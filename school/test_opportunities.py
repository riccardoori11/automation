#!/usr/bin/env python3
"""Tests for opportunities.py. No network, no real mail, no real files."""
import json, tempfile, unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import opportunities as o
import school as s

NOW = datetime(2026, 12, 30, 15, 0, tzinfo=s.TZ)


def mail(uid, text="Apply at https://good.example/apply", subject="Stage"):
    return {"uid": uid, "from": "a@b.fr", "subject": subject, "date": "2026-12-30", "text": text}


def new(uid, **kw):
    return {"new": [{"mail": uid, "name": f"Job {uid}", "summary": "x", **kw}]}


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, value in {"DATA": Path(tmp.name) / "d/o.json", "PAGE": Path(tmp.name) / "d/o.html"}.items():
            p = mock.patch.object(o, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(s, "load_state", lambda: {})
        p.start()
        self.addCleanup(p.stop)
        self.data = o.load()

    def test_new_item_keeps_only_links_from_the_email(self):
        o.merge(self.data, new(1, deadline="2027-02-01", links=["https://good.example/apply", "https://evil.example",
                                                                 "javascript:alert(1)"]), [mail(1)])
        item = self.data["items"][0]
        self.assertEqual([u for _, u in item["links"]], ["https://good.example/apply"])
        self.assertEqual(item["mails"], [{"uid": 1, "subject": "Stage", "date": "2026-12-30"}])
        self.assertEqual((item["deadline"], item["when"]), ("2027-02-01T23:59", "1 February 2027"))

    def test_bad_values_and_unknown_mail_are_ignored(self):
        o.merge(self.data, {**new(9), "updates": [{"mail": 1, "id": "none", "text": "x"}, "junk"]}, [mail(1)])
        self.assertEqual(self.data["items"], [])
        o.merge(self.data, new(1, deadline="soon", details=["x"], links=None), [mail(1)])
        self.assertEqual(self.data["items"][0]["when"], "No date given")

    def test_same_opportunity_is_not_added_twice(self):
        for _ in range(2):
            o.merge(self.data, new(1), [mail(1)])
        self.assertEqual(len(self.data["items"]), 1)

    def test_update_changes_deadline_and_keeps_the_old_one_visible(self):
        o.merge(self.data, new(1, deadline="2027-02-01"), [mail(1)])
        o.merge(self.data, {"updates": [{"mail": 2, "id": "job-1", "deadline": "2027-02-10", "text": "Extended."}]}, [mail(2)])
        item = self.data["items"][0]
        self.assertEqual(item["when"], "10 February 2027")
        self.assertEqual([r["uid"] for r in item["mails"]], [1, 2])
        self.assertIn("Deadline was: 1 February 2027", item["updates"][0]["text"])

    def test_position_stays_put_when_claude_is_unavailable(self):
        self.data["seen"] = {"valid": "1", "uid": 0}
        mails = [mail(u) for u in range(1, 9)]
        with mock.patch.object(o, "fetch", return_value=(mails, "1")), \
                mock.patch.object(o, "ask", side_effect=[new(1), s.Problem("down")]):
            with self.assertRaises(s.Problem):
                o.update(self.data, NOW)
        self.assertEqual(self.data["seen"]["uid"], 6)  # first batch done, second waits
        self.assertEqual(len(json.loads(o.DATA.read_text())["items"]), 1)

    def test_unreadable_mail_is_reported_after_three_tries(self):
        with mock.patch.object(o, "fetch", return_value=([mail(5)], "1")), \
                mock.patch.object(o, "ask", side_effect=o.BadAnswer):
            for _ in range(2):
                with self.assertRaises(s.Problem):
                    o.update(self.data, NOW)
            o.update(self.data, NOW)
        self.assertEqual((self.data["unread"][0]["subject"], self.data["seen"]["uid"]), ("Stage", 5))

    def test_wrong_password_is_tried_once_a_day(self):
        with mock.patch.object(o, "fetch", side_effect=s.Refused("no")) as f:
            for _ in range(3):
                with self.assertRaises(s.Problem):
                    o.update(self.data, NOW)
        self.assertEqual(f.call_count, 1)

    def test_page_cannot_be_broken_by_an_email(self):
        o.merge(self.data, new(1, summary="</script><script>alert(1)</script>"), [mail(1)])
        o.save(self.data)
        self.assertNotIn("</script><script>alert", o.PAGE.read_text())
        self.assertEqual(o.DATA.stat().st_mode & 0o777, 0o600)

    def test_mailbox_is_opened_read_only_from_the_saved_position(self):
        box = mock.MagicMock()
        box.__enter__.return_value = box
        box.response.return_value = ("OK", [b"7"])
        raw = b"From: a@b.fr\r\nSubject: Hi\r\nDate: Wed, 30 Dec 2026 10:00:00 +0100\r\n\r\nBody"
        box.uid.side_effect = lambda cmd, *a: ("OK", [b"10 11"] if cmd == "search" else [(b"1", raw)])
        with mock.patch.object(s, "secret", lambda k: "x"), mock.patch.object(o.imaplib, "IMAP4_SSL", return_value=box):
            mails, _ = o.fetch({"valid": "7", "uid": 10})  # servers return the last mail even when it is old
        self.assertEqual([m["uid"] for m in mails], [11])
        box.select.assert_called_with("INBOX", readonly=True)
        self.assertIn("PEEK", box.uid.call_args.args[2])


if __name__ == "__main__":
    unittest.main()
