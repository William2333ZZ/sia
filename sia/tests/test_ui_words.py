"""sia/ui/words.py 的检查（工作项 #92）：状态词、额度文案三种情况、报错话不含术语。"""

import re
import unittest
from datetime import datetime, timezone, timedelta

from sia.ui import words

# 内部错误原文：错误码、路径、英文术语。输出里不许出现它们的任何片段。
RAW_ERRORS = [
    "ConnectionError: [Errno 61] Connection refused",
    "PermissionError: [Errno 1] Operation not permitted: '/Users/x/.sia/store.json'",
    "FileNotFoundError: [Errno 2] No such file or directory: 'sia/ui/tokens.css'",
    "HTTP 429 rate_limit_error: quota exceeded",
    "TimeoutError: timed out after 30s",
    "Traceback (most recent call last):\n  File \"/tmp/a.py\", line 3, in <module>\nKeyError: 'sid'",
    "exit code 137 (SIGKILL)",
    "HTTP 403 network_edge_blocked",
    "sqlite3.OperationalError: database is locked",
    "",
    None,
]
LEAK = re.compile(r"[A-Za-z]{2,}|\d{3,}|/|\\|Errno|\.py|\.json")


class StatusTest(unittest.TestCase):
    def test_every_status(self):
        expected = {
            "working": "在做",
            "waiting": "等你决定",
            "idle": "空闲",
            "done": "做完了",
            "failed": "没做成",
        }
        for key, word in expected.items():
            self.assertEqual(words.status_word(key), word)
            self.assertTrue(words.status_dot(key).startswith("dot-"))
        self.assertEqual(len({words.status_dot(k) for k in expected}), 5)

    def test_unknown_status_not_invented(self):
        self.assertEqual(words.status_word("???"), "暂时读不到")
        self.assertEqual(words.status_word(None), "暂时读不到")


class QuotaTest(unittest.TestCase):
    RESET = datetime(2026, 12, 11, 22, 0, tzinfo=timezone(timedelta(hours=8)))  # 周五

    def test_normal(self):
        self.assertEqual(
            words.quota_text("本周", 52, self.RESET), ("本周额度已用 52%，周五 22:00 重置", False)
        )

    def test_high_warns(self):
        text, warn = words.quota_text("本周", 80, self.RESET)
        self.assertTrue(warn)
        self.assertIn("已用 80%", text)
        self.assertFalse(words.quota_text("本周", 79.4, self.RESET)[1])

    def test_missing_data(self):
        for bad in (None, "52", -1, float("nan"), float("inf"), True):
            text, warn = words.quota_text("本周", bad, self.RESET)
            self.assertEqual(text, "本周额度暂时读不到")
            self.assertFalse(warn)

    def test_over_100_means_used_up(self):
        for p in (100.3, 101, 250):
            self.assertEqual(
                words.quota_text("本周", p, self.RESET), ("本周额度已用 100%，周五 22:00 重置", True)
            )

    def test_reset_converted_to_beijing(self):
        utc = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)
        self.assertIn("周五 22:00", words.quota_text("本周", 52, utc)[0])
        # 跨日：UTC 周五 20:00 = 北京周六 04:00
        late = datetime(2026, 12, 11, 20, 0, tzinfo=timezone.utc)
        self.assertIn("周六 04:00", words.quota_text("本周", 52, late)[0])
        us = datetime(2026, 12, 11, 6, 0, tzinfo=timezone(timedelta(hours=-8)))
        self.assertIn("周五 22:00", words.quota_text("本周", 52, us)[0])

    def test_naive_reset_is_unreadable_not_guessed(self):
        naive = datetime(2026, 12, 11, 22, 0)
        self.assertEqual(words.quota_text("本周", 52, naive), ("本周额度已用 52%", False))

    def test_missing_reset_not_invented(self):
        self.assertEqual(words.quota_text("本周", 52, None), ("本周额度已用 52%", False))

    def test_no_dollars(self):
        for p in (0, 52, 100, None):
            text = words.quota_text("本周", p, self.RESET)[0]
            self.assertNotIn("$", text)
            self.assertNotIn("美元", text)


class NoJargonTest(unittest.TestCase):
    def test_error_text_has_no_internal_terms(self):
        for raw in RAW_ERRORS:
            out = words.error_text(raw)
            self.assertTrue(out)
            self.assertIsNone(LEAK.search(out), (raw, out))
            for piece in re.findall(r"[A-Za-z_]{3,}|\d{3,}", raw or ""):
                self.assertNotIn(piece, out)

    def test_all_fixed_words_have_no_jargon(self):
        fixed = [w for w, _ in words.STATUS.values()] + [words.GENERIC_ERROR, words.UNAVAILABLE]
        fixed += [w for _, w in words._KNOWN]
        for text in fixed:
            self.assertIsNone(LEAK.search(text), text)


if __name__ == "__main__":
    unittest.main()
