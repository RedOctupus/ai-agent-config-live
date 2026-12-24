"""Short, synthetic decision paths with explicit action outcomes."""
import unittest
from unittest.mock import patch
from test_review_verification import AuditCase
from test_review_script import Freight
import test_review_script as harness
import mobile_review as m

PLAN=dict(difference="中途暂停后结果是否仍相同",step="先在运行中按暂停，确认剩余步数",
          stop="缺运行中暂停就换路",cost_s=25,value=3,sequence=["运行","暂停","发运","继续"])


class Paths(AuditCase,unittest.TestCase):
    def test_prioritises_value_but_never_overrides_a_window(self):
        self.begin()
        self.flow("path",task="R6",**dict(PLAN,cost_s=180))
        self.flow("path",task="R6.3",**PLAN)
        card=self.cli("status")["attention"]
        self.assertEqual(card["task"],"R6.3")
        self.assertIn("中途暂停",str(card["path"]))
        self.flow("scene",task="R6",locks=["text:退出"],window=True,onsite=True,
                  next_step="保住即将消失的入口")
        self.assertEqual(self.cli("status")["attention"]["task"],"R6")

    def test_prevents_scaling_the_wrong_first_example(self):
        self.begin()
        self.dev=Freight(fail=0)
        self.flow("path",task="R6",**PLAN)
        result=harness.Script.invoke(self,"batch('发运',field='id:qty',values=[str(i) for i in range(1,120)],protect=['id:safe'])",rc=1)
        self.assertLessEqual(len(self.dev.actions),1)
        self.assertIn("运行",str(result))
        self.assertIsNone(self.read().data["pending"])

    def test_valid_prefix_can_scale_even_when_over_estimate(self):
        self.begin()
        self.dev=Freight(fail=0)
        self.flow("path",task="R6",**dict(PLAN,sequence=["发运"],repeat="发运",cost_s=1))
        result=harness.Script.invoke(self,"batch('发运',field='id:qty',values=['1','2','3'],protect=['id:safe'])")
        self.assertEqual(result["confirmed"],3)

    def test_time_is_union_with_opaque_remainder(self):
        from review_priorities import attribution
        spans=[("device",1,6),("readback",6,9),("recovery",7,10),("shared",1,4),("validation",10,12)]
        result=attribution([(0,20)],spans)
        self.assertEqual(result["accounted_s"],11)
        self.assertEqual(result["other_s"],9)
        self.assertEqual(result["shared_s"],3)
        self.assertEqual(result["overlap_s"],2)
        self.assertIsNone(attribution([],spans)["accounted_s"])
        self.assertEqual(attribution([(0,4),(3,6)],spans)["elapsed_s"],6)

    def test_budget_advice_needs_stall_and_overrun_never_a_score_penalty(self):
        from review_priorities import guidance
        recent=[dict(status="observed",issued=10,effect="matched",changed=True,target="运行")]
        missed=[dict(status="not_sent",reason="读回失败",target="暂停")]*2
        self.assertFalse(guidance(PLAN,270,2977,recent)["redirect"])
        self.assertFalse(guidance(PLAN,270,45,missed)["redirect"])
        self.assertFalse(guidance(PLAN,270,None,missed)["redirect"])
        self.assertTrue(guidance(PLAN,270,2977,recent+missed)["redirect"])
        self.assertFalse(guidance(PLAN,270,2977,missed+recent)["redirect"])
        self.assertFalse(guidance(PLAN,270,2977,[])["redirect"])

    def test_unmeasured_is_not_reported_as_zero_and_persisted_timer_has_spans(self):
        import review_task_time as timing
        self.begin()
        self.flow("path",task="R6",**PLAN)
        self.assertIsNone(self.cli("status")["attention"]["path"]["time"]["elapsed_s"])
        start=m.now()
        with patch.object(m,"now",return_value=start):
            timing.change(self.root,self.s,self.specs,["R6"],explicit=True)
        with patch.object(m,"now",return_value=start+20):
            timing.change(self.root,self.s,self.specs,explicit=True)
        self.assertEqual(self.cli("status")["attention"]["path"]["time"]["elapsed_s"],20)


class BudgetSignal(AuditCase,unittest.TestCase):
    def test_only_stalled_overrun_needs_an_assistant_interrupt(self):
        from review_flow_support import overdue
        from review_task_time import change
        import review_flow_io as io
        self.begin()
        change(self.root,self.s,self.specs,["R6"],explicit=True)
        at=m.now()+3000
        self.assertFalse(overdue(self.root,self.s,self.specs,at))
        with io.edit(self.root,self.s) as b:
            for n in (1,2):
                b.data["ops"][str(n)]=dict(status="not_sent",epoch=b.epoch,ids=["R6"],at=m.now()+n)
        self.assertIn("R6",overdue(self.root,self.s,self.specs,at))
        with io.edit(self.root,self.s) as b:
            b.data["ops"]["3"]=dict(status="observed",epoch=b.epoch,ids=["R6"],at=m.now()+3,
                                    issued=m.now()+3,effect="matched",changed=True)
        self.assertFalse(overdue(self.root,self.s,self.specs,at))
