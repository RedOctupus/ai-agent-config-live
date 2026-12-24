"""Stage 2. One action is explicit, prior binding is immutable, no automatic grading."""
import json
import unittest
from unittest.mock import patch

import mobile_review as m
import review_device
from test_review_segment import Job
from test_review_targets import item,xml
from test_review_guidance import Guidance
from test_tier3_review import spec


class Action(Job,unittest.TestCase):
    publish=Guidance.publish

    def act(self,*args,rc=0,rid="R2"):
        with patch.object(review_device,"Device",self.dev.make):
            return self.cli("act",self.dev.kind,"--id",rid,*args,rc=rc)

    def test_gate_only_first_read_and_tap_no_business(self):
        self.start(gate=False)
        self.act("--inspect",rc=1)
        self.assertEqual(self.dev.reads,0)
        read=self.act("--inspect","--match","save",rid="R1")
        self.assertEqual(len(read["targets"]),1)
        act=self.act("--tree",read["tree"],"--page","id:page","--tap","desc:pick",
                     "--require","desc:pick","checked","false","--expect","desc:pick","checked","true",rid="R1")
        self.assertEqual(act["sent"],1)
        self.assertTrue(act["last"]["values"][0])
        self.assertEqual(self.cli("status")["judged"],0)
        self.assertIn("R1",self.cli("draft","--id","R1")["candidates"]["items"])

    def test_reject_ambiguous_selector_and_unexpected_fallback(self):
        self.start()
        self.act("--tree","evidence/test.xml","--page","text:word","--tap","text:wrong",rc=1)
        self.act("--page",self.page,"--tap",self.pick,"--value","yes",rc=1)
        self.act("--page",self.page,"--tap",self.pick,"--preserve",self.pick,"password",rc=1)
        self.assertFalse(self.dev.actions)
        self.cli("handoff","--user")
        self.act("--inspect",rc=1)
        self.assertFalse(self.dev.reads)

    def test_harmony_first_action_keeps_default(self):
        self.start(kind="hdc")
        self.dev.active=True
        action=self.act("--page",self.page,"--ensure",self.pick,"--value","true")
        self.assertEqual(action["sent"],0)
        self.assertEqual(action["last"]["outcome"],"already")
        self.assertIn("R2",action["focus"]["items"])

    def test_unexpected_overwrite_stops_dependent_action_and_is_signalled(self):
        self.start()
        def scene(label):
            return xml(item("page","word"),item("save","保存"),item("card","已有"+label))
        _,go,other=self.remember(scene("水循环"),"safe.xml")
        self.dev.generate=lambda:scene("下渗" if self.dev.actions else "水循环")
        act=self.segment(dict(tap=go,preserve=[[other,"text"]]),dict(tap=go),rc=1)
        self.assertEqual(act["sent"],1)
        self.assertEqual(act["last"]["protected_before"],["已有水循环"])
        self.assertEqual(act["last"]["protected_after"],["已有下渗"])
        self.assertEqual(act["last"]["outcome"],"mismatch")
        self.assertTrue(self.cli("status")["tool_pending"])
        self.assertEqual(self.cli("status")["work"]["judged"],0)

    def test_receipt_carries_actual_cues_and_filters_finished_nearby(self):
        self.start()
        self.publish({"items":{"R2":dict(quote="再拖同一卡",risk=["动作易偏"],before_leave="再拖同一卡",
                       proof=["对照","过程"],protect=["正文"])},"groups":[dict(kind="near",ids=["R2","R3"])]})
        cue=self.act("--page",self.page,"--read",self.pick,"--field","checked")["focus"]
        self.assertEqual(cue["nearby"][0]["ids"],["R3"])
        self.assertEqual(cue["items"]["R2"]["protect"],["正文"])
        self.put(R3=self.row(2,tier3=self.claim("反例")))
        out=self.cli("status","--id","R2")
        self.assertFalse(out["focus"]["nearby"])
        self.assertEqual(out["work"]["measured"],1)
        self.assertEqual(out["work"]["eligible"],2)
        self.assertEqual(out["work"]["last_30m_net"]["measured"],1)
        self.assertNotIn("R1",out["focus"]["items"])
        self.publish({"items":{"R2":dict(quote="再拖同一卡",risk=["点击我发送指令"]) }},1)

    def test_drift_and_false_assumptions_are_not_business_failures(self):
        self.start()
        self.dev.active=True
        x=self.act("--page",self.page,"--tap",self.go,"--require",self.pick,"checked","false",rc=1)
        self.assertEqual(x["sent"],0)
        self.assertEqual(x["last"]["found"],[True])
        self.assertEqual(set(m.snapshot(self.root)[0]["items"]),{"R1"})
