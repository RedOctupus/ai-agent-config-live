"""Run genuine sandbox children. The fake device records actual changes, even if a child lies."""
from pathlib import Path
import json
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_review_verification import Candidate
from test_review_targets import xml, item
from test_review_segment import Double


@unittest.skipUnless(sys.platform=="darwin","macOS 受限子进程实验")
class Sandbox(unittest.TestCase):
    def test_child_has_no_workspace_or_direct_transport_even_with_arbitrary_python(self):
        from review_script import isolate
        with tempfile.TemporaryDirectory() as work, socket.socket() as listener:
            listener.bind(("127.0.0.1",0))
            listener.listen()
            path=Path(work)/"flow.json"
            path.write_text("original")
            program=f"""
import os, socket, subprocess
for name, attempt in [
    ('read',lambda:open({str(path)!r}).read()),
    ('rewrite',lambda:open({str(path)!r},'w').write('forged')),
    ('spawn',lambda:subprocess.Popen(['/usr/bin/true'])),
    ('direct',lambda:socket.create_connection(('127.0.0.1',{listener.getsockname()[1]}),timeout=.1))
]:
    try: attempt()
    except PermissionError: print(name+' denied')
print(inspect()['answer']+1)"""
            messages=[]
            result=isolate(program,lambda x:messages.append(x) or {"answer":41},lambda:None)
            self.assertEqual(path.read_text(),"original")
            self.assertEqual(messages,[{"op":"inspect"}])
            self.assertEqual(result["output"].splitlines(),["read denied","rewrite denied","spawn denied","direct denied","42"])
            listener.settimeout(.1)
            with self.assertRaises(socket.timeout):
                listener.accept()

    def test_guard_revocation_terminates_child_even_outside_a_device_call(self):
        from review_script import isolate
        import time
        now=time.monotonic()
        def guard():
            if time.monotonic()-now>.4:
                raise InterruptedError("stopped")
        with self.assertRaises(InterruptedError):
            isolate("while True: pass",lambda x:None,guard)
        self.assertLess(time.monotonic()-now,3)


class Freight(Double):
    def __init__(self,fail=3):
        super().__init__("adb")
        self.adb=True
        self.count=0
        self.fail=fail
        self.generate=lambda:xml(item("page","货运"),item("go","发运"),
                                item("qty",str(self.count)),item("safe","保留原件"))

    def send(self,op,at,endpoint=None,argument=None):
        super().send(op,at,endpoint,argument)
        if len(self.actions)!=self.fail:
            self.count+=1


