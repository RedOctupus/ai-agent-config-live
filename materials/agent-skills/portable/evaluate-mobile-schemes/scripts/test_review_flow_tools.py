"""Real review CLI with disposable roots. The bridge is stubbed except in the device pilot."""
from contextlib import redirect_stderr
from io import StringIO
from unittest.mock import patch
import json
import os
import sys
import unittest

import mobile_review as m
import review_device as device
from test_review_segment import Job, Double
from test_tier3_review import spec


class Managed(Job):
    mode="enforce"
    def init(self,*rows):
        return Job.init(self,*(dict(row,rubric="核对"+row["id"]) for row in rows))

    def cli(self,*args,**kwargs):
        if args[0]=="init":
            args=(*args,"--flow",self.mode)
            with patch("review_session.launch_timer",return_value="isolated"):
                return Job.cli(self,*args,**kwargs)
        return Job.cli(self,*args,**kwargs)

    def flow(self,verb="next",rc=0,**data):
        return self.cli("flow",verb,"--input","-",batch=data,rc=rc)

    def accept_counter(self,rid):
        from test_review_counter import decision
        self.put(**{rid:dict(recheck=decision(self,rid))})

    def read(self):
        from review_flow_io import load
        return load(self.root,m.snapshot(self.root)[0])

    def act(self,*args,rc=0,rid="R2"):
        with patch.object(device,"Device",self.dev.make):
            return self.cli("act",self.dev.kind,"--id",rid,*args,rc=rc)


