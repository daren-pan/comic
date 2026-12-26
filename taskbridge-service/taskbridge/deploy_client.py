"""宿主机发布助手（deploy-helper）的 HTTP 客户端。

TaskBridge 在容器里，没有 docker；发布要动宿主机 docker。
所以它只通过本模块调宿主机上的 helper（白名单 target：web / front），
由 helper 执行固定脚本。这里不做任何命令拼接 —— target 只校验枚举。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from . import config

#: 支持发布的目标（与 deploy/deploy_helper.py 的 TARGETS 保持一致）
TARGETS = ("web", "front")


class DeployError(Exception):
    """发布助手调用失败（连同不上 / 鉴权失败 / 参数错误）。"""


class DeployBusy(DeployError):
    """已有发布在进行中（helper 返回 409）。"""

    def __init__(self, job_id: str = "") -> None:
        super().__init__(f"已有发布在进行中（job {job_id}）")
        self.job_id = job_id


def _call(method: str, path: str, body: dict | None = None, timeout: float = 10) -> dict:
    url = config.DEPLOY_URL.rstrip("/") + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if config.DEPLOY_TOKEN:
        headers["X-Deploy-Token"] = config.DEPLOY_TOKEN
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        detail: object = ""
        try:
            detail = json.loads(exc.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            pass
        if exc.code == 409 and isinstance(detail, dict) and detail.get("error") == "busy":
            raise DeployBusy(str(detail.get("job_id") or "")) from exc
        msg = detail.get("error") if isinstance(detail, dict) else detail
        raise DeployError(f"发布助手 HTTP {exc.code}：{msg or exc.reason}") from exc
    except Exception as exc:  # noqa: BLE001
        raise DeployError(f"连不上发布助手（{url}）：{exc}") from exc


def release(target: str) -> dict:
    """发起发布，返回 {job_id, target, status}。忙 / 失败抛 DeployBusy / DeployError。"""
    return _call("POST", "/release", {"target": target})


def status(job_id: str) -> dict:
    """查某次发布的状态：{job_id, target, status, exit_code, note, log_tail, ...}。"""
    return _call("GET", f"/release/{job_id}")


def latest() -> dict:
    return _call("GET", "/release/latest")
