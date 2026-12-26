"""TaskBridge 对外消息统一渲染（纯函数，无 IO、不连库）—— 小D人设 + 固定模板。

所有推给 QQ / 经 Dify 回给用户的文字都从这里出，固定三段：

    【类型·状态】#任务号 [· 附加信息]
    正文：小D口吻的引导语 + 固定字段；超长按预算截断（答案留头、日志留尾），并提示「进度」看全文
    下一步：小D的建议 + 可直接复制的命令

约定：
  · 任务号在标题里写作 `#3F863057`；**可复制的命令里不带 #**（TaskBridge 的 RE_TASK_ID 不认 #）；
  · 整条不超过 config.PUSH_MAX_CHARS（QQ 官方单条上限，默认 800），保证不会被拒收；
  · 状态永远用中文，不暴露 answered / applied / succeeded 这类英文枚举；
  · 小D人设只改口吻：标签、字段、文件清单、命令原文、报错/日志原文保持不动。
"""
from __future__ import annotations

from typing import Any

from . import config

_STATUS_CN = {
    "queued": "排队中",
    "running": "执行中",
    "awaiting_review": "待确认",
    "applying": "正在提交",
    "applied": "已提交",
    "discarded": "已丢弃",
    "failed": "失败",
    "answered": "已回答",
    "deploying": "发布中",
    "deployed": "已发布",
    "deploy_failed": "发布失败",
}


def _limit() -> int:
    try:
        n = int(getattr(config, "PUSH_MAX_CHARS", 800))
    except Exception:  # noqa: BLE001
        n = 800
    return max(300, n)


def _clip(text: Any, n: int, mode: str = "head") -> str:
    """截到 n 字以内：head 留开头、tail 留结尾，截断处补省略号。"""
    s = str(text or "").strip()
    if n <= 1:
        return "…" if s else ""
    if len(s) <= n:
        return s
    return ("…" + s[-(n - 1):]) if mode == "tail" else (s[: n - 1] + "…")


def _budget(header: str, footer: str) -> int:
    """正文可用字数 = 总上限 − 标题 − 下一步段 − 换行。"""
    return max(40, _limit() - len(header) - len(footer) - 2)


def _assemble(header: str, body: str = "", next_step: str = "") -> str:
    limit = _limit()
    body = (body or "").strip()
    footer = f"下一步：{next_step}" if next_step else ""
    fixed = len(header) + (1 + len(footer) if footer else 0)
    avail = max(0, limit - fixed - (1 if body else 0))
    if len(body) > avail:
        body = body[: max(0, avail - 1)].rstrip() + ("…" if avail > 1 else "")
    parts = [header]
    if body:
        parts.append(body)
    if footer:
        parts.append(footer)
    return "\n".join(parts)


def _file_lines(files: list[str], max_show: int = 6) -> list[str]:
    files = list(files or [])
    lines = [f"  · {_clip(f, 78)}" for f in files[:max_show]]
    if len(files) > max_show:
        lines.append(f"  … 共 {len(files)} 个文件，完整列表回复「进度」查看")
    return lines


def _summary_lines(files: list[str], diff_stat: str, answer: str, avail: int) -> list[str]:
    stat = (diff_stat or "").strip()
    lines = [f"改动：{len(files)} 个文件" + (f"（{_clip(stat, 70)}）" if stat else "")]
    lines += _file_lines(files)
    ans = (answer or "").strip()
    if ans:
        rest = avail - len("\n".join(lines)) - len("\n说明：")
        if rest >= 24:
            lines.append("说明：" + _clip(ans, rest))
    return lines


# ---------------- 各场景渲染（小D口吻 + 固定骨架） ----------------

def _help(**_f: Any) -> str:
    return "\n".join([
        "【帮助】小D的使用说明",
        "主人～小D会这些：",
        "改代码：直接发需求，如「3 把首页轮播改成 5 秒」",
        "查问题：如「3 查一下 comic 容器状态」（只读，不改文件）；聊天直接叫「小D」也行～",
        "待确认后：回复「应用 3F863057」只提交｜「应用并发布 web」提交并上线｜「丢弃 3F863057」放弃",
        "只上线：「发布 web」或「发布 front」｜看进度：「进度 3F863057」｜看线路：「分支」",
        "下一步：主人直接发一句需求或问题就行，小D随时候命～",
    ])


