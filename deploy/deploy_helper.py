#!/usr/bin/env python3
"""deploy-helper —— 宿主机发布助手（只认白名单目标，命令写死）。

为什么单独一个服务：
  comic-taskbridge 跑在容器里，没有 docker CLI / docker.sock；而「发布」要动宿主机 docker。
  既不能把 socket 塞进容器（等于给 agent 宿主机 root），也不能让容器里的 opencode 自己跑发布。
  所以由宿主机上的这个小进程代劳：只接受 `target` 枚举（web / front），命令固定。

接口（全部 JSON，除 /healthz 外都要 X-Deploy-Token）：
  GET  /healthz             {ok, targets, busy}
  GET  /targets             可用目标
  POST /release             {target} -> 202 {job_id} | 409 {error:"busy", job_id}
  GET  /release/{job_id}    {job_id, target, status, exit_code, note, log_tail}
  GET  /release/latest      最近一次发布
  GET  /status              只读：comic-* 容器的运行状态（docker ps）

状态机：running → succeeded | failed。同一时刻只允许一个发布在跑（串行），
后来的请求得到 409 busy —— 只读查询（/release/...）不受影响。
"""
from __future__ import annotations

import hmac
import json
import os
import signal
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(os.environ.get("DEPLOY_REPO", "/root/comic")).resolve()
BIND = os.environ.get("DEPLOY_HELPER_BIND", "127.0.0.1")
PORT = int(os.environ.get("DEPLOY_HELPER_PORT", "8899"))
TOKEN = os.environ.get("DEPLOY_HELPER_TOKEN", "")
TIMEOUT = int(os.environ.get("DEPLOY_HELPER_TIMEOUT", "900"))
LOG_DIR = Path(os.environ.get("DEPLOY_HELPER_LOG_DIR", str(REPO / "logs" / "deploy-helper")))

#: 白名单：target -> 固定命令（不接收任何额外参数）
TARGETS: dict[str, list[str]] = {
    "web": ["bash", "deploy/up.sh", "--web"],
    "front": ["bash", "deploy/up.sh", "--front"],
}

#: 发布后要重载 nginx 的容器：comic-app 重建后 IP 会变，而 comic-front 的 nginx 只在启动时解析一次
RELOAD_NGINX = ("comic-front",)

_lock = threading.Lock()
_jobs: dict[str, dict] = {}
_running: str | None = None


def _tail(path: str, n: int = 1500) -> str:
    try:
        data = Path(path).read_bytes()
        return data[-n:].decode("utf-8", "replace")
    except OSError:
        return ""


def _public(job: dict) -> dict:
    out = {k: v for k, v in job.items() if k not in ("log", "note")}
    out["note"] = job.get("note", "")
    out["log_tail"] = _tail(job.get("log", ""))
    return out


def _container_status() -> list[dict]:
    """只读查询宿主机上的 comic-* 容器（固定 docker ps 命令，不接受任何参数）。"""
    r = subprocess.run(
        ["docker", "ps", "-a", "--format", "{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}"],
        capture_output=True, text=True, timeout=20,
    )
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "docker ps failed").strip()[:300])
    items: list[dict] = []
    for line in r.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        name = parts[0].split(",")[0].strip()
        if not name.startswith("comic-"):
            continue
        items.append({"name": name, "image": parts[1], "status": parts[2], "ports": parts[3] or "-"})
    return sorted(items, key=lambda x: x["name"])


