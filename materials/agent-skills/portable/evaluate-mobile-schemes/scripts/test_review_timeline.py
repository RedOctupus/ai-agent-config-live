"""Offline action/record joins and negative controls. No screen or device I/O."""
import time
import unittest
from unittest.mock import patch

import mobile_review as m
from review_objections import scope
import review_timeline as timeline
from test_review_segment import Job


class Evidence(Job, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.start()
        self.state,self.specs=m.snapshot(self.root)
        self.clip=self.ev/"clip-initial"
        self.clip.mkdir()
        self.name="evidence/clip-initial/native.mp4"
        self.active=dict(serial="dev",pkg="app",device="adb",ids=["R2"],seconds=10,started=m.now(),
                         status="已发起设备录屏",scope=scope(self.state))
        m.write(self.clip/"capture.json",self.active)

    def ready(self,**changes):
        (self.root/self.name).write_bytes(b"first")
        result=dict(self.active,status="待回看",video=self.name,ended=m.now())
        result.update(changes)
        m.write(self.clip/"capture.json",result)

    def pictures(self):
        result=[]
        for n in ("one","two"):
            d=self.ev/("shot-"+n)
            d.mkdir()
            file=d/"screen.png"
            file.write_bytes(n.encode())
            name=str(file.relative_to(self.root))
            m.write(d/"capture.json",dict(serial="dev",pkg="app",started=m.now(),device="adb",
                    ids=[],status="待核图",image=name,evidence={name:"画面"+n}))
            result.append(name)
        return result

    def gather(self,rid="R2",*args):
        with patch("review_objections.read",side_effect=AssertionError):
            return self.cli("draft","--id",rid,*args)["candidates"]

    def test_anonymous_mark_and_actions_reconnect_without_new_test(self):
        self.assertTrue(self.gather()["items"]["R2"]["pending"])
        self.assertFalse(self.gather("R3")["items"]["R3"]["pending"])
        note=self.cli("mark","已有正文变化","--file","evidence/run.log")
        images=self.pictures()
        act=self.segment(dict(tap=self.pick),clip="evidence/clip-initial/capture.json")
        self.ready()
        view=self.gather()
        paths={v["path"]:k for k,v in view["files"].items()}
        self.assertTrue({act["log"],self.name,*images}<=set(paths))
        self.assertEqual(view["items"]["R2"]["clips"][0]["key"],paths[self.name])
        self.assertIn("已有正文变化",str(view["events"]))
        self.assertNotIn(self.name,str(self.gather("R3")["files"]))
        across=self.gather("R3","--from-id","R2","--marker",note["marker"])
        self.assertIn(self.name,str(across["files"]))
        self.assertIn("evidence/run.log",str(across["files"]))
        self.assertEqual((self.frozen/"state.json").read_bytes(),self.before)
        self.assertEqual(len(self.dev.actions),1)

    def test_pick_then_confirm_and_stale_keys(self):
        self.ready()
        key=self.gather()["items"]["R2"]["picks"][0]
        row=dict(tier=2,observed="保存后收到新提示",why="返回列表",pick={key:"核保存时段"})
        self.cli("draft","--input","-",batch={"R3":row},rc=1)
        data=self.cli("draft","--input","-",batch={"R2":row})["drafts"]["R2"]
        self.assertEqual(data["view"],[self.name])
        self.assertEqual(data["row"]["evidence"],{self.name:"核保存时段"})
        (self.root/self.name).write_bytes(b"modified")
        self.cli("draft","--input","-",batch={"R2":row},rc=1)
        self.cli("confirm","R2="+data["token"],"--viewed",rc=1)
        self.assertEqual((self.frozen/"state.json").read_bytes(),self.before)

    def test_proof_types_choose_original_values_and_order_without_counting_a_result(self):
        rules=dict(items=dict(R2=dict(quote="再拖同一卡",proof=["顺序","对象","原值","对照","结果"])))
        import review_guidance as g
        g.write(g.location(self.rub,self.state["rubric_sha"]),g.envelope(self.state["rubric_sha"],rules|{"groups":[]}))
        self.segment(dict(tap=self.pick),clip="evidence/clip-initial/capture.json")
        self.cli("mark","核原值","--file","evidence/run.log")
        self.ready()
        view=self.gather()
        row=view["items"]["R2"]
        paths=[view["files"][k]["path"] for k in row["picks"]]
        self.assertEqual(paths[0],self.name)
        self.assertTrue(paths[1].endswith("step002.xml"))
        self.assertTrue(paths[2].endswith("step001.xml"))
        self.assertIn("evidence/run.log",[v["path"] for v in view["files"].values()])
        self.assertEqual(set(row["picks"]),set(row["purpose"]))
        self.cli("draft","--id","R2","--marker","notfound",rc=1)
        self.assertNotIn("R2",m.snapshot(self.root)[0]["items"])

    def test_invalid_scope_receipt_and_unsafe_mark(self):
        self.ready(scope="other")
        self.assertNotIn(self.name,str(self.gather()))
        self.cli("mark","坏路径","--file","evidence/../review/state.json",rc=1)
        self.cli("mark","非本表","--id","R90",rc=1)
        self.cli("mark","\n",rc=1)
        self.cli("record","adb","--id","R90",rc=1)
        self.cli("frames",self.name,rc=1)
        self.assertEqual(len(self.dev.actions),0)

    def test_candidates_use_explicit_video_clock_or_warn(self):
        info=dict(started=100,seconds=30,ended=130)
        at=[dict(at=105,end=106,ref="A"),dict(at=130.1,ref="B")]
        good=timeline.timing(info,at,dict(duration=30.1))
        self.assertEqual(good["outside"],["B"])
        self.assertEqual(good["candidate_s"],[["A",4.5,6.65]])
        for preview in (None,dict(duration=15),dict(duration=30,sparse=True)):
            self.assertEqual(timeline.timing(info,at,preview)["candidate_s"],[])
        self.assertFalse(timeline.timing(self.active,at,dict(duration=10))["candidate_s"])

    def test_late_mark_not_misreported_as_covered(self):
        self.ready()
        self.cli("mark","撤销","--id","R2")
        snapshot=self.gather()
        self.assertTrue(snapshot["items"]["R2"]["clips"][0]["outside"])
        self.assertNotIn("checked_media",snapshot)

    def test_pending_receipt_goes_bad_no_confirm(self):
        row=self.row(evidence={self.name:"候选连续操作"})
        self.put(R2=row)
        self.ready(status="采集失败")
        view=self.cli("draft","--id","R2")["drafts"]["R2"]
        self.assertTrue(view["problems"])
        self.assertNotIn("token",view)

    def test_non_media_confirm_is_per_rubric_and_atomic(self):
        x=self.cli("draft","--input","-",batch={"R2":self.row(),"R3":self.row()})["drafts"]
        keys=[k+"="+v["token"] for k,v in x.items()]
        self.cli("confirm",keys[0],keys[1]+"bad",rc=1)
        self.assertEqual(set(m.snapshot(self.root)[0]["items"]),{"R1"})
        self.cli("confirm",*keys)
        self.assertEqual(set(m.snapshot(self.root)[0]["items"]),{"R1","R2","R3"})

    def test_gate_failure_in_draft_never_deferred(self):
        out=self.cli("draft","--input","-",batch={"R1":self.row(1),"R2":self.row()},rc=2)
        self.assertEqual(out["halt"],"R1")
        self.assertEqual(set(m.snapshot(self.root)[0]["items"]),{"R1"})

    def test_on_expiry_no_promotion_of_staged_material(self):
        self.cli("draft","--input","-",batch={"R2":self.row()})
        with patch.object(m,"now",return_value=self.state["deadline"]+2):
            out=self.cli("status")
            self.assertTrue(out["closed"])
            self.assertEqual(out["business_judged"],0)
            self.assertNotIn("token",self.cli("draft","--id","R2")["drafts"]["R2"])
            self.cli("mark","已过期",rc=1)
