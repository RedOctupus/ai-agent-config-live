"""Exercise actual subprocess, template, control, and capture boundaries with local doubles."""
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import mobile_review as m
import test_review_repeat_transport as transport
from test_review_flow_tools import Managed


class Transport(Managed,unittest.TestCase):
    setup_cli=transport.Managed.setup_cli
    invoke=transport.Managed.invoke
    calls=transport.Managed.calls
    fixture=transport.Managed.fixture
    prepare=transport.Managed.prepare
    run_managed=transport.Managed.run_managed

    def command(self,*args):
        return subprocess.run(self.cmd+list(map(str,args)),env=self.env,text=True,
                              capture_output=True,timeout=12)

    def test_A18_raw_command_cannot_evade_by_manual_reason(self):
        self.fixture("adb")
        args=["run","--node","off","--id","R2","--manual-reason","需要另走一条路径","--"]
        result=self.command(*args,self.env["ADB"],"-s","dev","shell","input","tap","17","14")
        self.assertNotEqual(result.returncode,0)
        self.assertFalse((self.base/"first").exists())
        note=self.base/"local.py"
        note.write_text("open("+repr(str(self.base/"hidden"))+",'w').close()")
        x=self.command(*args,sys.executable,note)
        self.assertNotEqual(x.returncode,0)
        self.assertFalse((self.base/"hidden").exists())
        self.assertEqual(self.cli("status")["attention"]["managed"],"仅受管入口")

    def test_A18_fresh_batch_attached_to_own_first_case(self):
        self.prepare("adb")
        self.assertTrue(self.read().data["batch"])
        self.invoke("act","adb","--id","R2","--page",self.pg,"--tap",self.target,rc=1)
        self.assertEqual(len([row for row in self.calls() if "tap" in row]),1)
        self.flow("scene",task="R2.3",window=True,locks=["id:pick"],next_step="保护首例对象")
        guarded=self.run_managed(rc=3)
        self.assertIn("保护",guarded["reason"])
        self.assertEqual(guarded["confirmed"],0)
        self.assertEqual(guarded["unconfirmed"],0)
        self.assertEqual(len([row for row in self.calls() if "tap" in row]),1)

    def test_A05_harmony_real_template_stops_after_first_drift(self):
        self.prepare("hdc")
        script=self.base/"standin"
        # The third additional input reaches the bridge but stalls before toggling the control.
        script.write_text(script.read_text().replace('    (p/"first").touch()', '''    (p/"first").touch()
    if (p/"calls").read_text().count("uinput -T -c")>=4:
        sys.exit(0)'''))
        out=self.run_managed("--times","5",rc=3)
        self.assertEqual((out["confirmed"],out["unconfirmed"],out["not_attempted"]),(2,1,2))
        self.assertEqual(len(self.read().data["ops"]),4)
        self.assertEqual(sum("uinput -T -c" in str(row) for row in self.calls()),4)
        self.assertEqual(self.read().data["batch"]["R2"]["confirmed"],2)
        self.assertEqual(self.read().data["batch"]["R2"]["status"],"暂停")

    def test_A14_invalidation_does_not_allow_old_template_or_example(self):
        self.prepare("hdc")
        self.flow("invalidate",reason="reinstall")
        output=self.command(*self.job_args,*self.do)
        self.assertNotEqual(output.returncode,0)
        self.assertNotIn("R2",self.read().data["batch"])
        self.assertEqual(sum("uinput -T -c" in str(row) for row in self.calls()),1)
        self.assertNotEqual(self.command("repeat","--id","R2","--times","2",
                           "--check","changed pick@checked").returncode,0)

    @patch("review_technical.RELEASE","3.1.2")  # Legacy transport, not a new case.
    def test_A19_rapid_takeover_stops_recording_and_no_cleanup(self):
        self.fixture("adb")
        x=self.invoke("record","adb","--id","R2","--seconds","12")
        # Exercise an actual in-flight command even when the test bridge starts slowly.
        until=time.monotonic()+4
        path=self.base/"calls"
        while time.monotonic()<until and not (path.exists() and "screenrecord" in path.read_text()):
            time.sleep(.02)
        self.assertTrue(path.exists() and "screenrecord" in path.read_text(),x)
        self.invoke("handoff","--user")
        count=len(self.calls())
        self.invoke("handoff","--release")
        (self.base/"finish-clip").touch()
        for _ in range(40):
            doc=m.read(Path(x["capture"]))
            if doc.get("stopped"):
                break
            time.sleep(.06)
        self.assertTrue(doc.get("stopped"),doc)
        self.assertEqual(len(self.calls()),count)

    def test_A19_never_advertise_recording_before_a_transport_exists(self):
        from unittest.mock import patch
        import review_capture as capture
        self.fixture("adb")
        folder=self.ev/"clip-failure"
        folder.mkdir()
        m.write(folder/"control.json",dict(control=self.read().data["control"]))
        updates=[]
        def save(path,value):
            updates.append(value["status"])
        with patch.object(capture,"write",side_effect=save),patch("review_capture.subprocess.Popen",
                side_effect=FileNotFoundError("no bridge")):
            capture.worker(folder,"adb",15,m.snapshot(self.root)[0]["start"])
        self.assertEqual(updates,["采集失败"])

    def test_field_cycle_needs_intermediate_proof_and_stops_if_missing(self):
        self.fixture("hdc")
        check="cycle pick@checked"
        def first(checked):
            steps=[dict(tap=self.target,**(dict(require=[[self.target,"checked",old]],
                                                 expect=[[self.target,"checked",not old]]) if checked else {}))
                   for old in (False,True)]
            config=json.dumps(dict(page=self.pg,steps=steps))
            call=subprocess.run(self.cmd+["segment","hdc","--id","R2"],input=config,
                                env=self.env,text=True,timeout=12,capture_output=True)
            self.assertEqual(call.returncode,0,call.stdout)
            first=json.loads(call.stdout)
            return self.invoke("repeat","--id","R2","--times","2","--check",check,"--part",first["part"])
        self.assertFalse(first(False)["first_check"]["matched"])
        ok=first(True)
        self.assertTrue(ok["first_check"]["matched"])
        self.path=Path(ok["path"])
        self.job_args=["run","--id","R2","--node",self.path.stem]
        self.do=["--",sys.executable,"-B",str(self.path),"--go"]
        script=self.base/"standin"
        script.write_text(script.read_text().replace('    (p/"first").touch()', '''    (p/"first").touch()
    if (p/"calls").read_text().count("uinput -T -c")>=7:
        sys.exit(0)'''))
        out=self.run_managed(rc=3)
        self.assertEqual((out["confirmed"],out["unconfirmed"]),(1,1))
        self.assertEqual(sum("uinput -T -c" in str(row) for row in self.calls()),7)

    def test_A18_shadow_external_must_match_the_assigned_machine(self):
        self.mode="observe"
        self.fixture("adb")
        tool=self.base/"adb"
        tool.write_text("#!"+sys.executable+"\nfrom pathlib import Path\nPath("+repr(str(self.base/"crossed"))+").touch()")
        tool.chmod(0o700)
        out=self.command("run","--id","R2","--node","wrong","--external","--manual-reason",
                         "准备只读采样","--",tool,"-s","wrong","shell","input","tap","17","14")
        self.assertNotEqual(out.returncode,0)
        self.assertFalse((self.base/"crossed").exists())

    def test_A18_scoped_manual_exception_needs_fresh_evidence_cannot_override_locks(self):
        self.prepare("adb")
        name=self.base/"reason.json"
        args=["act","adb","--id","R2","--page",self.pg,"--tap",self.target,"--exception",str(name)]
        reason=dict(reason="not_repeatable",why="这次要手动观察焦点",
                    resume="恢复稳定后校准",evidence=["evidence/missing.xml"])
        m.write(name,reason)
        self.invoke(*args,rc=1)
        m.write(name,dict(reason,evidence=["evidence/ready.xml"]))
        self.assertEqual(self.invoke(*args)["sent"],1)
        self.assertIn("not_repeatable",str(self.read().data["ops"]))
        self.flow("scene",task="R2.3",window=True,locks=["id:pick"])
        self.invoke(*args,rc=1)
        self.assertEqual(sum("tap" in row for row in self.calls()),2)

    def test_A05_no_unusable_empty_or_stale_template_in_short_receipts(self):
        self.fixture("adb")
        initial=self.invoke("task","--id","R2","--brief","--device","adb")
        self.assertNotIn("batch_template",initial)
        self.assertIn("首例",str(initial))
        self.invoke("repeat","--id","R2","--blank","adb",rc=1)
        first=self.invoke("act","adb","--id","R2","--page",self.pg,"--tap",self.target)
        t=self.invoke("repeat","--id","R2","--part",first["part"],"--check","changed pick@checked")
        self.assertIn(t["path"],str(self.invoke("task","--id","R2","--brief")))
        self.flow("invalidate",reason="reinstall")
        self.assertNotIn(t["path"],str(self.invoke("task","--id","R2","--brief")))

    def test_Q59_error_receipt_names_failed_batch_and_holds_uncertain_prefix(self):
        self.prepare("hdc")
        standin=self.base/"standin"
        standin.write_text(standin.read_text().replace('    (p/"first").touch()', '    sys.exit(0)'))
        r=self.command(*self.job_args,*self.do)
        self.assertEqual(r.returncode,3,r.stderr[:500])
        receipt=json.loads(r.stderr.splitlines()[-1])
        self.assertEqual(receipt["attention"]["scene"],"exception")
        self.assertIn("暂停",receipt["attention"]["result"])
        progress=self.flow("recover")["batch"]["R2"]
        self.assertEqual((progress["confirmed"],progress["unconfirmed"],progress["not_attempted"]),(0,1,1))

    @patch("review_technical.RELEASE","3.1.2")  # Legacy transport, not a new case.
    def test_A15_external_spawn_failure_no_pending_no_node_alias_reset(self):
        self.fixture("adb")
        def cmd(node):
            return self.command("run","--id","R2","--node",node,"--external","--manual-reason",
                                "仅做一次已授权的本地前置动作","--",str(self.base/"missing-tool"))
        for n in ("one","two"):
            r=cmd(n)
            self.assertNotEqual(r.returncode,0)
            self.assertFalse(self.read().data["pending"])
            self.assertIn("未发",json.loads(r.stderr.splitlines()[-1])["attention"]["result"])
        self.assertEqual(len(self.read().data["events"]),1)
        self.assertIn("同法",cmd("three").stdout)
        self.flow("invalidate",reason="external")
        self.assertIn("未发",cmd("one").stderr)
        self.assertFalse(self.read().data["pending"])
