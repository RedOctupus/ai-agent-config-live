"""End-to-end CLI check with a disposable loopback view and a shortened wait."""
from datetime import datetime
from http.client import HTTPConnection
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import urlsplit


class Session(unittest.TestCase):
    def test_live_handoff(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td).resolve()
            root = work / "run"
            code = work / "app"
            code.mkdir()
            (code / "Note.kt").write_text("fun click() {}")
            (code / "unused").write_text("not part of the record")
            app = work / "app.apk"
            app.write_bytes(b"test")
            digest = hashlib.sha256(app.read_bytes()).hexdigest()
            rub = work / "rubric.json"
            rub.write_text(json.dumps([dict(id="R1", type="hard-gate", anchors={"1":"no","2":"ok"}),
                                       dict(id="R2", anchors={"0":"none","1":"partial","2":"all"})]))
            cmd = [sys.executable, str(Path(__file__).with_name("deliver_mobile.py")), "review", "--root", str(root)]
            def call(*args, row=None):
                p = subprocess.run(cmd + list(map(str,args)), text=True, capture_output=True,
                                   input=json.dumps(row) if row else None, timeout=6)
                self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                return json.loads(p.stdout)
            # Use the normal three-hour cap. Simulate an almost exhausted clock at startup.
            deadline = time.time() + 5
            at = datetime.fromtimestamp(deadline-10800).astimezone().isoformat()
            status = call("init","--view","--source",code,"--model","sim","--judge","evamux/qwen4-max",
                          "--serial","dev","--pkg","demo","--rubric",rub,"--started-at",at)
            url = urlsplit(status["view"])
            self.assertEqual(url.hostname, "127.0.0.1")
            def get(path, expected=200):
                conn = HTTPConnection(url.hostname,url.port,timeout=2)
                try:
                    conn.request("GET",path)
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, expected, path)
                    return resp.read().decode()
                finally:
                    conn.close()
            def view():
                return json.loads(get("/api/state"))
            ev = root/"evidence"
            ident = dict(serial="dev",pkg="demo",identity=dict(match=True,installed_sha=digest,eval_sha=digest))
            (ev/"install.log").write_text("test install")
            (ev/"id.json").write_text(json.dumps(ident))
            call("bind","--artifact",app,"--identity","evidence/id.json","--raw","evidence/install.log")
            call("put",row={"R1":dict(tier=2,why="installed",observed="install exit 0",
                                       evidence={"evidence/install.log":"line 1"})})
            self.assertEqual(view()["review"]["judged"],1)
            row = dict(tier=1,why="likely partial",inferred="empty handler",evidence={"source/Note.kt":"line 1"})
            call("put",row={"R2":row})
            data = view()
            self.assertEqual(data["review"]["score"],"75.00%")
            self.assertEqual(data["review"]["issues"][0]["text"],"推测：likely partial")
            self.assertIn("empty handler",get(data["report"]["url"]))
            self.assertIn("推测：likely partial",get(data["report"]["url"]))
            ref = data["records"]["sim"]["items"]["R2"]["artifacts"][0]["url"]
            self.assertEqual(get(ref),"fun click() {}")
            get("/api/review-source/R2/1",404)
            get("/api/review-source/R1/0",404)
            get("/api/review-source/R2/../unused",404)
            call("put",row={"R2":dict(row,tier=0)})
            self.assertEqual(view()["review"]["latest"]["previous"],1)
            self.assertEqual(view()["review"]["score"],"50.00%")
            # No requests at the deadline. Inspect files before reading the view.
            time.sleep(max(0, deadline + .5 - time.time()))
            self.assertTrue(json.loads((root/"review/state.json").read_text())["expired"])
            self.assertIn("已到期",(root/"review/review.md").read_text())
            self.assertTrue(view()["review"]["closed"])
            self.assertEqual(call("resume","--minutes","1","--note","explicit test","--view")["view"],status["view"])
            call("finish")
            call("verify")
            self.assertTrue((root/"review/before-resume-1.md").is_file())
            # The original session can take objections after handoff without reopening.
            current = view()["discussion"]
            data = dict(id="R2", note="模拟复核", ref="a2"*12, revision=current["revisions"]["R2"])
            conn = HTTPConnection(url.hostname,url.port,timeout=2)
            try:
                conn.request("POST","/api/objections",json.dumps(data),{
                    "Content-Type":"application/json","X-Review-Token":current["token"],
                    "Origin":status["view"].rstrip("/")})
                response = conn.getresponse()
                self.assertEqual(response.status,200)
                self.assertEqual(json.loads(response.read())["entry"]["note"],data["note"])
            finally:
                conn.close()
            self.assertTrue(call("inbox")["closed"])
            self.assertNotIn("entries",call("inbox"))
            self.assertEqual(call("inbox","--ref",data["ref"])["entries"][0]["note"],data["note"])
            self.assertNotIn("objections_pending",call("verify"))
            call("finding","--id","R2","--ref",data["ref"],"--note","执行方内部说明")
            self.assertNotIn("findings",view()["discussion"]["entries"][0])
            self.assertNotIn("objections_pending",call("verify"))
            import review_objections as notes
            import mobile_review
            original = mobile_review.snapshot(root)[0]
            card = notes.inbox(root,original,local=True,desk=True)[0]
            notes.change(root,rid="R2",ref=card["ref"],message="仅本地核实",seen=card["seen"])
            self.assertEqual(view()["discussion"]["entries"][0]["reply"],"仅本地核实")
            self.assertNotIn("objections_pending",call("verify"))


if __name__ == "__main__":
    unittest.main()