@unittest.skipUnless(sys.platform=="darwin","macOS 受限子进程实验")
class Script(Candidate,unittest.TestCase):
    def invoke(self,script,rc=0):
        src=self.root/"route.py"
        src.write_text(script)
        with patch("review_device.Device",self.dev.make):
            return self.cli("script","adb","--id","R6","--input",src,rc=rc)

    def start_script(self,fail=3):
        self.begin()
        self.dev=Freight(fail)

    def test_first_anomaly_stops_child_and_preserves_only_the_confirmed_prefix(self):
        self.start_script()
        out=self.invoke("for n in range(1,6): tap('发运', expect={'id:qty':str(n)}, protect=['id:safe'])",rc=1)
        self.assertEqual((self.dev.count,len(self.dev.actions)),(2,3))
        self.assertEqual(out["confirmed"],2)
        self.assertEqual(out["stopped_at"],3)
        self.assertEqual([r["value"] for r in out["attempts"]],["1","2","2"])
        self.assertEqual(out["attempts"][-1]["expected"],"3")
        self.assertIn("R6",self.status()["open"])

    def test_confirmed_prefix_is_counted_as_real_script_batch_not_as_template_generation(self):
        import review_batch
        self.start_script(fail=3)
        out=self.invoke("batch('发运',field='id:qty',values=['1','2','3','4','5'],protect=['id:safe'])",rc=1)
        self.assertEqual(out["confirmed"],2)
        progress=review_batch.summary(self.root,self.s,self.specs)
        self.assertEqual(progress["started"],["R6"])
        self.assertEqual(progress["verified"],["R6"])
        self.assertNotIn("R6",progress["generated"])
        prefix=progress["script"]["R6"]
        self.assertEqual(prefix["confirmed"],2)
        self.assertEqual(prefix["remaining"],2)
        self.assertEqual(prefix["status"],"暂停")
        self.assertEqual(self.flow("recover")["script"]["R6"],prefix)

    def test_first_case_alone_is_not_a_successful_batch(self):
        import review_batch
        self.start_script(fail=2)
        out=self.invoke("batch('发运',field='id:qty',values=['1','2','3'],protect=['id:safe'])",rc=1)
        self.assertEqual(out["confirmed"],1)
        progress=review_batch.summary(self.root,self.s,self.specs)
        self.assertEqual(progress["started"],["R6"])
        self.assertEqual(progress["verified"],[])
        self.assertEqual(progress["script"]["R6"]["status"],"暂停")

    def test_no_business_delta_twice_contacts_the_original_aid_without_a_manual_report(self):
        self.start_script(fail=1)
        self.dev.send=lambda *a,**kw:Double.send(self.dev,*a,**kw)
        program="tap('发运',expect={'id:qty':'1'},protect=['id:safe'])"
        self.invoke(program,rc=1)
        self.assertFalse(self.read().data["events"])
        self.invoke(program,rc=1)
        events=[e for e in self.read().data["events"].values() if e["kind"]=="stalled"]
        self.assertEqual(len(events),1)
        self.assertIn("after",events[0]["contexts"][-1])
        self.invoke(program[:-1]+",context='改写了描述')",rc=1)
        self.assertEqual(len(self.dev.actions),2)
        self.assertEqual(len([e for e in self.read().data["events"].values() if e["kind"]=="stalled"]),1)
        self.dev.count=2
        self.dev.send=Freight.send.__get__(self.dev)
        self.invoke("tap('发运',expect={'id:qty':'3'},protect=['id:safe'])")
        self.assertEqual(self.dev.count,3)

    def test_two_singles_receive_a_candidate_not_fake_batch_credit(self):
        import review_batch
        self.start_script(fail=None)
        self.invoke("tap('发运',expect={'id:qty':'1'},protect=['id:safe'])")
        self.invoke("tap('发运',expect={'id:qty':'2'},protect=['id:safe'])")
        progress=review_batch.summary(self.root,self.s,self.specs)
        self.assertIn("R6",progress["suggested"])
        self.assertEqual(progress["started"],[])
        self.assertEqual(progress["verified"],[])
        self.assertIn("批量",str(self.cli("task","--id","R6","--brief")["attention"]))
        self.flow("invalidate",reason="data")
        current=review_batch.summary(self.root,self.s,self.specs)
        self.assertNotIn("R6",current["suggested"])

    def test_a_second_call_cannot_repeat_an_already_reached_goal_as_a_new_first_case(self):
        self.start_script(fail=None)
        self.invoke("tap('发运',expect={'id:qty':'1'},protect=['id:safe'])")
        self.invoke("tap('发运',expect={'id:qty':'1'},protect=['id:safe'])",rc=1)
        self.assertEqual(len(self.dev.actions),1)

    def test_normal_control_and_first_case_require_real_change(self):
        self.start_script(fail=None)
        out=self.invoke("batch('发运',field='id:qty',values=['1','2','3','4','5'],protect=['id:safe'])")
        self.assertEqual((self.dev.count,out["confirmed"]),(5,5))
        self.assertEqual(len(self.read().data["ops"]),5)
        self.assertEqual(out["remaining"],0)
        self.assertFalse(self.read().answered("R6"))

    def test_catching_an_error_or_lying_about_output_does_not_release_remaining_commands(self):
        self.start_script(fail=1)
        script="""try: tap('发运',expect={'id:qty':'1'})
except Exception: pass
print('success')
tap('发运')"""
        self.invoke(script,rc=1)
        self.assertEqual(len(self.dev.actions),1)
        self.assertEqual(self.dev.count,0)

    def test_protected_object_changing_between_rounds_stops_before_sending_to_another_account(self):
        self.start_script(fail=None)
        self.dev.generate=lambda:xml(item("page","货运"),item("go","发运"),
                        item("qty",str(self.dev.count)),item("safe","本人" if self.dev.reads<3 else "他人"))
        result=self.invoke("batch('发运',field='id:qty',values=['1','2','3'],protect=['id:safe'])",rc=1)
        self.assertEqual(self.dev.count,1)
        self.assertEqual(result["confirmed"],1)
        self.assertEqual(result["remaining"],2)
        self.assertIn("前提",result["reason"])
        import review_batch
        self.assertNotIn("R6",review_batch.summary(self.root,self.s,self.specs)["verified"])

    def test_a_silent_aid_gets_the_same_event_once_even_with_only_the_script_entry_point(self):
        self.start_script(fail=1)
        self.dev.send=lambda *a,**kw:Double.send(self.dev,*a,**kw)
        program="tap('发运',expect={'id:qty':'1'},protect=['id:safe'])"
        self.invoke(program,rc=1)
        follow=self.invoke(program,rc=1)
        self.assertEqual(follow["t3_thread_send"]["threadId"],"original")
        self.assertIn(follow["event"],follow["t3_thread_send"]["clientRequestId"])
        self.assertNotIn("t3_thread_send",self.invoke("print(inspect())"))
        self.assertEqual(len(self.dev.actions),2)

    def test_long_script_receipt_keeps_failed_iteration_and_every_original_is_retrievable(self):
        self.start_script(fail=10)
        values=list(map(str,range(1,13)))
        out=self.invoke("batch('发运',field='id:qty',values="+repr(values)+",protect=['id:safe'])",rc=1)
        self.assertLess(len(out["attempts"]),10)
        self.assertEqual(out["attempts"][-1]["value"],"9")
        self.assertEqual(out["attempts"][-1]["expected"],"10")
        full=json.loads((self.root/out["log"]).read_text())
        self.assertEqual(len(full["attempts"]),10)
        self.assertEqual(out["remaining"],2)
        self.assertEqual(out["confirmed"],9)
        self.assertEqual(out["attempts"][-1]["operation"],full["attempts"][-1]["operation"])

    def test_read_loop_is_not_a_batch_and_a_seen_protection_survives_a_discarded_card(self):
        self.start_script()
        out=self.invoke("for i in range(3): inspect()")
        self.assertFalse(out.get("batch"))
        self.assertFalse(self.dev.actions)
        self.flow("scene",task="R6.3",locks=["text:发运"],window=True,onsite=True,
                  next_step="先验证第三次失效")
        self.cli("task","--id","R6")
        self.invoke("tap('发运')",rc=1)
        self.assertFalse(self.dev.actions)
        self.assertIn("R6.3",self.status()["open"])


