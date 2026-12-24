"""End-to-end CLI checks. Both executable paths are always set to a local fake."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

import mobile_review as m
from test_review_segment import Job
from test_review_targets import scene

STUB=r'''
import json,sys,time
from pathlib import Path
p=Path(__file__).parent
argv=sys.argv[1:]
assert argv[:2] in (["-s","dev"],["-t","dev"])
adb=argv[0]=="-s"
with (p/"calls").open("a") as o:
    o.write(json.dumps(argv)+"\n")
cmd=" ".join(argv[2:])
if cmd in ("shell input tap 17 14","shell uinput -T -c 17 14"):
    (p/"first").touch()
    if (p/"hang").exists():
        time.sleep(9)
    if (p/"error").exists():
        print("error: unknown id")
        sys.exit(0)
    if (p/"selected").exists():
        (p/"selected").unlink()
    else:
        (p/"selected").touch()
elif cmd=="shell dumpsys window":
    print("  mCurrentFocus=Window{synthetic u1 app/.Main}")
elif cmd.startswith(("shell uiautomator dump /sdcard/","shell uitest dumpLayout -p /data/local/tmp/",
                     "shell rm -f /sdcard/","shell rm -f /data/local/tmp/",
                     "shell snapshot_display -f /data/local/tmp/")):
    assert ("/sdcard/" in cmd)==adb
elif cmd.startswith(("pull /sdcard/","file recv /data/local/tmp/")):
    remote,target=argv[-2:]
    dest=Path(target)
    assert dest.is_relative_to(p/"job"/"evidence")
    if remote.endswith(".jpeg"):
        dest.write_bytes(b"\xff\xd8\xff fake")
    elif remote.endswith(".mp4"):
        dest.write_bytes(b"ftyp fake")
    else:
        name="yes" if (p/"selected").exists() else "no"
        dest.write_bytes((p/name).read_bytes())
elif cmd=="exec-out screencap -p":
    sys.stdout.buffer.write(b"\x89PNG\r\n\x1a\n fake")
elif cmd.startswith("shell screenrecord --time-limit"):
    until=time.monotonic()+6
    while not (p/"finish-clip").exists() and time.monotonic()<until:
        time.sleep(.02)
elif cmd=="shell screenrecord --help":
    print("--time-limit")
else:
    sys.exit("Unexpected synthetic command "+cmd)
'''


class Cli(Job,unittest.TestCase):
    def setup_cli(self,kind="adb"):
        self.start(kind)
        for active,name in [(True,"yes"),(False,"no")]:
            raw=scene(kind,active)
            if kind=="hdc":
                data=json.loads(raw)
                data["attributes"]["focused"]="true"
                raw=json.dumps(data)
            (self.base/name).write_text(raw)
        tool=self.base/"standin"
        tool.write_text("#!"+sys.executable+"\n"+STUB)
        tool.chmod(0o700)
        self.env=dict(os.environ,ADB=str(tool),HDC=str(tool),PYTHONDONTWRITEBYTECODE="1")
        self.cmd=[sys.executable,"-B",str(Path(m.__file__).with_name("deliver_mobile.py")),
                  "review","--root",str(self.root)]
        self.job=self.base/"job.json"
        self.segment_cmd=["segment",kind,"--id","R2","--input",str(self.job)]
        m.write(self.job,dict(page=self.page,steps=[dict(tap=self.pick)],repeat=3))

    def invoke(self,*args,rc=0):
        result=subprocess.run(self.cmd+list(args),env=self.env,stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,text=True,timeout=16)
        self.assertEqual(result.returncode,rc,result.stderr+result.stdout[:1500])
        return json.loads(result.stdout)

    def calls(self):
        return [json.loads(s) for s in (self.base/"calls").read_text().splitlines()]

    def test_two_platform_commands_paired_images_finalized_clip_and_batch(self):
        for device in ("hdc","adb"):
            with self.subTest(platform=device):
                if device=="adb":
                    Job.setUp(self)
                self.setup_cli(device)
                clip=self.invoke("record",device,"--seconds","15")
                name=str(Path(clip["capture"]).relative_to(self.root))
                self.assertEqual(clip["capture_relative"],name)
                self.assertIn("started",clip)
                self.assertEqual(clip["seconds"],15)
                try:
                    m.write(self.job,dict(page=self.page,before_shot=True,clip=name,
                        steps=[dict(tap=self.pick,expect=[[self.pick,"checked",True]],shot=True),
                               dict(ensure=self.pick,checked=True,shot=True),dict(tap=self.pick)]))
                    result=self.invoke(*self.segment_cmd)
                    self.assertEqual((result["sent"],result["reads"]),(2,4))
                finally:
                    (self.base/"finish-clip").touch()
                for _ in range(120):
                    if m.read(self.root/name).get("status")=="待回看":
                        break
                    time.sleep(.04)
                out=self.invoke("bundle","--part",result["part"],"--id","R2")
                self.assertEqual(out["warnings"],[])
                kinds=[v["kind"] for v in out["files"].values()]
                self.assertEqual((kinds.count("video"),kinds.count("still")),(1,3))
                self.assertIn("wall_s",out["parts"][0]["events"][0])
                self.assertTrue(all(a[:2]==["-s" if device=="adb" else "-t","dev"] for a in self.calls()))
                self.assertEqual(self.before,(self.frozen/"state.json").read_bytes())

    def test_failed_command_does_not_resend(self):
        self.setup_cli()
        (self.base/"error").touch()
        a=self.invoke(*self.segment_cmd,rc=1)
        self.assertEqual((a["sent"],a["uncertain"],a["remaining"]),(0,1,2))
        self.assertEqual(len([c for c in self.calls() if "tap" in c]),1)
        self.assertEqual(a["last"]["outcome"],"blocked")
        self.assertIn("reported",a)

    def interrupt(self,how):
        self.setup_cli()
        if how=="expiry":
            state,specs=m.snapshot(self.root)
            state["deadline"]=m.now()+1.8
            m.save(self.root,state,specs)
        (self.base/"hang").touch()
        with subprocess.Popen(self.cmd+self.segment_cmd,env=self.env,stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,text=True) as task:
            try:
                start=time.monotonic()
                while not (self.base/"first").exists() and time.monotonic()-start<4 and task.poll() is None:
                    time.sleep(.02)
                self.assertTrue((self.base/"first").exists())
                before=self.calls()
                if how=="stop":
                    self.invoke("stop","--note","用户叫停")
                elif how=="feedback":
                    self.invoke("feedback","--id","R1","--tier","1","--note","硬门槛实测未通过",rc=2)
                elif how=="user":
                    self.assertTrue(self.invoke("handoff","--user")["user"])
                text,err=task.communicate(timeout=5)
            finally:
                if task.poll() is None:
                    task.kill()
        self.assertEqual(task.returncode,1,err+text[:300])
        result=json.loads(text)
        self.assertTrue(result["interrupted"])
        self.assertEqual(result["remaining"],2)
        self.assertNotIn("reported",result)
        self.assertEqual(self.calls(),before)
        self.invoke(*self.segment_cmd,rc=1)
        self.assertEqual(self.calls(),before)
        if how=="user":
            self.invoke("handoff","--release")
            self.assertFalse(m.user_controls(self.root))
        if how=="expiry":
            self.assertTrue(self.invoke("status")["closed"])

    def test_takeover_cancels_blocked_request(self):
        self.interrupt("user")

    def test_stop_preempts_writer(self):
        self.interrupt("stop")

    def test_manual_gate_failure_preempts_writer(self):
        self.interrupt("feedback")

    def test_expiry_inside_a_command(self):
        self.interrupt("expiry")


if __name__=="__main__":
    unittest.main()
