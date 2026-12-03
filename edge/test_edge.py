"""Checks for the edge's stale quota cooldown sweeper: python3 edge/test_edge.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import edge  # noqa: E402

NOW = 1_800_000_000.0


def auth_file(**kw):
    f = {"name": "codex-a.json", "provider": "codex", "auth_index": "a1", "disabled": False,
         "cooldowns": [{"scope": "credential", "reason": "credential_quota", "remaining_seconds": 180000}]}
    f.update(kw)
    return f


def overview(used=(0.0, 0.0), age=60, **acct):
    a = {"auth_index": "a1", "quota_error": None,
         "windows": [{"id": f"w{i}", "used": u} for i, u in enumerate(used)]}
    a.update(acct)
    return {"poller": {"last_ok": NOW - age}, "accounts": [a]}


class StaleCooldowns(unittest.TestCase):
    def check(self, files, ov, last=None):
        return edge.stale_cooldowns(files, ov, NOW, last or {})

    def test_clears_when_live_quota_is_below_limit(self):
        self.assertEqual(self.check([auth_file()], overview()), ["codex-a.json"])

    def test_claude_too(self):
        self.assertEqual(self.check([auth_file(provider="claude")], overview((68.0, 33.0))), ["codex-a.json"])

    def test_keeps_when_a_window_is_full(self):
        self.assertEqual(self.check([auth_file()], overview((0.0, 100.0))), [])

    def test_keeps_when_quota_is_stale_or_missing(self):
        self.assertEqual(self.check([auth_file()], overview(age=3600)), [])
        self.assertEqual(self.check([auth_file()], overview(quota_error="HTTP 401")), [])
        self.assertEqual(self.check([auth_file()], overview(windows=[])), [])
        self.assertEqual(self.check([auth_file()], {"poller": {}, "accounts": []}), [])
        self.assertEqual(self.check([auth_file(auth_index="other")], overview()), [])

    def test_ignores_other_cooldowns_and_accounts(self):
        transient = [{"reason": "rate_limit", "remaining_seconds": 30}]
        self.assertEqual(self.check([auth_file(cooldowns=transient)], overview()), [])
        self.assertEqual(self.check([auth_file(cooldowns=[])], overview()), [])
        self.assertEqual(self.check([auth_file(disabled=True)], overview()), [])
        self.assertEqual(self.check([auth_file(provider="antigravity")], overview()), [])

    def test_waits_between_attempts(self):
        last = {"codex-a.json": NOW - 60}
        self.assertEqual(self.check([auth_file()], overview(), last), [])
        last = {"codex-a.json": NOW - edge.SWEEP_RETRY_SECONDS - 1}
        self.assertEqual(self.check([auth_file()], overview(), last), ["codex-a.json"])


if __name__ == "__main__":
    unittest.main()
