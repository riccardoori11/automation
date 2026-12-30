import json, tempfile, threading, unittest
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs
import school as s

NOW = datetime(2027, 1, 4, 9, 0, tzinfo=s.TZ)
s.TASKS = Path("/nonexistent")
s.CFG["exams"] = [{"name": "Réseaux", "code": "UL3IN033", "start": "2027-01-07T11:00",
                   "end": "2027-01-07T13:00", "need": 10}]
# made-up marks
RES = {"Devoir 01 - A": [16, 20], "Devoir 02 - B": [0, 20], "TP 01 - C": [12, 20],
       "Partiel - Ex1 sur 40": [10, 40], "Partiel - Ex2 sur 8": [4, 8], "Partiel - Ex3 sur 8": [2, 8]}
LOG = {"QUIZ-cours1": [10, 10], "QUIZ-cours2": [5, 10], "QUIZ-cours3": [10, 10], "QUIZ-cours4": [10, 10],
       "Devoir 2 - x": [0, 10], "Evaluation décembre": [17.5, 35]}


def item(due, id="a", tracked=True):
    return {"id": id, "due": due, "title": "TME", "course": "OS", "tracked": tracked}


class Fake(BaseHTTPRequestHandler):
    posts = []

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        if self.path == "/hook":
            Fake.posts.append(json.loads(body)); out = {}
        else:
            f = parse_qs(body)["wsfunction"][0]
            ts = int((NOW + timedelta(hours=20)).timestamp())
            out = {"core_webservice_get_site_info": {"userid": 1},
                   "core_enrol_get_users_courses": [{"id": 5, "fullname": "UL3IN033 - Réseaux"},
                                                    {"id": 6, "fullname": "Site de vie L3"}],
                   "core_calendar_get_action_events_by_timesort": {"events": [
                       {"id": 9, "name": "x", "activityname": "TME 12", "timesort": ts, "course": {"fullname": "OS"}}]},
                   "core_course_get_contents": [{"modules": [{"id": 3, "name": "Quiz &amp; co",
                       "availabilityinfo": "Disponible jusqu’au <strong>6 janvier 2027, 12:00</strong>"}]}],
                   "gradereport_user_get_grade_items": {"usergrades": [{"gradeitems": [
                       {"itemname": k, "graderaw": v, "grademax": t} for k, (v, t) in RES.items()]
                       + [{"itemname": None, "graderaw": 3, "grademax": 20}]}]}}[f]
        self.send_response(200); self.end_headers(); self.wfile.write(json.dumps(out).encode())

    def log_message(self, *a): pass


