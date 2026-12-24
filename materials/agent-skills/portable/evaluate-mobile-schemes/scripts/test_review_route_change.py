"""An observed route must not silently disappear when the explorer moves on."""
import sys
import unittest
from unittest.mock import patch

import mobile_review as m
import review_workspace as ws
from test_review_verification import Candidate,spec
from test_review_script import Freight


@unittest.skipUnless(sys.platform=="darwin","macOS 受限子进程实验")
class Departure(Candidate,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.init(spec(6,"继续推进"),spec(7,"恢复后数量不变"))
        self.s,self.specs=m.snapshot(self.root)
        self.a=ws.home(self.root)
        contact=self.root.parent/".mobile-contacts"/(self.root.name+".json")
        contact.parent.mkdir()
        m.write(contact,dict(root=str(self.root),threadId="original",assistantSerial="assistant"))
        draft=dict(reader="lead",rubric=self.s["rubric_sha"],items={
              k:[dict(key="fact",tier=2,quote="达标",kind="effect",goal="读回实值"),
                 dict(key="again",tier=3,quote=extra,kind="effect",goal="重复后读回实值")]
              for k,extra in [("R6","继续推进"),("R7","恢复后数量不变")]})
        self.flow("propose",reading=draft)
        self.assist("reading",data=dict(draft,reader="assistant"))
        self.dev=Freight(None)

    def trial(self,rid="R6",*args,rc=0,source="tap('发运')"):
        path=self.a/"route.py"
        path.write_text(source)
        with patch("review_device.Device",self.dev.make):
            return self.assist("explore","adb","--id",rid,"--input",str(path),*args,rc=rc)

    def send(self,op):
        return self.assist("method",data=dict(task="R6",op=op,premise="货运页一箱待发",steps="点发运",
                           success="计数加一",expires="已发运或出现留港提示"))

    def test_unshared_evidence_survives_many_reads_and_a_switch_only_pauses_the_unrelated_mutation(self):
        first=self.trial()
        op=first["attempts"][0]["operation"]
        self.trial("R7",source="print(inspect())")
        result=self.trial("R7",rc=1)
        self.assertEqual(self.dev.count,1)
        self.assertIn(op,result["reason"])
        self.assertIn("method",result["reason"])
        self.assertFalse(self.status()["methods"])
        sent=self.send(op)
        self.trial("R7")
        self.assertEqual(self.dev.count,2)
        self.assertIn(sent["ref"],self.status()["methods"])
        self.assertNotIn("R6",self.status()["verified"])

    def test_a_method_id_cannot_be_acked_as_a_verified_response_without_a_lead_trial(self):
        sent=self.send(self.trial()["attempts"][0]["operation"])
        error=self.flow("ack",ref=sent["ref"],result="verified",rc=1)
        self.assertIn("flow verify",str(error))
        self.assertNotIn("R6",self.status()["verified"])
        self.assertIn("R6",self.status()["open"])

    def test_no_solution_can_be_recorded_once_without_pretending_success_or_creating_a_hint(self):
        first=self.trial()
        op=first["attempts"][0]["operation"]
        self.trial("R7","--unshared",op,"只到入口，还未证实重复后计数",source="tap('发运')")
        self.assertEqual(self.dev.count,2)
        self.assertFalse(self.status()["methods"])
        visit=ws.read(self.root,self.s,"exploration")["unshared"][op]
        self.assertEqual(visit["next"],"R7")
        self.assertIn("还未证实",visit["reason"])
        self.assertIn("R6",self.status()["open"])

    def test_a_stale_opt_out_does_not_erase_later_progress(self):
        one=self.trial()
        two=self.trial()
        stale=one["attempts"][0]["operation"]
        result=self.trial("R7","--unshared",stale,"没有新依据",rc=1)
        self.assertIn(two["attempts"][0]["operation"],str(result))
        self.assertEqual(self.dev.count,2)

    def test_an_urgent_unanswered_request_does_not_wait_for_unrelated_handoff(self):
        self.trial()
        self.flow("request",task="R7",problem="现场即将消失，需要立刻试路",urgency="urgent")
        self.trial("R7")
        self.assertEqual(self.dev.count,2)

    def test_a_failed_action_with_no_state_change_cannot_force_a_handoff(self):
        self.dev.fail=1
        self.trial()
        self.trial("R7")
        self.assertEqual(len(self.dev.actions),2)
