"""A local result is a lead to verify. A failed probe is not a global outage."""
import shutil
import unittest
from unittest.mock import patch

import mobile_review as m
import review_support as support
import review_workspace as book
from review_attention import check_finish
from test_review_flow_tools import Managed
from test_tier3_review import spec


class Handoff(Managed, unittest.TestCase):
    def setUp(self):
        super().setUp()
        # Preserve the old block-premise contract on cases opened before independent review.
        with patch("review_technical.RELEASE","3.1.2"):
            self.init(spec(1,"核启动",type="hard-gate"),spec(14,"翻面"),spec(10,"反馈后去下一张"),spec(25,"切换"))
        self.put(R1=self.row(3,tier3=self.claim()))
        contact=self.root.parent/".mobile-contacts"/(self.root.name+".json")
        contact.parent.mkdir()
        m.write(contact,dict(root=str(self.root),threadId="aid"))
        self.sample=book.home(self.root)/"samples/next.xml"
        self.sample.parent.mkdir(parents=True)
        self.sample.write_text("复习 2/2")
        self.probe="evidence/run.log"

    def aid(self,*args):
        return support.invoke(support.parser().parse_args(["--root",str(self.root),*args]))

    def alert(self):
        return self.aid("alert","--id","R10","--level","yellow","--file","samples/next.xml",
                        "--at","2/2","--gap","另一安装件，先备两张","--next","第一张点良好，确认第二张题面")

    def test_alert_arrives_on_actual_question_and_never_as_proof(self):
        before=self.frozen/"state.sha256"
        token=before.read_text()
        ref=self.alert()["ref"]
        self.assertNotIn("第二张",str(self.cli("task","--id","R14","--brief")))
        result=self.cli("task","--id","R10","--brief")
        self.assertEqual(result["support"]["notes"][0]["ref"],ref)
        # The scheduler can still prefer R14. Show the method for the actual switch.
        notes=result["attention"]["notices"]
        self.assertLessEqual(len(notes),3)
        line=next((n for n in notes if "第一张点良好" in n),"")
        for term in ("R10","先备两张","确认第二张题面","本机"):
            self.assertIn(term,line)
        self.assertEqual(before.read_text(),token)
        self.assertFalse(self.read().data["facts"])
        self.assertNotIn("第一张点良好",str(self.cli("task","--id","R25","--brief")))
        self.sample.write_text("不再是同一份样本")
        changed=self.cli("task","--id","R10","--brief")
        self.assertNotIn("第一张点良好",str(changed))
        self.assertIn("助手样本",changed.get("support_warning",""))

    def test_lost_sample_does_not_silence_a_red_warning(self):
        ref=self.aid("alert","--id","R10","--level","red","--file","samples/next.xml",
                     "--at","页面 2","--gap","下次提交会清空","--next","先保护原对象")["ref"]
        self.sample.unlink()
        result=self.cli("task","--id","R14","--brief")
        self.assertIn(ref,str(result.get("support")))
        self.assertIn("助手样本",result.get("support_warning",""))
        self.assertNotIn("助手试路",str(result["attention"]))

    def test_accept_and_continuation_nudge_without_a_second_message(self):
        request=self.flow("request",task="R14",problem="如何复验")
        message=request["t3_thread_send"]["message"]
        self.assertIn("成功标志",message)
        self.assertLessEqual(len(message)-len(str(self.root)),235)
        ref=request["event"]
        self.aid("wait","--thread","aid","--seconds","0")
        receipt=self.aid("accept","--thread","aid","--ref",ref)
        self.assertIn("alert",receipt["hint"])
        self.assertIn("成功标志",receipt["hint"])
        self.assertNotIn("t3_thread_send",receipt)
        self.assertLessEqual(len(receipt["hint"]),85)

    def test_normal_advice_on_subgoal_reaches_parent_with_its_limit(self):
        from review_flow_support import Queue
        self.flow("plan",tasks={"R10.3":{"ids":["R14","R10"]}})
        ref=self.flow("request",task="R10.3",problem="需要下一张卡",urgency="normal")["event"]
        q=Queue(self.root,*m.snapshot(self.root))
        self.assertEqual(q.receive("aid")["ref"],ref)
        q.accept("aid",ref)
        q.reply("aid",ref,"advice","先备两张，首张良好后核第二题",basis="异件演示",expires="只剩一张")
        other=self.cli("task","--id","R14","--brief")["attention"]
        self.assertNotIn("首张",str(other))
        card=self.cli("task","--id","R10","--brief")["attention"]
        self.assertIn(ref,card.get("advice",[]))
        self.assertIn("只剩一张",str(card["notices"]))
        self.flow("ack",ref=ref,result="seen")
        self.assertNotIn("首张",str(self.cli("task","--id","R10","--brief")["attention"]))

    def test_shared_capture_cannot_alias_the_owner_of_a_blocker(self):
        self.flow("plan",tasks={"R10.3":{"ids":["R14","R10"]}})
        self.flow("block",task="R14.3",evidence=[self.probe],reason="缺翻面过程")
        self.flow("block",task="R10.3",evidence=[self.probe],reason="缺进入下一题过程")
        self.assertIn("R14.3",check_finish(self.root,m.snapshot(self.root)[0]).get("R10.3",""))

    def test_method_visible_when_only_blocked_questions_remain(self):
        trial=self.claim("受阻",reason="没出现第二题",next="准备两题再看")
        self.put(R14=self.row(3,tier3=self.claim()),R10=self.row(tier3=trial),R25=self.row(3,tier3=self.claim()))
        self.alert()
        card=self.cli("task","--id","R10","--brief")["attention"]
        self.assertIn("确认第二张题面",str(card["notices"]))

    def test_reuse_is_scoped_by_actual_material_not_file_names_or_order(self):
        evidence=[self.probe,"evidence/other.log"]
        (self.ev/"other.log").write_text("独立故障诊断")
        shutil.copyfile(self.ev/"other.log",self.ev/"renamed.log")
        self.flow("block",task="R25.3",evidence=evidence,reason="缩小尺寸后画面错位")
        self.flow("block",task="R25",evidence=evidence,reason="同题同一次")
        self.assertNotIn("R25",check_finish(self.root,m.snapshot(self.root)[0]))
        result=self.flow("block",task="R14.3",evidence=["evidence/renamed.log",self.probe],reason="本机全坏")
        self.assertIn("R25",str(result["attention"]["notices"]))
        self.assertIn("premise",check_finish(self.root,m.snapshot(self.root)[0])["R14.3"])
        self.flow("block",task="R14.3",premise="本题仍用同一窗口和尺寸，核对到相同故障")
        self.assertNotIn("R14.3",check_finish(self.root,m.snapshot(self.root)[0]))
        self.assertIn("同一窗口",self.flow("recover")["gaps"]["R14.3"]["blocker"]["premise"])
        self.flow("invalidate",reason="restart")
        self.assertIn("R14.3",check_finish(self.root,m.snapshot(self.root)[0]))
        self.flow("restore",task="R14.3",changed="回到原生尺寸",evidence=[self.probe])
        self.assertEqual(self.read().tasks["R14.3"]["status"],"preparing")
        self.assertFalse(self.read().data["pending"])

    def test_new_material_no_extra_prompt_and_changes_are_local(self):
        for key,body in (("R25.3","原生画面变黑"),("R10.3","切换后编码中止")):
            name="evidence/"+key+".log"
            (self.root/name).write_text(body)
            self.flow("block",task=key,evidence=[name],reason="采集异常")
            self.assertNotIn(key,check_finish(self.root,m.snapshot(self.root)[0]))
        self.assertEqual(self.read().tasks["R14.3"]["status"],"pending")

    def test_verified_scope_cannot_survive_replaced_material(self):
        name="evidence/short.log"
        (self.root/name).write_text("尺寸和参数甲")
        for key in ("R25.3","R10.3"):
            self.flow("block",task=key,evidence=[name],reason="应用内切换未录到")
        self.flow("block",task="R10.3",premise="同一组参数")
        (self.root/name).write_text("参数乙")
        self.flow("block",task="R10.3",premise="还是相同参数",rc=1)
        self.assertIn("原件",check_finish(self.root,m.snapshot(self.root)[0]).get("R10.3",""))

    def test_takeover_and_expiry_override_pending_scope_checks(self):
        trial=self.claim("受阻",reason="同一路径没录到中段",next="改尺寸后短录")
        self.put(R14=self.row(tier3=trial),R10=self.row(tier3=trial),R25=self.row(3,tier3=self.claim()))
        state,specs=m.snapshot(self.root)
        self.assertIn("R10.3",check_finish(self.root,state))
        self.cli("handoff","--user")
        card=self.flow("next")["attention"]
        self.assertIsNone(card["task"])
        self.assertNotIn("premise",str(card["notices"]))
        with patch.object(m,"now",return_value=state["deadline"]+1):
            self.assertTrue(m.expire(self.root,state,specs))
            current=m.snapshot(self.root)[0]
            self.assertTrue(current["closed"] and current["expired"])
            self.assertEqual(current["items"]["R10"]["tier"],2)

    def test_same_blocked_grades_save_but_early_finish_needs_current_basis(self):
        trial=self.claim("受阻",reason="同一设备上录屏连续黑场",next="恢复后试一段同路径录像")
        self.put(R14=self.row(tier3=trial),R10=self.row(tier3=trial),R25=self.row(3,tier3=self.claim()))
        state=m.snapshot(self.root)[0]
        self.assertEqual(state["items"]["R10"]["tier"],2)
        self.assertEqual(self.cli("finish",rc=1)["errors"].keys(),{"R10.3"})
        self.flow("block",task="R10.3",premise="同一次切换覆盖两题，已核日志这段")
        self.assertTrue(self.cli("finish")["closed"])


class Observer(Managed, unittest.TestCase):
    mode="observe"

    def test_observation_warns_but_does_not_block_early_handoff(self):
        self.init(spec(10,"下一卡"),spec(14,"翻面"))
        trial=self.claim("受阻",reason="同一段回放不可读",next="在新前提下短录")
        result=self.put(R10=self.row(tier3=trial),R14=self.row(tier3=trial))
        self.assertIn("premise",str(result["attention"]["notices"]))
        self.assertTrue(self.cli("finish")["closed"])


if __name__=="__main__":
    unittest.main()