class Actions(Managed,unittest.TestCase):
    def test_sop_role_estimates_agree_without_a_legacy_budget(self):
        from test_review_guidance import Guidance
        self.start()
        assignment=Guidance.publish(self,{"estimate_min":{"R2":0.5}})["task_time"]
        self.assertNotIn("reserve_s",assignment)
        actual=self.cli("task")["task_time"]["items"]
        for rid,row in assignment["items"].items():
            self.assertEqual(row["estimate_s"],actual[rid]["estimate_s"])
            self.assertEqual(row["limit_s"],row["estimate_s"])
        self.assertEqual(actual["R2"]["estimate_s"],30)

    def test_sop_repeat_without_a_sample_does_not_suggest_a_forbidden_template(self):
        self.start()
        out=self.cli("repeat","--id","R2",rc=1)
        self.assertNotIn("--blank",str(out))
        self.assertIn("首例",str(out))
        self.assertEqual(self.dev.actions,[])

    def test_sop_observer_and_enforced_roles_give_the_same_first_step(self):
        self.mode="observe"
        self.start()
        with patch.dict(os.environ,MOBILE_REVIEW_FULL="1"):
            row=self.cli("task","--id","R2","--device","adb")
        self.assertNotIn("--blank",str(row))
        self.assertNotIn("batch_template",row)
        self.assertIn("首例",str(row))

    def test_A03_A18_autowatch_ordinary_and_composite_keep_window(self):
        self.start()
        self.flow("watch",task="R2.3",when=[{"field":"id","equals":"page","min":1}],
                  locks=["id:go"],next_step="先核选择",window=True)
        # No separate query between ship and tap. Even a discarded receipt leaves a trace.
        x=self.act("--page",self.page,"--tap",self.go,rc=1)
        self.assertEqual(self.dev.actions,[])
        self.assertIn("先核选择",str(x["attention"]))
        self.assertTrue(self.read().data["notices"])
        receipt=self.cli("task","--brief","--id","R2")
        self.assertEqual(receipt["attention"]["task"],"R2.3")
        self.assertLessEqual(len(receipt["attention"]["notices"]),3)
        y=self.segment(dict(tap=self.pick),dict(tap=self.go),dict(tap=self.pick),rc=1)
        self.assertEqual(len(self.dev.actions),1)
        self.assertEqual(y["sent"],1)
        self.assertEqual(self.read().next()["task"],"R2.3")
        self.assertEqual(self.read().data["pending"],None)

    def test_A06_crash_after_submit_no_auto_replay_or_old_permission(self):
        self.start()
        from review_flow_io import Operation
        state,specs=m.snapshot(self.root)
        op=Operation(self.root,state,specs)
        ref=op.prepare("R2","tap",["id:go"],"evidence/test.xml")
        op.sending(ref)
        with self.assertRaises(ValueError):
            op.sending(ref)
        self.assertIsNotNone(self.flow("recover")["attention"]["unconfirmed"])
        self.act("--page",self.page,"--tap",self.go,rc=1)
        self.assertFalse(self.dev.actions)
        with self.assertRaises(ValueError):
            op.resolve(ref,"evidence/test.xml","已核实")
        got=self.act("--inspect")
        self.flow("resolve",op=ref,after=got["tree"],result="confirmed",basis="已核对本次对象未变化")
        self.assertFalse(self.read().data["pending"])
        self.act("--page",self.page,"--tap",self.go)
        self.assertEqual(len(self.dev.actions),1)
        with self.assertRaises(ValueError):
            op.sending(ref)

    def test_A06_lost_readback_is_uncertain(self):
        self.start()
        def die():
            self.dev.generate=lambda:"not a tree"
        self.dev.on_send=die
        x=self.act("--page",self.page,"--tap",self.pick,rc=1)
        self.assertTrue(x["attention"]["unconfirmed"])
        self.assertEqual(len(self.dev.actions),1)
        self.assertTrue(self.read().data["pending"])

    def test_A18_shadow_would_block_and_no_policy_fallback_for_corruption(self):
        self.mode="observe"
        self.start()
        self.flow("scene",task="R2.3",locks=["id:go"],window=True)
        x=self.act("--page",self.page,"--tap",self.go)
        self.assertTrue(x["attention"]["would_block"])
        self.assertEqual(len(self.dev.actions),1)
        path=self.frozen/"flow.json"
        path.write_text("{}")
        self.act("--page",self.page,"--tap",self.go,rc=1)
        self.assertEqual(len(self.dev.actions),1)

    def test_A19_short_handoff_revokes_permission_before_resume(self):
        self.start()
        from review_flow_io import Operation
        state,specs=m.snapshot(self.root)
        op=Operation(self.root,state,specs)
        ref=op.prepare("R2","tap",["id:go"],"evidence/test.xml")
        self.cli("handoff","--user")
        self.act("--inspect",rc=1)
        self.cli("handoff","--release")
        with self.assertRaises((ValueError,InterruptedError)):
            op.sending(ref)
        self.assertEqual(self.dev.reads,0)
        self.assertEqual(self.act("--inspect")["sent"],0)

    def test_A05_allow_one_receipt_only_batch_gate_before_repeat(self):
        self.start()
        self.segment(dict(tap=self.pick),repeat=3,rc=1)
        self.assertFalse(self.dev.actions)
        out=self.act("--page",self.page,"--tap",self.pick,"--expect",self.pick,"checked","true")
        self.assertEqual(out["sent"],1)
        self.assertIn("attention",out)
        self.assertTrue(out["attention"]["result"])
        one=self.read()
        self.assertEqual(len(one.data["ops"]),1)
        from review_flow_io import Operation
        op=Operation(self.root,*m.snapshot(self.root))
        ref,=one.data["ops"]
        previous=one.data["ops"][ref]
        op.complete(ref,previous["after"],"observed")
        self.assertEqual(one.data["ops"],self.read().data["ops"])

    def test_A20_finish_returns_to_unfinished_and_timeout_preserves_ledger(self):
        self.start()
        before=self.cli("finish",rc=1)
        self.assertFalse(before["closed"])
        self.assertIn("R2",before["attention"]["open"])
        state,specs=m.snapshot(self.root)
        with patch.object(m,"now",return_value=state["deadline"]+2):
            status=self.cli("status")
            self.assertTrue(status["closed"])
            self.assertIn("R2",status["attention"]["open"])
            self.assertEqual(status["attention"]["deadline"],state["deadline"])
            saved=(self.frozen/"review.md").read_bytes()
            self.flow("scene",task="R2",window=True,rc=1)
            self.assertEqual(saved,(self.frozen/"review.md").read_bytes())

    def test_A01_A02_freeze_source_and_apply_review(self):
        self.start()
        out=self.flow("source")
        self.assertEqual(out["source"]["items"]["R2"]["position"],2)
        from test_review_flow_plan import reading
        raw=out["source"]
        a=reading(raw,"A")
        for rid,items in a["items"].items():
            for row in items:
                row.update(quote=raw["items"][rid]["original"]["anchors"][str(row["tier"])])
        result=self.flow("propose",reading=a)
        self.assertFalse(result["reusable"])
        self.assertEqual(len(result["unreviewed"]),3)
        self.assertIn("R2",self.read().tasks)

    def test_focus_selected_question_and_short_receipt(self):
        self.start()
        card=self.cli("task","--id","R3","--brief")["attention"]
        self.assertEqual(card["task"],"R3")
        self.flow("scene",task="R2.3",window=True,locks=["id:go"])
        card=self.cli("task","--id","R3","--brief")["attention"]
        self.assertEqual(card["task"],"R2.3")

    def test_Q59_Q60_every_decision_is_small_and_has_expandable_output(self):
        self.start()
        r=self.act("--page",self.page,"--tap",self.pick)
        self.assertNotIn("work",r)
        self.assertLess(len(json.dumps(r,ensure_ascii=False)),2400)
        full=m.read(self.root/r["details"])
        self.assertEqual(full["actions"][0]["op"],"tap")
        self.assertIn("after",full["last"])
        self.assertTrue(r["attention"]["task"])
        bad=self.act("--page",self.page,"--tap","invalid",rc=1)
        self.assertEqual(bad["attention"]["scene"],"exception")
        self.assertIn("blocked",bad)

    def test_A02_actual_alternative_path_clears_only_its_own_lock(self):
        self.start()
        self.flow("scene",task="R2.3",locks=["id:go"],window=True)
        self.flow("defer",task="R2.3",reason="external",missing="测试账户不具备权限",
                  resume="管理员开通独立账户",evidence=["evidence/run.log"])
        self.act("--page",self.page,"--tap",self.go,rid="R3")
        self.assertEqual(len(self.dev.actions),1)
        self.assertIn("R2.3",self.read().data["deferred"])

    def test_field_inspect_uses_id_even_without_prior_task_command(self):
        self.start()
        self.assertEqual(self.act("--inspect",rid="R3")["attention"]["task"],"R3")

    def test_field_ready_requires_foreground_user_not_just_hdc(self):
        self.start("hdc")
        class Boot:
            output=b""
            def shell(dummy,*cmd,**kw):
                return dummy.output if cmd[0]=="param" else b"ID: 100:\n  package\n"
        bridge=Boot()
        with patch.object(device,"Device",return_value=bridge):
            self.assertFalse(self.cli("ready","hdc",rc=1)["ready"])
            bridge.output=b"true \n"
            self.assertTrue(self.cli("ready","hdc")["ready"])
            self.cli("handoff","--user")
            self.assertIn("接管",self.cli("ready","hdc",rc=1)["blocked"])

    def test_field_system_overlay_dismiss_cannot_replay_unconfirmed_input(self):
        self.start("hdc")
        from test_review_targets import item,harmony
        from review_flow_io import Operation
        op=Operation(self.root,*m.snapshot(self.root))
        ref=op.prepare("R2","input",["id:field"],"evidence/test.xml")
        op.sending(ref)
        def overlay(label):
            tree=json.loads(harmony(item("dismiss",label)))
            tree["attributes"].update(bundleName="other.ime",focused="true",type="root")
            return json.dumps(tree)
        (self.ev/"dialog.json").write_text(overlay("取消"))
        args=("dismiss","hdc","--op",ref,"--tree","evidence/dialog.json","--package","other.ime","--control","dismiss")
        with patch.object(device,"Device",self.dev.make):
            self.dev.generate=lambda:overlay("同意")
            self.cli(*args,rc=1)
            self.assertEqual(len(self.dev.actions),0)
            self.dev.generate=lambda:overlay("取消")
            self.cli(*args)
            self.assertEqual(len(self.dev.actions),1)
            self.cli(*args,rc=1)
            self.assertEqual(len(self.dev.actions),1)
        self.assertEqual(self.read().data["pending"],ref)

    def test_field_distinct_second_overlay_can_be_closed_without_consent(self):
        self.start("hdc")
        from test_review_targets import item,harmony
        from review_flow_io import Operation
        op=Operation(self.root,*m.snapshot(self.root))
        ref=op.prepare("R2","input",["id:field"],"evidence/test.xml")
        op.sending(ref)
        def dialog(name,label):
            tree=json.loads(harmony(item(name,label)))
            tree["attributes"].update(bundleName="other.ime",focused="true",type="root")
            return json.dumps(tree)
        with patch.object(device,"Device",self.dev.make):
            for name,label,rc in [("first","取消",0),("choice","同意全量模式",1),("close","退出应用",0),("first","取消",1)]:
                self.dev.generate=lambda:dialog(name,label)
                (self.ev/"dialog.json").write_text(self.dev.generate())
                self.cli("dismiss","hdc","--op",ref,"--tree","evidence/dialog.json","--package",
                         "other.ime","--control",name,rc=rc)
        self.assertEqual(len(self.dev.actions),2)
        self.assertEqual(self.read().data["pending"],ref)

    def test_field_preserve_only_this_window_with_current_verified_fact(self):
        self.start()
        self.flow("watch",task="R2.3",when=[dict(field="id",equals="page")],locks=["id:go"],
                  window=True,next_step="先确认当前选择")
        row=self.act("--page",self.page,"--tap",self.pick,"--expect",self.pick,"checked","true")
        info=dict(task="R2.3",subject="选项",action="点击",effect="已选中",files=[row["last"]["after"]])
        def keep(ref,rc=0):
            return self.flow("preserve",task="R2.3",refs=[ref],basis="已保存选项变化，仍需检查其他分支",rc=rc)
        keep(self.flow("fact",**info)["ref"],1)
        keep(self.flow("fact",**dict(info,task="R3"),level="verified")["ref"],1)
        self.assertIn("R2.3",self.read().protected())
        ref=self.flow("fact",**info,level="verified")["ref"]
        keep(ref)
        self.assertNotIn("R2.3",self.read().protected())
        self.assertNotEqual(self.read().tasks["R2.3"]["status"],"done")
        self.assertEqual(self.act("--page",self.page,"--tap",self.go)["sent"],1)
        self.flow("challenge",ref=ref,reason="发现选项错位")
        self.act("--page",self.page,"--tap",self.go,rc=1)
        self.assertEqual(len(self.dev.actions),2)

    def test_field_notices_follow_current_work_and_clear_resolved_batch(self):
        self.start()
        from review_flow_io import edit,notice,checkpoint
        state=m.snapshot(self.root)[0]
        with edit(self.root,state) as b:
            notice(b,"R2","旧输入需恢复")
            b.data["batch"]["R2"]=dict(status="暂停",epoch=b.epoch)
        self.assertIn("旧输入需恢复",self.cli("task","--brief","--id","R2")["attention"]["notices"])
        self.assertNotIn("旧输入需恢复",self.cli("task","--brief","--id","R3")["attention"]["notices"])
        checkpoint(self.root,state,"R2",dict(status="暂停"))
        self.assertIn("批量",str(self.cli("task","--brief","--id","R2")["attention"]["notices"]))
        checkpoint(self.root,state,"R2",dict(status="完成"))
        self.assertNotIn("批量",str(self.cli("task","--brief","--id","R2")["attention"]["notices"]))

    def test_field_new_lock_between_permit_and_send_blocks(self):
        self.start()
        from review_flow_io import Operation
        op=Operation(self.root,*m.snapshot(self.root))
        ref=op.prepare("R2","tap",["id:go"],"evidence/test.xml")
        self.flow("scene",task="R3.3",window=True,locks=["id:go"])
        with self.assertRaisesRegex(ValueError,"保护"):
            op.sending(ref)
        op.complete(ref,None,"not_sent")
        self.assertFalse(self.read().data["pending"])
        self.assertEqual(self.read().data["ops"][ref]["status"],"not_sent")

    def test_field_wake_releases_only_wait_lock_and_preserves_original_window(self):
        self.start()
        self.flow("scene",task="R2.3",window=True,locks=["id:go"],next_step="核对两行")
        self.flow("wait",task="R2.3",target="第二项",event="完成",locks=["id:pause"])
        x=self.act("--page",self.page,"--tap",self.go,rid="R3",rc=1)
        self.assertIn("第二项",x["reason"])
        self.assertNotIn("核对两行",x["attention"]["notices"])
        self.flow("wake",task="R2.3",target="第一项",event="完成",epoch=0,rc=1)
        self.flow("wake",task="R2.3",target="第二项",event="完成",epoch=0)
        self.assertEqual(self.read().tasks["R2.3"]["locks"],["id:go"])
        self.assertTrue(self.read().tasks["R2.3"]["window"])
        self.act("--page",self.page,"--tap",self.go,rc=1)
        self.assertFalse(self.dev.actions)

    def test_field_timeout_requires_post_wait_evidence_and_keeps_protection(self):
        self.start()
        self.flow("scene",task="R2.3",window=True,locks=["id:go"],next_step="确认两项")
        self.flow("wait",task="R2.3",target="job2",event="已完成",locks=["id:retry"])
        payload=dict(task="R2.3",target="job2",event="已完成",epoch=0,actual="已暂停，原因超时")
        self.flow("wake",**payload,rc=1)
        self.flow("wake",**payload,evidence=["evidence/test.xml"],rc=1)
        t=self.act("--inspect")["tree"]
        self.flow("wake",**payload,evidence=[t])
        b=self.read()
        self.assertEqual(b.tasks["R2.3"]["status"],"preparing")
        self.assertEqual(b.tasks["R2.3"]["locks"],["id:go"])
        self.assertIn("超时",str(b.data["history"][-1]))
        self.assertIn("超时",str(self.flow()["attention"]))
        self.assertFalse(self.dev.actions)

    def test_A19_rapid_control_change_interrupts_before_device_read(self):
        self.start()
        import review_flow_io as io
        def flip():
            state=m.snapshot(self.root)[0]
            io.handoff(self.root,state,False)
            io.handoff(self.root,state,True)
        self.dev.override=flip
        self.act("--inspect",rc=1)
        self.assertFalse(self.dev.reads)
        self.dev.override=None
        self.dev.on_send=flip
        out=self.act("--page",self.page,"--tap",self.pick,rc=1)
        self.assertTrue(out["attention"]["unconfirmed"])
        self.assertEqual(self.dev.reads,1)

    def test_A18_read_only_inspection_also_records_recovery_tree(self):
        self.start()
        r=self.act("--inspect")
        self.assertEqual(self.flow("recover")["attention"]["last_tree"],r["tree"])

    def test_A18_unmet_gate_blocks_business_capture_and_allows_named_gate(self):
        self.start(gate=False)
        with patch("review_capture.capture",return_value={"skipped":"fixture"}) as cap:
            self.cli("shot","adb","--id","R2",rc=1)
            cap.assert_not_called()
            self.cli("shot","adb","--id","R1")
            self.assertEqual(cap.call_count,1)

    def test_A06_prepare_install_unbound_resolves_only_from_gate_readback(self):
        from review_flow_io import Operation
        m.write(self.rub,[dict(spec(1,"启动",type="hard-gate"),rubric="门槛")])
        self.cli("init","--model","test","--serial","dev","--pkg","app","--rubric",self.rub)
        state,specs=m.snapshot(self.root)
        op=Operation(self.root,state,specs)
        ref=op.prepare("R1","external",["*"],None,unbound=True)
        op.sending(ref)
        (self.ev/"boot.log").write_text("核对本机新装件")
        self.flow("resolve",op=ref,after="evidence/boot.log",result="confirmed",basis="已核实包身份")
        self.assertFalse(self.read().data["pending"])

    @patch("review_technical.RELEASE","3.1.2")  # Pre-condition protocol for in-flight cases.
    def test_A03_A20_full_old_judgement_contract_blocker_and_continuation(self):
        self.init(spec(1,"硬门槛",type="hard-gate"),spec(2,"用两条路径对照"),spec(3,"异常恢复"))
        self.put(R1=self.row(3,tier3=self.claim()),R2=self.row(),R3=self.row(2))
        self.assertNotEqual(self.read().tasks["R2.3"]["status"],"done")
        self.cli("finish",rc=1)
        self.put(R2=dict(tier3=self.claim("反例")),
                 R3=dict(tier3=self.claim("受阻",reason="独立环境无网络服务",next="服务可用后继续")))
        self.accept_counter("R2")
        self.assertEqual(self.read().tasks["R2.3"]["status"],"done")
        self.assertEqual(self.read().tasks["R3.3"]["status"],"blocked")
        self.assertIn("独立环境",str(self.flow("recover")["gaps"]))
        self.assertTrue(self.cli("finish")["closed"])
        original=m.sha(self.frozen/"review.md")
        self.assertEqual(self.read().data["seal"]["report"],original)
        gate=self.read().data["deadline"]
        with patch("review_session.launch_timer",return_value="isolated"):
            self.cli("resume","--keep-deadline","--note","隔离测试的授权续接")
        self.assertEqual(self.read().data["deadline"],gate)
        self.assertFalse(self.read().data["seal"])
        self.assertEqual(m.sha(self.frozen/"before-resume-1.md"),original)
        self.assertGreater(self.read().epoch,0)

    @patch("review_technical.RELEASE","3.1.2")  # Pre-condition protocol for in-flight cases.
    def test_A20_never_seal_while_awaiting_actual_outcome_or_drifted_proof(self):
        from review_attention import check_finish
        self.start()
        self.flow("wait",task="R2",target="job",event="完成",locks=["editor"])
        self.assertIn("R2",check_finish(self.root,m.snapshot(self.root)[0]))
        self.flow("wake",task="R2",target="job",event="完成",epoch=0)
        name="evidence/before.log"
        (self.root/name).write_text("measured")
        f=self.flow("fact",task="R2",subject="项目",action="提交",effect="完成",files=[name],level="verified")
        self.flow("cite",task="R2",refs=[f["ref"]],claim={"effect":"完成"},answer="核对完成")
        self.assertNotIn("R2",check_finish(self.root,m.snapshot(self.root)[0]))
        (self.root/name).write_text("changed")
        self.assertIn("R2",check_finish(self.root,m.snapshot(self.root)[0]))

    def test_A06_recover_ui_only_from_intact_current_device_readback(self):
        self.start()
        from review_flow_io import Operation
        op=Operation(self.root,*m.snapshot(self.root))
        ref=op.prepare("R2","tap",["id:pick"],"evidence/test.xml")
        op.sending(ref)
        def resolve(name,rc=1):
            self.flow("resolve",op=ref,after=name,result="safe_retry",basis="核实未选中",rc=rc)
        for file,body in (("mistake.json","{}"),("copy.xml",self.dev.generate())):
            (self.ev/file).write_text(body)
            resolve("evidence/"+file)
        name=self.act("--inspect")["tree"]
        (self.root/name).write_text(self.dev.generate()+"\n")
        resolve(name)
        prev=self.act("--inspect")["tree"]
        self.cli("handoff","--user")
        self.cli("handoff","--release")
        resolve(prev)
        resolve(self.act("--inspect")["tree"],0)
        self.assertFalse(self.dev.actions)

    def test_A18_watched_capture_and_gesture_endpoint_protected(self):
        self.start()
        self.flow("watch",task="R2.3",when=[dict(field="id",equals="page")],
                  locks=["id:go"],next_step="目标勿拖入")
        (self.ev/"fresh.xml").write_text(self.dev.generate())
        with patch("review_capture.capture",return_value={"tree":"evidence/fresh.xml"}):
            out=self.cli("shot","adb","--tree","--id","R2")
        self.assertIn("目标勿拖入",str(out["attention"]))
        self.assertEqual(self.dev.reads,0)
        self.segment(dict(drag=[self.pick,self.go]),rc=1)
        self.assertEqual(self.dev.actions,[])
        self.assertIn("R2.3",self.read().protected())

    def test_A18_watch_ignores_private_and_background_windows(self):
        self.start("hdc")
        from test_review_targets import item,harmony
        tree=json.loads(harmony(item("main"),item("secret",password="true")))
        other=json.loads(harmony(item("background")))
        other["attributes"].update(focused="false",type="root")
        tree["children"].append(other)
        self.dev.generate=lambda:json.dumps(tree)
        for key,ident in (("R2.3","background"),("R3.3","secret")):
            self.flow("watch",task=key,when=[dict(field="id",equals=ident)],
                      locks=["id:go"],next_step="不能误认")
        self.act("--inspect")
        self.assertFalse(self.read().protected())

    def test_A08_unfocused_empty_no_send_is_archived_and_recovery_clears_notice(self):
        from test_review_targets import item,xml
        self.start()
        def tree(focused,value=""):
            return xml(item("page","word"),item("field",value,focused=focused,type="android.widget.EditText"))
        _,ref=self.remember(tree("true"),"field.xml")
        self.dev.generate=lambda:tree("false")
        out=self.segment(dict(input=ref,value="example"),rc=1)
        self.assertNotIn("旧值",str(out["attention"]))
        b=self.read()
        self.assertEqual(b.data["ops"][b.data["last_op"]]["status"],"not_sent")
        self.assertTrue(b.data["ops"][b.data["last_op"]]["before"])
        self.assertFalse(self.dev.actions)
        self.dev.generate=lambda:tree("true","example" if self.dev.actions else "")
        out=self.segment(dict(input=ref,value="example"))
        self.assertNotIn("未聚焦",str(out["attention"]))
        self.assertEqual(out["sent"],1)

    def test_A15_block_or_stall_then_restore_requires_evidence(self):
        self.start()
        data=dict(task="R2",target="target",premise="P",outcome="empty")
        for method in ("A","A","B"):
            self.flow("attempt",method=method,**data)
        self.assertTrue(self.flow("recover")["gaps"]["R2"]["suspended"])
        self.flow("restore",task="R2",changed="服务已恢复",evidence=["evidence/test.xml"])
        self.assertEqual(self.read().policy("R2",method="A",target="target",premise="P")["level"],"allow")
        for k in ("R2","R2.3"):
            self.flow("block",task=k,reason="服务已关闭",evidence=["evidence/test.xml"])
        self.act("--page",self.page,"--tap",self.go,rc=1)
        self.assertFalse(self.dev.actions)
        self.flow("restore",task="R2",changed="服务已恢复",evidence=["evidence/test.xml"])
        self.assertEqual(self.act("--page",self.page,"--tap",self.go)["sent"],1)

    @patch("review_technical.RELEASE","3.1.2")  # Pre-condition protocol for in-flight cases.
    def test_A01_A03_late_review_keeps_started_window_and_adds_unanswered_conditions(self):
        self.start()
        import review_requirements as req
        source=self.flow("source")["source"]
        rows={rid:[dict(key="level"+str(level),tier=level,quote=o["original"]["anchors"][str(level)],
                         goal="核对完整原句") for level in (2,3)] for rid,o in source["items"].items()}
        rows["R2"].append(dict(rows["R2"][-1],key="other",goal="另一动作条件"))
        reading=dict(items=rows,reader="lead",rubric=source["rubric"])
        packet=req.export(source,req.compare(source,reading,dict(reading,reader="assistant")))
        self.act("--page",self.page,"--tap",self.pick)
        self.flow("scene",task="R2.3",window=True,locks=["id:go"],next_step="先保持现场")
        self.flow("reuse",**packet)
        t=self.read().tasks
        self.assertIn("R2.3.other",t)
        self.assertEqual(t["R2.3"]["locks"],["id:go"])
        self.assertEqual(t["R2"]["status"],"exploring")
        self.assertEqual(t["R1"]["status"],"done")
        self.put(R2=self.row(2),R3=self.row(2,tier3=self.claim("反例")))
        self.accept_counter("R3")
        t=self.read().tasks
        self.assertEqual(t["R2"]["status"],"done")
        self.assertEqual(t["R3"]["status"],"done")
        self.assertEqual(t["R3.3"]["status"],"done")
        self.assertNotEqual(t["R2.3.other"]["status"],"done")
        self.assertEqual(self.flow()["attention"]["task"],"R2.3")
        self.assertEqual(self.flow("reuse",**packet)["reusable"],True)
        self.assertEqual(t,self.read().tasks)

    @patch("review_technical.RELEASE","3.1.2")  # Pre-condition protocol for in-flight cases.
    def test_A01_previously_accepted_put_does_not_invent_late_split_answers(self):
        self.start()
        import review_requirements as req
        source=self.flow("source")["source"]
        rows={rid:[dict(key="level"+str(level),tier=level,quote=o["original"]["anchors"][str(level)],
                         goal="完整原句") for level in (2,3)] for rid,o in source["items"].items()}
        self.put(R3=self.row(2,tier3=self.claim("反例")))
        self.accept_counter("R3")
        rows["R3"].append(dict(rows["R3"][-1],key="different",goal="核对另一对象"))
        reading=dict(items=rows,reader="lead",rubric=source["rubric"])
        packet=req.export(source,req.compare(source,reading,dict(reading,reader="assistant")))
        self.flow("reuse",**packet)
        tasks=self.read().tasks
        self.assertEqual(tasks["R3.3"]["status"],"done")
        for name in ("level3","different"):
            self.assertEqual(tasks["R3.3."+name]["status"],"pending")
        self.assertEqual(self.read().data["grades"]["R3"]["tier"],2)
