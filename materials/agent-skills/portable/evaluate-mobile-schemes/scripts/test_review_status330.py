"""Role projections agree on progress, and an emitted request is never delivery."""
import unittest
import mobile_review as m
import review_flow_io as io
from unittest.mock import patch
from test_review_verification import AuditCase
import test_review_technical as tech


class Dispatch(tech.Technical):
    def test_only_action_receipts_may_consume_an_incident(self):
        report=self.report()
        self.assertLess(list(report).index("technical"),list(report).index("attention"))
        with patch.object(m,"now",return_value=m.now()+135):
            out=self.cli("status")
            self.assertEqual(out["attention"]["technical"]["owner"],"主会话")
            self.assertNotIn("manager_notice",out)
            self.assertFalse(list(self.frozen.glob("incident-*.json")))
            self.assertIn("manager_notice",self.cli("task","--id","R2","--brief"))

    def test_real_negative_platform_receipt_is_visible_without_establishing_a_technical_route(self):
        ref=self.report()["reported"]
        m.write(self.contact,dict(m.read(self.contact),managerThreadId="parent"))
        out=self.flow("tech",ref=ref,receipt=dict(self.receipt,status="failed"),basis="平台回执显示派出失败")
        self.assertEqual(out["manager_notice"]["t3_thread_send"]["threadId"],"parent")
        self.assertNotIn("threadId",out["technical"])
        record=self.cli("status")["verification"]["support"][ref]
        self.assertEqual(record["stage"],"failed")
        self.assertFalse(record["delivered"])
        again=self.flow("tech",ref=ref,receipt=dict(self.receipt,status="failed"),basis="同一失败")
        self.assertNotIn("t3_thread_send",again["manager_notice"])
        self.flow("tech",ref=ref,receipt=dict(self.receipt,taskId="other"),rc=1)
        self.flow("tech",ref=ref,receipt=self.receipt)
        self.assertEqual(self.cli("status")["verification"]["support"][ref]["stage"],"starting")

    def test_no_implicit_receipt_and_no_ack_without_completion(self):
        ref=self.report()["reported"]
        def route():
            return self.cli("status")["verification"]["support"][ref]
        self.assertEqual(route()["stage"],"prepared")
        self.assertEqual(route()["owner"],"主评")
        self.assertFalse(route()["delivered"])
        self.flow("tech",ref=ref,receipt=self.receipt)
        self.assertEqual(route()["stage"],"starting")
        self.assertTrue(route()["delivered"])
        self.flow("tech",ref=ref,receipt=dict(self.receipt,status="running"))
        self.flow("tech",ref=ref,receipt=self.receipt)
        self.assertEqual(route()["stage"],"running")
        self.flow("tech",ref=ref,receipt=dict(self.receipt,status="completed"))
        self.assertEqual(route()["stage"],"completed")
        self.assertFalse(route()["verified"])
        self.flow("tech",ref=ref,result="verified",basis="已核入口日志，问题消失")
        self.assertTrue(route()["verified"])
        self.assertFalse(self.report()["technical"].get("delegate_task"))


class Progress(AuditCase,unittest.TestCase):
    def test_short_submission_only_projects_progress_but_saves_full_drill_down(self):
        self.begin()
        row=dict(tier=2,why="已放置",facts={"R6":self.player(),"R6.3":self.counter()})
        out=self.put(R6=row)
        self.assertNotIn("items",out["attention"]["verification"])
        detail=m.read(self.root/out["details"])
        self.assertIn("R6",detail["verification"]["items"])
        self.assertEqual(detail["verification"]["progress"],out["verification"]["progress"])

    def test_initial_grade_is_not_evidence_linked_and_short_and_long_agree(self):
        self.begin()
        self.grade()
        s=self.cli("status")
        p=s["verification"]["progress"]
        self.assertEqual(p,s["attention"]["verification"]["progress"])
        self.assertEqual([p[x] for x in ("graded","linked","reviewed","gaps","conditions")],[1,0,0,1,2])
        self.assertEqual(p["entry"],"review_mobile status")
        row=dict(tier=2,why="已经放置，高档缺文件",facts={"R6":self.player(),"R6.3":self.counter()})
        put=self.put(R6=row)
        p=self.status()["progress"]
        self.assertEqual(put["verification"]["progress"],p)
        self.assertEqual([p[x] for x in ("linked","reviewed","due")],[1,0,2])
        self.assertEqual(self.assist("brief")["verification"]["progress"],p)
        self.audit(["R6"])
        p=self.status()["progress"]
        self.assertEqual([p[x] for x in ("linked","reviewed","due")],[1,0,1])
        self.audit()
        v=self.cli("status")["verification"]
        self.assertTrue(v["items"]["R6"]["reviewed"])
        self.assertEqual([v["progress"][x] for x in ("reviewed","gaps","open")],[1,0,1])
        self.sweep()
        self.assertEqual(self.status()["progress"]["open"],0)
        import review_verification
        s,_=m.snapshot(self.root)
        review_verification.project(self.root,s)
        self.assertEqual(s["verification"]["progress"],self.status()["progress"])

    def test_unknown_does_not_manufacture_empty_gaps(self):
        from review_progress import compact
        for snap in (None,{},{"open":{}},{"progress":{"open":0}}):
            p=compact(snap)
            self.assertFalse(p["known"])
            self.assertIsNone(p["open"])
            self.assertIn("status",p["entry"])

    def test_changed_evidence_reopens_only_the_link_that_lost_integrity(self):
        self.begin()
        self.put(R6=dict(tier=2,why="二档完成",facts={"R6":self.player(),"R6.3":self.counter()}))
        self.audit()
        (self.ev/"p0.xml").write_text("changed")
        v=self.cli("status")["verification"]
        self.assertFalse(v["items"]["R6"]["linked"])
        self.assertEqual(v["items"]["R6"]["missing"],["R6"])
        self.assertIn("R6.3",v["audited"])

    def test_new_attempt_invalidates_an_old_permit_without_allowing_false_confirmation(self):
        self.begin()
        op=io.Operation(self.root,self.s,self.specs)
        ref=op.prepare("R6","tap",["builder"],"evidence/run.log",target="builder")
        op.sending(ref)
        self.flow("invalidate",reason="restart",rc=1)
        self.assertEqual(self.read().data["pending"],ref)
        with io.edit(self.root,self.s) as b:
            b.invalidate("handoff")
        with self.assertRaisesRegex(ValueError,"现场"):
            op.resolve(ref,"evidence/run.log","同名控件仍在")

    def test_view_uses_canonical_counts_and_seeks_to_only_decisive_ranges(self):
        from test_review_media_scope import MediaScope
        import progress_view
        self.begin(evidence="建议提供前后截图和录屏")
        ref=self.op()
        video=MediaScope.stub_video(self,ref)
        item=dict(finding="玩家部署完成",refs=[dict(file=video,interval=[0,.001],seen=True,at="战场右侧")])
        self.put(R6=dict(tier=2,why="部署完成，缺交付件",facts={"R6":item,"R6.3":self.counter()}))
        data=progress_view.build_state(self.root)
        self.assertEqual(data["review"]["verification"]["progress"],self.status()["progress"])
        decision=data["records"]["test"]["items"]["R6"]
        self.assertFalse(decision["missing_screenshot"])
        self.assertFalse(decision["screenshot_requirements"])
        self.assertEqual(decision["assessment"],"反例")
        self.assertEqual(decision["evidence_state"]["linked"],True)
        clip=next(v for v in decision["artifacts"] if v["path"]==video)
        self.assertEqual(clip["locations"],[dict(interval=[0,.001],at="战场右侧",tasks=["R6"])])
        self.audit()
        self.assertTrue(progress_view.build_state(self.root)["records"]["test"]["items"]["R6"]["evidence_state"]["reviewed"])


