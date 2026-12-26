# 踩坑与复盘（TaskBridge）
本文件只记录踩过的坑、实测结论与处理方式；设计取舍见 `../README.md`，参数见 README 的配置表。

## opencode 的日志目录可能不可写
默认写 `~/.local/share/opencode/log`，在受限沙箱或只读 HOME 下会直接报 `FileSystem.open(...)` 然后退出。
处理：把 `XDG_DATA_HOME` / `XDG_CACHE_HOME` / `XDG_CONFIG_HOME` 重定向到本服务自己的目录，路径由 `TB_XDG_ROOT` 决定（默认 `logs/taskbridge/ocdata`）。

## worktree 副本方案会把改动写回主仓库
worktree 的 `.git` 只是指针文件，`--git-common-dir` 会解析回主仓库；agent 据此把工程根判成主仓库，改动全落在主仓库、副本里 diff 为空。
处理：改用**分支模型**（原地开 `tb/<任务号>` 分支），不再有副本；同时保留「路径白名单 + 文件数上限」两道硬校验（无改动不再视为失败，正常进入待审回复）。

## 多行提示词经 `.cmd` 壳子会被截断
Windows 上 npm 全局安装的 `opencode` 是 `.cmd` 批处理壳子，命令行里的换行会被 `cmd.exe` 截断，多行需求只剩第一行。
处理：解析壳子内容找到真正的 `opencode.exe` 直接调用；同时把提示词里的换行压平成一行的 `\n` 转义（`_flatten`）。

## 容器里的 git 会把整仓看成已修改
仓库从 Windows 宿主挂进 Linux 容器时，工作区是 CRLF，而容器里的 git 默认按 LF 比较 → `git status` 报 400+ 个「已修改」。后果很隐蔽：**基线被污染后，真实改动反而被过滤成「无改动」**，任务全部失败。
处理：镜像里固化 `core.autocrlf true` 与 `core.fileMode false`（WSL 挂载的可执行位也不一致），并加 `safe.directory`（容器内以 root 操作宿主仓库）。

## opencode 的库不跨平台
宿主那份 `logs/taskbridge/ocdata` 是 Windows 版 opencode 建的 SQLite 库，Linux 容器读它会报 `Failed query: select ... from project`。
处理：容器把 `TB_XDG_ROOT` 指到 `/root/ocdata`，并挂独立命名卷 `taskbridge_oc`；宿主与容器各用各的。

## `pythonw` 拉不起 uvicorn
`pythonw.exe` 没有标准输出，uvicorn 启动阶段写日志会失败，进程起来又消失（现象：PID 出现后马上没了，端口不监听）。
处理：不要用 pythonw；无窗口需求改成 `cmd /c ... >> log 2>&1`（或用容器）。

## `run_task` 返回值扩容后要同步所有调用点
为支持只读问答，`agent.run_task` 的返回值从 2 个变成 3 个（多一个完整 stdout）。只改了 ask 分支，正常代码路径仍是 `a, b = ...`，结果每个改代码任务都报 `ValueError: too many values to unpack`。
处理：所有调用点统一解包；这类「改签名」必须全局搜一遍。

## 代理缓存会让「后端已挂」看起来正常
Dify 的 HTTP 节点经 `ssrf_proxy`（squid）出网，squid 默认会缓存 GET 响应。实测停掉后端后，**同一关键词仍返回旧数据**，只有新关键词才会走异常分支。
处理：在 `dify/docker/ssrf_proxy/squid.conf.template` 里加 `cache deny all` 并重建该容器。这条不在本模块内，但排查时容易误判成「TaskBridge 没生效」。

## 应用后自动推送与容器 ssh 依赖
apply 成功后会**先在本地提交，再推远端** —— 两步都在同一次 apply 里完成，无需再手工 push。
推送失败**不回滚**本地提交（提交已在 `tb/<任务号>` 分支上，代码不会丢）：错误按原样回报到 QQ，并附上补救命令，方便人工补推或修正凭据后重试。
容器里必须装 `openssh-client`，且把宿主 `~/.ssh` **只读**挂载进容器；缺任一项时 `git push` 会报 `cannot run ssh`（找不到 ssh 可执行文件或读不到密钥）。
## 改完代码要发布：只能走宿主机白名单助手（deploy-helper）

