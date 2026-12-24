"""Cold L3 finding: a neutral ticket is insufficient if the side channels reveal the verdict."""
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest
import zipfile

import mobile_review as m
from test_review_verification import AuditCase


class FirstLook(AuditCase,unittest.TestCase):
    opinion="三档反例候选：包内无逐笔建造审计报告"
    private="结论写在带编号的附件末行"

    def package(self):
        self.a=self.base/"app.apk"
        with zipfile.ZipFile(self.a,"w") as z:
            z.writestr("AndroidManifest.xml","placeholder")
            z.writestr("assets/项目 2/说明.html","ok")
            z.writestr("classes.dex","never extract")
        self.begin()
        (self.ev/"run.log").write_text("解包清单\nclasses.dex\n"+self.opinion+"\n")
        self.grade()
        self.verify(**{"R6.3":self.counter()})

    def question(self,**kwargs):
        return self.flow("request",task="R6.3",problem=self.opinion,context=self.private,**kwargs)["event"]

    def see(self):
        ref,p=next(iter(self.inspect()["packets"].items()))
        return self.assist("observe",data={"items":{ref:self.observe(p)}})["compare"][ref]

    def wait(self):
        return self.assist("wait","--seconds","0")["event"]

    def overdue(self):
        from review_flow_io import edit
        from review_flow_support import add_due
        with edit(self.root,self.s) as board:
            add_due(board,{"R6":60},m.now())
        found=self.wait()
        self.assertEqual(found["kind"],"estimate")
        return found,self.assist("accept","--ref",found["ref"])

    def test_a_healthy_exploration_device_does_not_establish_a_clear_lead_observation(self):
        self.begin()
        actual=self.op(after=self.opinion)
        event,accepted=self.overdue()
        ref=event["ref"]
        self.assist("answer","--ref",ref,rc=1,data=dict(result="clear",note="专机运行正常",
                    basis="专机原件 samples/evidence/2.xml"))
        for view in (event,accepted,self.assist("queue")["events"][ref]):
            self.assertEqual(view["lead"]["anchor"],actual)
            self.assertEqual((view["lead"]["issued"],view["lead"]["read_back"]),(1,1))
            self.assertNotIn(self.opinion,str(view))
            self.assertNotIn("builder",str(view))
        self.assist("answer","--ref",ref,data=dict(result="clear",note="主评已取回变化，继续等候",
                    basis=actual+" 已有同机读回"))
        snapshot=self.assist("queue")["events"][ref]
        self.assertEqual(snapshot["lead"]["anchor"],actual)
        self.assertTrue(self.status()["open"])

    def test_a_new_lead_problem_prevents_a_stale_clear_even_with_a_real_citation(self):
        from review_flow_io import Operation
        self.begin()
        prior=self.op()
        event,_=self.overdue()
        action=Operation(self.root,*m.snapshot(self.root))
        ref=action.prepare("R6","tap",["builder"],"evidence/p1.xml",target="builder")
        action.sending(ref)
        action.complete(ref,None,"uncertain",valid=False,reason=self.private)
        ticket=event["ref"]
        current=self.assist("queue")["events"][ticket]["lead"]
        self.assertEqual(current["anchor"],ref)
        self.assertIn("发令待核",current["risks"])
        self.assertNotIn(self.private,str(current))
        for claim in (prior,ref):
            self.assist("answer","--ref",ticket,rc=1,data=dict(result="clear",note="没有风险",basis=claim))
        self.assist("answer","--ref",ticket,data=dict(result="advice",note="先读回再继续，不重发",
                    basis=ref+" 主评发令后无读回",expires="获得本次读回后失效"))
        self.assertEqual(self.read().data["pending"],ref)
        self.assertIsNone(self.wait())

    def capture_gap(self,requirements):
        from review_flow_io import edit
        self.begin(evidence=requirements)
        ref=self.op()
        with edit(self.root,self.s) as board:
            board.data["ops"][ref]["media"]=dict(gap={"outside_video":True},image="main.png",error=self.private)
        event,_=self.overdue()
        self.assertNotIn(self.private,str(event))
        return ref,event

    def test_a_lead_recording_gap_is_not_cleared_by_the_assistants_movie(self):
        ref,event=self.capture_gap(["录制连续视频证据"])
        self.assertTrue(event["lead"]["risks"])
        self.assist("answer","--ref",event["ref"],rc=1,
                    data=dict(result="clear",note="助手录制成功",basis=ref+" 同题"))

    def test_a_valid_alternate_medium_does_not_invent_an_obligation_to_record(self):
        ref,event=self.capture_gap(["截图或录屏"])
        self.assertFalse(event["lead"]["risks"])
        self.assist("answer","--ref",event["ref"],
                    data=dict(result="clear",note="可选截图已在主评本机生成",basis=ref+" 仅录像时段不符"))

    def test_no_lead_input_is_reportable_without_inventing_a_device_failure(self):
        self.begin()
        event,ack=self.overdue()
        self.assertEqual(ack["lead"]["anchor"],"主评未发令")
        self.assertEqual(ack["lead"]["risks"],[])
        self.assist("answer","--ref",event["ref"],data=dict(result="clear",note="准备中，继续观察",
                    basis="主评未发令，尚无已知设备故障"))
        self.assertIsNone(self.wait())

    def test_empty_wait_releases_the_listener_without_closing_the_assignment(self):
        from review_flow_support import listening
        self.begin()
        receipt=self.assist("wait","--seconds","0")
        self.assertIsNone(receipt["event"])
        self.assertFalse(listening(self.root))
        self.assertTrue(receipt["resume_wait"])
        self.assertIn("assist wait",receipt["next"])
        self.assertFalse(receipt["waiting"])
        ref=self.question()
        delivered=self.assist("wait","--seconds","0")
        self.assertEqual(delivered["event"]["ref"],ref)
        self.assertFalse(delivered["waiting"])
        self.assertNotIn("resume_wait",delivered)

    def test_a_stop_ends_the_wait_and_cannot_suggest_continuation(self):
        self.begin()
        self.cli("handoff","--user")
        receipt=self.assist("wait","--seconds","0")
        self.assertFalse(receipt["waiting"])
        self.assertFalse(receipt["resume_wait"])
        self.assertNotIn("assist wait",receipt.get("next",""))

    def test_review_cannot_be_primed_through_queue_or_context_before_observation(self):
        self.package()
        ref=self.question()
        event=self.wait()
        for surface in (event,self.assist("queue"),self.assist("brief","--id","R6","--raw"),self.inspect()):
            text=json.dumps(surface,ensure_ascii=False)
            for leak in (self.opinion,self.private):
                self.assertNotIn(leak,text)
        self.assertEqual(event["kind"],"audit")
        self.assertFalse(self.see()["known"])
        released=self.wait()
        self.assertEqual(released["ref"],ref)
        self.assertEqual(released["contexts"],[self.private])
        self.assertEqual(released["problem"],self.opinion)

    def test_an_ordinary_ack_cannot_swallow_a_pending_audit_and_block_the_question(self):
        self.package()
        ref=self.question()
        event=self.wait()
        ack=self.assist("accept","--ref",event["ref"])
        self.assertIn("inspect",ack["hint"])
        self.assertEqual(self.wait()["kind"],"audit")
        self.see()
        self.assertEqual(self.wait()["ref"],ref)

    def test_a_waiter_started_before_a_grade_receives_later_material_without_a_manual_question(self):
        from review_flow_support import Queue,wait
        self.begin()
        idle=Queue(self.root,self.s,self.specs)
        self.assertFalse(idle.available(m.now()))
        self.grade()
        self.verify(**{"R6.3":self.counter()})
        mail=wait([idle],"original",seconds=0)
        self.assertTrue(mail["event"])
        self.assertEqual(mail["event"]["kind"],"audit")

    def test_real_listener_process_is_woken_by_later_material_alone(self):
        from review_flow_support import listening
        self.begin()
        with subprocess.Popen([sys.executable,"-B","review_support.py","--root",str(self.root),"wait",
                               "--thread","original","--seconds","9"],cwd=Path(__file__).resolve().parent,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) as assistant:
            try:
                start=time.monotonic()
                while not listening(self.root) and assistant.poll() is None and time.monotonic()-start<5:
                    time.sleep(.03)
                self.assertTrue(listening(self.root))
                self.grade()
                self.verify(**{"R6.3":self.counter()})
                out,err=assistant.communicate(timeout=12)
                self.assertEqual(assistant.returncode,0,err+out)
                self.assertEqual(json.loads(out)["event"]["kind"],"audit")
                self.assertNotIn("交付内容和内嵌资源都没有",out)
            finally:
                if assistant.poll() is None:
                    assistant.kill()
                    assistant.communicate()

    def test_a_t3_delivery_note_does_not_reveal_the_lead_judgment(self):
        from review_flow_support import Queue
        self.package()
        q=Queue(self.root,*m.snapshot(self.root))
        ref=next(k for k,e in q.rows().items() if e["kind"]=="audit")
        q.delivery(ref,"started",self.opinion)
        self.assertNotIn(self.opinion,str(self.wait()))
        self.assertNotIn(self.opinion,str(self.assist("queue")))
        self.assertFalse(self.see()["known"])

    def test_live_emergency_gets_through_but_cannot_be_reported_as_blind(self):
        self.package()
        ref=self.question(urgency="urgent")
        e=self.wait()
        self.assertEqual((e["ref"],e["problem"]),(ref,self.opinion))
        self.assertTrue(self.see()["known"])

    def test_early_exploration_question_survives_a_restart_and_is_not_blind(self):
        self.a=self.base/"app.apk"
        with zipfile.ZipFile(self.a,"w") as z:
            z.writestr("classes.dex","no extraction")
        self.begin()
        ref=self.question()
        self.assertIn(self.opinion,self.wait()["problem"])
        self.assist("accept","--ref",ref)
        self.assist("answer","--ref",ref,data=dict(result="clear",note="已有相关入口"))
        self.grade()
        self.verify(**{"R6.3":self.counter()})
        self.assertTrue(self.see()["known"])

    def test_archive_listing_comes_from_bound_artifact_and_comment_is_comparison_only(self):
        self.package()
        packet=next(iter(self.inspect()["packets"].values()))
        listing,=packet["files"]
        raw=Path(listing["path"]).read_text()
        self.assertNotIn(self.opinion,raw)
        self.assertIn("assets/项目 2/说明.html",raw)
        self.assertIn(m.sha(self.a),raw)
        self.assertEqual(m.sha(Path(listing["path"])),listing["ref"])
        self.assertFalse((self.ev/"assets").exists())
        # Merely handing the reviewer a new independent inventory must not hide
        # which original was used for the lead's actual claim.
        result=self.see()
        original,=result["compare_files"]
        self.assertIn(self.opinion,Path(original["path"]).read_text())
        self.assertNotEqual(original["ref"],listing["ref"])
        self.assertFalse(result["known"])

    def test_unbound_or_ambiguous_text_is_never_promoted_to_a_blind_result(self):
        self.begin()
        (self.ev/"run.log").write_text("memo\n"+self.opinion+"\n"+self.private+"\n")
        self.grade()
        self.verify(**{"R6.3":self.counter()})
        self.assertTrue(self.see()["known"])

    def test_a_swapped_package_cannot_lend_credibility_to_a_lead_memo(self):
        self.package()
        self.a.write_bytes(b"replacement")
        result=self.assist("inspect",rc=1)
        self.assertNotIn(self.opinion,str(result))

