"""小D 语气层：把 TaskBridge 标准模板交给 opencode CLI 以小D口吻重写。

流程：
  messages.render/status → 标准模板（确定性、事实与命令都写死）
       ↓  voice.say/say_status
  拼 instruction + 标准模板 → agent.run_voice()（opencode run --pure，不带 --auto）
       ↓  校验：首行标签/任务号、所有「」命令、文件名、关键字段、日志尾部、长度
  合格 → 用 opencode 写出来的小D口吻回复
  不合格 / 超时 / 异常 / TB_VOICE=off → 退回 messages 的固定小D模板（永不失联、事实不丢）

固定模板从此是「不能变的骨架 + 兜底」，真正说出口的话由 opencode 每次现写，所以不会每次都是同一句。
"""
from __future__ import annotations

import re
from typing import Any

from . import agent, config, messages

_VOICE_PROMPT = (
    "你是「小D」——聚漫画团队里古灵精怪的项目助手。下面是一条 TaskBridge 生成的标准通知，"
    "请把它改写成你亲口对「主人」说的消息：保持标准模板的骨架和全部事实，只把生硬的引导语/衔接语换成小D的语气。\n"
    "【硬性要求】\n"
    "1. 第一行原样保留（标签、任务号、commit/job/耗时/退出码等一字不改），前面不要加任何东西。\n"
    "2. 最后一行必须以「下一步：」开头，并原样保留通知里所有「」里的命令、参数、数字，一个不能少、不改字、不加#。\n"
    "3. 所有事实原样保留：文件名、个数、改动量、提交信息、报错原文、日志尾部原文；不要编造、不要省略。\n"
    "4. 中间可以改写的只是小D的引导语、衔接语和收尾话：活泼、俏皮、口语化，可轻微卖萌（最多一个「～」或颜文字），"
    "称用户「主人」、自称「小D」；先讲正事，别油腻别刷屏。\n"
    "5. 不调用任何工具、不读写文件、不解释；只输出改写后的整条消息，不要代码块、不要前后缀。\n"
    "6. 整条不超过 {limit} 字。\n\n"
    "【标准通知】\n{canonical}"
)

_LABELS_MUST_KEEP = ("提交信息：", "需求：", "改动：", "日志尾部：")


def _build_prompt(canonical: str) -> str:
    return _VOICE_PROMPT.format(limit=messages._limit(), canonical=canonical)


def _valid(canonical: str, voiced: str) -> bool:
    """严格校验：骨架/事实/命令必须都在，否则退回标准模板。"""
    if not voiced or len(voiced) > messages._limit():
        return False
    cl = canonical.splitlines()
    vl = voiced.splitlines()
    if not vl or vl[0].strip() != cl[0].strip():
        return False
    if cl[-1].startswith("下一步：") and not vl[-1].startswith("下一步："):
        return False
    # 所有「」括起来的命令/参数/提示一个都不能少
    for token in re.findall(r"「([^」]+)」", canonical):
        if token not in voiced:
            return False
    # 文件清单里的每个路径都要在
    for line in cl:
        m = re.match(r"^\s*· (.+)$", line)
        if m and m.group(1).strip() not in voiced:
            return False
    # 关键字段标签、需求/改动/提交信息原文要保留
    for label in _LABELS_MUST_KEEP:
        if label not in canonical:
            continue
        if label not in voiced:
            return False
        for line in cl:
            if line.startswith(label):
                value = line[len(label):].strip()
                if value and value not in voiced:
                    return False
    # 日志尾部原文必须原样出现
    body = "\n".join(cl[1:-1]) if len(cl) > 2 else ""
    if "日志尾部：\n" in body:
        tail = body.split("日志尾部：\n", 1)[1].strip()
        if tail and tail not in voiced:
            return False
    return True


def _voice(canonical: str) -> str:
    if config.VOICE_MODE != "opencode":
        return canonical
    try:
        voiced = agent.run_voice(_build_prompt(canonical), timeout=config.VOICE_TIMEOUT).strip()
    except Exception as exc:  # noqa: BLE001 —— 语气失败绝不能影响通知送达
        print(f"[voice] opencode 重写失败，退回标准模板：{exc}", flush=True)
        return canonical
    if not _valid(canonical, voiced):
        print("[voice] opencode 输出未通过校验（骨架/命令/事实可能被改动），退回标准模板", flush=True)
        return canonical
    print(f"[voice] 已由 opencode 现写（{len(canonical)}→{len(voiced)} 字）", flush=True)
    return voiced


def say(kind: str, **fields: Any) -> str:
    """渲染一条标准消息，再交给 opencode 以小D口吻说出来；失败退回标准模板。"""
    return _voice(messages.render(kind, **fields))


def say_status(task: dict[str, Any], deploy_text: str = "") -> str:
    return _voice(messages.status(task, deploy_text))