def _accepted(task_id: str, mode: str = "code", text: str = "", **_: Any) -> str:
    kind = "查询" if mode == "ask" else "改代码"
    header = f"【已受理·{kind}】#{task_id}"
    next_step = f"主人稍等～完成后小D会主动发消息给你；随时回复「进度 {task_id}」查看"
    avail = _budget(header, "下一步：" + next_step)
    if mode == "ask":
        body = "主人稍等，小D这就去翻翻～\n需求：" + _clip(text, max(10, avail - 18))
    else:
        body = "好嘞主人～小D这就去干活！\n需求：" + _clip(text, max(10, avail - 18))
    return _assemble(header, body, next_step)


def _answered(task_id: str, answer: str = "", **_: Any) -> str:
    header = f"【查询结果】#{task_id}"
    next_step = f"小D随时候命，主人还想问啥直接发就行～回复「进度 {task_id}」可重看完整回答"
    avail = _budget(header, "下一步：" + next_step)
    text = str(answer or "").strip() or "（小D这次没拿到答案…）"
    note = f"\n…内容有点长，已截断；回复「进度 {task_id}」看全文～"
    if len(text) > avail:
        text = text[: max(0, avail - len(note) - 1)].rstrip() + note
    return _assemble(header, text, next_step)


def _no_answer(task_id: str, **_: Any) -> str:
    header = f"【查询结果】#{task_id}"
    next_step = f"主人换个说法再问小D一次；回复「进度 {task_id}」看执行日志"
    return _assemble(header, "呜…小D这次没拿到能读的回答，可能中途卡了一下～", next_step)


def _review(task_id: str, files: list[str] | None = None, diff_stat: str = "", answer: str = "", **_: Any) -> str:
    files = list(files or [])
    header = f"【改代码·待确认】#{task_id}"
    next_step = f"主人回复「应用 {task_id}」小D就提交｜「应用并发布 web」提交并上线｜「丢弃 {task_id}」放弃"
    avail = _budget(header, "下一步：" + next_step)
    intro = "主人～小D改好啦，等你过目哟～"
    lines = [intro] + _summary_lines(files, diff_stat, answer, avail - len(intro) - 1)
    return _assemble(header, "\n".join(lines)[:avail], next_step)


def _applied(task_id: str, commit: str = "-", message: str = "", deploy: str = "", deploy_state: str = "",
             deploy_job: str = "", deploy_log: str = "", **_: Any) -> str:
    header = f"【已提交】#{task_id} · commit {commit}"
    lines = ["搞定！小D已经帮主人提交并推送到远端啦～", f"提交信息：{_clip(message, 90)}"]
    if deploy:
        if deploy_state == "running":
            lines.append(f"发布 {deploy}：小D已经发起啦（job {deploy_job}）")
            next_step = f"主人稍等，完成后小D推结果给你；回复「进度 {task_id}」查看"
        elif deploy_state == "busy":
            lines.append(f"发布 {deploy}：还没开始呢（已有发布在进行中）")
            next_step = f"等当前发布完成后，主人回复「发布 {deploy}」小D再发"
        elif deploy_state == "skipped":
            lines.append(f"发布 {deploy}：没有发起（推送失败）")
            next_step = f"主人先处理推送，再回复「发布 {deploy}」小D来发"
        else:
            lines.append(f"发布 {deploy}：发起失败（{_clip(deploy_log or '未知原因', 100)}）")
            next_step = f"主人回复「发布 {deploy}」小D再试一次；回复「进度 {task_id}」看详情"
    else:
        next_step = "主人想上线就回复「发布 web」；下次也可以用「应用并发布 web」一步到位"
    avail = _budget(header, "下一步：" + next_step)
    return _assemble(header, "\n".join(lines)[:avail], next_step)


def _unpushed(task_id: str, commit: str = "-", message: str = "", push_msg: str = "", deploy: str = "", **_: Any) -> str:
    header = f"【已提交·未推送】#{task_id} · commit {commit}"
    next_step = "主人登录服务器执行 cd /root/comic && git push，推完回复「发布 web」"
    avail = _budget(header, "下一步：" + next_step)
    lines = [
        "呜…主人，小D本地提交成功了，可推送远端时翻车了：",
        f"提交信息：{_clip(message, 90)}",
        "失败原因：" + _clip(push_msg or "未知原因", 160),
    ]
    if deploy:
        lines.append(f"发布 {deploy}：未发起（推送没成功）")
    lines.append("本地提交还在；若远端有新提交，先 git pull --rebase 再推～")
    return _assemble(header, "\n".join(lines)[:avail], next_step)


def _discarded(task_id: str, **_: Any) -> str:
    header = f"【已丢弃】#{task_id}"
    return _assemble(header, "好嘞～小D已经把这次的改动和分支收拾干净啦，main 一点没动～", "主人直接发新需求给小D就行～")


