"""messages.py 的纯逻辑测试（不连库、不碰网络、不 import 数据库实例）。

运行：PYTHONPATH=taskbridge-service python -m unittest discover -s taskbridge-service/tests -p "test_messages.py"
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taskbridge import commands, config, messages  # noqa: E402

TASK = "3F863057"
JOB = "c2f94c11"

SAMPLES: list[tuple[str, dict]] = [
    ("help", {}),
    ("accepted", dict(task_id=TASK, mode="code", text="把首页轮播间隔改成 5 秒")),
    ("accepted", dict(task_id=TASK, mode="ask", text="查一下 comic 容器状态")),
    ("answered", dict(task_id=TASK, answer="comic-app 运行中，comic-mysql healthy。")),
    ("no_answer", dict(task_id=TASK)),
    ("review", dict(task_id=TASK, files=["a.py", "b.py"], diff_stat="2 files changed, 3 insertions(+)", answer="改了 a.py")),
    ("applied", dict(task_id=TASK, commit="abc1234", message="fix(api): 改接口")),
    ("applied", dict(task_id=TASK, commit="abc1234", message="fix(api): 改接口", deploy="web", deploy_state="running", deploy_job=JOB)),
    ("applied", dict(task_id=TASK, commit="abc1234", message="fix(api): 改接口", deploy="web", deploy_state="busy", deploy_job=JOB)),
    ("applied", dict(task_id=TASK, commit="abc1234", message="fix(api): 改接口", deploy="web", deploy_state="skipped")),
    ("applied", dict(task_id=TASK, commit="abc1234", message="fix(api): 改接口", deploy="web", deploy_state="failed", deploy_log="连不上")),
    ("unpushed", dict(task_id=TASK, commit="abc1234", message="fix(api): 改接口", push_msg="Permission denied", deploy="web")),
    ("discarded", dict(task_id=TASK)),
    ("no_pending", {}),
    ("no_tasks", {}),
    ("not_found", dict(task_id="DEADBEEF")),
    ("deploy_running", dict(task_id=TASK, target="web", job=JOB)),
    ("deploy_timeout", dict(task_id=TASK, target="front", job=JOB)),
    ("deploy_ok", dict(task_id=TASK, target="web", job=JOB, duration=32.4, note="")),
    ("deploy_ok", dict(task_id=TASK, target="web", job=JOB, duration=31.8, note="nginx reload 失败")),
    ("deploy_fail", dict(task_id=TASK, target="web", job=JOB, exit_code=1, tail="== [5/6] 自检\n!! comic-app 自检失败")),
    ("deploy_busy", dict(task_id=TASK, target="web", job=JOB)),
    ("deploy_start_failed", dict(task_id=TASK, target="web", error="连不上发布助手：timed out")),
    ("failed", dict(task_id=TASK, error="agent 超时（600s）")),
    ("usage_deploy", dict(targets=("web", "front"))),
]

_ENUM_WORDS = ("awaiting_review", "answered", "applied", "discarded", "succeeded", "failed", "deploying", "deployed")


class MessageFormatTest(unittest.TestCase):
    def test_all_samples_fit_and_are_structured(self):
        limit = int(config.PUSH_MAX_CHARS)
        for kind, fields in SAMPLES:
            with self.subTest(kind=kind, fields={k: str(v)[:20] for k, v in fields.items()}):
                out = messages.render(kind, **fields)
                self.assertLessEqual(len(out), limit, f"{kind} 超长 {len(out)} > {limit}")
                lines = out.splitlines()
                self.assertTrue(lines[0].startswith("【"), lines[0])
                self.assertTrue(lines[-1].startswith("下一步："), lines[-1])
                self.assertNotIn("#", lines[-1], "下一步里的命令不能带 #（TaskBridge 不认）")
                for word in _ENUM_WORDS:
                    self.assertNotIn(word, out, f"{kind} 泄露英文枚举 {word}")

    def test_next_step_commands_are_recognized_by_parser(self):
        verbs = ("应用", "提交", "丢弃", "放弃", "进度", "状态", "发布", "部署", "帮助", "apply", "discard", "status", "deploy", "help")
        for kind, fields in SAMPLES:
            for cmd in re.findall(r"「([^」]+)」", messages.render(kind, **fields).splitlines()[-1]):
                if not cmd.startswith(verbs):
                    continue
                if cmd in ("帮助", "help"):
                    continue  # handle() 在 _split_verb 之前单独拦截
                with self.subTest(kind=kind, cmd=cmd):
                    verb, _rest = commands._split_verb(cmd)
                    self.assertNotEqual(verb, "", f"「{cmd}」没有被命令解析器识别")

    def test_long_answer_is_cut_with_pointer(self):
        out = messages.render("answered", task_id=TASK, answer="答" * 5000)
        self.assertLessEqual(len(out), int(config.PUSH_MAX_CHARS))
        self.assertIn("已截断", out)
        self.assertIn(f"进度 {TASK}", out)
        self.assertTrue(out.splitlines()[-1].startswith("下一步："))

    def test_long_log_keeps_tail(self):
        tail = "旧日志" * 1000 + "\nTAIL_MARK_999"
        out = messages.render("deploy_fail", task_id=TASK, target="web", job=JOB, exit_code=1, tail=tail)
        self.assertLessEqual(len(out), int(config.PUSH_MAX_CHARS))
        self.assertIn("TAIL_MARK_999", out)
        self.assertIn("退出码 1", out)

    def test_review_lists_files_and_actions(self):
        files = [f"dir{i}/file{i}.py" for i in range(10)]
        out = messages.render("review", task_id=TASK, files=files, diff_stat="10 files changed", answer="说明")
        self.assertLessEqual(len(out), int(config.PUSH_MAX_CHARS))
        self.assertIn("10 个文件", out)
        self.assertIn("dir0/file0.py", out)
        self.assertIn(f"应用 {TASK}", out)
        self.assertIn("应用并发布 web", out)
        self.assertIn(f"丢弃 {TASK}", out)

    def test_status_variants(self):
        base = dict(id=TASK, answer="", files=[], diff_stat="", error="", commit_hash="abc1234", commit_msg="fix: x",
                    deploy_target="", deploy_status="", deploy_log="")
        cases = {
            "awaiting_review": "【进度·待确认】",
            "answered": "【查询结果】",
            "applied": "【进度·已提交】",
            "failed": "【进度·失败】",
            "queued": "【进度·排队中】",
            "running": "【进度·执行中】",
            "discarded": "【进度·已丢弃】",
            "deploying": "【进度·发布中】",
            "deployed": "【进度·已发布】",
            "deploy_failed": "【进度·发布失败】",
        }
        for st, tag in cases.items():
            with self.subTest(status=st):
                out = messages.status(dict(base, status=st, answer="答案文字"))
                self.assertIn(tag, out.splitlines()[0])
                self.assertLessEqual(len(out), int(config.PUSH_MAX_CHARS))
        app = messages.status(dict(base, status="applied"), "发布 web：已发布")
        self.assertIn("发布 web：已发布", app)

    def test_applied_without_deploy_points_to_publish(self):
        out = messages.render("applied", task_id=TASK, commit="abc1234", message="fix: x")
        self.assertIn("发布 web", out.splitlines()[-1])
        self.assertIn("应用并发布 web", out.splitlines()[-1])

    def test_every_message_has_xiaod_flavor(self):
        """人设 + 固定模板：每条至少带小D/主人，同时保留标签头与下一步。"""
        for kind, fields in SAMPLES:
            with self.subTest(kind=kind, fields={k: str(v)[:16] for k, v in fields.items()}):
                out = messages.render(kind, **fields)
                self.assertTrue("小D" in out or "主人" in out, f"{kind} 缺少小D口吻：\n{out}")
                self.assertTrue(out.splitlines()[0].startswith("【"))
                self.assertTrue(out.splitlines()[-1].startswith("下一步："))
        for st in ("awaiting_review", "answered", "applied", "failed", "queued", "running",
                   "discarded", "deploying", "deployed", "deploy_failed"):
            out = messages.status(dict(id=TASK, status=st, answer="答案", files=["a.py"], diff_stat="1 file",
                                       error="err", commit_hash="abc1234", commit_msg="fix: x",
                                       deploy_target="web", deploy_status="succeeded", deploy_log="log", deploy_job_id=JOB))
            self.assertTrue("小D" in out or "主人" in out, f"status={st} 缺少小D口吻：\n{out}")

    def test_receipts_keep_fixed_fields(self):
        """人设不吞固定字段：commit/文件/下一步命令仍在。"""
        a = messages.render("applied", task_id=TASK, commit="abc1234", message="fix: x")
        self.assertIn("【已提交】#" + TASK, a)
        self.assertIn("commit abc1234", a)
        self.assertIn("提交信息：fix: x", a)
        r = messages.render("review", task_id=TASK, files=["a.py"], diff_stat="1 file changed", answer="改了")
        self.assertIn("改动：1 个文件", r)
        self.assertIn("· a.py", r)
        self.assertIn("说明：改了", r)


if __name__ == "__main__":
    unittest.main()