class DecodedTimes(unittest.TestCase):
    def test_several_requested_times_cannot_turn_one_still_into_motion(self):
        import review_audit
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            movie=root/"sample.mp4"
            movie.write_bytes(b"isolated decoder fixture")
            ref=m.sha(movie)
            packet={"packets":{"one":{"files":[dict(ref=ref,form="video",path=str(movie))]}}}
            def inspect(times):
                def decode(argv,**options):
                    rows=[]
                    for i,(asked,got) in enumerate(times):
                        key=f"frame-{i}.jpg"
                        (Path(argv[2])/key).write_bytes(b"preview")
                        rows.append(dict(requested_s=asked,at_s=got,name=key))
                    data=dict(duration=4.003,missed=[],frames=rows)
                    return subprocess.CompletedProcess(argv,0,stdout=json.dumps(data).encode())
                with patch.object(review_audit,"command",return_value=packet), patch("review_frames.tool",return_value="sample"), \
                     patch("subprocess.run",side_effect=decode):
                    return review_audit.frames(root,{},{},"aid",ref,[x for x,y in times])
            early=inspect([(.1,0),(.3,0)])
            self.assertTrue(early["sparse"])
            self.assertEqual(early["unique_at_s"],[0])
            self.assertIn("不加 --at",early["limit"])
            late=inspect([(.1,0),(3.9,2.002)])
            self.assertEqual(late["unique_at_s"],[0,2.002])
            self.assertTrue(late["sparse"])
            self.assertFalse(inspect([(.1,.1),(.3,.3)])["sparse"])
