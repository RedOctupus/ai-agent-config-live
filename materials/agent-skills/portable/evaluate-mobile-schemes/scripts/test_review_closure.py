"""Independent acceptance regressions. Only disposable evidence and local child processes."""
import fcntl
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import unittest
from unittest.mock import patch

import mobile_review as m
import progress_view
import test_review_audit as fixture
from test_tier3_review import spec


class Acceptance(unittest.TestCase):
    setUp = fixture.Audit.setUp
    cli = fixture.Audit.cli
    init = fixture.Audit.init
    put = fixture.Audit.put
    claim = fixture.Audit.claim
    row = fixture.Audit.row
    page = fixture.Audit.page
    gate = fixture.Audit.gate
    state = fixture.Audit.state

    def test_bad_gate_grade_never_leaves_a_valid_pass(self):
        self.gate()
        for tier in ("第1档","0分","1 档。","判为零档","第 一 档","０ 分（启动失败）",False,{"value":0},[1],"x"):
            with self.subTest(tier=tier):
                bad=self.row(tier,observed="冷启动崩溃")
                res=self.put(rc=1,R2=self.row(3,tier3=self.claim()),R1=bad)
                self.assertIn("R1",res["gate_pending"])
                self.assertFalse(res["halt"])
                self.assertNotIn("R2",self.state()["items"])
                self.assertEqual(self.state()["changes"][-1][1]["tier"],3)
                self.assertFalse(self.cli("finish",rc=1)["closed"])
                self.put(R1=self.page())
        self.put(R2=self.row(3,tier3=self.claim()))
        self.cli("finish")
        self.cli("verify")

    def test_unmeasured_prefix_cannot_confirm_a_halt(self):
        self.gate()
        for observed in ("未测（时间不足）","时间不够(未执行)","未执行【无结果】","工具空跑/无动作","没测（尚未执行）","本轮未实测（暂无设备）"):
            with self.subTest(observed=observed):
                res=self.put(rc=1,R1=self.row(0,observed=observed))
                self.assertIn("R1",res["gate_pending"])
                self.assertFalse(res["halt"])
                self.put(R1=self.page())
        self.put(rc=2,R1=self.row(0,observed="未测到预期进程，启动命令返回崩溃堆栈"))

    def test_non_attempts_with_parentheses_punctuation_and_spacing(self):
        self.init(spec(1,"朗读服务"))
        for invalid in ("时间不足（已到点）","未发出请求（脚本空跑）","未测（时间不足）",
                        "时间不足[授权未到]","未实际执行 — 没时间","工具空跑/无操作","未 发 出 请 求（未触发）"):
            for key in ("reason","result","action"):
                with self.subTest(invalid=invalid,key=key):
                    c=self.claim("受阻",reason="本机未安装语音引擎",next="换有语音服务的机位")
                    (c["checks"][0] if key=="result" else c)[key]=invalid
                    self.put(rc=1,R1=self.row(2,tier3=c))
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        c=self.claim("受阻",reason="系统服务缺失（已探测服务列表）",next="换有语音引擎的机位")
        c["checks"][0]["result"]="语音引擎列表为空（已刷新）"
        self.put(R1=self.row(2,tier3=c))
        self.cli("finish")
        self.cli("verify")

    def test_manual_gate_halt_interrupts_long_run_without_taking_over(self):
        self.gate()
        fixture.legacy_editions(self.root)
        self.put(R2=self.row(3,tier3=self.claim()))
        cmd=[sys.executable,"-B",str(Path(m.__file__).with_name("deliver_mobile.py")),"review","--root",str(self.root)]
        child='import time; print("ready",flush=True); time.sleep(4)'
        with subprocess.Popen(cmd+["run","--node","dummy","--seconds","8","--",sys.executable,"-c",child],
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE) as task:
            self.assertTrue(select.select([task.stdout],[],[],4)[0])
            self.assertEqual(task.stdout.readline().strip(),b"ready")
            for rid,note in (("R1"," "),("R2","业务更正"),("R9","不存在")):
                trial=subprocess.run(cmd+["feedback","--id",rid,"--tier","0","--note",note],
                                     capture_output=True,timeout=2)
                self.assertEqual(trial.returncode,1)
                self.assertIsNone(task.poll())
            feedback=subprocess.run(cmd+["feedback","--id","R1","--tier","0","--note","人工核实启动崩溃",
                                         "--file",str(self.base/"absent")],capture_output=True,timeout=3)
            self.assertEqual(feedback.returncode,2,feedback.stdout)
            self.assertEqual(json.loads(feedback.stdout)["halt"],"R1")
            task.communicate(timeout=2)
            self.assertEqual(task.returncode,130)
        state=self.state()
        self.assertEqual(state["halt"],"R1")
        self.assertEqual(len(state["feedback"]),1)
        self.assertTrue(state["runs"][-1]["human_stop"])
        self.assertFalse(state["runs"][-1].get("handoff"))
        self.assertFalse(m.user_controls(self.root))
        self.assertFalse(m.manual_stop_pending(self.root))
        self.cli("finish",rc=1)
        self.cli("verify",rc=1)
        for name in ("review.md","visual.md","visual.html"):
            body=(self.frozen/name).read_text()
            self.assertIn("人工核实启动崩溃",body)
            self.assertIn("反证原件待核",body)
            self.assertNotIn("100.00%",body)

    def test_signal_preempts_capture_and_disappears_on_writer_exit(self):
        self.gate()
        with (self.frozen/".manual-stop.lock").open("a") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            self.assertTrue(m.manual_stop_pending(self.root))
            with patch.object(subprocess,"Popen",side_effect=AssertionError("no capture")):
                for action in ("record","shot"):
                    self.assertIn("人工",self.cli(action,"adb")["skipped"])
            self.assertFalse(m.user_controls(self.root))
        self.assertFalse(m.manual_stop_pending(self.root))
        self.assertTrue(self.cli("status")["collect"])

    def test_video_requires_final_status_and_receipts_cannot_prove_success(self):
        self.init(spec(1,"下载录屏"))
        d=self.ev/"clip-case"
        d.mkdir()
        movie="evidence/clip-case/native.mp4"
        report="evidence/clip-case/capture.json"
        (self.root/movie).write_bytes(b"fixture clip")
        fields=dict(pkg="app",serial="dev",video=movie)
        m.write(self.root/report,fields)
        row=self.row(3,tier3=self.claim(),evidence={movie:"演示下载"})
        self.put(rc=1,R1=row)
        m.write(self.root/report,dict(fields,status="待回看"))
        self.put(R1=row)
        self.cli("finish")
        self.cli("verify")

    def test_receipt_can_report_an_obstacle_but_cannot_prove_a_grade(self):
        self.init(spec(1,"下载录屏"))
        d=self.ev/"clip-case"
        d.mkdir()
        name="evidence/clip-case/capture.json"
        m.write(self.root/name,dict(status="已停止",stopped=True,ready=False,pkg="app",serial="dev",reason="录制权限被拒"))
        for alias in ("evidence/renamed.json","evidence/other.log"):
            (self.root/alias).write_bytes((self.root/name).read_bytes())
            self.put(rc=1,R1=self.row(3,evidence={alias:"改名的停录回执"},tier3=self.claim()))
        for outcome,tier in (("通过",3),("反例",2),("前提失败",0)):
            with self.subTest(outcome=outcome):
                self.put(rc=1,R1=self.row(tier,evidence={name:"停止回执"},tier3=self.claim(outcome)))
        blocked=self.claim("受阻",reason="系统拒绝录屏权限",next="经授权后重新核实录屏能力")
        blocked["checks"][0]["result"]="回执记录录屏权限被拒"
        self.put(R1=self.row(2,evidence={name:"停止回执"},tier3=blocked))
        saved=next(iter(self.state()["items"]["R1"]["hashes"]))
        self.put(rc=1,R1=self.row(3,evidence={saved:"保存的回执"},tier3=self.claim()))
        self.assertEqual(self.state()["items"]["R1"]["tier3"]["outcome"],"受阻")
        self.cli("finish")
        self.cli("verify")

    def check_recovery(self,cmd):
        self.init(spec(1,"核对开屏"))
        self.put(R1=self.page())
        original=self.ev/"a.png"
        info=original.stat()
        if cmd=="feedback":
            self.cli("finish")
        original.unlink()
        deadline=self.state()["deadline"]
        end=deadline if cmd=="expire" else m.now()+1
        with patch.object(m,"now",return_value=end):
            if cmd=="feedback":
                self.cli("feedback","--id","R1","--note","核对开屏内容")
            elif cmd=="expire":
                self.assertTrue(self.cli("status")["expired"])
            else:
                self.cli("stop","--note","明确停止，交当版")
            state=(self.frozen/"state.json").read_bytes()
            self.assertIn("待核",(self.frozen/"review.md").read_text())
            self.cli("verify",rc=1)
            original.write_bytes(fixture.png(0))
            os.utime(original,ns=(info.st_atime_ns,info.st_mtime_ns))
            self.cli("repair")
            self.cli("verify")
            self.assertNotIn("gallery_warning",self.cli("status"))
            self.assertEqual(state,(self.frozen/"state.json").read_bytes())
            self.assertIn("旧图已核黑色",(self.frozen/"review.md").read_text())

    def test_rebuild_after_feedback(self):
        self.check_recovery("feedback")

    def test_rebuild_after_expiry(self):
        self.check_recovery("expire")

    def test_rebuild_after_stop(self):
        self.check_recovery("stop")

    def test_damage_to_both_copies_withdraws_all_inline_references(self):
        self.init(spec(1,"启动"))
        fixture.legacy_editions(self.root)
        self.put(R1=self.page())
        self.cli("finish")
        for path in (self.ev/"a.png",next((self.frozen/"media").iterdir())):
            path.write_bytes(fixture.png(255))
        self.cli("gallery",rc=1)
        for name in ("review.md","visual.md","visual.html"):
            body=(self.frozen/name).read_text()
            self.assertNotIn("旧图已核黑色",body)
            self.assertIn("待核",body)
        self.assertFalse(progress_view.build_state(self.root)["records"]["test"]["items"]["R1"]["artifacts"])
        self.cli("verify",rc=1)

    def test_legacy_rebuild_preserves_main_report(self):
        self.init(spec(1,"旧稿"))
        fixture.legacy_editions(self.root)
        self.put(R1=self.page())
        self.cli("finish")
        state,specs=m.snapshot(self.root)
        state.pop("publication_version",None)
        m.write(self.frozen/"state.json",state)
        m.write(self.frozen/"state.sha256",m.sha(self.frozen/"state.json"))
        m.write(self.frozen/"review.md","legacy frozen report")
        self.cli("gallery")
        self.assertEqual((self.frozen/"review.md").read_text(),"legacy frozen report")


if __name__=="__main__":
    unittest.main()