def _no_pending(**_f: Any) -> str:
    header = "【提示】没有待确认的任务"
    return _assemble(header, "小D翻了翻，现在没有等主人确认的改动哦～", "要修改就直接告诉小D；回复「进度」看最近任务")


def _no_tasks(**_f: Any) -> str:
    header = "【提示】还没有任何任务"
    return _assemble(header, "小D这里还空空如也呢～", "主人直接发一句需求或问题，比如「3 查一下 comic 容器状态」")


def _not_found(task_id: str = "", **_: Any) -> str:
    header = "【提示】没有找到这个任务"
    return _assemble(header, f"呜…小D没翻到任务号：{task_id or '（空）'}，主人核对下 8 位编号嘛～",
                     "回复「进度」看最近任务；回复「帮助」小D给你讲用法")


def _deploy_running(task_id: str, target: str = "web", job: str = "", **_: Any) -> str:
    header = f"【发布·进行中】#{task_id} → {target}" + (f" · job {job}" if job else "")
    return _assemble(header, f"收到主人！小D已经在宿主机上开始发布 {target} 啦～（重建镜像并重启对应服务）",
                     f"主人稍等，完成后小D马上报信；回复「进度 {task_id}」查看")


def _deploy_timeout(task_id: str, target: str = "web", job: str = "", **_: Any) -> str:
    header = f"【发布·进行中】#{task_id} → {target}" + (f" · job {job}" if job else "")
    return _assemble(header, "呜…等了这么久还在跑，小D先不催它～发布仍在宿主机执行中。",
                     f"回复「进度 {task_id}」查看；完成后小D还是会推送结果")


def _deploy_ok(task_id: str, target: str = "web", job: str = "", duration: Any = None, note: str = "", **_: Any) -> str:
    header = f"【发布·成功】#{task_id} → {target}" + (f" · job {job}" if job else "") + (
        f" · {int(duration)}s" if isinstance(duration, (int, float)) else "")
    body = f"叮咚～发布成功！小D已经把 {target} 重新上线啦：宿主机发布脚本执行成功，comic-front nginx 也重载好了 (๑•̀ㅂ•́)و✧"
    if note:
        body += f"\n小D提醒：{_clip(note, 120)}"
    return _assemble(header, body, "主人打开页面验验货～想查容器状态可发「3 查一下 comic 容器状态」")


def _deploy_fail(task_id: str, target: str = "web", job: str = "", exit_code: Any = None, tail: str = "", **_: Any) -> str:
    header = f"【发布·失败】#{task_id} → {target}" + (f" · job {job}" if job else "") + (
        f" · 退出码 {exit_code}" if exit_code is not None else "")
    next_step = f"主人回复「发布 {target}」让小D再试一次；回复「进度 {task_id}」看完整日志"
    avail = _budget(header, "下一步：" + next_step)
    prefix = "呜…这次发布没成功，小D把日志尾巴叼来给主人看：\n日志尾部：\n"
    body = prefix + _clip(tail, max(20, avail - len(prefix)), mode="tail")
    return _assemble(header, body[:avail], next_step)


def _deploy_busy(task_id: str, target: str = "web", job: str = "", **_: Any) -> str:
    header = f"【发布·未开始】#{task_id} → {target}"
    body = "哎呀主人，已经有一个发布在跑啦" + (f"（job {job}）" if job else "") + "，小D这次先不抢～"
    return _assemble(header, body, f"等它完成后，主人回复「发布 {target}」；回复「进度 {task_id}」看当前进度")


def _deploy_start_failed(task_id: str, target: str = "web", error: str = "", **_: Any) -> str:
    header = f"【发布·失败】#{task_id} → {target}"
    next_step = f"主人确认 deploy-helper 正常后，回复「发布 {target}」小D再试一次"
    avail = _budget(header, "下一步：" + next_step)
    return _assemble(header, "呜呜…小D没能把发布送出去：" + _clip(error or "未知原因", max(10, avail - 15)), next_step)


def _failed(task_id: str, error: str = "", hint: str = "", **_: Any) -> str:
    header = f"【失败】#{task_id}"
    next_step = hint or f"主人重发需求再试一次；回复「进度 {task_id}」小D给你翻详情"
    avail = _budget(header, "下一步：" + next_step)
    return _assemble(header, "呜…小D这次没办好，原因：" + _clip(error or "未知原因", max(10, avail - 15)), next_step)


def _usage_deploy(targets: Any = None, **_: Any) -> str:
    names = "、".join(targets or ("web", "front"))
    header = "【用法】发布命令"
    body = f"主人～小D能发布的目标是：{names} 哦（web=网页端 85，front=移动端 86）。\n用法：回复「发布 web」或「发布 front」"
    return _assemble(header, body, "主人直接回复上面的命令就行；不确定就问小D「帮助」")


