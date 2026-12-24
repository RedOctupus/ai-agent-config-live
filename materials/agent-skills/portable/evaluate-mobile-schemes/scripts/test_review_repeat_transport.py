"""Exercise the executable template through run. ADB and HDC are always local test doubles."""
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest

import mobile_review as m
from test_review_segment import Job
from test_review_targets import item,xml,harmony
import test_review_transport as transport


class Managed(Job,unittest.TestCase):
    setup_cli=transport.Cli.setup_cli
    invoke=transport.Cli.invoke
    calls=transport.Cli.calls

    def fixture(self,kind):
        self.setup_cli(kind)
        for active,name in [(True,"yes"),(False,"no")]:
            raw=(xml if kind=="adb" else harmony)(
                item("page","word"),item("pick","one",checked=str(active).lower(),checkable="true"),
                item("book","same"))
            if kind=="hdc":
                root=json.loads(raw)
                root["attributes"]["focused"]="true"
                raw=json.dumps(root)
            (self.base/name).write_text(raw)
        self.pg,self.target,_=self.remember((self.base/"no").read_text(),"ready.xml")

    def prepare(self,kind,check="changed pick@checked"):
        self.fixture(kind)
        first=self.invoke("act",kind,"--id","R2","--page",self.pg,"--tap",self.target)
        result=self.invoke("repeat","--id","R2","--times","2","--check",check,"--part",first["part"])
        self.assertIn("changed pick@checked",result["candidates"])
        self.path=Path(result["path"])
        self.assertEqual(self.path,self.root/result["template"])
        self.job_args=["run","--id","R2","--node",self.path.stem]
        self.do=["--",sys.executable,"-B",str(self.path),"--go"]

    def run_managed(self,*args,rc=0):
        return self.invoke(*self.job_args,*self.do,*args,rc=rc)

    def test_actual_generated_template_android(self):
        self.prepare("adb")
        before=self.cli("status")["score"]
        result=self.run_managed()
        self.assertEqual(result["status"],"完成",result)
        self.assertEqual(result["confirmed"],2)
        self.assertFalse(result["template"]["edited"])
        self.assertEqual(result["template"]["kind"],"example")
        self.assertGreaterEqual(result["template_to_first_s"],result["first_verified_s"])
        self.assertEqual(self.cli("status")["score"],before)
        self.assertEqual(self.cli("status")["business_judged"],0)
        self.assertEqual(len([row for row in self.calls() if "tap" in row]),3)
        self.assertEqual(len(list((self.frozen/"segments").glob("*.json"))),3)
        self.assertTrue(self.cli("draft","--id","R2")["candidates"]["items"]["R2"])
        self.run_managed("--resume",rc=1)
        self.assertEqual(len([row for row in self.calls() if "tap" in row]),3)

    def test_actual_generated_template_harmony_resume(self):
        self.prepare("hdc")
        with self.path.open("a") as f:
            f.write("\n# adjusted locally\n")
        self.assertEqual(self.run_managed("--stop-after","1",rc=3)["confirmed"],1)
        run=m.snapshot(self.root)[0]["runs"][-1]
        self.assertEqual(run["exit"],0)
        self.assertEqual(run["checkpoint"]["status"],"分段暂停")
        self.assertTrue(run["checkpoint"]["template"]["edited"])
        self.assertEqual(self.run_managed("--resume")["confirmed"],2)
        self.assertEqual(len([row for row in self.calls() if "uinput -T" in " ".join(row)]),3)

    def test_template_without_confirmation_and_changed_source(self):
        self.prepare("adb")
        calls=self.calls()
        result=self.invoke(*self.job_args,*self.do[:-1],rc=1)
        self.assertEqual(result["status"],"未启动")
        next(self.ev.glob("part-*/events.jsonl")).write_text("{}")
        self.assertEqual(self.run_managed(rc=1)["status"],"未启动")
        self.assertEqual(calls,self.calls())

    def test_blank_template_does_not_create_unconfirmed_work(self):
        self.fixture("adb")
        out=self.invoke("repeat","--id","R2","--blank","adb","--times","2","--check","changed pick@checked")
        result=self.invoke("run","--id","R2","--node","tmp","--",sys.executable,"-B",out["path"],"--go",rc=1)
        self.assertEqual(result["status"],"未启动")
        self.assertIn("空模板",result["reason"])
        self.assertNotIn("repeat_progress",self.invoke("status"))

    def test_handoff_preempts_custom_blocking_callback(self):
        self.prepare("adb")
        done=self.base/"entered"
        action=f"def slow(value):\n    from pathlib import Path\n    import time\n    Path({str(done)!r}).touch()\n    time.sleep(10)\n"
        self.path.write_text(self.path.read_text().replace("if __name__",action+"\nif __name__").replace(
            "repeat(action,", "repeat(slow,"))
        with subprocess.Popen(self.cmd+self.job_args+self.do,env=self.env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              text=True) as p:
            try:
                end=time.monotonic()+6
                while not done.exists() and p.poll() is None and time.monotonic()<end:
                    time.sleep(.02)
                self.assertTrue(done.is_file())
                calls=self.calls()
                self.invoke("handoff","--user")
                p.communicate(timeout=4)
                self.assertEqual(p.returncode,130)
                self.assertEqual(calls,self.calls())
                result=self.invoke("status")["repeat_progress"]["R2"]
                self.assertEqual(result["unconfirmed"],1)
                self.assertEqual(result["confirmed"],0)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.communicate(timeout=2)

    def test_timeout_preserves_possible_send(self):
        self.prepare("hdc")
        (self.base/"hang").touch()
        p=subprocess.run(self.cmd+self.job_args+["--seconds","2"]+self.do,env=self.env,
                         stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=8)
        self.assertEqual(p.returncode,124,p.stderr[-800:])
        status=self.cli("status")["repeat_progress"]["R2"]
        self.assertEqual(status["unconfirmed"],1)
        (self.base/"hang").unlink()
        n=len([row for row in self.calls() if "uinput" in " ".join(row)])
        self.assertEqual(self.run_managed("--resume",rc=3)["status"],"暂停")
        self.assertEqual(len([row for row in self.calls() if "uinput" in " ".join(row)]),n)