`comic-taskbridge` 跑在容器里，没有 docker CLI 也没有 `/var/run/docker.sock`（见上一条同类问题）。发布要动宿主机 docker，但**不能把 socket 挂进容器** —— 那等于把宿主机 root 交给 agent。
处理：宿主机上跑 `deploy/deploy_helper.py`（systemd `deploy-helper.service`），只监听 docker0 网关、只认 `X-Deploy-Token`、只接受白名单 target：

| target | 固定命令 |
|---|---|
| `web` | `bash deploy/up.sh --web` |
| `front` | `bash deploy/up.sh --front` |

成功后顺手 `docker exec comic-front nginx -s reload`：comic-app 重建后 IP 会变，comic-front 的 nginx 只在启动时解析一次 upstream，不重载就一直 502（见 `deploy` 相关笔记）。
同一时刻只允许一个发布在跑：忙时 `POST /release` 返回 409 `busy`，只读查询不受影响。
TaskBridge 侧：`deploy_client.py` 客户端 + `worker.start_deploy/_watch_deploy`（轮询结果、写回 `deploy_*` 字段并推 QQ）。
命令：`发布 web`（纯发布）/ `应用 XXXX`（只提交，不发布）/ `应用并发布 web`、`应用 XXXX 并发布 front`（提交成功且推送成功后才发起发布）。回复带「发布」但不在动词形状里的照常当需求提交。
踩坑：`helper` 的 `REPO/LOG_DIR` 在模块导入时读环境变量；测试注入要在 import 前设 env 或直接改模块属性。systemd 的 `EnvironmentFile` 需 `chmod 600`。
## agent 查容器状态：deploy-helper 加只读 `/status`，容器内走 `deploy/deploy_ctl.py status`
第一版 helper 只有发布接口，所以问「查容器状态」时 agent 仍只能答“没有 docker”。补法：helper 新增 `GET /status`（同一令牌），固定执行只读 `docker ps -a`，只返回 `comic-*` 的 name/image/status/ports；容器内 `python3 deploy/deploy_ctl.py status` 读 `TB_DEPLOY_URL` / `TB_DEPLOY_TOKEN` 直连它。`worker.ENV_HINT` 追加到每个任务提示词末尾告诉 agent 怎么用。发布仍只能由人回复「发布 web」/「应用并发布」触发，agent 拿不到 `/release` 入口。
## 对外消息统一走 messages.py（标签头 + 正文 + 下一步）
以前各处 `f-string` 拼文案：格式不一、英文枚举外漏（answered / succeeded）、「应用」既 reply 又 push 造成同一动作两条 QQ。现在全部由 `messages.render(kind, **fields)` / `messages.status(task, deploy_text)` 生成：标题 `【类型·状态】#任务号 [· commit/job/耗时]`，正文固定字段且整条 ≤ `PUSH_MAX_CHARS`（800，答案留头、日志留尾，截断提示「进度 ID」看全文），末行固定「下一步：…」。**下一步里的可复制命令不带 `#`**（RE_TASK_ID 只认 8 位任务号开头；标题里才用 `#`）。同步命令（应用/发布/进度/丢弃）的回执只走 `/command` 的 reply，不另推 QQ（`worker.apply_task(..., announce=False)`）；异步事件（待审、查询结果、任务失败、发布结果/超时）才 `notify.push_text`。单测见 `taskbridge-service/tests/test_messages.py`。
## Dify「输入标准化」的命令白名单要和 TaskBridge 同步
不带编号的运维命令（应用 / 丢弃 / 进度 / 发布…）会先过 Dify 输入标准化节点（id `1794908983401`）的正则；漏一个就会被 Dify 当成「首次使用」回菜单，根本到不了 TaskBridge。2026-12-26 加「发布」后曾漏掉，已在线上工作流（version_number 19）补成 `应用|提交|丢弃|放弃|进度|状态|帮助|发布|部署|deploy|apply|discard|status|help`；同时把「确认分类」answer 改成统一的 `【请选择服务】` 菜单。以后 TaskBridge 新增顶层命令词，必须同步改 Dify 这个正则并发布工作流。Dify 的「回复」节点原样输出 `reply`，不额外包前后缀。
## 小D 人设（只改口吻，不改规则）
`persona.py` 的 `STYLE_HINT` 追加到 opencode 的每个任务提示词（改代码和只读问答都带），让 answer / 待审「说明」用「小D」口吻：自称小D、称用户「主人」、古灵精怪可轻微卖萌（一段最多一个「～」或颜文字），先说正事。`ASK_PREFIX`（只读约束）、`ENV_HINT`（容器内怎么查状态）、`messages.py` 的标签头/改动清单/「下一步」命令保持不变；命令、代码、diff、提交信息不得带语气词。`TB_PERSONA=off` 可一键关闭 TaskBridge 侧人设。Dify 侧（工作流 v20）：`LLM` / `LLM 3` 的 system prompt 与小D一致；原静态「确认分类」answer 节点改为「小D接待」LLM →「小D回复整理」Code（强制附完整 1/2/3 菜单）→ Answer；输入标准化支持呼叫（小D/在吗/小D你好）与「小D <请求>」剥称呼，任务/运维类请求直接进任务线，纯寒暄/菜单走接待。人设节点不影响意图分类与路由判断。
## 固定模板也要小D口吻（人设 + 固定骨架）
2026-12-26 晚起 `messages.py` 的**全部** render/status 文案都带小D口吻：同步回执（帮助、已受理、已提交/未推送、已丢弃、进度、发布用法/进行中/未开始/发起失败、没有待确认任务…）与异步推送（待审、查询结果、失败、发布成功/失败/超时）正文加「主人～小D…」式引导，`下一步：` 带小D建议但**命令原文、标签头 `【类型·状态】#ID`、字段（commit、job、改动量、退出码、日志原文）、下一步命令不带 #** 全部保留。opencode 生成的 answer / 说明仍由 `persona.STYLE_HINT` 带人设。单测 `test_messages.py` 新增：每条至少含「小D」或「主人」、固定字段仍在、命令仍可被 `_split_verb` 解析、总长 ≤800。
## 真正开口的是 opencode：TaskBridge 的「小D语气层」(voice.py)
固定小D文案只是骨架与兜底；实际每条对外消息（同步回执 + 异步推送 + 发布结果）都会把 `messages.py` 渲染出的标准模板交给 `voice.say()/say_status()`：
`agent.run_voice()` 在独立 scratch 目录跑 `opencode run --pure --dir <空目录> -m <模型>`（**不带 --auto、不加载插件**，独立 `VOICE_ROOT`/XDG，与任务 opencode 隔离），让它以小D口吻重写标准通知；默认 `TB_VOICE=opencode`，`TB_VOICE_TIMEOUT=25s`，`TB_VOICE=off` 可切回固定文案。
重写后由 `voice._valid()` 硬校验：首行标签/任务号/commit/job/耗时/退出码原样、所有「」里的命令与参数一个不少、文件路径齐全、提交信息/需求/改动/日志尾部原文保留、最后一行以「下一步：」开头、整条 ≤ `PUSH_MAX_CHARS`。任何一项不过、超时或 opencode 异常 → 自动退回标准模板（`[voice]` 日志可见），所以事实/命令永远不丢。实测单次重写约 5~6 秒（容器内）；同步命令会慢几秒，异步推送由后台线程承担。

省调用原则（2026-12-26 优化）：**任务自己产出的文字不再二次 voice**——`_run_ask` / code 无改动回答的 `answered`、改完待审的 `review`（说明来自任务 opencode 带的小D人设）、任务失败的 `failed` 都直接 `messages.render` 套模板（`messages.render` 的固定小D串只作标签/引导骨架）。`voice.say` 只留给任务 opencode 不在场时的控制面消息：已受理回执、帮助、应用/丢弃/发布回执、进度查询、发布结果/超时等。
## 追问要沿用最近一次线路（Dify v21 修正）
之前 Dify「输入标准化」只在 `last_kind in ("1","2")` 时沿用线路；选过 3 后不带编号的追问（如「那网页端呢」「再查一下数据库」）会落到「首次使用」→ 回菜单。2026-12-26 改为 `last_kind in ("1","2","3")` 都沿用——除非用户明确写了新的 1/2/3 编号或运维命令。纯呼叫/寒暄（小D/在吗）仍走小D接待且不改 last_kind；带称呼的请求按 2.5 分支处理。TaskBridge 的 `ASK_HINTS` 补了「呢」，让「那网页端呢」这类追问归只读查询。
