"""Counterexamples must have a separate, current review before closing the third tier."""
import unittest
from unittest.mock import patch

import mobile_review as m
from test_review_flow_tools import Managed, spec


def decision(case, rid):
    detail = case.flow("detail",task=rid)["counter_review"]
    return dict(token=detail["token"], quote=detail["anchor"], check=1,
                verified="已核对正常路径和目标项，点击实际生效",
                conflict="切换后仍停在原项，与要求的切换结果冲突")


@patch("review_technical.RELEASE","3.1.2")  # Old, in-flight self-review protocol.
class Counter(Managed, unittest.TestCase):
    def begin(self):
        self.init(spec(1,"交付完整清单",type="hard-gate"),spec(2,"切换后显示所选项"))
        return self.put(R1=self.row(2,tier3=self.claim("反例")),
                        R2=self.row(2,tier3=self.claim("反例")))

    def test_first_submission_keeps_grade_but_reopens_third_tier(self):
        receipt=self.begin()
        self.assertEqual(receipt["attention"]["counter_pending"],["R1","R2"])
        status=self.cli("status")
        self.assertEqual(status["tier3_gate"]["pending"],["R1","R2"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.assertEqual(self.read().data["grades"]["R2"]["tier"],2)
        self.assertFalse(self.read().answered("R2.3"))
        self.assertEqual(self.read().next()["task"],"R1.3")
        for rid in ("R1","R2"):
            self.put(**{rid:dict(recheck=decision(self,rid))})
        self.assertEqual(self.cli("status")["tier3_gate"]["results"]["反例"],["R1","R2"])
        self.assertTrue(self.cli("finish")["closed"])
        self.cli("verify")

    def test_must_be_separate_bound_and_located(self):
        self.begin()
        good=decision(self,"R2")
        for bad in [dict(good,token=decision(self,"R1")["token"]),dict(good,quote="别的题"),
                    dict(good,check=3),dict(good,verified="未实测"),dict(good,conflict="")]:
            self.put(rc=1,R2=dict(recheck=bad))
        self.put(rc=1,R2=dict(recheck=good,tier3=self.claim("反例")))
        self.put(R2=dict(tier3=self.claim("反例",action="换路径，检查新的作用对象")))
        self.put(rc=1,R2=dict(recheck=good))
        newer=decision(self,"R2")
        chosen=self.flow("detail",task="R2")["counter_review"]["checks"][0]["file"]
        (self.root/chosen).write_text("changed")
        self.put(rc=1,R2=dict(recheck=newer))
        self.assertFalse(self.read().answered("R2.3"))

    def test_can_replace_with_pass_or_valid_blocker_without_confirming(self):
        self.begin()
        old=decision(self,"R1")
        self.put(R1=self.row(3,tier3=self.claim()),R2=dict(tier3=self.claim("受阻",
                 reason="服务端返回不可用，未回到待核状态",next="恢复网络后再切换")))
        self.put(rc=1,R1=dict(recheck=old))
        self.assertEqual(self.read().tasks["R2.3"]["status"],"blocked")
        self.assertTrue(self.cli("finish")["closed"])

    def test_replacing_reviewed_claim_requires_another_review(self):
        self.begin()
        self.put(R1=dict(recheck=decision(self,"R1")))
        self.put(R1=dict(tier3=self.claim("反例",action="另一份结果与原交付清单核对")))
        self.assertEqual(self.read().tasks["R1.3"]["status"],"gap")
        self.assertIn("R1",self.cli("status")["tier3_gate"]["pending"])

    def test_hotswap_before_finish_keeps_live_gate_and_reopens_closed_task(self):
        with patch("counter_review.stage"):
            self.begin()
        self.assertTrue(self.read().answered("R1.3"))
        old,_=m.snapshot(self.root)
        self.cli("finish",rc=1)
        new,specs=m.snapshot(self.root)
        self.assertEqual(m.unmet_gates(new,specs,root=self.root),[])
        for key in ("start","deadline","identity","changes"):
            self.assertEqual(new.get(key),old.get(key))
        for rid,row in old["items"].items():
            self.assertEqual(new["counter_reviews"][rid]["trial"],row["tier3"])
            for k in row.keys()-{"tier3"}:
                self.assertEqual(row[k],new["items"][rid][k])
            self.assertEqual(self.read().tasks[rid+".3"]["status"],"gap")

    def test_timing_proof_retained_and_still_valid_while_pending(self):
        self.init(spec(1,"在响应前先出现反馈，按时间线验证"))
        claim=self.claim("反例")
        claim["checks"][0]["order"]=[1,2,3]
        self.put(R1=self.row(tier3=claim))
        state,specs=m.snapshot(self.root)
        self.assertFalse(m.verify_files(self.root,state,specs))
        self.assertIn("order",state["counter_reviews"]["R1"]["trial"]["checks"][0])
        self.put(R1=dict(recheck=decision(self,"R1")))
        self.assertTrue(self.cli("finish")["closed"])

    def test_clock_still_wins(self):
        self.begin()
        state,_=m.snapshot(self.root)
        with patch.object(m,"now",return_value=state["deadline"]+1):
            out=self.cli("status")
        self.assertTrue(out["closed"])
        self.assertEqual(out["tier3_gate"]["pending"],["R1","R2"])

    def test_observe_is_unchanged(self):
        self.mode="observe"
        self.begin()
        self.assertTrue(self.cli("finish")["closed"])
