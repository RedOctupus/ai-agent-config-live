"""Independent regression expectations for the daily workflow. Synthetic data only."""
import base64
import fcntl
import os
import shutil
import struct
import unittest
import zlib
from unittest.mock import patch

import mobile_review as m
import review_session
import test_tier3_review as fixture
from test_tier3_review import spec


def png(b):
    def chunk(name, data):
        return struct.pack(">I",len(data))+name+data+struct.pack(">I",zlib.crc32(name+data))
    return (b"\x89PNG\r\n\x1a\n"+chunk(b'IHDR',struct.pack(">IIBBBBB",1,1,8,2,0,0,0))
            +chunk(b'IDAT',zlib.compress(bytes([0,b,b,b])))+chunk(b'IEND',b''))


def legacy_editions(root):
    """Model a pre-2.29.1 open fixture. Do not use an opt-in on new reviews."""
    state,specs=m.snapshot(root)
    assert state.pop("report_only") and not (state.get("closed") or state.get("halt"))
    state["workflow_release"]="2.29.0"
    m.save(root,state,specs)


class Audit(unittest.TestCase):
    setUp = fixture.ThirdTier.setUp
    cli = fixture.ThirdTier.cli
    init = fixture.ThirdTier.init
    put = fixture.ThirdTier.put
    claim = fixture.ThirdTier.claim
    row = fixture.ThirdTier.row

    def state(self):
        return m.snapshot(self.root)[0]

    def page(self, name="a.png"):
        (self.ev/name).write_bytes(png(0))
        key = "evidence/"+name
        return self.row(3, observed="原图黑色", why="实测显示黑色", evidence={key:"旧图已核黑色"},
                        checked_media=[key], tier3=self.claim(checks=[dict(at="屏中",result="状态为黑色")]))

    def gate(self):
        self.init(spec(1,"成功启动",type="hard-gate"), spec(2,"显示设置"))
        self.put(R1=self.page())

    def test_gate_failure_survives_bad_selection(self):
        self.gate()
        (self.ev/"b.png").write_bytes(png(255))
        crash=self.row(0, observed="本轮启动崩溃", evidence={"evidence/b.png":"白屏"},
                       checked_media=["evidence/b.png"])
        result=self.put(rc=2, R2=self.row(3,tier3=self.claim()), R1=crash)
        self.assertEqual(result["halt"],"R1")
        self.assertIsNone(result["score"])
        state=self.state()
        self.assertNotIn("R2",state["items"])
        self.assertEqual(state["changes"][-1][1]["tier"],3)
        self.assertEqual(state["items"]["R1"]["tier"],0)
        self.assertIn("checked_media",str(state["items"]["R1"]))
        self.assertNotIn("checked_media",state["items"]["R1"])
        self.assertIn("本轮启动崩溃",(self.frozen/"review.md").read_text())
        self.cli("finish",rc=1)
        self.cli("verify",rc=1)

    def test_bad_retirement_does_not_hide_failure(self):
        self.gate()
        self.put(rc=2,R1=self.row(1,retire_media=["evidence/absent.png"],tier3=[]))
        self.assertEqual(self.state()["halt"],"R1")

    def test_invalid_failure_is_pending_not_previous_pass(self):
        self.gate()
        self.put(rc=1,R1=self.row(0,evidence={"evidence/absent.png":"记录"}),R2=self.row())
        s=self.state()
        self.assertFalse(s.get("halt"))
        self.assertIsNone(s["items"]["R1"]["tier"])
        self.assertIn("原件",s["items"]["R1"]["gap"])
        self.assertEqual(s["changes"][-1][1]["tier"],3)
        self.assertNotIn("R2",s["items"])
        self.put(rc=1,R2=self.row())
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.put(R1=self.page(),R2=self.row(3,tier3=self.claim()))
        self.cli("finish")
        self.cli("verify")

    def test_takeover_before_damaged_snapshot_and_release_stays_guarded(self):
        self.init(spec(1,"启动"))
        for f in ("rubric.json","state.json","state.sha256"):
            p=self.frozen/f
            previous=p.read_bytes()
            p.write_text("broken")
            result=self.cli("handoff","--user")
            self.assertTrue(result["user"] and result["warning"])
            self.cli("handoff","--release",rc=1)
            self.assertTrue(m.user_controls(self.root))
            p.write_bytes(previous)
            self.assertFalse(self.cli("handoff","--release")["user"])

    def test_takeover_cannot_follow_symlinked_workspace(self):
        self.root.mkdir()
        (self.root/"review").symlink_to(self.src)
        self.cli("handoff","--user",rc=1)
        self.assertFalse((self.src/".user-control").exists())

    def test_stdin_never_blocks_timer_or_applies_late_rows(self):
        self.init(spec(1,"启动"))
        deadline=self.state()["deadline"]
        original=m.read
        def slow(path, *a, **kw):
            if str(path)=="-":
                with (self.root/".review.lock").open("a") as lock:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with patch.object(m,"now",return_value=deadline):
                    review_session.settle(self.root)
                    self.assertTrue(self.state()["expired"])
            return original(path,*a,**kw)
        with patch.object(m,"read",slow):
            self.put(rc=1,R1=self.row())
        self.assertTrue(self.state()["expired"])
        self.assertEqual(self.state()["items"],{})

    def test_pipe_version_conflict_for_put_and_gallery(self):
        self.init(spec(1,"启动"))
        legacy_editions(self.root)
        original=m.read
        def race(path,*a,**kw):
            if str(path)=="-":
                with (self.root/".review.lock").open("a") as lock:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    s,sp=m.snapshot(self.root)
                    s["competing_writer"]=s.get("competing_writer",0)+1
                    m.save(self.root,s,sp)
            return original(path,*a,**kw)
        with patch.object(m,"read",race):
            self.put(rc=1,R1=self.row())
            self.cli("gallery","--input","-",batch={},rc=1)
        self.assertEqual(self.state()["competing_writer"],2)
        self.assertFalse(self.state()["items"])

    def test_bound_file_aliases_copies_and_pins_rejected(self):
        self.init(spec(1,"可切页"))
        os.link(self.ev/"install.log",self.ev/"hardlink.log")
        shutil.copyfile(self.ev/"install.log",self.ev/"copy.txt")
        for name in ("install.log","./install.log","/install.log","hardlink.log","copy.txt","id.json"):
            with self.subTest(name=name):
                self.put(rc=1,R1=self.row(3,evidence={"evidence/"+name:"声称业务证据"},tier3=self.claim()))
        self.assertFalse((self.ev/"snapshots").is_dir())
        self.assertIsNone(self.state()["items"]["R1"]["tier"])

    def test_managed_receipt_and_cross_app_context(self):
        self.init(spec(1,"可切页"))
        d=self.ev/"shot-123"
        d.mkdir()
        name="evidence/shot-123/layout.json"
        m.write(self.root/name,{"attributes":{"bundleName":"app"},"children":[]})
        row=self.row(3,evidence={name:"采集树"},tier3=self.claim())
        for serial,pkg in (("wrong","app"),("dev","other")):
            m.write(d/"capture.json",dict(serial=serial,pkg=pkg,tree=name))
            self.put(rc=1,R1=row)
        m.write(d/"capture.json",dict(serial="dev",pkg="app",tree=name))
        m.write(self.root/name,{"attributes":{"bundleName":"wrong.app"},"children":[]})
        self.put(rc=1,R1=row)
        self.put(R1=dict(row,external={name:"题目要求通过外部应用分享，已核跳转目标"}))
        m.write(self.root/name,{"attributes":{"bundleName":"com.android.permissioncontroller"},"children":[]})
        self.put(R1=row)
        m.write(self.root/name,{"attributes":{"bundleName":"wrong.app"},"children":[{"bundleName":"app"}]})
        self.put(R1=row)
        self.cli("finish")
        self.cli("verify")

    def test_gate_inventory_keeps_business_denominator(self):
        init=self.init(spec(1,"附连续启动录屏与关键帧截图",type="hard-gate",evidence=["同状态真实运行截图与 UI 树"]),
                       spec(2,"正文"),spec(3,"交付清单",type="hard-gate"))
        self.assertIn("R1",init["screenshot_requirements"])
        self.assertNotIn("R3",init["screenshot_requirements"])
        x=self.put(R1=self.row(3,tier3=self.claim()))["visual"]
        for key in ("no_screenshot","no_recording","review_needed"):
            self.assertIn("R1",x[key])
        self.assertEqual(x["business"],1)
        self.assertEqual(x["no_visual"],["R2"])
        p,v="evidence/start.png","evidence/cold.mp4"
        (self.root/p).write_bytes(png(0))
        (self.root/v).write_bytes(b"fixture video")
        x=self.put(R1=dict(add_media={v:"冷启动"}))["visual"]
        self.assertNotIn("R1",x["no_recording"])
        self.assertIn("R1",x["unchecked"])
        self.assertIn("R1",x["no_screenshot"])
        x=self.put(R1=dict(add_media={p:"首屏"}))["visual"]
        self.assertIn("R1",x["review_needed"])
        self.assertEqual(x["images"],[])
        self.assertEqual(x["recordings"],[])
        x=self.put(R1=dict(checked_media=[p,v]))["visual"]
        self.assertNotIn("R1",x["review_needed"])
        self.assertEqual(x["unchecked"],[])
        self.assertEqual(x["gate_images"],["R1"])
        self.assertEqual(x["gate_recordings"],["R1"])

    def test_multiple_observations_are_not_extra_rounds(self):
        self.init(spec(1,"输入和笔记各两轮",tier3_strategy=dict(types=["组合","重复"],targets=["输入","笔记"])))
        checks=[]
        for obj in ("输入","笔记"):
            for n in (1,2):
                for action in ("藏","显"):
                    name=f"evidence/{obj}-{n}-{action}.json"
                    m.write(self.root/name,dict(attributes={"bundleName":"app","text":name},children=[]))
                    checks.append(dict(file=name,at=action+"键盘",result="光标一致",round=n,target=obj))
        def put(rows,rc):
            self.put(rc=rc,R1=self.row(3,tier3=self.claim(checks=rows),
                                         evidence={x["file"]:"实际位置" for x in rows}))
        first=[x for x in checks if x["round"]==1]
        put([{k:v for k,v in x.items() if k!="round"} for x in first],1)
        put(first,1)
        put(checks,0)
        self.assertEqual([x["round"] for x in self.state()["items"]["R1"]["tier3"]["checks"]],[1,1,2,2]*2)
        self.cli("finish")
        self.cli("verify")

    def test_log_aliases_overlap_and_legitimate_local_order(self):
        self.init(spec(1,"旧查询延迟更久再发新查询三轮"))
        def put(positions,rc):
            checks=[dict(at=at,result="新结果",order=[1,2,3,4],round=i+1) for i,at in enumerate(positions)]
            return self.put(rc=rc,R1=self.row(3,tier3=self.claim(checks=checks)))
        put(["行1-5","第1至5行","L1-L5"],1)
        put(["第 1 至 3 行","第3到4行","第5至6行"],1)
        put(["行1","行2","行999"],1)
        put(["首轮成功","二轮成功","三轮成功"],1)
        x=put(["行1-2","第3至4行","L5-L6"],0)
        self.assertIn("R1",x["tier3_gate"]["review_order"])
        self.cli("finish")
        self.cli("verify")

    def test_appended_snapshot_cannot_recount_same_lines(self):
        self.init(spec(1,"两轮点击"))
        self.put(R1=self.row())
        name=next(iter(self.state()["items"]["R1"]["hashes"]))
        original="evidence/run.log"
        with (self.root/original).open("a") as f:
            f.write("7: heartbeat\n8: selected D\n")
        def submit(at,rc):
            checks=[dict(round=1,file=name,at="L1-L2",result="状态已变"),
                    dict(round=2,file=original,at=at,result="状态已变")]
            self.put(rc=rc,R1=self.row(3,evidence={name:"旧快照",original:"新记录"},tier3=self.claim(checks=checks)))
        submit("行1-2",1)
        submit("第2行",1)
        submit("行8",0)
        self.cli("finish")
        self.cli("verify")

    def test_independent_video_ranges_and_shared_targets(self):
        self.init(spec(1,"两处各两轮",tier3_strategy=dict(types=["组合","重复"],targets=["输入","笔记"])))
        name="evidence/input.mp4"
        (self.root/name).write_bytes(b"fixture only")
        def submit(at,rc):
            checks=[dict(round=i+1,target=target,file=name,at=pos,result="位置已核")
                    for target in ("输入","笔记") for i,pos in enumerate(("1–3 秒",at))]
            self.put(rc=rc,R1=self.row(3,evidence={name:"并排核对"},tier3=self.claim(checks=checks)))
        submit("00:01-00:03",1)
        submit("2s-4s",1)
        submit("00:04-00:07",0)
        self.cli("finish")
        self.cli("verify")

    def test_feedback_consistency_and_stop_replaces_gallery(self):
        self.gate()
        legacy_editions(self.root)
        self.put(R2=self.row(3,tier3=self.claim()))
        self.cli("finish")
        proof=self.base/"proof#2.txt"
        proof.write_text("counterexample")
        self.cli("feedback","--id","R2","--tier","1","--note","实测切换错误","--file",proof)
        self.cli("feedback","--id","R2","--note","补充复现入口")
        for name in ("visual.html","visual.md","review.md"):
            s=(self.frozen/name).read_text()
            for value in ("100.00%","66.67%","实测切换错误","补充复现入口","人工","proof"):
                self.assertIn(value,s,name)
        self.cli("verify")
        self.cli("feedback","--id","R1","--tier",0,"--note","复查确认启动崩溃",rc=2)
        for _ in range(2):
            result=self.cli("status",rc=2)
            self.assertTrue(result["read_first"].endswith("review.md"))
            self.assertFalse(result.get("score"))
            for name in ("review.md","visual.md","visual.html"):
                s=(self.frozen/name).read_text()
                for value in ("停手","复查确认启动崩溃","实测切换错误","原判"):
                    self.assertIn(value,s,name)
                self.assertNotIn("100.00%",s)
                self.assertNotIn("66.67%",s)
            self.cli("gallery")

    def damaged(self,cmd,delete=False):
        self.init(spec(1,"首页"))
        legacy_editions(self.root)
        self.put(R1=self.page())
        if cmd in ("feedback","gallery"):
            self.cli("finish")
        if delete:
            (self.ev/"a.png").unlink()
        else:
            (self.ev/"a.png").write_bytes(png(255))
        if cmd=="expire":
            with patch.object(m,"now",return_value=self.state()["deadline"]):
                result=self.cli("status")
        elif cmd=="stop":
            result=self.cli("stop","--note","停止交本版")
        elif cmd=="gallery":
            self.cli("gallery",rc=1)
            result=self.cli("status")
        else:
            result=self.cli("feedback","--id","R1","--note","已收悉")
        self.assertTrue(result["closed"])
        self.assertTrue(result["gallery_warning"])
        self.assertIn("R1",result["visual"]["review_needed"])
        self.assertNotIn("R1",result["visual"]["images"])
        for name in ("visual.html","visual.md"):
            s=(self.frozen/name).read_text()
            self.assertNotIn(base64.b64encode(png(255)).decode(),s)
            self.assertNotIn("旧图已核黑色",s)
            self.assertNotIn("evidence/a.png)",s)
            self.assertIn("待核",s)
        self.assertEqual(self.state()["items"]["R1"]["hashes"]["evidence/a.png"],m.hashlib.sha256(png(0)).hexdigest())
        self.cli("verify",rc=1)

    def test_recheck_receipt_after_pinning_even_for_a_halt(self):
        self.init(spec(1,"可切页"))
        d=self.ev/"shot-tree"
        d.mkdir()
        name="evidence/shot-tree/layout.json"
        m.write(self.root/name,{"attributes":{"bundleName":"app"},"children":[]})
        m.write(d/"capture.json",dict(serial="dev",pkg="app",tree=name))
        self.put(R1=self.row(3,evidence={name:"已读"},tier3=self.claim()))
        row=self.state()["items"]["R1"]
        saved=next(iter(row["hashes"]))
        self.assertIn("snapshots/",saved)
        self.assertEqual(row["receipts"][saved]["original"],name)
        m.write(d/"capture.json",dict(serial="dev-other",pkg="app",tree=name))
        result=self.cli("finish",rc=1)
        self.assertIn("serial",str(result["errors"]))
        self.assertFalse(result["closed"])

    def test_upgrade_does_not_accept_old_round_counts_or_change_grades(self):
        self.init(spec(1,"两轮切换"))
        self.put(R1=self.row(3))
        s,sp=m.snapshot(self.root)
        for key in ("audit_version","tier3_policy"):
            s.pop(key)
        row=s["items"]["R1"]
        file=next(iter(row["hashes"]))
        old=self.claim(checks=[dict(at="行1",result="打开",file=file),dict(at="行2",result="关闭",file=file)])
        row["tier3"]=old
        m.save(self.root,s,sp)
        self.assertTrue(self.cli("status")["tier3_gate"]["complete"])
        blocked=self.cli("finish",rc=1)
        self.assertFalse(blocked["closed"])
        self.assertIn("round",blocked["upgrade_notes"]["R1"])
        saved=self.state()
        self.assertEqual(saved["deadline"],s["deadline"])
        self.assertEqual(saved["items"]["R1"]["tier"],3)
        self.assertEqual(saved["changes"][-1][1]["tier3"],old)
        self.put(R1=dict(tier3=self.claim(n=2)))
        self.cli("finish")
        self.cli("verify")

    def test_old_sealed_gate_inventory_and_scores_remain_verifiable(self):
        self.init(spec(1,"两轮启动，保留截图",type="hard-gate"))
        self.put(R1=self.row(3))
        s,sp=m.snapshot(self.root)
        for key in ("audit_version","tier3_policy"):
            s.pop(key,None)
        row=s["items"]["R1"]
        file=next(iter(row["hashes"]))
        row["tier3"]=self.claim(checks=[dict(at="行1",result="启动",file=file),dict(at="行2",result="启动",file=file)])
        s.update(closed=True,closed_at=m.now())
        m.write(self.frozen/"state.json",s)
        m.write(self.frozen/"state.sha256",m.sha(self.frozen/"state.json"))
        m.write(self.frozen/"review.md",m.render(self.root,s,sp))
        before={p.name:m.sha(p) for p in self.frozen.iterdir() if p.is_file()}
        self.cli("status")
        self.cli("verify")
        self.assertEqual(before,{p.name:m.sha(p) for p in self.frozen.iterdir() if p.is_file()})

    def test_damaged_supplement_preserves_other_pictures(self):
        self.init(spec(1,"结果"))
        legacy_editions(self.root)
        self.put(R1=self.row(3,tier3=self.claim()))
        (self.ev/"extra.png").write_bytes(png(1))
        (self.ev/"kept.png").write_bytes(png(2))
        self.cli("finish")
        self.cli("gallery","--input","-",batch={"R1":{"evidence/extra.png":"旧题补图","evidence/kept.png":"保留图"}})
        (self.ev/"extra.png").write_bytes(png(3))
        self.cli("gallery",rc=1)
        self.assertIn("R1",self.cli("status")["gallery_warning"])
        for name in ("visual.html","visual.md"):
            body=(self.frozen/name).read_text()
            self.assertIn("保留图",body)
            self.assertIn("待核",body)
            self.assertNotIn("旧题补图",body)
        self.cli("verify")

    def test_published_media_cannot_follow_an_overwrite(self):
        import re
        import progress_view as pv
        self.init(spec(1,"启动录屏",evidence=["关键截图","连续录屏"]))
        legacy_editions(self.root)
        name="evidence/video.mp4"
        (self.root/name).write_bytes(b"first clip")
        row=self.page()
        row["evidence"][name]="播放片段"
        row["tier3"]["checks"][0]["file"]="evidence/a.png"
        row["checked_media"].append(name)
        self.put(R1=row)
        self.cli("finish")
        html=(self.frozen/"visual.html").read_text()
        self.assertIn(base64.b64encode(png(0)).decode(),html)
        media=re.search(r'<video [^>]+src="([^"]+)"',html)[1]
        thumbnail=re.search(r'!\[R1 截图\]\(([^)]+)\)',(self.frozen/"visual.md").read_text())[1]
        (self.root/name).write_bytes(b"changed clip")
        (self.ev/"a.png").write_bytes(png(1))
        self.assertEqual((self.frozen/media).read_bytes(),b"first clip")
        self.assertEqual((self.frozen/thumbnail).read_bytes(),png(0))
        self.cli("gallery",rc=1)
        info=pv.build_state(self.root)
        self.assertIn("R1",info["review"]["visual"]["review_needed"])
        self.assertFalse(info["records"]["test"]["items"]["R1"]["artifacts"])
        self.assertNotIn("<video ",(self.frozen/"visual.html").read_text())

    def test_feedback_without_file_or_tier_does_not_erase_latest_grade(self):
        import progress_view as pv
        self.gate()
        legacy_editions(self.root)
        self.put(R2=self.row(3,tier3=self.claim()))
        self.cli("finish")
        for n in (1,2):
            self.cli("feedback","--id","R2","--tier",n,"--note",f"复核 {n} 档")
        self.cli("feedback","--id","R2","--note","保留异议 <img> & #")
        self.assertEqual(self.cli("verify")["revised_score"],"83.33%")
        for name in ("visual.html","visual.md"):
            s=(self.frozen/name).read_text()
            for text in ("原判 3 档","人工定档 2 档","复核 1 档","保留异议","83.33%"):
                self.assertIn(text,s)
            self.assertNotIn("保留异议 <img>",s)
        self.cli("feedback","--id","R1","--tier",0,"--note","阻断并返场",rc=2)
        result=pv.build_state(self.root)
        self.assertEqual(result["gates"]["hard_gate"]["by_model"]["test"]["R1"],0)
        self.assertIsNone(result["review"]["revised_score"])

    def test_render_failure_replaces_stale_gallery(self):
        import review_gallery as gallery
        self.init(spec(1,"入口"))
        legacy_editions(self.root)
        self.put(R1=self.page())
        self.cli("finish")
        with patch.object(gallery,"card",side_effect=ValueError("invalid caption")):
            result=self.cli("feedback","--id","R1","--tier",2,"--note","修订")
        self.assertIn("gallery_warning",result)
        self.assertEqual(result["read_first"],result["report"])
        for name in ("visual.html","visual.md"):
            s=(self.frozen/name).read_text()
            self.assertIn("图文版待核",s)
            self.assertNotIn("100.00%",s)
        self.cli("gallery")
        self.assertNotIn("gallery_warning",self.cli("status"))
        self.cli("verify")

    def test_expiry_changed_bytes(self):
        self.damaged("expire")

    def test_stop_changed_bytes(self):
        self.damaged("stop")

    def test_feedback_changed_bytes(self):
        self.damaged("feedback")

    def test_republish_missing_original(self):
        self.damaged("gallery",True)


if __name__ == "__main__":
    unittest.main()
