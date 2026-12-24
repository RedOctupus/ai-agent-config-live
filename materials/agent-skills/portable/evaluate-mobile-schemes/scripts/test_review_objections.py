"""Local synthetic sessions only. No installed apps, devices, external services or live scores."""
import base64
from concurrent.futures import ThreadPoolExecutor
import fcntl
import http.client
import json
from pathlib import Path
import secrets
import threading
import unittest
from unittest.mock import patch

import mobile_review as m
import progress_view as view
import review_objections as notes
import test_review_audit as fixture


class Discussion(unittest.TestCase):
    cli = fixture.Audit.cli
    init = fixture.Audit.init
    put = fixture.Audit.put
    row = fixture.Audit.row
    page = fixture.Audit.page
    gate = fixture.Audit.gate
    state = fixture.Audit.state
    claim = fixture.Audit.claim

    def setUp(self):
        fixture.Audit.setUp(self)
        self.gate()
        self.put(R2=self.page("second.png"))
        self.server = self.serve(True)
        self.info = self.get()["discussion"]
        self.payload = dict(id="R2", ref=secrets.token_hex(12), note="手动复核时结果不同。请看第 3 秒。",
                            revision=self.info["revisions"]["R2"])
        self.pic = "data:image/png;base64," + base64.b64encode(fixture.png(73)).decode()

    def serve(self, enabled):
        s, _ = view.create_server(self.root, objections=enabled)
        worker = threading.Thread(target=s.serve_forever, args=(.01,), daemon=True)
        worker.start()
        self.addCleanup(s.server_close)
        self.addCleanup(worker.join, 2)
        self.addCleanup(s.shutdown)
        return s

    def req(self, path, *, server=None, payload=None, status=200, headers=None):
        port = (server or self.server).server_port
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            if payload is None:
                conn.request("GET", path)
            else:
                h = {"Content-Type":"application/json", "X-Review-Token":self.info["token"],
                     "Origin":"http://127.0.0.1:"+str(port)}
                h.update(headers or {})
                conn.request("POST",path,json.dumps(payload,ensure_ascii=False).encode(),h)
            res = conn.getresponse()
            body = res.read()
            self.assertEqual(res.status,status,(path,body[:250]))
            return body
        finally:
            conn.close()

    def post(self, payload=None, **options):
        return self.req("/api/objections",payload=payload if payload is not None else self.payload,**options)

    def get(self, server=None):
        return json.loads(self.req("/api/state",server=server))

    def answer(self, text, rid="R2", rc=0):
        card = next(e for e in notes.inbox(self.root,self.state(),local=True,desk=True,refs=[self.payload['ref']])
                    if e["ref"]==self.payload["ref"])
        def send():
            return notes.change(self.root,rid=rid,ref=card["ref"],message=text,seen=card["seen"])
        if rc:
            with self.assertRaises(ValueError):
                send()
        else:
            return send()

    def test_finding_is_private_stale_and_competing_answer(self):
        self.post()
        saved = notes.inbox(self.root,self.state(),local=True,desk=True)[0]
        args = ["--id","R2","--ref",saved["ref"],"--note","内部核查文本"]
        self.cli("reply",*args,rc=1)
        for _ in range(2):
            self.assertEqual(self.cli("finding",*args)["finding_saved"],saved["ref"])
        self.assertNotIn("内部核查文本",self.post().decode())
        self.assertNotIn("findings",self.get()["discussion"]["entries"][0])
        self.assertEqual(len(self.cli("inbox","--ref",self.payload["ref"])["entries"][0]["findings"]),1)
        with self.assertRaises(ValueError):
            notes.change(self.root,rid="R2",ref=saved["ref"],message="过期",seen=saved["seen"])
        card=notes.inbox(self.root,self.state(),local=True,desk=True)[0]
        def send(i):
            try:
                notes.change(self.root,rid="R2",ref=card["ref"],message=str(i),seen=card["seen"])
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(send,range(2))),1)
        self.assertEqual(self.get()["discussion"]["entries"][0]["answered_by"],"助手")
        self.cli("finding",*args,rc=1)

    def test_note_image_and_reply_do_not_grade(self):
        original = self.state()
        submitted = json.loads(self.post(dict(self.payload,image=self.pic)))["entry"]
        self.assertEqual(submitted["initial_tier"], 3)
        self.assertEqual(self.req("/api/objection-image/"+submitted["image"]),fixture.png(73))
        self.assertNotIn("objections_pending",self.cli("status"))
        self.assertIn("screenshot",self.cli("inbox","--ref",self.payload["ref"])["entries"][0])
        self.answer("错题",rid="R1",rc=1)
        self.answer("  ",rc=1)
        self.answer("已核对第 3 秒，未确认点击生效。")
        self.answer("已核对第 3 秒，未确认点击生效。")
        self.answer("覆盖原回复",rc=1)
        self.assertNotIn("objections_pending",self.cli("status"))
        self.assertIn("点击生效",self.get()["discussion"]["entries"][0]["reply"])
        self.assertEqual(original,self.state())
        self.assertNotIn(self.payload["note"], (self.root/"experience/EVAL-IMPROVEMENTS.md").read_text())

    def test_submissions_are_quiet_even_during_other_work(self):
        log=self.root/"experience/EVAL-EXPERIENCE.md"
        before=log.read_bytes()
        self.post()
        self.assertEqual(log.read_bytes(),before)
        self.assertEqual(self.get()["discussion"]["entries"][0]["note"],self.payload["note"])
        with patch.object(notes,"read",side_effect=AssertionError("ordinary work opened the objections")):
            self.assertNotIn("entries",self.cli("inbox"))
            for cmd in ("status","handoff","finish","verify","repair"):
                output=self.cli(cmd)
                self.assertFalse(any(k.startswith("objections") for k in output))
                self.assertNotIn(self.payload["ref"],str(output))
        self.cli("inbox","--ref","a"*24,rc=1)

    def test_ordinary_get_and_generic_server_stay_read_only(self):
        readonly = self.serve(False)
        before = {p:p.stat().st_mtime_ns for p in self.root.rglob("*")}
        for s in (readonly,self.server):
            self.req("/",server=s)
            self.get(s)
            self.req("/api/state",server=s,payload=self.payload,status=405)
        self.assertNotIn("discussion",self.get(readonly))
        self.post(server=readonly,status=405)
        self.assertEqual(before,{p:p.stat().st_mtime_ns for p in self.root.rglob("*")})
        with self.assertRaises(ValueError):
            view.create_server(self.root,host="0.0.0.0",objections=True)

    def test_reports_are_internal_only(self):
        issue=dict(tool="内部说明",expected="出现新按钮",actual="旧状态",evidence="无原件，采集失败",
                   impact="此项待核",fallback="查看本轮录像")
        self.cli("report","--id","R2",batch=issue)
        self.assertNotIn("内部说明",json.dumps(self.get(),ensure_ascii=False))
        self.req("/"+self.root.name+"/review/tool-reports.json",status=403)

    def test_only_local_notes_without_grades_commands_or_paths(self):
        for h in ({"Origin":"null"},{"Origin":"https://other.invalid"},{"Host":"site.invalid"},
                  {"X-Review-Token":""},{"Sec-Fetch-Site":"cross-site"}):
            self.post(headers=h,status=403)
        self.post(headers={"Content-Type":"text/plain"},status=400)
        self.post(headers={"Content-Length":str(notes.MAX_BODY+1)},status=413)
        for change in ({"id":"R9"},{"note":" "},{"note":"x"*2001},{"ref":".."},{"file":str(self.a)},
                       {"tier":0},{"command":"run"},{"reply":"自动通过"},{"image":self.pic[:-4]+"eA=="},
                       {"image":"data:text/html;base64,PGgxPg=="},{"image":"file:///tmp/test"}):
            self.post(dict(self.payload,**change),status=409)
        self.assertFalse((self.frozen/notes.FILE).exists())
        self.assertFalse(self.state().get("halt"))

    def test_parallel_submissions_and_retries_during_run(self):
        batch = [dict(self.payload,ref=secrets.token_hex(12),note=str(i)) for i in range(6)]
        with (self.root/".review.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(self.post, batch+[self.payload]*3))
            self.assertEqual(len(notes.inbox(self.root,self.state(),local=True,desk=True)),7)
            self.answer("已核对对应原件。")
        self.assertEqual(len(notes.inbox(self.root,self.state(),local=True,desk=True)),6)
        self.post(dict(self.payload,note="复用同号不同内容"),status=409)
        self.assertEqual(len(self.get()["discussion"]["entries"]),7)

    def test_question_revised_while_editing_rejects_stale_draft(self):
        self.cli("feedback","--id","R1","--note","其他题不影响本题")
        self.post()
        self.cli("feedback","--id","R2","--note","本题更新","--tier",1)
        self.post()  # Lost HTTP receipt, no new note.
        new = dict(self.payload,ref=secrets.token_hex(12))
        self.post(new,status=409)
        new["revision"] = self.get()["discussion"]["revisions"]["R2"]
        self.post(new)
        self.assertEqual(len(self.get()["discussion"]["entries"]),2)
        self.assertEqual(self.get()["records"]["test"]["items"]["R2"]["human_tier"],1)

    def test_close_resume_and_user_takeover(self):
        fixture.legacy_editions(self.root)
        self.cli("finish")
        saved = {k:(self.frozen/k).read_bytes() for k in ("state.json","state.sha256","review.md","visual.md","visual.html")}
        self.cli("handoff","--user")
        self.post()
        self.assertTrue(self.cli("inbox")["user_control"])
        self.assertNotIn("objections_pending",self.cli("verify"))
        self.assertEqual(saved,{k:(self.frozen/k).read_bytes() for k in saved})
        self.cli("handoff","--release")
        self.cli("resume","--keep-deadline","--note","模拟授权")
        self.answer("已核对，原观察不足。")
        self.assertIn("原观察",self.get()["discussion"]["entries"][0]["reply"])

    def test_expired_notes_and_hard_stop_do_not_resume(self):
        with patch.object(m,"now",return_value=self.state()["deadline"]):
            self.assertTrue(self.cli("status")["expired"])
            self.post()
            self.cli("resume","--minutes","1","--note","模拟决定续评")
            self.assertEqual(len(self.get()["discussion"]["entries"]),1)
            self.cli("feedback","--id","R1","--tier","0","--note","门槛失败",rc=2)
            self.assertIsNone(self.get()["discussion"]["token"])
            self.post(dict(self.payload,ref=secrets.token_hex(12)),status=409)
            self.answer("已停手，仅保留本地核对结果。")
            self.assertEqual(self.state()["halt"],"R1")

    def test_corrupt_inbox_or_image_does_not_silently_disappear(self):
        self.post(dict(self.payload,image=self.pic))
        entry = self.cli("inbox","--ref",self.payload["ref"])["entries"][0]
        img = Path(entry["screenshot"])
        self.req("/"+self.root.name+"/review/objections/"+img.name,status=403)
        img.write_bytes(fixture.png(99))
        self.assertIn("warning",self.cli("inbox","--ref",self.payload["ref"])["entries"][0])
        self.req("/api/objection-image/"+img.name,status=404)
        (self.frozen/notes.FILE).write_text("bad")
        self.assertNotIn("objections_warning",self.cli("status"))
        self.cli("inbox","--ref",self.payload["ref"],rc=1)
        self.assertNotIn("discussion",self.get())
        self.post(status=400)
        self.assertEqual((self.frozen/notes.FILE).read_text(),"bad")
        self.cli("finish")
        self.cli("verify")

    def test_symlinks_and_changed_workspace_rejected(self):
        (self.frozen/"objections").symlink_to(self.src, target_is_directory=True)
        self.post(dict(self.payload,image=self.pic),status=409)
        self.assertEqual(len(list(self.src.iterdir())),1)
        (self.frozen/notes.FILE).symlink_to(self.a)
        self.post(status=409)
        self.assertEqual(self.a.read_bytes(),b"mock")
        (self.frozen/notes.FILE).unlink()
        state, specs = m.snapshot(self.root)
        state["model"]="changed"
        m.save(self.root,state,specs)
        self.post(status=409)
        self.assertNotIn("discussion",self.get())


if __name__ == "__main__":
    unittest.main()