_BUILDERS = {
    "help": _help,
    "accepted": _accepted,
    "answered": _answered,
    "no_answer": _no_answer,
    "review": _review,
    "applied": _applied,
    "unpushed": _unpushed,
    "discarded": _discarded,
    "no_pending": _no_pending,
    "no_tasks": _no_tasks,
    "not_found": _not_found,
    "deploy_running": _deploy_running,
    "deploy_timeout": _deploy_timeout,
    "deploy_ok": _deploy_ok,
    "deploy_fail": _deploy_fail,
    "deploy_busy": _deploy_busy,
    "deploy_start_failed": _deploy_start_failed,
    "failed": _failed,
    "usage_deploy": _usage_deploy,
}


def render(kind: str, **fields: Any) -> str:
    """按场景渲染一条消息。kind 必须是 _BUILDERS 里的键。"""
    builder = _BUILDERS.get(kind)
    if builder is None:
        raise KeyError(f"未知消息类型：{kind}")
    return builder(**fields)


def status(task: dict[str, Any], deploy_text: str = "") -> str:
    """「进度 / 进度 <任务号>」的回复：按任务当前状态渲染（小D口吻 + 固定骨架）。"""
    tid = task["id"]
    st = task.get("status") or ""
    dt = task.get("deploy_target") or ""
    extra = f"\n{deploy_text}" if deploy_text else ""
    if st == "awaiting_review":
        header = f"【进度·待确认】#{tid}"
        next_step = f"主人回复「应用 {tid}」小D就提交｜「应用并发布 web」提交并上线｜「丢弃 {tid}」放弃"
        avail = _budget(header, "下一步：" + next_step)
        intro = "主人～小D还在等你发话确认呢～"
        lines = [intro] + _summary_lines(task.get("files") or [], task.get("diff_stat") or "", task.get("answer") or "", avail - len(intro) - 1)
        body = "\n".join(lines) + extra
        return _assemble(header, body[:avail], next_step)
    if st == "answered":
        return _answered(tid, answer=task.get("answer") or "")
    if st == "applied":
        header = f"【进度·已提交】#{tid} · commit {task.get('commit_hash') or '-'}"
        body = f"提交信息：{_clip(task.get('commit_msg') or '', 90)}\n小D已经提交好啦～ " + (deploy_text or "目前还没发布哦")
        return _assemble(header, body, f"想上线就回复「发布 web」；回复「进度 {tid}」刷新")
    if st == "failed":
        header = f"【进度·失败】#{tid}"
        next_step = "主人重发需求再试一次；或发「帮助」看用法"
        avail = _budget(header, "下一步：" + next_step)
        return _assemble(header, ("呜…小D这次没成功，原因：" + _clip(task.get("error") or "未知原因", max(10, avail - 14)))[:avail] + extra, next_step)
    if st in ("queued", "running"):
        header = f"【进度·{_STATUS_CN[st]}】#{tid}"
        body = "小D已经在排队等着啦，马上开工～" if st == "queued" else "小D正在卖力处理中，完成后会自动推送结果～"
        return _assemble(header, body, f"主人稍候看推送；回复「进度 {tid}」可再查")
    if st == "discarded":
        header = f"【进度·已丢弃】#{tid}"
        return _assemble(header, "小D已经把改动和分支收拾干净啦，main 未受影响～", "主人直接发新需求给小D就行～")
    if st == "deploying":
        header = f"【进度·发布中】#{tid} → {dt or '-'}"
        return _assemble(header, "小D正在宿主机上帮主人发布呢～" + extra, f"完成后小D推送结果；回复「进度 {tid}」查看")
    if st == "deployed":
        header = f"【进度·已发布】#{tid} → {dt or '-'}"
        return _assemble(header, deploy_text or "发布成功啦～", "主人打开页面验验货；查容器状态可发「3 查一下 comic 容器状态」")
    if st == "deploy_failed":
        header = f"【进度·发布失败】#{tid} → {dt or '-'}"
        next_step = f"回复「发布 {dt}」小D再试一次" if dt else "主人回复「发布 web」小D再试一次"
        body = deploy_text or ("呜…这次发布没成功：\n" + _clip(task.get("deploy_log") or "未知原因", 200, mode="tail"))
        return _assemble(header, body, next_step)
    header = f"【进度】#{tid} · {_STATUS_CN.get(st, st)}"
    return _assemble(header, extra.strip() or "小D在盯着呢～", f"回复「进度 {tid}」刷新；回复「帮助」看用法")
