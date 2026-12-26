"""小D 人设注入的纯逻辑测试（不连库、不跑 agent）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taskbridge import config, persona, worker  # noqa: E402


class PersonaTest(unittest.TestCase):
    def test_style_hint_is_xiaod_and_guards_rules(self):
        hint = persona.style_hint(True)
        self.assertIn("小D", hint)
        self.assertIn("主人", hint)
        self.assertIn("只影响你写给人看的回答/说明文字", hint)
        self.assertIn("不要改写用户需要复制的命令", hint)
        self.assertEqual(persona.style_hint(False), "")

    def test_config_flag_default_on(self):
        self.assertTrue(config.PERSONA_ENABLED)

    def test_ask_prefix_still_forbids_edits(self):
        self.assertIn("只读任务", worker.ASK_PREFIX)
        self.assertIn("不要修改", worker.ASK_PREFIX)

    def test_env_hint_still_points_to_readonly_ctl(self):
        self.assertIn("deploy/deploy_ctl.py status", worker.ENV_HINT)
        self.assertIn("没有 docker", worker.ENV_HINT)


if __name__ == "__main__":
    unittest.main()