class Incidents(AuditCase,unittest.TestCase):
    def test_one_dispatch_resolves_and_recurs_only_after_renewal(self):
        from review_incidents import attach
        self.begin()
        p=self.root.parent/".mobile-contacts"/(self.root.name+".json")
        m.write(p,dict(m.read(p),managerThreadId="parent"))
        def run(**kw):
            out=dict(id="R6",**kw)
            attach(self.root,self.s,out)
            return out.get("manager_notice",{})
        first=run(restored=False,reason="拒绝再次选择，不能启动，材料文本不可转发")
        self.assertEqual(first["t3_thread_send"]["threadId"],"parent")
        self.assertFalse(first["delivered"])
        self.assertNotIn("材料文本",str(first["t3_thread_send"]))
        second=run(restored=False,reason="相同错误")
        self.assertEqual(first["ref"],second["ref"])
        self.assertNotIn("t3_thread_send",second)
        self.assertFalse(run(restored=True))
        self.assertFalse(run(reason="普通评分歧义"))
        renewed=run(restored=False)
        self.assertNotEqual(renewed["ref"],first["ref"])
        self.cli("handoff","--user")
        self.assertFalse(run(restored=False))

    def test_no_recipient_no_guess_and_only_assistant_workspace_may_change(self):
        from review_incidents import attach
        self.begin()
        out=dict(id="R6",restored=False)
        before=set(self.frozen.iterdir())
        attach(self.root,self.s,out,role="assistant")
        self.assertEqual(set(self.frozen.iterdir()),before)
        self.assertNotIn("t3_thread_send",out["manager_notice"])
        self.assertIn("主会话",out["manager_notice"]["next"])


class Focus(AuditCase,unittest.TestCase):
    def test_detail_scopes_both_levels_and_materials_but_preserves_global_progress(self):
        from test_tier3_review import spec
        self.init(*(spec(i,"复测") for i in range(1,13)))
        state,rules=m.snapshot(self.root)
        contact=self.root.parent/".mobile-contacts"/(self.root.name+".json")
        contact.parent.mkdir()
        m.write(contact,dict(root=str(self.root),threadId="original",assistantSerial="assistant"))
        conditions={rid:[dict(key="base",tier=2,quote="达标",goal=rid+"基线"),
                    dict(key="again",tier=3,quote="复测",goal=rid+"复测")] for rid in rules}
        self.flow("propose",reading=dict(reader="first",rubric=state["rubric_sha"],items=conditions))
        self.assist("reading",data=dict(reader="aid",rubric=state["rubric_sha"],items=conditions))
        view=self.cli("flow","detail","--id","R1")
        self.assertEqual(set(view["tasks"]),{"R1","R1.3"})
        self.assertEqual(set(view["verification"]["open"]),{"R1","R1.3"})
        self.assertEqual(view["verification"]["progress"]["total"],12)
        self.assertNotIn("R10基线",str(view))
        self.assertIn("R10基线",str(self.flow("detail")))
        self.assertEqual(list(self.cli("flow","detail","--id","R1.3")["tasks"]),["R1.3"])

    def test_a_large_open_list_is_in_details_not_the_default_start_receipt(self):
        from test_tier3_review import spec
        first=self.init(*(spec(i,"复测") for i in range(1,13)))
        self.assertGreater(len(m.read(self.root/first["details"])["attention"]["open"]),8)
        self.assertNotIn("open",first["attention"])
        self.assertGreater(first["attention"]["remaining"],8)
