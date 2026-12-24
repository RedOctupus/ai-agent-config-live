"""CLI tests use disposable reviews and controlled capture completion."""
from pathlib import Path
import unittest
from unittest.mock import patch

import mobile_review as m
from test_review_segment import Job
from test_tier3_review import spec


class Drafts(Job,unittest.TestCase):
    photo="evidence/photo.png"
    movie="evidence/clip-wait1234/native.mp4"

    def setUp(self):
        super().setUp()
        self.start()
        (self.root/self.photo).write_bytes(b"photo A")
        self.clip=(self.root/self.movie).parent
        self.clip.mkdir()
        self.receipt=dict(status="已发起设备录屏",started=m.now(),seconds=15,device="adb",serial="dev",pkg="app")
        m.write(self.clip/"capture.json",self.receipt)
        self.proposed=self.row(evidence={self.movie:"回放后核实保存",self.photo:"保存前"},
                               checked_media=[self.movie,self.photo])

    def complete(self):
        (self.root/self.movie).write_bytes(b"movie A")
        m.write(self.clip/"capture.json",dict(self.receipt,status="待回看",video=self.movie))

    def test_pending_patch_keeps_other_fields_and_counts_once(self):
        self.cli("draft","--input","-",batch={"R2":self.row()})
        out=self.put(R2={"evidence":{self.movie:"补充回放"},"checked_media":[self.movie]})
        self.assertEqual(out["deferred"],["R2"])
        trace=m.snapshot(self.root)[0]["productivity"][-1]
        self.assertEqual(trace["attempted"],["R2"])
        self.assertFalse(trace["errors"])
        self.complete()
        d=self.cli("draft","--id","R2")["drafts"]["R2"]
        self.assertEqual(d["row"].get("observed"),self.row()["observed"])
        self.assertEqual(set(d["row"]["evidence"]),{"evidence/run.log",self.movie})
        self.assertNotIn("checked_media",d["row"])
        self.cli("confirm","R2="+d["token"],"--viewed")

    def test_stale_token_leaves_sibling_and_never_overwrites_stale_draft(self):
        self.complete()
        drafts=self.cli("draft","--input","-",batch={"R2":self.proposed,"R3":self.row()})["drafts"]
        (self.root/self.photo).write_bytes(b"photo B")
        out=self.cli("confirm","R2="+drafts["R2"]["token"],"R3="+drafts["R3"]["token"],"--viewed",rc=1)
        self.assertEqual(set(out.get("errors",{})),{"R2"})
        self.assertEqual(out["business_judged"],1)
        state,_=m.snapshot(self.root)
        self.assertNotIn("R2",state["items"])
        self.assertEqual(state["items"]["R3"]["tier"],2)
        self.assertEqual(set(state["productivity"][-1]["attempted"]),{"R2","R3"})
        self.assertEqual(state["productivity"][-1]["errors"],["R2"])
        self.assertEqual(out["drafts"]["review"],["R2"])
        self.assertEqual(self.cli("draft","--id","R2")["drafts"]["R2"]["row"],drafts["R2"]["row"])

    def test_one_unusable_patch_keeps_other_draft_and_never_attests(self):
        self.complete()
        out=self.cli("draft","--input","-",batch={"R2":{"unknown":True},"R3":self.proposed},rc=1)
        self.assertEqual(set(out.get("errors",{})),{"R2"})
        draft=out["drafts"]["R3"]
        before=(self.frozen/"state.json").read_bytes()
        result=self.cli("confirm","R3="+draft["token"],rc=1)
        state,_=m.snapshot(self.root)
        self.assertNotIn("R3",state["items"])
        self.assertIn("--viewed",result["blocked"])
        self.assertEqual(before,(self.frozen/"state.json").read_bytes())
        self.assertEqual(self.cli("status")["drafts"]["review"],["R3"])

    def test_duplicate_or_suspect_gate_is_not_a_partial_confirmation(self):
        token=self.cli("draft","--input","-",batch={"R2":self.row()})["drafts"]["R2"]["token"]
        self.cli("confirm","R2="+token,"R2="+token,rc=1)
        self.cli("confirm","R2="+token,"R1="+"f"*24,rc=1)
        self.assertEqual(self.cli("status")["business_judged"],0)
        self.assertEqual(self.cli("confirm","R2="+token)["business_judged"],1)

    def test_waiting_put_preserves_ready_sibling_and_not_attested(self):
        x=self.put(R2=self.proposed,R3=self.row())
        self.assertEqual(x["deferred"],["R2"])
        self.assertEqual(x["drafts"]["waiting"],["R2"])
        self.assertEqual(x["business_judged"],1)
        self.assertNotIn("R2",m.snapshot(self.root)[0]["items"])
        self.assertNotIn("token",self.cli("draft","--id","R2")["drafts"]["R2"])
        self.complete()
        self.assertEqual(self.cli("status")["drafts"]["review"],["R2"])
        draft=self.cli("draft","--id","R2")["drafts"]["R2"]
        self.assertNotIn("checked_media",draft["row"])
        self.assertEqual(draft["view"],[self.movie,self.photo])
        self.assertNotIn("R2",m.snapshot(self.root)[0]["items"])
        self.cli("confirm","R2="+draft["token"],rc=1)
        final=self.cli("confirm","R2="+draft["token"],"--viewed")
        self.assertEqual(final["business_judged"],2)
        self.assertNotIn("drafts",final)
        self.assertEqual(m.snapshot(self.root)[0]["items"]["R2"]["checked_media"],draft["view"])
        self.cli("confirm","R2="+draft["token"],"--viewed",rc=1)

    def test_tokens_bind_selected_bytes_previous_row_and_receipt(self):
        self.complete()
        def token():
            return self.cli("draft","--input","-",batch={"R2":self.proposed})["drafts"]["R2"]["token"]
        first=token()
        (self.root/self.photo).write_bytes(b"photo B")
        self.cli("confirm","R2="+first,"--viewed",rc=1)
        second=token()
        m.write(self.clip/"capture.json",dict(self.receipt,status="待回看",video=self.movie,extra=1))
        self.cli("confirm","R2="+second,"--viewed",rc=1)
        third=token()
        self.put(R2=self.row())
        self.cli("confirm","R2="+third,"--viewed",rc=1)
        self.assertNotIn("checked_media",m.snapshot(self.root)[0]["items"]["R2"])

    def test_old_media_order_and_patch(self):
        self.complete()
        self.put(R2=self.row(evidence={self.movie:"旧录像"},checked_media=[self.movie]))
        row=self.row(evidence={self.photo:"当前状态"},checked_media=[self.photo])
        first=self.cli("draft","--input","-",batch={"R2":row})["drafts"]["R2"]
        self.assertEqual(first["view"],[self.photo,self.movie])
        self.assertEqual(first["retained"],[self.movie])
        second=self.cli("draft","--input","-",batch={"R2":{"why":"确认此刻选中状态"}})["drafts"]["R2"]
        self.assertEqual(second["row"]["observed"],row["observed"])
        self.assertNotEqual(first["token"],second["token"])
        self.cli("confirm","R2="+first["token"],"--viewed",rc=1)
        self.cli("confirm","R2="+second["token"],"--viewed")
        self.assertEqual(m.snapshot(self.root)[0]["items"]["R2"]["checked_media"],second["view"])

    def test_other_device_failed_or_fake_clips_never_deferred(self):
        for change in (dict(serial="other"),dict(status="已停止"),dict(device="window"),dict(started=0)):
            with self.subTest(change=change):
                m.write(self.clip/"capture.json",dict(self.receipt,**change))
                result=self.put(R2=self.proposed,rc=1)
                self.assertNotIn("deferred",result)
                self.assertIn("R2",result["errors"])
                self.assertNotIn("R2",result.get("drafts",{}).get("waiting",[]))

    def test_attach_tier3_and_confirm_media_in_one_request(self):
        self.put(R2=self.row(evidence={self.photo:"当前页面","evidence/run.log":"操作"}))
        proposed=self.claim("反例")
        proposed["checks"][0]["file"]=next(k for k in m.snapshot(self.root)[0]["items"]["R2"]["hashes"]
                                             if k.endswith(".log"))
        row=self.cli("draft","--input","-",batch={"R2":{"tier3":proposed}})["drafts"]["R2"]
        self.assertIn("token",row,row)
        self.cli("confirm","R2="+row["token"],"--viewed")
        item=m.snapshot(self.root)[0]["items"]["R2"]
        self.assertEqual(item["checked_media"],[self.photo])
        self.assertEqual(item["tier3"]["outcome"],"反例")

    def test_explicit_delta_reuses_prior_observation_and_evidence_no_implicit_upgrade(self):
        self.put(R2=self.row())
        self.cli("draft","--extend","--input","-",batch={"R2":{"tier":3}},rc=1)
        self.cli("draft","--extend","--input","-",batch={"R1":{"review":"新发现"}},rc=1)
        row=self.cli("draft","--extend","--input","-",batch={"R2":{
                   "review":"核实对象","evidence":{self.photo:"新增对照"}}})["drafts"]["R2"]
        self.assertIn("token",row,row)
        self.assertEqual(row["row"]["observed"],self.row()["observed"])
        self.assertEqual(len(row["row"]["evidence"]),2)
        self.cli("confirm","R2="+row["token"],"--viewed")
        self.assertEqual(m.snapshot(self.root)[0]["items"]["R2"]["tier"],2)

    def test_preview_multiple_problems_then_fix(self):
        bad=self.row(3,evidence={"workspace/Missing.kt":"源码"},why="",
                     tier3=self.claim(n=1))
        draft=self.cli("draft","--input","-",batch={"R3":bad})["drafts"]["R3"]
        self.assertGreaterEqual(len(draft["problems"]),3)
        self.assertNotIn("token",draft)
        self.assertNotIn("R3",m.snapshot(self.root)[0]["items"])
        better=self.cli("draft","--input","-","--reset",batch={"R3":self.row()})["drafts"]["R3"]
        self.cli("confirm","R3="+better["token"])
        self.assertEqual(m.snapshot(self.root)[0]["items"]["R3"]["tier"],2)

    def test_deferred_and_gate_failure_same_batch(self):
        result=self.put(R2=self.proposed,R1=self.row(0),rc=2)
        self.assertEqual(result["halt"],"R1")
        self.assertNotIn("R2",m.snapshot(self.root)[0]["items"])
        self.cli("draft","--input","-",batch={"R2":self.proposed},rc=1)
