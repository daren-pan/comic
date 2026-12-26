#!/usr/bin/env python3
"""容器内只读查询宿主机 comic 容器状态（经 deploy-helper 的 GET /status）。

agent 在 comic-taskbridge 里没有 docker CLI / docker.sock；
TaskBridge 已把 TB_DEPLOY_URL / TB_DEPLOY_TOKEN 注入容器环境，本脚本继承后直连宿主机 helper。
只能查状态，不能发布 —— 发布由人回复「发布 web」/「应用并发布」触发。

用法：python3 deploy/deploy_ctl.py status
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd != "status":
        print("用法：python3 deploy/deploy_ctl.py status")
        return 2
    base = os.environ.get("TB_DEPLOY_URL", "http://host.docker.internal:8899").rstrip("/")
    token = os.environ.get("TB_DEPLOY_TOKEN", "")
    if not token:
        print("缺少 TB_DEPLOY_TOKEN（需要在 comic-taskbridge 容器内运行）", file=sys.stderr)
        return 2
    req = urllib.request.Request(base + "/status", headers={"X-Deploy-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        print(f"查询失败：HTTP {exc.code} {exc.read().decode('utf-8', 'replace')[:200]}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"查询失败：{exc}", file=sys.stderr)
        return 1
    items = data.get("containers") or []
    if not items:
        print("没有找到 comic-* 容器。")
        return 0
    ts = data.get("ts", "")
    print(f"comic 容器状态（{ts}）：")
    for c in items:
        print(f"  {c['name']:<18} {c['status']:<26} {c['image']:<24} {c.get('ports') or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
