"""The original assistant acknowledges the event. A message file alone is not delivery."""
import json
import os
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

import mobile_review as m
import review_task_time as timing
import review_workspace as book
from review_objections import digest
from test_review_flow_tools import Managed


class Support(Managed,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.start()
        self.file=self.root.parent/".mobile-contacts"/(self.root.name+".json")
        self.file.parent.mkdir()
        self.contact=dict(root=str(self.root),threadId="original")
        m.write(self.file,self.contact)
        self.s,self.specs=m.snapshot(self.root)
        self.t=m.now()
        from review_flow_support import Queue
        self.q=Queue(self.root,self.s,self.specs)
        self.q.thread("original")

    def blocked_path(self):
        # Waiting on new information is different from silently exceeding an estimate.
        self.flow("path",task="R2",difference="能否恢复",step="重读关卡",stop="状态保持",
                  limit="模拟器缺该接口，原路径无新信息")

    def time(self,offset,rid):
        with patch.object(m,"now",return_value=self.t+offset):
            timing.change(self.root,self.s,self.specs,[rid] if rid else [],explicit=True)

    def test_A16_strict_cumulative_once_when_lead_is_silent(self):
        self.blocked_path()
        self.time(1,"R2")
        estimate=timing.read(self.root,self.s,self.specs)["rows"]["R2"]["estimate_s"]
        self.time(11,"R3")
        self.time(14,"R2")
        at=self.t+4+estimate
        self.assertFalse(self.q.available(at))
        self.assertEqual(timing.snapshot(self.root,self.s,self.specs,at=at)["overdue"],[])
        self.assertEqual(timing.snapshot(self.root,self.s,self.specs,at=at+.1)["overdue"],["R2"])
        with patch.object(m,"now",return_value=at+.1):
            self.q.tick()
            item,=self.q.available(m.now())
            self.assertEqual(item["kind"],"estimate")
            self.assertEqual(self.q.summary()["pending"],1)
            self.assertEqual(self.q.summary()["accepted"],0)
            found=self.q.receive("original")
            self.assertEqual(self.q.summary()["accepted"],0)
            self.q.accept("original",found["ref"])
            with self.assertRaisesRegex(ValueError,"主评"):
                self.q.reply("original",found["ref"],"clear","进度持续变化")
            self.q.reply("original",found["ref"],"clear","准备中，继续等候",basis="主评未发令，尚无异常")
            self.assertEqual(self.q.summary()["clear"],1)
            self.assertFalse(self.q.available(m.now()))
        self.time(estimate+6,"R3")
        self.time(estimate+7,"R2")
        with patch.object(m,"now",return_value=at+10):
            self.q.tick()
            self.assertFalse(self.q.available(m.now()))
            self.assertFalse(self.q.advice("R2"))
            self.assertEqual(self.q.summary()["events"],1)

    def test_A16_real_wait_process_no_lead_call(self):
        self.blocked_path()
        self.time(0,"R2")
        data=timing.read(self.root,self.s,self.specs)
        # Simulate previously accumulated work, leave the last second to the real clock.
        data["rows"]["R2"]["elapsed"]=data["rows"]["R2"]["estimate_s"]-.85
        m.write(self.frozen/"task-time.json",dict(data,checksum=digest(data)))
        token=(self.frozen/"state.sha256").read_bytes()
        started=time.monotonic()
        job=subprocess.run([sys.executable,"-B","review_support.py","--root",str(self.root),"wait",
                            "--thread","original","--seconds","6"],capture_output=True,text=True,
                           cwd=m.Path(__file__).resolve().parent,timeout=10)
        self.assertEqual(job.returncode,0,job.stdout+job.stderr)
        self.assertGreater(time.monotonic()-started,.5)
        self.assertEqual(json.loads(job.stdout)["event"]["kind"],"estimate")
        self.assertEqual(token,(self.frozen/"state.sha256").read_bytes())
        self.assertEqual(self.q.summary()["accepted"],0)

    def test_A17_merge_receipt_failure_busy_and_advice(self):
        a=self.flow("request",task="R2",problem="输入未发",obstacle="editor",context="旧值存在")["event"]
        from review_flow_io import edit
        with edit(self.root,self.s) as b:
            auto=b.event("R2","stalled","控件状态",obstacle="editor",context="失焦")
        self.assertEqual(a,auto)
        with self.assertRaises(ValueError):
            self.q.receive("other")
        self.q.delivery(a,"failed","测试断线")
        self.assertTrue(self.q.summary()["escalate"])
        x=self.q.receive("original")
        self.assertEqual(x["contexts"],["旧值存在","失焦"])
        self.q.accept("original",a)
        self.flow("request",task="R2",problem="输入未发",obstacle="editor",context="补原件")
        self.assertFalse(self.q.receive("original"))
        self.assertIn("补原件",self.q.row(a)["contexts"])
        self.q.reply("original",a,"advice","先核旧值，再恢复焦点",basis="回执显示未发令",expires="输入框改变")
        self.assertTrue(self.q.advice("R3"))
        self.assertIn("恢复焦点",str(self.cli("task","--brief","--id","R3")["attention"]))
        self.assertIn("恢复焦点",str(self.cli("task","--brief","--id","R3")["attention"]))
        self.flow("ack",ref=a,result="verified")
        self.assertFalse(self.q.advice("R2"))
        self.assertEqual(self.q.summary()["accepted"],1)
        self.assertFalse(self.q.receive("original"))

    def test_A17_mismatched_contact_does_not_reroute(self):
        self.flow("request",task="R2",problem="需要核查")
        self.q.receive("original")
        m.write(self.file,dict(self.contact,threadId="other"))
        with self.assertRaises(ValueError):
            self.q.receive("other")
        with self.assertRaises(ValueError):
            self.q.receive("original")

    def test_A19_A20_takeover_and_late_answer(self):
        ref=self.flow("request",task="R2",problem="一个问题")["event"]
        self.q.receive("original")
        self.q.accept("original",ref)
        self.cli("handoff","--user")
        self.assertFalse(self.q.receive("original"))
        with patch.object(m,"now",return_value=self.s["deadline"]+1):
            self.cli("status")
            before=m.sha(self.frozen/"review.md")
            self.q.reply("original",ref,"human","实际不一致",basis="旧材料",expires="已到点")
            self.assertEqual(m.sha(self.frozen/"review.md"),before)
            self.assertTrue(self.q.row(ref)["late"])
            self.assertFalse(self.q.advice("R2"))

    def test_A01_independent_packet_contains_no_lead_answer(self):
        from test_review_flow_plan import reading
        import review_support
        source=self.flow("source")["source"]
        a=reading(source,"lead")
        for rid,items in a["items"].items():
            for row in items:
                row.update(quote=source["items"][rid]["original"]["anchors"][str(row["tier"])])
        self.flow("propose",reading=a)
        def run(*args):
            return review_support.invoke(review_support.parser().parse_args(["--root",str(self.root),*args]))
        self.assertEqual(run("source"),dict(source=source))
        m.write(self.base/"independent.json",dict(a,reader="assistant"))
        run("reading","--input",str(self.base/"independent.json"))
        self.assertTrue(self.flow("compare")["reusable"])
        self.assertNotIn("identity",self.read().data["readings"])

    def test_A17_ended_waiter_prepares_one_route_never_forwards_report_text(self):
        question="不要把这一段自由文本发到 T3"
        a=self.flow("request",task="R3",problem=question)
        request=a["t3_thread_send"]
        self.assertEqual(request["threadId"],"original")
        self.assertNotIn(question,request["message"])
        self.assertEqual(self.q.summary()["delivered"],0)
        b=self.flow("request",task="R3",problem=question)
        self.assertNotIn("t3_thread_send",b)
        self.assertEqual(a["event"],b["event"])
        self.q.delivery(a["event"],"started","T3 ticket")
        self.assertEqual(self.q.summary()["delivered"],1)
        self.assertEqual(self.q.summary()["accepted"],0)

    def test_v30_report_and_auto_queue_single_accept(self):
        self.s["workflow_release"]="3.0.1"
        m.save(self.root,self.s,self.specs)
        with self.q.listen("original"):
            row={k:"测试报告" for k in ("tool","expected","actual","evidence","impact","fallback")}
            a=self.cli("report","--id","R2","--input","-",batch=row)
            self.assertNotIn("t3_thread_send",a)
            self.assertEqual(self.q.summary()["events"],1)
            self.assertEqual(a["event"],self.q.receive("original")["ref"])
            self.assertIn("attention",a)

    def test_A16_A20_headless_runtime_seals_without_spurious_alarm_or_lead(self):
        from datetime import datetime
        import fcntl
        base=self.base/"standalone"
        begin=datetime.fromtimestamp(m.now()-55).astimezone().isoformat()
        args=[sys.executable,"-B",str(m.Path(m.__file__)),"--root",str(base)]
        def call(*cmd):
            r=subprocess.run(args+list(cmd),capture_output=True,text=True,timeout=8)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            return json.loads(r.stdout)
        p=call("init","--model","test","--serial","dev","--pkg","app","--rubric",str(self.rub),
               "--flow","enforce","--minutes","1","--started-at",begin)
        self.assertTrue(p.get("timer"),p)
        call("task","--id","R1","--brief")
        current,spec=m.snapshot(base)
        data=timing.read(base,current,spec)
        data["rows"]["R1"]["elapsed"]=data["rows"]["R1"]["estimate_s"]-.5
        m.write(base/"review/task-time.json",dict(data,checksum=digest(data)))
        end=time.monotonic()+8
        # settle() holds this lock across state, report and seal. Reading 'closed'
        # in the middle of that write does not yet give us a consistent snapshot.
        while time.monotonic()<end:
            with (base/".review.lock").open("rb") as lock:
                try:
                    fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    final=m.snapshot(base)[0]
                    if final.get("closed"):
                        b=m.read(base/"review/flow.json")
                        break
            time.sleep(.1)
        else:
            self.fail("计时进程未在限时内完成交稿")
        self.assertTrue(final.get("closed"))
        self.assertEqual(current["deadline"],final["deadline"])
        self.assertFalse(b["events"],"超过预估但没有停滞信号，不打断助手")
        self.assertEqual(b["seal"]["report"],m.sha(base/"review/review.md"))
        self.assertFalse((base/"review/view.url").exists())

    def test_A19_probe_requires_exact_assigned_machine_before_first_read(self):
        import review_probe
        from test_review_segment import Double
        dev=Double("adb")
        def capture(serial="aid"):
            return review_probe.capture(self.root,self.s,"adb",serial,self.a)
        with patch.object(review_probe.transport,"Device",dev.make):
            with self.assertRaises(ValueError):
                capture()
            m.write(self.file,dict(self.contact,assistantSerial="aid"))
            for serial in ("alternate","dev"):
                with self.assertRaises(ValueError):
                    capture(serial)
            other=self.base/"other.hap"
            other.write_bytes(b"other")
            with self.assertRaises(ValueError):
                review_probe.capture(self.root,self.s,"adb","aid",other)
            self.assertEqual(dev.reads,0)
            self.assertEqual(capture()["serial"],"aid")
            def change():
                self.cli("handoff","--user")
                self.cli("handoff","--release")
            dev.override=change
            with self.assertRaises(ValueError):
                capture()
            self.assertEqual(dev.reads,1)

    def test_A17_automatic_stall_offers_original_route_and_status_never_consumes(self):
        p=dict(task="R2",target="编辑器",method="输入",premise="缺焦点",outcome="empty")
        self.assertNotIn("t3_thread_send",self.flow("attempt",**p))
        two=self.flow("attempt",**p)
        self.assertEqual(two["t3_thread_send"]["threadId"],"original")
        self.assertEqual(self.q.row(two["event"])["kind"],"stalled")
        self.assertNotIn("t3_thread_send",self.cli("status"))
        self.assertNotIn("t3_thread_send",self.cli("task","--id","R2","--brief"))
        self.assertIn(two["event"],self.q.summary()["escalate"])
        self.q.delivery(two["event"],"failed","平台明确退回")
        self.flow("route",ref=two["event"],rc=1)
        retry=self.flow("route",ref=two["event"],retry="平台确认此前未送达")
        self.assertEqual(retry["t3_thread_send"]["clientRequestId"],two["t3_thread_send"]["clientRequestId"])
        self.assertEqual(self.q.summary()["delivered"],0)
        self.q.delivery(two["event"],"started","真实平台回执")
        self.assertEqual(self.q.summary()["delivered"],1)
        self.assertFalse(self.q.summary()["escalate"])

    def test_A17_idle_route_pins_recipient_before_first_receipt_and_separates_obstacles(self):
        ref=self.flow("request",task="R3",problem="输入旧值")["event"]
        self.assertEqual(self.flow("request",task="R3",problem="输入旧值")["event"],ref)
        self.assertNotEqual(self.flow("request",task="R3",problem="异步超时")["event"],ref)
        m.write(self.file,dict(self.contact,threadId="replacement"))
        with self.assertRaises(ValueError):
            self.q.receive("replacement")

    def test_A17_receipt_after_fast_business_answer_does_not_lose_host_result(self):
        ref=self.flow("request",task="R3",problem="求助")["event"]
        self.q.receive("original")
        self.q.accept("original",ref)
        self.q.reply("original",ref,"clear","已解决")
        self.q.delivery(ref,"started","平台消息先到，稍后登记")
        self.assertEqual(self.q.row(ref)["delivery"],"started")
        self.assertEqual(self.q.summary()["clear"],1)
        self.assertFalse(self.q.advice("R3"))

    def test_A17_expired_support_never_demands_wake(self):
        with patch.object(m,"now",return_value=self.s["deadline"]+.01):
            self.assertIn("停",self.q.summary()["route"])
            self.assertFalse(self.q.summary()["escalate"])

    def test_A01_export_frozen_review_and_diagnose_new_version_only(self):
        from test_review_flow_plan import reading
        import review_flow_io as io
        source=self.flow("source")["source"]
        a=reading(source,"lead")
        for rid,items in a["items"].items():
            for row in items:
                row["quote"]=source["items"][rid]["original"]["anchors"][str(row["tier"])]
        self.flow("propose",reading=a)
        self.flow("export",rc=1)
        with book.edit(self.root,self.s,"readings",live=True) as data:
            data["independent"]=dict(a,reader="aid")
        self.flow("compare")
        packet=self.flow("export")
        self.assertEqual(set(packet),{"version","fields","record","checksum"})
        self.assertNotIn(str(self.root),str(packet))
        self.assertFalse(self.flow("diff",**packet)["changes"])
        filename=self.frozen/"requirements.json"
        m.write(filename,packet)
        self.root=self.base/"b"
        def setup(rc=0):
            return self.cli("init","--model","different","--serial","other","--pkg","other.app",
                            "--rubric",self.rub,"--requirements",filename,rc=rc)
        setup()
        b=io.load(self.root,m.snapshot(self.root)[0])
        self.assertTrue(b.data["readings"]["reusable"])
        self.assertFalse(b.data["grades"])
        self.assertFalse(b.data["facts"])
        self.assertEqual(b.tasks["R2.3"]["rounds"],2)
        self.root=self.base/"c"
        rows=m.read(self.rub)
        rows[1]["anchors"]["3"]="新三档"
        m.write(self.rub,rows)
        setup(rc=1)
        self.assertFalse((self.root/"review").exists())
        self.cli("init","--model","third","--serial","third","--pkg","app","--rubric",self.rub)
        diff=self.flow("diff",**packet)
        self.assertEqual(diff["changes"],{"R2":["anchors.3"]})
        self.flow("reuse",**packet,rc=1)

    def test_A17_after_estimate_new_premise_never_revives_old_advice(self):
        self.blocked_path()
        self.time(0,"R2")
        estimate=timing.read(self.root,self.s,self.specs)["rows"]["R2"]["estimate_s"]
        with patch.object(m,"now",return_value=self.t+estimate+1):
            self.q.tick()
            ref=self.q.receive("original")["ref"]
            self.q.accept("original",ref)
            self.q.reply("original",ref,"advice","先核旧服务",basis="日志",expires="更换服务")
            self.assertTrue(self.q.advice("R2"))
            self.flow("invalidate",reason="source")
            self.assertFalse(self.q.advice("R2"))
            self.q.tick()
            self.assertFalse(self.q.available(m.now()))
            self.assertEqual(self.q.summary()["events"],1)

    def test_A13_A17_real_dependent_conflict_one_request_not_for_short_citation(self):
        fact=self.flow("fact",task="R2",subject="选项",action="保存",effect="生效",
                       files=["evidence/run.log"],level="verified")["ref"]
        for k in ("R2","R3"):
            self.flow("cite",task=k,refs=[fact],claim={"effect":"生效"},answer="已核实")
        self.assertFalse(self.q.summary()["events"])
        out=self.flow("challenge",ref=fact,reason="重启后无法复现")
        self.assertEqual(set(out["affected"]),{"R2","R3"})
        event=self.q.receive("original")
        self.assertEqual(event["kind"],"conflict")
        self.assertIn("R3",str(event["contexts"]))
        self.assertEqual(out["event"],event["ref"])
        self.assertEqual(self.q.summary()["events"],1)

    def test_A17_important_window_in_repeated_danger_reaches_support_once(self):
        self.flow("scene",task="R2.3",locks=["id:go"],window=True,next_step="保留选择")
        for i in range(3):
            self.act("--page",self.page,"--tap",self.go,rc=1)
            self.assertEqual(self.q.summary()["events"],int(i>0))
        event=self.q.receive("original")
        self.assertEqual(event["urgency"],"urgent")
        self.assertEqual(event["task"],"R2.3")
        self.assertFalse(self.dev.actions)

    def test_A17_human_decision_visible_to_coordinator_without_replacing_advice_or_score(self):
        ref=self.flow("request",task="R3",problem="需要用户决定")["event"]
        self.q.receive("original")
        self.q.accept("original",ref)
        before=m.sha(self.frozen/"review.md")
        self.q.reply("original",ref,"human","外部入口需要用户授权",basis="原件中的权限提示",expires="用户确认")
        support=self.cli("status")["attention"]["support"]
        self.assertIn(ref,support["escalate"])
        self.assertIn("用户授权",support["human"][0]["note"])
        self.assertEqual(support["human"][0]["task"],"R3")
        self.assertFalse(self.q.advice("R3"))
        self.assertEqual(m.sha(self.frozen/"review.md"),before)

    def test_Q64_recovery_separates_hypotheses_observations_and_live_facts(self):
        for level in ("hypothesis","observed","verified"):
            self.flow("fact",task="R2",subject="选项",action="保存",effect="生效",
                       files=["evidence/run.log"],level=level)
        info=self.flow("recover")
        self.assertEqual(info["attention"]["covered"],1)
        self.assertEqual(info["attention"]["fact_levels"],dict(hypothesis=1,observed=1,verified=1))
        self.assertFalse(info["facts_to_recheck"])
        self.flow("invalidate",reason="reinstall")
        info=self.flow("recover")
        self.assertEqual(info["attention"]["covered"],0)
        self.assertEqual(len(info["facts_to_recheck"]),1)

    def test_Q60_Q62_advice_details_expose_scope_and_proof_without_resending(self):
        ref=self.flow("request",task="R2",problem="首例不稳定",urgency="normal")["event"]
        self.q.delivery(ref,"started","平台已排队")
        self.q.receive("original")
        self.q.accept("original",ref)
        self.q.reply("original",ref,"advice","先核输入状态",basis="证据第七秒",expires="换安装件")
        state=(self.frozen/"flow.json").read_bytes()
        for verb in ("detail","recover"):
            x=self.flow(verb,task="R2")
            self.assertNotIn("t3_thread_send",x)
            answer=x["support_details"][ref]
            self.assertEqual(answer["basis"],"证据第七秒")
            self.assertEqual(answer["expires"],"换安装件")
            self.assertEqual(answer["delivery"],"started")
            self.assertNotIn("recipient",answer)
        self.assertEqual(self.flow("detail",task="R3")["support_details"],{})
        self.assertEqual(state,(self.frozen/"flow.json").read_bytes())
        self.flow("ack",ref=ref,result="seen")
        self.assertEqual(self.flow("detail")["support_details"][ref]["ack"],"seen")
        self.assertNotIn(ref,self.flow("recover")["support_details"])

    def test_Q62_recovery_excludes_prior_failures_after_handoff(self):
        data=dict(task="R2",target="view",method="tap",premise="无变化",outcome="empty")
        self.flow("attempt",**data)
        self.assertEqual(len(self.flow("recover")["active_failures"]),1)
        self.cli("handoff","--user")
        self.cli("handoff","--release")
        self.assertEqual(self.flow("recover")["active_failures"],{})
        self.assertEqual(len(self.flow("detail")["failures"]),1)
