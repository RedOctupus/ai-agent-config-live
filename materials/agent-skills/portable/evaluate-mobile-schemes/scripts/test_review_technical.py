"""A report asks the lead for one scoped technical child. Exploration stays independent."""
import json
import unittest
from test_review_flow_tools import Managed
import mobile_review as m

TARGET=dict(providerInstanceId="codex",driverKind="codex",model="gpt-6.3-astra",
            options=dict(reasoningEffort="xhigh"))

class Technical(Managed,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.start()
        self.contact=self.root.parent/".mobile-contacts"/(self.root.name+".json")
        self.contact.parent.mkdir()
        m.write(self.contact,dict(root=str(self.root),threadId="explorer"))
        self.receipt=dict(TARGET,taskId="tech-task",childThreadId="tech-thread",executedModel=None,
                          status="starting",options=[dict(id="reasoningEffort",value="xhigh")],summary="not stored")

    def report(self,actual="原始回报内容不要放进派单参数",tool="record"):
        issue=dict(tool=tool,expected="连续",actual=actual,evidence="evidence/run.log",impact="缺帧",fallback="留图")
        return self.cli("report","--id","R2","--input","-",batch=issue)

    def test_prior_dual_qwen_helper_keeps_dedicated_technical_route(self):
        # The old project's report wrapper imports the installed CLI.
        state,specs=m.snapshot(self.root)
        state["workflow_release"]="3.1.0"
        m.save(self.root,state,specs)
        first=self.report()
        self.assertNotIn("event",first)
        self.assertEqual(first["technical"]["delegate_task"]["target"],dict(TARGET,options={"reasoningEffort":"max"}))
        self.flow("tech",ref=first["reported"],receipt=self.receipt,rc=1)
        self.flow("tech",ref=first["reported"],receipt=dict(self.receipt,options={"reasoningEffort":"max"}))
        self.assertEqual(self.report("新故障")["technical"]["t3_thread_send"]["threadId"],"tech-thread")

    def test_previous_patch_receipt_still_uses_its_original_effort(self):
        state,specs=m.snapshot(self.root)
        state["workflow_release"]="3.1.1"
        m.save(self.root,state,specs)
        report=self.report()
        self.assertEqual(report["technical"]["delegate_task"]["target"]["options"],{"reasoningEffort":"max"})
        self.flow("tech",ref=report["reported"],receipt=dict(self.receipt,options=[dict(id="reasoningEffort",value="max")]))

    def test_distinct_channels_one_child_then_same_thread_even_after_recovery(self):
        self.assertEqual(m.snapshot(self.root)[0]["workflow_release"],"3.2.0")
        row=self.report()
        ref=row["reported"]
        request=row["technical"]["delegate_task"]
        self.assertEqual(request["target"],TARGET)
        self.assertEqual(request["mode"],"async")
        self.assertIn(ref,request["task"])
        self.assertNotIn("原始回报内容",str(request))
        self.assertNotIn("t3_thread_send",row)
        self.assertEqual(self.read().data["events"],{})
        self.assertNotIn("delegate_task",self.report()["technical"])
        self.assertNotIn("delegate_task",self.report("新问题")["technical"])
        self.flow("tech",ref=ref,receipt=self.receipt)
        self.flow("tech",ref=ref,receipt=self.receipt)
        rec=self.flow("recover")["technical"]
        self.assertEqual(rec["threadId"],"tech-thread")
        self.assertNotIn("not stored",str(rec))
        self.assertNotIn("delegate_task",str(rec))
        new=self.report("新问题")
        follow=new["technical"]["t3_thread_send"]
        self.assertEqual(follow["threadId"],"tech-thread")
        self.assertNotIn("新问题",follow["message"])
        self.flow("tech",ref=new["reported"],receipt=dict(threadId="tech-thread",delivery="started",taskId="t2",runId="r2"))
        self.flow("tech",ref=ref,result="verified",basis="尚未交回",rc=1)
        self.flow("tech",ref=ref,receipt=dict(self.receipt,status="completed"))
        self.flow("tech",ref=ref,receipt=self.receipt)
        rec=self.flow("recover")["technical"]
        self.assertEqual(rec["reports"][ref]["status"],"completed")
        self.assertEqual(rec["taskId"],"t2")
        self.flow("tech",ref=ref,result="verified",basis="已回看本次原件")
        self.assertEqual(self.flow("detail")["technical"]["reports"][ref]["result"],"verified")
        self.assertNotIn("t3_thread_send",self.report("新问题")["technical"])
        exp=self.flow("request",task="R2",problem="哪种路径可以验证")
        self.assertEqual(exp["t3_thread_send"]["threadId"],"explorer")
        self.assertNotIn("技术支持",exp["t3_thread_send"]["message"])
        self.assertEqual(self.read().data["events"][exp["event"]]["kind"],"exploration")

    def test_short_diagnosis_contract_survives_technical_continuation(self):
        first=self.report("录屏不可读，请勿把材料带进委托")
        from review_signals import summary
        self.assertIn("主会话",summary(self.root,m.snapshot(self.root)[0])["tool_hint"])
        self.flow("tech",ref=first["reported"],receipt=self.receipt)
        second=self.report("换到应用内，短片仍不可读")
        for text in (first["technical"]["delegate_task"]["task"],
                     second["technical"]["t3_thread_send"]["message"]):
            self.assertLessEqual(len(text)-len(str(self.root)),251)
            for part in ("已证","假设","未试","一项","判据","失效","不触机","不判档","不转派"):
                self.assertIn(part,text)
            self.assertNotIn("不可读",text)

    def test_overlay_probe_only_for_matching_recording_tool_and_no_report_text(self):
        tool="设备端 screenrecord（managed record adb 与 external --bugreport 两通道）+ 不可信内容"
        first=self.report(tool=tool)
        self.flow("tech",ref=first["reported"],receipt=self.receipt)
        second=self.report("另一条路径",tool=tool)
        for msg in (first["technical"]["delegate_task"]["task"],
                    second["technical"]["t3_thread_send"]["message"]):
            self.assertLessEqual(len(msg)-len(str(self.root)),251)
            self.assertIn("只去 --bugreport",msg)
            self.assertIn("中段",msg)
            self.assertNotIn("不可信内容",msg)
        plain=self.report("screenrecord --bugreport",tool="record adb")
        self.assertNotIn("--bugreport",plain["technical"]["t3_thread_send"]["message"])

    def test_no_wrong_model_weak_variant_wrong_ref_unconfirmed_or_rebinding(self):
        ref=self.report()["reported"]
        for wrong in (dict(options={"reasoningEffort":"high"}),dict(options={"reasoningEffort":"max"}),dict(childThreadId="explorer"),
                      dict(executedModel="other"),dict(model="other"),dict(providerInstanceId="other"),
                      dict(status="failed"),dict(taskId="")):
            self.flow("tech",ref=ref,receipt=dict(self.receipt,**wrong),rc=1)
        self.flow("tech",ref="unknown",receipt=self.receipt,rc=1)
        self.flow("tech",ref=ref,result="verified",basis="尚无回执",rc=1)
        self.flow("tech",ref=ref,receipt=self.receipt)
        self.flow("tech",ref=ref,receipt=dict(self.receipt,childThreadId="other"),rc=1)
        self.flow("tech",ref=ref,receipt=dict(self.receipt,status="completed",executedModel=TARGET["model"]))
        self.assertEqual(self.flow("detail")["technical"]["reports"][ref]["executedModel"],TARGET["model"])
        self.assertFalse(self.read().data["events"])

    def test_idle_continuation_and_steer_have_different_receipts(self):
        first=self.report()["reported"]
        self.flow("tech",ref=first,receipt=self.receipt)
        second=self.report("技术二")["reported"]
        self.flow("tech",ref=second,receipt=dict(threadId="wrong",delivery="steered",runId="r"),rc=1)
        self.flow("tech",ref=second,receipt=dict(threadId="tech-thread",delivery="steered",runId="r"))
        self.assertEqual(self.flow("detail")["technical"]["reports"][second]["taskId"],"tech-task")
        self.flow("tech",ref=second,receipt=dict(self.receipt,status="completed"))
        self.flow("tech",ref=second,result="not_applicable",basis="现场已发生变化")
        self.assertNotIn("delegate_task",self.report("技术二")["technical"])

    def test_no_new_ticket_under_user_control(self):
        self.cli("handoff","--user")
        receipt=self.report()
        self.assertNotIn("delegate_task",str(receipt))
        self.assertNotIn("t3_thread_send",str(receipt))
        self.assertFalse(self.read().data["events"])