@unittest.skipUnless(sys.platform=="darwin","macOS 受限子进程实验")
class TwoRoles(Candidate,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.begin()
        import review_workspace
        self.a=review_workspace.home(self.root)
        self.dev=Freight(None)

    def explore(self,script="tap('发运',expect={'id:qty':'1'})",rc=0):
        path=self.a/"route.py"
        path.write_text(script)
        def make(kind,state,guard):
            self.assertEqual(state["serial"],"assistant")
            return self.dev.make(kind,state,guard)
        with patch("review_device.Device",make):
            return self.assist("explore","adb","--id","R6","--input",str(path),rc=rc)

    def test_path_requires_the_assistants_own_success_and_does_not_turn_into_a_lead_fact(self):
        import mobile_review as m
        original=[m.sha(self.frozen/path) for path in ("flow.json","state.json")]
        result=self.explore()
        op=result["attempts"][0]["operation"]
        method=dict(task="R6",op=op,premise="首笔货物在港",steps="点发运一箱",success="实际交付增加一",
                    expires="航线中断或离开货运页")
        self.assist("method",data=dict(method,op="unissued"),rc=1)
        self.assist("method",data=method)
        self.assertEqual(original,[m.sha(self.frozen/path) for path in ("flow.json","state.json")])
        view=self.status()
        self.assertIn("点发运一箱",str(view["open"]["R6"]))
        self.assertFalse(self.read().answered("R6"))
        self.assertFalse(self.read().data["ops"])
        self.assertEqual(len(view["methods"]),1)

    def test_assignment_and_both_stop_signals_preempt_device_access(self):
        self.cli("handoff","--user")
        self.explore(rc=1)
        self.assertFalse(self.dev.actions)
        self.cli("handoff","--release")
        import mobile_review as m
        path=self.root.parent/".mobile-contacts"/(self.root.name+".json")
        m.write(path,dict(m.read(path),assistantSerial="dev"))
        self.explore(rc=1)
        self.assertFalse(self.dev.actions)

    def test_silent_lead_can_receive_a_correction_after_a_wait_without_polling_its_own_summary(self):
        from review_flow_support import Queue,wait
        self.grade()
        self.verify(**{"R6.3":self.counter()})
        q=Queue(self.root,*__import__("mobile_review").snapshot(self.root))
        event=wait([q],"original",.1)["event"]
        self.assertIsNotNone(event)
        self.assertEqual(event["kind"],"audit")
        self.assertNotIn("反例",str(event))
        self.assertNotIn("tier",str(event))

    def test_reply_offers_immediate_handoff_without_falsely_announcing_a_solution(self):
        self.assertNotIn("share",self.explore("print(inspect())"))
        result=self.explore()
        last=result["attempts"][-1]["operation"]
        offer=result["share"]
        self.assertEqual(offer["ops"],[last])
        self.assertIn("R6",offer["needs"])
        self.assertIn("method",offer["next"])
        self.assertNotIn("tier",str(offer))
        self.assertFalse(self.status()["methods"])
        self.assertFalse(self.read().answered("R6"))
        self.assist("method",data=dict(task="R6",op=last,premise="库内有一件货",
                  steps="点发运",success="数量1",expires="离开货运"))
        self.assertIn("R6",str(self.cli("task","--id","R6","--brief")["attention"]["methods"]))

    def test_an_act_using_a_guide_text_target_is_valid_even_when_the_locator_is_hashed(self):
        ref=self.ready_method()
        self.dev=Freight(None)
        self.page,self.button,self.qty,self.safe=self.remember(self.dev.generate())
        self.act("--page",self.page,"--tap",self.button,rid="R6")
        op=self.read().data["last_op"]
        check=self.verify(R6=dict(outcome="verified",op=op,method=ref,finding="实发且货运计数增加至1"))
        self.assertNotIn("gap",check["R6"])
        self.assertIn("R6",self.status()["audit_due"])
        self.assertFalse(self.read().answered("R6"))

    def test_a_similar_name_or_different_action_does_not_count_as_the_method(self):
        from review_explore import linked_operations
        method=dict(version="m",target="发运",action_type="tap",at=1,epoch=0)
        same=dict(issued=2,epoch=0,status="observed",available_methods=["m"],method="tap",target="hash",
                  effects=["text:发运"])
        wrong=[dict(same,effects=["text:发运预览"]),dict(same,method="swipe"),
               dict(same,available_methods=[])]
        self.assertEqual(linked_operations(method,[*wrong,same]),[same])

    def ready_method(self):
        result=self.explore()
        return self.assist("method",data=dict(task="R6",op=result["attempts"][0]["operation"],
                    premise="首笔货物在港",steps="点发运一箱",success="实际交付增加一",
                    expires="航线中断或离开货运页"))["ref"]

    def local_result(self,*,late=False,cite=False,conflict=False,decisive=False):
        from test_review_verification import AuditCase
        def board():
            device=Freight(None)
            owner="电脑" if conflict else "玩家"
            device.generate=lambda:xml(item("go","放置风机"),item("site",owner+"风机 1" if device.count else "合法空位"),
                                       item("player","玩家 0" if conflict or not device.count else "玩家 1"))
            return device
        def send_route():
            self.dev=board()
            op=self.explore("tap('放置风机')")["attempts"][0]["operation"]
            return self.assist("method",data=dict(task="R6",op=op,premise="合法空位待放置",
                steps="点放置风机",success="从空位变成风机后核对所有者",expires="位置已被占用"))["ref"]
        if not late:
            ref=send_route()
        self.dev=board()
        op=Script.invoke(self,"tap('放置风机')")["attempts"][0]["operation"]
        if late:
            ref=send_route()
        result="合法空位变为电脑风机，玩家仍为 0" if conflict else "空位变成玩家风机，玩家数由 0 到 1"
        record=dict(outcome="verified",op=op,finding=result)
        if cite:
            record["method"]=ref
        if conflict:
            record.update(outcome="counter",premise="玩家操作合法空位",scope="核对该格和玩家数量",
                          conflict="本应归玩家的风机实际归电脑")
        if decisive:
            self.put(R6=dict(tier=2,why=result,facts={"R6":record}))
        else:
            self.grade(observed=result)
            self.assertNotIn("gap",self.verify(R6=record)["R6"])
        packets=self.assist("inspect")["packets"]
        self.assertTrue(packets)
        self.assist("observe",data=dict(items={k:AuditCase.observe(self,p,boundary=result) for k,p in packets.items()}))
        self.assist("audit",data=dict(items={k:dict(decision="fits",basis="主评本机相同对象前后值可定位")
                                             for k in packets}))
        view=self.status()
        self.assertNotIn("R6",view["open"])
        return view["methods"][ref]

    def test_decisive_fact_preserves_method_attribution_after_real_local_use(self):
        r=self.local_result(cite=True,decisive=True)
        self.assertEqual(r["action"],"verified")
        self.assertTrue(r["issued"])

    def test_a_success_after_receipt_without_citation_has_unknown_attribution(self):
        self.assertEqual(self.local_result()["action"],"unattributed")

    def test_a_solution_before_the_advice_is_independent(self):
        self.assertEqual(self.local_result(late=True)["action"],"independent")

    def test_an_adopted_method_and_its_product_result_are_distinct(self):
        self.assertEqual(self.local_result(cite=True)["action"],"verified")

    def test_confirming_a_counterexample_does_not_mean_the_verification_method_failed(self):
        report=self.local_result(cite=True,conflict=True)
        self.assertEqual(report["action"],"counter")
        self.assertTrue(report["issued"])

    def test_a_late_method_reaches_the_next_switch_and_cannot_certify_a_previous_action(self):
        self.dev=Freight(None)
        old=Script.invoke(self,"tap('发运')")
        self.dev=Freight(None)
        ref=self.ready_method()
        receipt=self.cli("task","--id","R6","--brief")["attention"]
        self.assertIn("实际交付增加一",str(receipt))
        self.assertIn(ref,str(receipt))
        previous=old["attempts"][0]["operation"]
        check=self.verify(R6=dict(method=ref,op=previous,outcome="verified",finding="已按助手建议复验"))
        self.assertIn("gap",check["R6"])
        self.assertNotIn("action",self.status()["methods"][ref])
        self.assertIn("R6",self.status()["open"])

    def test_declining_a_method_preserves_the_question_and_loses_the_decline_when_its_basis_changes(self):
        ref=self.ready_method()
        result=self.flow("handle",decision="decline",premise="已不同局",ref=ref,
                         reason="样本容量不一致",instead="另一条现成路线",evidence=["evidence/run.log"])
        self.assertTrue(result["pending"])
        self.assertNotIn("点发运",self.status()["open"]["R6"])
        (self.root/"evidence/run.log").write_text("新依据")
        self.assertIn("点发运",self.status()["open"]["R6"])

    def test_discarding_the_brief_never_records_a_success_or_lets_a_note_turn_into_an_action(self):
        ref=self.ready_method()
        self.dev=Freight(None)
        out=Script.invoke(self,"print(inspect())")
        self.assertNotIn("action",self.status()["methods"][ref])
        self.assertIn(ref,str(out["attention"]))
        answer=Script.invoke(self,"tap('发运',expect={'id:qty':'1'})")
        key=answer["attempts"][0]["operation"]
        self.assertIn(ref,self.read().data["ops"][key]["available_methods"])
        self.assertNotEqual("verified",self.status()["methods"][ref].get("action"))

    def test_uncertain_assistant_operation_needs_a_real_later_readback_before_continuing(self):
        import review_workspace as workspace
        import review_explore as explore
        bridge=explore.Explorer(self.root,self.s,self.specs,"original")
        packet=self.explore("print(inspect())")
        ref=bridge.prepare("R6","tap",["发运"],packet["tree"])
        bridge.sending(ref)
        self.explore(rc=1)
        self.assertFalse(self.dev.actions)
        proof=dict(op=ref,after=packet["tree"],result="safe_retry",basis="原目标与数值均未变化")
        self.assist("readback",data=proof,rc=1)
        after=self.explore("print(inspect())")["tree"]
        self.assist("readback",data=dict(proof,after=after))
        self.assertFalse(workspace.read(self.root,self.s,"exploration").get("pending"))
        self.explore()
        self.assertEqual(len(self.dev.actions),1)