def _run_job(job_id: str, target: str) -> None:
    global _running
    job = _jobs[job_id]
    log_path = Path(job["log"])
    cmd = TARGETS[target]
    rc = -1
    note = ""
    try:
        with log_path.open("wb") as fh:
            fh.write(f"[deploy-helper] {time.strftime('%F %T')} target={target} cmd={' '.join(cmd)}\n".encode())
            fh.flush()
            proc = subprocess.Popen(
                cmd, cwd=str(REPO), stdout=fh, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True,
            )
            try:
                rc = proc.wait(timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                proc.wait()
                fh.write(f"\n[deploy-helper] TIMEOUT after {TIMEOUT}s\n".encode())
                fh.flush()
                rc = -9
        if rc == 0:
            for name in RELOAD_NGINX:
                try:
                    r = subprocess.run(
                        ["docker", "exec", name, "nginx", "-s", "reload"],
                        capture_output=True, text=True, timeout=30,
                    )
                    with log_path.open("ab") as fh:
                        fh.write(f"[deploy-helper] reload {name}: rc={r.returncode} {(r.stderr or '').strip()[:200]}\n".encode())
                    if r.returncode != 0:
                        note = f"nginx reload 失败（{name}），请检查"
                except Exception as exc:  # noqa: BLE001
                    note = f"nginx reload 失败：{exc}"
    except Exception as exc:  # noqa: BLE001
        rc = -1
        note = f"{type(exc).__name__}: {exc}"
    with _lock:
        job["status"] = "succeeded" if rc == 0 else "failed"
        job["exit_code"] = rc
        job["finished_at"] = time.time()
        job["note"] = note
        _running = None


class Handler(BaseHTTPRequestHandler):
    server_version = "deploy-helper/1.0"

    def log_message(self, fmt, *args):  # 安静一点，结果都在 job 状态里
        return

    def _send(self, code: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authed(self) -> bool:
        if not TOKEN:
            return False
        return hmac.compare_digest(self.headers.get("X-Deploy-Token", ""), TOKEN)

    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            with _lock:
                busy = _running
            return self._send(200, {"ok": True, "targets": list(TARGETS), "busy": busy})
        if not self._authed():
            return self._send(403, {"error": "forbidden"})
        if path == "/targets":
            return self._send(200, {"targets": [{"name": k, "cmd": " ".join(v)} for k, v in TARGETS.items()]})
        if path == "/status":
            try:
                items = _container_status()
            except Exception as exc:  # noqa: BLE001
                return self._send(502, {"error": "docker_status_failed", "message": str(exc)})
            return self._send(200, {"ts": time.strftime("%F %T"), "containers": items})
        if path == "/release/latest":
            with _lock:
                job = _jobs[max(_jobs, key=lambda k: _jobs[k]["started_at"])] if _jobs else None
                return self._send(200, _public(job) if job else {})
        if path.startswith("/release/"):
            jid = path[len("/release/"):]
            with _lock:
                job = _jobs.get(jid)
                if not job:
                    return self._send(404, {"error": "job_not_found"})
                return self._send(200, _public(job))
        return self._send(404, {"error": "not_found"})

    def do_POST(self):  # noqa: N802
        global _running
        path = self.path.split("?", 1)[0]
        if path != "/release":
            return self._send(404, {"error": "not_found"})
        if not self._authed():
            return self._send(403, {"error": "forbidden"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(length, 4096)).decode("utf-8") or "{}")
        except Exception:  # noqa: BLE001
            return self._send(400, {"error": "bad_json"})
        target = str(body.get("target") or "").strip().lower()
        if target not in TARGETS:
            return self._send(400, {"error": "bad_target", "targets": list(TARGETS)})
        with _lock:
            if _running:
                return self._send(409, {"error": "busy", "job_id": _running,
                                        "message": "已有发布在进行中，请等待完成后再发"})
            jid = uuid.uuid4().hex[:8]
            job = {
                "job_id": jid, "target": target, "status": "running", "exit_code": None,
                "started_at": time.time(), "finished_at": None, "note": "",
                "log": str(LOG_DIR / f"{jid}.log"),
            }
            _jobs[jid] = job
            _running = jid
        threading.Thread(target=_run_job, args=(jid, target), daemon=True).start()
        return self._send(202, {"job_id": jid, "target": target, "status": "running"})


def main() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    print(f"[deploy-helper] bind={BIND}:{PORT} repo={REPO} targets={','.join(TARGETS)} token={'set' if TOKEN else 'MISSING'}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
