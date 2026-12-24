"""Regression probes from the independent 2.25 recheck. No real devices or scores."""
from unittest.mock import patch
import unittest

import mobile_review as m
import progress_view
import test_review_audit as fixture
from test_tier3_review import spec


class Recheck(unittest.TestCase):
    setUp = fixture.Audit.setUp
    cli = fixture.Audit.cli
    init = fixture.Audit.init
    put = fixture.Audit.put
    claim = fixture.Audit.claim
    row = fixture.Audit.row
    page = fixture.Audit.page
    gate = fixture.Audit.gate
    state = fixture.Audit.state

    def test_malformed_failure_is_never_a_pass_or_a_confirmed_failure(self):
        self.gate()
        for tier in ("0",0.0," 1 ","1.0","0 档",1.0,"０档","1e0","零档"):
            with self.subTest(tier=tier):
                res=self.put(rc=1,R1=self.row(tier,observed="冷启动崩溃"),R2=self.row(3,tier3=self.claim()))
                self.assertIsNone(res["halt"])
                self.assertIn("R1",res["gate_pending"])
                self.assertIsNone(self.state()["items"]["R1"]["tier"])
                self.assertNotIn("R2",self.state()["items"])
                self.assertFalse(self.cli("finish",rc=1)["closed"])
                self.put(R1=self.page())

    def test_unmeasured_gate_and_identity_only_do_not_decide_failure(self):
        self.gate()
        for changes in (dict(observed="未测"),dict(observed="尚未实测。"),
                        dict(evidence={"evidence/id.json":"已核身份"}),
                        dict(observed="时间不足",evidence={"evidence/id.json":"身份"})):
            with self.subTest(changes=changes):
                res=self.put(rc=1,R1=self.row(0,**changes))
                self.assertIn("R1",res["gate_pending"])
                self.assertFalse(res["halt"])
                self.put(R1=self.page())
        self.put(rc=2,R1=self.row(1,observed="启动进入白屏，进程随后崩溃"))

    def test_gate_precedes_business_and_gaps_cannot_finish(self):
        self.init(spec(1,"独立启动",type="hard-gate"),spec(2,"入口可用"))
        res=self.put(rc=1,R2=self.row(3,tier3=self.claim()))
        self.assertIn("门槛",res["errors"]["R2"])
        self.assertNotIn("R2",self.state()["items"])
        trial=self.claim("受阻",reason="设备未提供该系统服务",next="重新核实运行环境")
        self.put(R1=dict(gap="环境待核",follow="查系统服务",evidence={"evidence/run.log":"尝试"},tier3=trial))
        self.put(rc=1,R2=self.row(3,tier3=self.claim()))
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.put(R2=self.row(3,tier3=self.claim()),R1=self.row(3,tier3=self.claim()))
        self.cli("finish")
        self.cli("verify")

    def test_unbound_identity_document_is_not_an_install_or_launch_log(self):
        m.write(self.rub,[spec(1,"核对可启动",type="hard-gate")])
        self.cli("init","--rubric",self.rub,"--model","test","--serial","dev","--pkg","app")
        name="evidence/identity.json"
        m.write(self.root/name,dict(serial="dev",pkg="app",identity=dict(match=True,installed_sha="A",eval_sha="A")))
        result=self.put(rc=1,R1=self.row(0,observed="应用崩溃",evidence={name:"设备记录"}))
        self.assertIn("R1",result["gate_pending"])
        (self.ev/"fail.log").write_text("install failed\n")
        self.put(rc=2,R1=self.row(0,observed="包管理器报告安装失败",evidence={"evidence/fail.log":"失败码"}))

    def test_a_deleted_gate_original_cannot_authorise_new_business(self):
        self.gate()
        (self.ev/"a.png").unlink()
        result=self.put(rc=1,R2=self.row(3,tier3=self.claim()))
        self.assertIn("门槛",result["errors"]["R2"])
        self.assertNotIn("R2",self.state()["items"])
        self.put(R1=self.page(),R2=self.row(3,tier3=self.claim()))
        self.cli("finish")
        self.cli("verify")

    def test_nonattempts_are_not_blockers(self):
        self.init(spec(1,"核实通知到达"))
        for invalid in ("时间不足","工具空跑未触发","未发出请求","未实际执行","仅有桌面","没有时间","未实际发出请求","时间不够，尚未测试","工具空跑，没触发"):
            for key in ("reason","result"):
                with self.subTest(key=key,invalid=invalid):
                    c=self.claim("受阻",reason="设备没有语音引擎",next="在另一台有语音服务的设备复测")
                    if key=="reason":
                        c[key]=invalid
                    else:
                        c["checks"][0][key]=invalid
                    self.put(rc=1,R1=self.row(2,tier3=c))
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        good=self.claim("受阻",reason="系统未安装朗读服务",next="经授权后换有语音引擎的设备")
        good["checks"][0]["result"]="进入服务列表，系统显示无可用引擎"
        self.put(R1=self.row(2,tier3=good))
        self.cli("finish")
        self.cli("verify")

    def test_device_entry_points_agree_on_root_alias(self):
        self.init(spec(1,"启动"))
        actual=self.root
        self.root=self.base/"alias"
        self.root.symlink_to(actual,target_is_directory=True)
        with patch("subprocess.Popen",side_effect=AssertionError("must not spawn")), \
                patch("review_capture.capture",side_effect=AssertionError("must not capture")):
            for args in (("run","--node","example","--","true"),("record","hdc"),("shot","adb")):
                self.assertIn("工作区",self.cli(*args,rc=1)["blocked"])
        self.root=actual
        self.assertTrue(self.cli("handoff","--user")["user"])
        self.assertTrue(m.user_controls(self.root))

    def test_shared_log_and_video_positions_match_the_type_and_full_range(self):
        self.init(spec(1,"旧查询延迟更久再发新查询三轮"))
        (self.ev/"one.log").write_text("one event\n")
        (self.ev/"movie.mp4").write_bytes(b"fixture")
        def submit(file,at,rc):
            checks=[dict(at=p,round=n+1,result="新结果显示",order=[1,2,3,4]) for n,p in enumerate(at)]
            self.put(rc=rc,R1=self.row(3,evidence={"evidence/"+file:"记录"},tier3=self.claim(checks=checks)))
        submit("one.log",["1秒","2秒","3秒"],1)
        submit("run.log",["L1 to 5","L2 to 5","L3 to 5"],1)
        submit("run.log",["L1 : 5","L2 : 5","L3 : 5"],1)
        submit("run.log",["L1-L2 一轮","L3-L4 二轮","L5-L6 三轮"],1)
        submit("movie.mp4",["00:01 --> 00:06","00:01 --> 00:05","00:02 --> 00:04"],1)
        submit("movie.mp4",["第1行","第2行","第3行"],1)
        submit("movie.mp4",["1分02秒-1分06秒","00:01:05 --> 00:01:07","90秒-92秒"],1)
        submit("run.log",["L1 to 2","第3至4行","行5-6"],0)
        submit("movie.mp4",["1分02秒-1分06秒","00:01:06 --> 00:01:07","90秒-92秒"],0)
        self.cli("finish")
        self.cli("verify")

    def managed_tree(self):
        d=self.ev/"shot-a"
        d.mkdir()
        name="evidence/shot-a/layout.json"
        m.write(self.root/name,dict(attributes={"bundleName":"app"},children=[]))
        receipt=d/"capture.json"
        m.write(receipt,dict(serial="dev",pkg="app",tree=name))
        self.put(R1=self.row(3,evidence={name:"采集树"},tier3=self.claim()))
        saved=next(iter(self.state()["items"]["R1"]["hashes"]))
        return name,receipt,saved

    def test_saved_path_keeps_receipt_through_regrade_and_history(self):
        self.init(spec(1,"入口可用"),spec(2,"另一次操作"))
        name,receipt,saved=self.managed_tree()
        row=self.row(3,evidence={saved:"沿用快照"},tier3=self.claim())
        self.put(R1=row)
        self.assertEqual(self.state()["items"]["R1"]["receipts"][saved]["original"],name)
        self.put(R1=self.row(3,tier3=self.claim()))
        self.put(R2=row)
        self.assertIn(saved,self.state()["items"]["R2"]["receipts"])
        m.write(receipt,dict(serial="another",pkg="app",tree=name))
        self.put(rc=1,R1=row,R2=row)
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_changed_content_cannot_be_resubmitted_under_a_saved_digest(self):
        self.init(spec(1,"可用入口"))
        name,receipt,saved=self.managed_tree()
        m.write(self.root/saved,dict(attributes={"bundleName":"app","key":"changed"},children=[]))
        self.put(rc=1,R1=self.row(3,evidence={saved:"沿用已改的快照"},tier3=self.claim()))
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_stopped_or_incomplete_receipt_is_not_a_capture(self):
        self.init(spec(1,"截图可见"))
        d=self.ev/"shot-mock"
        d.mkdir()
        row=self.page("shot-mock/screen.png")
        name=next(iter(row["evidence"]))
        for bad in (dict(status="已停止",stopped=True,ready=False),dict(status="采集失败",image=name),
                    dict(ready=False,image=name),dict(status="准备中"),dict(serial="dev",pkg="app")):
            m.write(d/"capture.json",{"serial":"dev","pkg":"app",**bad})
            self.put(rc=1,R1=row)
        m.write(d/"capture.json",dict(serial="dev",pkg="app",status="待核图",image=name))
        self.put(R1=row)
        self.cli("finish")
        self.cli("verify")

    def test_migrate_managed_rows_before_rechecking_any_attempt(self):
        self.init(spec(1,"两轮查看"),spec(2,"两轮查看"))
        checks=[]
        files={}
        for i in range(2):
            d=self.ev/f"shot-{i}"
            d.mkdir()
            name=f"evidence/shot-{i}/screen.png"
            (self.root/name).write_bytes(fixture.png(i))
            m.write(d/"capture.json",dict(serial="dev",pkg="app",image=name))
            files[name]="入口"
            checks.append(dict(file=name,round=i+1,result="入口可见",at="首屏"))
        self.put(R1=self.row(3,evidence=files,tier3=self.claim(checks=checks)),R2=self.row(3,evidence=files))
        s,sp=m.snapshot(self.root)
        for k in ("audit_version","tier3_policy","snapshot_receipts"):
            s.pop(k,None)
        for row in s["items"].values():
            row.pop("receipts",None)
        for c in s["items"]["R1"]["tier3"]["checks"]:
            c.pop("round")
        m.save(self.root,s,sp)
        result=self.cli("finish",rc=1)
        self.assertFalse(result["closed"])
        self.assertEqual(result["tier3_gate"]["pending"],["R1","R2"])
        for rid,row in self.state()["items"].items():
            self.assertEqual(row["tier"],3)
            self.assertEqual(row["hashes"],s["items"][rid]["hashes"])
            self.assertEqual(set(row["receipts"]),set(files))
        for row in ("R1","R2"):
            self.put(**{row:dict(tier3=self.claim(checks=checks))})
        self.cli("finish")
        self.cli("verify")

    def test_human_halt_beats_a_missing_attachment(self):
        self.gate()
        fixture.legacy_editions(self.root)
        self.put(R2=self.row(3,tier3=self.claim()))
        self.cli("finish")
        result=self.cli("feedback","--id","R1","--tier","0","--note","用户确认崩溃",
                        "--file",self.base/"missing.txt",rc=2)
        self.assertIn("R1",result["gallery_warning"])
        self.assertEqual(result["read_first"],result["report"])
        self.assertEqual(self.state()["halt"],"R1")
        self.assertIsNone(result["revised_score"])
        for name in ("review.md","visual.html","visual.md"):
            text=(self.frozen/name).read_text()
            self.assertIn("用户确认崩溃",text)
            self.assertIn("反证原件待核",text)
            self.assertNotIn("100.00%",text)

    def test_lost_halt_attachment_refreshes_all_editions(self):
        self.gate()
        fixture.legacy_editions(self.root)
        self.put(R2=self.row(3,tier3=self.claim()))
        self.cli("finish")
        path=self.base/"proof #1.txt"
        path.write_text("proof")
        self.cli("feedback","--id","R1","--tier","0","--note","核实阻断","--file",path,rc=2)
        path.unlink()
        self.assertIn("R1",self.cli("status",rc=2)["gallery_warning"])
        self.assertTrue(self.cli("gallery",rc=1)["unavailable"])
        for name in ("review.md","visual.html","visual.md"):
            text=(self.frozen/name).read_text()
            self.assertIn("反证原件待核",text)
            self.assertNotIn("proof%20",text)
        self.assertTrue(self.cli("status",rc=2)["unavailable"])

    def test_live_movie_and_extra_screenshot_use_verified_copies(self):
        from urllib.parse import unquote
        self.init(spec(1,"连续切换，核对终态"))
        fixture.legacy_editions(self.root)
        folder=self.ev/"clip-run"
        folder.mkdir()
        name="evidence/clip-run/native.mp4"
        (self.root/name).write_bytes(b"movie fixture")
        receipt=folder/"capture.json"
        row=self.row(3,evidence={name:"回放切换并核终态"},checked_media=[name],tier3=self.claim())
        for status in ("录制中","采集失败","已停止","已发起设备录屏"):
            m.write(receipt,dict(status=status,serial="dev",pkg="app",video=name))
            self.put(rc=1,R1=row)
        m.write(receipt,dict(serial="dev",pkg="app",status="待回看",video=name))
        self.put(R1=row)
        extra="evidence/extra.png"
        (self.root/extra).write_bytes(fixture.png(77))
        self.cli("finish")
        self.cli("gallery","--input","-",batch={"R1":{extra:"可见终态"}})
        def shown():
            return progress_view.build_state(self.root)["records"]["test"]["items"]["R1"]["artifacts"]
        files=shown()
        self.assertEqual({f["path"] for f in files},{name,extra})
        for f in files:
            self.assertIn("/review/media/",unquote(f["url"]))
        for ext in ("mp4","png"):
            copy=next((self.frozen/"media").glob("*."+ext))
            before=copy.read_bytes()
            copy.write_bytes(b"damaged")
            self.assertIn("R1",self.cli("status")["unavailable"])
            self.assertNotIn(ext,[f["kind"] for f in shown()])
            self.cli("verify",rc=1)
            self.cli("gallery")
            self.assertEqual(copy.read_bytes(),before)
            self.cli("verify")
        path=self.frozen/"screens.json"
        manifest=m.read(path)
        manifest["R1"]["images"]=[]
        m.write(path,manifest)
        self.assertIn("图文版",self.cli("status")["unavailable"])
        self.cli("verify",rc=1)
        self.cli("gallery",rc=1)
        self.assertEqual([f["path"] for f in shown()],[name])

    def test_copy_damage_before_finish_is_repaired_before_commit(self):
        self.init(spec(1,"首屏"))
        fixture.legacy_editions(self.root)
        self.put(R1=self.page())
        self.cli("gallery")
        asset=next((self.frozen/"media").iterdir())
        asset.write_bytes(fixture.png(255))
        self.assertTrue(self.cli("finish")["closed"])
        self.assertEqual(asset.read_bytes(),fixture.png(0))
        self.cli("verify")

    def test_terminal_live_integrity_checks_original_and_public_copy(self):
        self.init(spec(1,"首屏"))
        self.put(R1=self.page())
        self.cli("finish")
        original=self.ev/"a.png"
        asset=next((self.frozen/"media").iterdir())
        for name in (original,asset):
            for remove in (True,False):
                with self.subTest(asset=name,removed=remove):
                    if remove:
                        name.unlink()
                    else:
                        name.write_bytes(fixture.png(255))
                    status=self.cli("status")
                    self.assertIn("R1",status["gallery_warning"])
                    self.assertNotIn("R1",status["visual"]["checked"])
                    self.assertFalse(status.get("gallery"))
                    shown=progress_view.build_state(self.root)
                    self.assertNotIn("R1",shown["review"]["visual"]["checked"])
                    self.assertEqual(shown["records"]["test"]["items"]["R1"]["artifacts"],[])
                    self.cli("verify",rc=1)
                    if name==original:
                        original.write_bytes(fixture.png(0))
                        # The files remain within the original task's capture window.
                    self.cli("repair")
                    self.assertEqual(asset.read_bytes(),fixture.png(0))
                    self.cli("verify")


if __name__=="__main__":
    unittest.main()