class Tests(unittest.TestCase):
    def test_warnings_escalate_once_each(self):
        due, state, got = NOW + timedelta(days=6), {}, []
        for h in range(0, 24 * 8):
            notes, keys = s.alarms([item(due)], state, NOW + timedelta(hours=h))
            state["warned"] = state.get("warned", []) + keys
            got += [h] if notes else []
        self.assertEqual(got, [0, 96, 120, 145])  # 7-day, 2-day, 1-day, late

    def test_late_discovery_sends_one_warning_and_extension_restarts(self):
        state = {}
        notes, keys = s.alarms([item(NOW + timedelta(hours=5))], state, NOW)
        self.assertEqual(len(notes), 1)
        state["warned"] = keys
        self.assertEqual(s.alarms([item(NOW + timedelta(hours=4))], {"warned": []}, NOW)[0][0].count("in 4 h"), 1)
        self.assertEqual(len(s.alarms([item(NOW + timedelta(days=5))], state, NOW)[0]), 1)

    def test_done_items_are_silent(self):
        self.assertEqual(s.merge([item(NOW)], {"done": ["a"]}, NOW), [])

    def test_french_closing_dates(self):
        self.assertEqual(s.closing_date("Disponible jusqu’au 24 décembre 2026, 12:00"),
                         datetime(2026, 12, 24, 12, 0, tzinfo=s.TZ))
        self.assertEqual(s.closing_date("jusqu'au vendredi 1er janvier 2027").day, 1)
        self.assertIsNone(s.closing_date("Disponible dès le 3 janvier 2027"))

    def test_ics(self):
        t = ("BEGIN:VEVENT\r\nUID:1\r\nSUMMARY:Rendu\\, TME\r\n  12\r\nDTSTART:20270105T225900Z\r\n"
             "DTEND:20270105T225900Z\r\nEND:VEVENT\r\n")
        d = s.parse_ics(t, NOW)[0]
        self.assertEqual((d["title"], d["due"].hour, d["due"].day), ("Rendu, TME 12", 23, 5))

    def test_reseaux_rule(self):
        f = s.reseaux(RES)  # work 14, midterm 8
        self.assertAlmostEqual(f(0), 14 * .2 + 8 * .3)
        self.assertAlmostEqual(f(10), 2.8 + 3 + 5)
        self.assertAlmostEqual(f(20), 20)
        self.assertGreaterEqual(f(s.needed(f)), 10)
        self.assertLess(f(s.needed(f) - .01), 10)

    def test_logique_rule_of_max(self):
        f = s.logique(LOG)  # 4 + 0 + 20 = 24 points before the exam
        self.assertAlmostEqual(f(0), 24 / 5)
        self.assertAlmostEqual(f(15), 15)
        self.assertEqual(s.needed(f), 10)
        self.assertEqual(s.needed(s.logique({**LOG, "Devoir 2 - x": [10, 10]})), 8)

    def test_grades_first_run_silent_then_only_changes(self):
        notes, ch = s.grade_changes({"UL3IN033 - R": RES}, {})
        self.assertEqual(notes, [])
        notes, ch2 = s.grade_changes({"UL3IN033 - R": {**RES, "TP 02 - D": [20, 20]}}, ch)
        self.assertIn("TP 02 - D: 20/20", notes[0])
        self.assertIn("/20** on the exam", notes[0])
        self.assertNotIn("TP 01", notes[0])
        self.assertEqual(s.grade_changes(ch2["grades"], ch2)[0], [])

    def test_calendar(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(s, "HERE", Path(t)):
            s.write_calendar()
            text = Path(t, "exams.ics").read_text()
        self.assertIn("DTSTART:20270107T100000Z", text)  # 11:00 in Paris
        self.assertEqual(text.count("BEGIN:VALARM"), 2)

    def test_mail_parsing(self):
        raw = ("From: Prof <p@x.fr>\r\nSubject: =?utf-8?q?D=C3=A9lai?=\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
               "<style>x{}</style><p>Rendre le <b>6 janvier</b></p>").encode()
        m = s.read_mail(raw)
        self.assertEqual((m["subject"], m["text"]), ("Délai", "Rendre le 6 janvier"))

    def test_own_tasks_disappear_once_submitted(self):
        status = {"value": "new"}

        def moodle(f, **k):
            if f == "mod_assign_get_assignments":
                return {"courses": [{"assignments": [{"id": 1, "cmid": 50}]}]}
            return {"lastattempt": {"submission": {"status": status["value"]}}}
        with tempfile.TemporaryDirectory() as t, mock.patch.object(s, "TASKS", Path(t, "t.json")), \
             mock.patch.object(s, "moodle", moodle), mock.patch.object(s, "secret", lambda k: k == "moodle_token"), \
             mock.patch.object(s, "moodle_deadlines", return_value=[]):
            s.TASKS.write_text(json.dumps([{"course": "OIP", "title": "File", "due": "2027-01-05T23:59",
                                            "moodle_id": 50, "steps": ["Write CV"]}]))
            sent = []
            s.morning({}, NOW, sent.append)
            self.assertIn("**OIP: File**, due in 2 days", sent[0])
            self.assertIn("• Write CV", sent[0])
            self.assertEqual(len(s.alarms(s.deadlines({}, NOW), {}, NOW)[0]), 1)
            self.assertEqual(len(s.own_tasks(NOW + timedelta(days=3))), 1)  # late and not handed in
            status["value"] = "submitted"
            self.assertEqual(s.own_tasks(NOW), [])

    def test_login_message(self):
        def titles(state, now, **k):
            sent = []
            with mock.patch.object(s, "load_state", return_value=state), mock.patch.object(s, "save_state"), \
                 mock.patch.object(s, "secret", return_value=None):
                s.tick(now, sent.append, **k)
            return [t.split("**")[1] for t in sent if t[0] in "☀👋🌙"]
        state, day = {}, NOW.replace(hour=1)
        self.assertEqual(titles(state, day, login=True), ["Welcome back"])
        self.assertEqual(titles(state, day.replace(hour=8)), ["Good morning"])  # still comes at 8:00
        self.assertEqual(titles(state, day.replace(hour=12), login=True), ["Welcome back"])
        self.assertEqual(titles(state, day.replace(hour=13)), [])
        self.assertEqual(titles(state, day.replace(hour=22), login=True), ["Good evening"])
        self.assertEqual(titles(state, day.replace(hour=23)), [])
        self.assertEqual(titles({}, day.replace(hour=12), login=True), ["Good morning"])

    def test_waits_for_login(self):
        with mock.patch.object(s, "stores", return_value=[]), mock.patch.object(s, "load_state") as state:
            self.assertIsNone(s.secret("discord"))
            s.tick(NOW)
            state.assert_not_called()

    def test_finds_keys_in_either_store(self):
        def dbus(dest, path, method, *a):
            if method.endswith("SearchItems"):
                return ([], []) if dest == s.STORES[0] else (["/item"], [])
            return ("", "/session") if method.endswith("OpenSession") else (("/session", b"", b"key", ""),)
        with mock.patch.object(s, "stores", return_value=list(s.STORES)), mock.patch.object(s, "dbus", dbus):
            self.assertEqual(s.secret("discord"), "key")

    def test_every_new_mail_is_announced_once(self):
        box = mock.MagicMock()
        box.__enter__.return_value = box
        inbox = {5: b"From: Old <o@x.fr>\r\nSubject: Old\r\n\r\nx"}
        box.response.side_effect = lambda k: (k, [b"7" if k == "UIDVALIDITY" else str(max(inbox) + 1).encode()])

        def uid(cmd, *a):
            if cmd == "search":
                return "OK", [" ".join(map(str, inbox)).encode()]
            self.assertIn("PEEK", a[1])  # never marks a mail as read
            return "OK", [(b"", inbox[int(a[0])])]
        box.uid.side_effect = uid
        state, sent = {}, []
        with mock.patch.object(s, "secret", lambda k: "x"), mock.patch.object(s.imaplib, "IMAP4_SSL", return_value=box):
            s.mail_alerts(state, NOW, sent.append)
            self.assertEqual(sent, [])  # existing mail is not announced
            inbox[6] = b'From: "Prof A" <a@x.fr>\r\nSubject: Salle\r\n\r\nVoir https://x.fr/abc merci'
            inbox[7] = b"From: Club <c@x.fr>\r\nSubject: Soiree\r\n\r\n"

            def down(_):
                raise s.Problem("Discord could not be reached")
            with self.assertRaises(s.Problem):
                s.mail_alerts(dict(state), NOW, down)
            s.mail_alerts(state, NOW, sent.append)
            s.mail_alerts(state, NOW, sent.append)
            self.assertEqual(sent, ["📧 **Prof A**\nSalle\n> Voir [link] merci\n\n📧 **Club**\nSoiree"])
            box.select.assert_called_with("INBOX", readonly=True)
            box.login.side_effect = s.imaplib.IMAP4.error  # wrong password: one try a day
            box.login.reset_mock()
            for _ in range(5):
                s.mail_alerts(state, NOW, sent.append)
            self.assertEqual((box.login.call_count, len(sent)), (1, 2))

    def test_digest_falls_back_to_subjects(self):
        mails = [{"subject": "Salle", "from": "", "date": "", "text": ""}]
        with mock.patch.object(s, "new_mail", return_value=(mails, {"uid": 1})), \
             mock.patch.object(s, "summarise", side_effect=ValueError):
            self.assertIn("• Salle", s.digest({}, NOW)[0])

    def test_long_messages_split(self):
        parts = s.chunks("\n".join(["x" * 100] * 50) + "\n" + "y" * 5000)
        self.assertTrue(all(len(p) <= 1900 for p in parts))
        self.assertEqual(sum(p.count("y") for p in parts), 5000)

    def test_app_link_and_key(self):
        import base64
        k = "a" * 32
        self.assertEqual(s.token_from(k), k)
        self.assertEqual(s.token_from("moodlemobile://token=" + base64.b64encode(f"sig:::{k}:::p".encode()).decode()), k)
        self.assertIsNone(s.token_from("hello"))

    def test_browser_sign_in(self):
        import base64, hashlib, os, subprocess
        from urllib.parse import urlparse
        k = "b" * 32

        def browser(good):
            def go(url):
                q = parse_qs(urlparse(url).query)
                sig = hashlib.md5((s.CFG["moodle"] + (q["passport"][0] if good else "x")).encode()).hexdigest()
                link = "moodlemobile://token=" + base64.b64encode(f"{sig}:::{k}:::p".encode()).decode()
                subprocess.Popen(["gio", "open", link], stderr=subprocess.DEVNULL)
            return go
        (s.HERE / "data").mkdir(mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, {
                "XDG_DATA_HOME": t + "/d", "XDG_CONFIG_HOME": t + "/c"}):
            Path(t, "c").mkdir()
            Path(t, "c/mimeapps.list").write_text("[Default Applications]\ntext/x=y.desktop\n")
            self.assertEqual(s.moodle_sign_in(browser(True), 15), k)
            with self.assertRaises(s.Problem):
                s.moodle_sign_in(browser(False), 15)
            with self.assertRaises(s.Problem):
                s.moodle_sign_in(lambda u: None, 1)
            self.assertEqual(Path(t, "c/mimeapps.list").read_text(), "[Default Applications]\ntext/x=y.desktop\n")
            self.assertEqual(list(Path(t, "d/applications").glob("*.desktop")), [])

    def test_whole_run_against_fake_servers(self):
        srv = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_port}"
        keys = {"discord": base + "/hook", "moodle_token": "t"}
        with tempfile.TemporaryDirectory() as t, mock.patch.object(s, "secret", keys.get), \
             mock.patch.object(s, "STATE", Path(t) / "d" / "state.json"), \
             mock.patch.dict(s.CFG, {"moodle": base}):
            s.tick(NOW.replace(hour=2))
            self.assertEqual(Fake.posts, [])  # quiet at night
            s.tick(NOW)
            text = "\n".join(p["content"] for p in Fake.posts)
            for want in ("TME 12", "Quiz & co", "Good morning", "Réseaux: 3 days"):
                self.assertIn(want, text)
            self.assertNotIn("New marks", text)
            self.assertEqual(s.STATE.stat().st_mode & 0o777, 0o600)
            n = len(Fake.posts)
            s.tick(NOW + timedelta(minutes=15)); s.tick(NOW + timedelta(hours=2))
            self.assertEqual(len(Fake.posts), n)  # nothing is repeated
            s.tick(NOW + timedelta(days=1))
            self.assertGreater(len(Fake.posts), n)
            n = len(Fake.posts)
            eve = datetime(2027, 1, 6, 21, 0, tzinfo=s.TZ)
            s.tick(eve); s.tick(eve + timedelta(minutes=15))
            night = [p["content"] for p in Fake.posts[n:] if "Good evening" in p["content"]]
            self.assertEqual(len(night), 1)
            self.assertIn("Réseaux exam tomorrow, 11:00-13:00", night[0])
            self.assertFalse(any("Good morning" in p["content"] for p in Fake.posts[n:]))
            # Discord down: nothing is remembered, so it is sent later
            hook = keys["discord"]
            keys["discord"] = "http://127.0.0.1:1/x"
            with self.assertRaises(s.Problem):
                s.tick(NOW + timedelta(days=4))
            self.assertNotEqual(s.load_state()["morning"], "2027-01-08")
            keys["discord"], n = hook, len(Fake.posts)
            s.tick(NOW + timedelta(days=4, minutes=15))
            self.assertIn("Good morning", Fake.posts[-1]["content"])
            self.assertEqual(s.load_state()["morning"], "2027-01-08")
        srv.shutdown()


unittest.main()
