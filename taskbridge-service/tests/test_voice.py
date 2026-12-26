"""小D 语气层（voice.py）的纯逻辑测试：不真调 opencode（mock agent.run_voice）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from taskbridge import agent, config, messages, voice  # noqa: E402


class VoiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._mode = config.VOICE_MODE
        config.VOICE_MODE = "opencode"

    def tearDown(self) -> None:
        config.VOICE_MODE = self._mode

    def test_say_uses_opencode_rewrite_when_valid(self) -> None:
        canonical = messages.render("help")
        voiced = canonical.replace("主人～小D会这些：", "主人～小D会的本事可多啦：")
        with mock.patch.object(agent, "run_voice", return_value=voiced) as m:
            out = voice.say("help")
        self.assertEqual(out, voiced)
        prompt = m.call_args[0][0]
        self.assertIn("【标准通知】", prompt)
        self.assertIn(canonical, prompt)
        self.assertIn("不调用任何工具", prompt)
        self.assertEqual(m.call_args[1].get("timeout"), config.VOICE_TIMEOUT)

    def test_invalid_rewrite_falls_back_to_template(self) -> None:
        voiced = "主人好～\n小D今天也在哦～\n下一步：主人想干嘛就告诉我吧～"
        with mock.patch.object(agent, "run_voice", return_value=voiced):
            out = voice.say("help")
        self.assertEqual(out, messages.render("help"))

    def test_exception_falls_back_to_template(self) -> None:
        with mock.patch.object(agent, "run_voice", side_effect=agent.AgentError("timeout")):
            out = voice.say("usage_deploy", targets=("web", "front"))
        self.assertEqual(out, messages.render("usage_deploy", targets=("web", "front")))

    def test_off_skips_opencode(self) -> None:
        config.VOICE_MODE = "off"
        with mock.patch.object(agent, "run_voice") as m:
            out = voice.say("discarded", task_id="3F863057")
        m.assert_not_called()
        self.assertEqual(out, messages.render("discarded", task_id="3F863057"))

    def test_say_status_goes_through_voice(self) -> None:
        task = dict(id="3F863057", status="applied", commit_hash="abc1234", commit_msg="fix: x",
                    deploy_target="web", deploy_status="succeeded", deploy_log="", deploy_job_id="")
        canonical = messages.status(task, "发布 web：已发布")
        voiced = canonical.replace("小D已经提交好啦～", "小D早就帮主人提交妥当啦～")
        with mock.patch.object(agent, "run_voice", return_value=voiced):
            self.assertEqual(voice.say_status(task, "发布 web：已发布"), voiced)

    def test_validator_keeps_skeleton_and_facts(self) -> None:
        canonical = messages.render("review", task_id="3F863057", files=["a.py"], diff_stat="1 file changed", answer="改了")
        good = canonical.replace("主人～小D改好啦，等你过目哟～", "主人～小D把活干完啦，快来瞧瞧～")
        self.assertTrue(voice._valid(canonical, good))
        self.assertFalse(voice._valid(canonical, good.replace("应用并发布 web", "发布")))
        self.assertFalse(voice._valid(canonical, "小D插了一句\n" + good))
        self.assertFalse(voice._valid(canonical, good.replace("· a.py", "· b.py")))
        self.assertFalse(voice._valid(canonical, good + "\n多出来的尾巴"))

        c2 = messages.render("deploy_fail", task_id="3F863057", target="web", job="abc12345", exit_code=1, tail="line1\nTAIL_ABC")
        good2 = c2.replace("呜…这次发布没成功，小D把日志尾巴叼来给主人看：", "呜哇…发布没成，小D把日志尾巴带回来啦：")
        self.assertTrue(voice._valid(c2, good2))
        self.assertFalse(voice._valid(c2, good2.replace("TAIL_ABC", "TAIL_?")))

    def test_validator_rejects_too_long_and_missing_footer(self) -> None:
        canonical = messages.render("discarded", task_id="3F863057")
        self.assertFalse(voice._valid(canonical, canonical + "啊" * (messages._limit() + 10)))
        self.assertFalse(voice._valid(canonical, "\n".join(canonical.splitlines()[:-1])))


if __name__ == "__main__":
    unittest.main()
