"""Outcome-based regressions for the condition ledger and the release decision."""
from contextlib import redirect_stdout
import copy
from io import StringIO
import json
import unittest
from unittest.mock import patch

import mobile_review as m
import review_support
from test_review_flow_tools import Managed, spec

REF = {"file":"evidence/run.log", "at":"L2-L3"}
BASIC = dict(key="player", tier=2, quote="玩家放置", goal="玩家放置完成", object="玩家", kind="effect")
EXTRA = dict(key="audit", tier=3, quote="建造审计文件", goal="建造审计文件", kind="delivery")


class Candidate(Managed):
    def begin(self, basic=None, extra=None, evidence=None, *, merged=True):
        r = spec(6, "建造审计文件")
        r["anchors"]["2"] = "玩家放置、退款、显示恢复与作业恢复、旧端对照"
        if evidence:
            r["evidence"] = evidence
        self.init(r)
        self.s, self.specs = m.snapshot(self.root)
        path = self.root.parent/".mobile-contacts"/(self.root.name+".json")
        path.parent.mkdir()
        m.write(path,dict(root=str(self.root),threadId="original",assistantSerial="assistant"))
        self.first = dict(reader="lead",rubric=self.s["rubric_sha"],
                          items={"R6":(basic or [BASIC])+(extra or [EXTRA])})
        self.second = dict(copy.deepcopy(self.first),reader="assistant")
        if merged:
            self.flow("propose",reading=self.first)
            self.assist("reading",data=self.second)

    def assist(self,verb,*args,data=None,rc=0):
        out=StringIO()
        if verb not in ("reading","source","brief","sample","checked","expand"):
            args=("--thread","original",*args)
        with patch("sys.stdin",StringIO(json.dumps(data))),redirect_stdout(out):
            code=review_support.main(["--root",str(self.root),verb,*args])
        self.assertEqual(code,rc,out.getvalue())
        return json.loads(out.getvalue())

    def status(self):
        return self.cli("status")["attention"]["verification"]

    def verify(self,**items):
        return self.flow("verify",items=items)["checked"]

    def grade(self, **more):
        trial=self.claim("反例")
        trial["checks"][0]["file"]=REF["file"]
        return self.put(R6=self.row(2,tier3=trial,**more))

    def counter(self):
        return dict(outcome="counter",refs=[REF],finding="交付内容和内嵌资源都没有审计文件",
                    premise="交付包目录与内嵌资源已穷举",scope="完整清单、内嵌资源与格式",conflict="未提供要求的文件")


class Coverage(Candidate,unittest.TestCase):
    def test_two_readings_merge_when_second_arrives_without_a_compare_command(self):
        self.begin(merged=False)
        self.flow("propose",reading=self.first)
        self.assertIn("R6",self.status()["unreviewed"])
        self.assertNotIn("lead",json.dumps(self.assist("source")))
        self.assist("reading",data=self.second)
        self.assertTrue(self.read().data["readings"]["reusable"])
        self.assertFalse(self.status()["unreviewed"])
        self.assertEqual(self.read().tasks["R6"]["condition"]["object"],"玩家")

    def test_late_reading_dispute_and_missing_branch_survive_existing_grade(self):
        self.begin(merged=False)
        self.flow("propose",reading=self.first)
        self.grade()
        self.second["items"]["R6"].append(dict(key="refund",tier=2,quote="退款",goal="取消后恢复余额"))
        self.assist("reading",data=self.second)
        self.assertEqual(self.status()["disputes"],["R6"])
        self.flow("compare",decisions={"R6":dict(choice="second",reason="原文要求退款，缺此无法核实")})
        self.assertIn("R6.2.refund",self.status()["open"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_provisional_grades_and_defer_cannot_consume_a_player_opportunity(self):
        self.begin()
        self.grade(inferred="待主评机验证玩家部署")
        self.flow("defer",task="R6",reason="counterexample",missing="三档缺少建造审计文件",
                  resume="补交建造审计文件后再查",evidence=["evidence/run.log"])
        self.grade(review="已采纳")
        view=self.status()
        self.assertIn("玩家放置",str(view["open"]["R6"]))
        self.assertIn("R6.3",view["open"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.assertEqual(m.snapshot(self.root)[0]["items"]["R6"]["tier"],2)
        self.assertIn("玩家放置",(self.frozen/"review.md").read_text())

    def test_mutable_static_inventory_and_other_role_cannot_establish_runtime_effect(self):
        self.begin()
        for ref in (REF, {"file":"samples/ok.xml","at":"L1"}):
            result=self.verify(R6=dict(outcome="verified",refs=[ref],finding="我方已部署"))
            self.assertIn("gap",result["R6"])
        self.assertIn("R6",self.status()["open"])

    def test_unconfirmed_action_and_inference_text_do_not_suppress_obligations(self):
        self.begin(basic=[dict(BASIC,kind="state")])
        import review_flow_io
        with review_flow_io.edit(self.root,self.s) as b:
            b.data["ops"]["w"] = dict(task="R6",status="uncertain",method="input",epoch=0,serial="dev")
            b.data["pending"]="w"
        self.grade()
        self.assertIn("operation",self.status()["open"])
        self.assertIn("R6",self.status()["open"])

    def test_deleting_or_renaming_an_exception_leaves_the_same_gap(self):
        self.begin()
        self.grade()
        self.flow("block",task="R6",reason="无法完成缺少三档审计",premise="没有审计",evidence=["evidence/run.log"])
        self.assertIn("R6",self.status()["open"])
        self.assertIn("gap",self.verify(R6=dict(outcome="blocked",refs=[REF],finding="没有审计"))["R6"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_deadline_keeps_condition_and_original_score_while_ending_without_aid(self):
        self.begin()
        self.grade()
        before=m.snapshot(self.root)[0]
        with patch.object(m,"now",return_value=before["deadline"]+.2):
            self.cli("status")
        saved=m.snapshot(self.root)[0]
        self.assertTrue(saved["closed"])
        self.assertEqual(saved["deadline"],before["deadline"])
        self.assertEqual(saved["items"]["R6"]["tier"],2)
        self.assertIn("R6",saved["verification"]["open"])
        self.assertIn("玩家放置",(self.frozen/"review.md").read_text())

class AuditCase(Candidate):
    def op(self, before="待部署 1 玩家 0", after="待部署 0 玩家 1", verdict="matched", name="p"):
        from review_flow_io import Operation
        from test_review_targets import xml,item
        path="evidence/"+name
        (self.root/(path+"0.xml")).write_text(xml(item("builder",before)))
        op=Operation(self.root,*m.snapshot(self.root))
        ref=op.prepare("R6","tap",["builder"],path+"0.xml",target="builder")
        op.sending(ref)
        (self.root/(path+"1.xml")).write_text(xml(item("builder",after)))
        op.complete(ref,path+"1.xml",verdict)
        return ref

    def player(self,**extra):
        return dict(outcome="verified",op=self.op(**extra),object="玩家",finding="玩家已部署")

    def observe(self,packet,**updates):
        return dict(dict(known=False,boundary="本机操作前后，仅限实际列出的对象",
                         seen=[dict(ref=r["ref"],at="目标控件或第 2 行",observed="核对前后玩家数量和待部署记录" if
                                    r["form"]=="tree" else "清单覆盖交付目录，未列出审计附件")
                               for r in packet["files"]]),**updates)

    def inspect(self):
        return self.assist("inspect")

    def audit(self,choose=None,decision="fits",**more):
        packets=self.inspect()["packets"]
        selection={k:x for k,x in packets.items() if not choose or x["task"] in choose}
        self.assertTrue(selection)
        observations={k:self.observe(p) for k,p in selection.items()}
        self.assist("observe",data=dict(items=observations))
        reviewed={k:dict(decision=decision,basis="所引对象及前提与原件位置相符",**more) for k in selection}
        return self.assist("audit",data=dict(items=reviewed))

    def sweep(self):
        receipt=self.inspect()["sweep"]
        return self.assist("sweep",data=dict(version=receipt["version"],gaps={},
                         scope="逐条核对原表、设备操作及尚未覆盖的条件"))


class Interlock(AuditCase,unittest.TestCase):
    def test_review_pending_is_not_a_second_request_to_repeat_business_work(self):
        self.begin()
        self.grade()
        self.verify(R6=self.player())
        self.assertIn("R6",self.status()["open"])
        self.assertEqual(self.read().next()["task"],"R6.3")
        self.verify(**{"R6.3":self.counter()})
        self.assertIsNone(self.read().next()["task"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.audit(["R6"],decision="mismatch",gap="只看到待部署变化",next="核对玩家数量")
        self.assertEqual(self.read().next()["task"],"R6")

    def test_waiting_for_an_audit_must_not_release_a_protected_scene(self):
        self.begin()
        self.grade()
        self.flow("scene",task="R6.3",locks=["text:退出"],window=True,onsite=True,
                  next_step="保留现场")
        self.verify(**{"R6.3":self.counter()})
        self.assertEqual(self.read().next()["task"],"R6.3")
        self.assertNotEqual(self.read().policy("R6",leave=True)["level"],"allow")

    def test_finished_business_work_calls_for_only_the_actual_remaining_review(self):
        self.begin()
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.audit()
        result=self.cli("finish",rc=1)
        self.assertIn("查漏",result["blocked"])
        self.assertNotIn("三档复查未完成",result["blocked"])
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])

    def test_assistant_must_first_see_unlabelled_current_material(self):
        self.begin()
        self.grade()
        self.verify(**{"R6.3":self.counter()})
        packet=self.inspect()
        text=json.dumps(packet,ensure_ascii=False)
        for leak in ("evidence/run.log","交付内容和内嵌资源都没有","反例","我方已部署","选择结果可定位"):
            self.assertNotIn(leak,text)
        key,=packet["packets"]
        self.assist("audit",data=dict(items={key:dict(decision="fits",basis="与主评一致")}),rc=1)
        self.assist("observe",data=dict(items={key:dict(known=False,seen=[],boundary="赞同")}),rc=1)
        self.assertIn("R6.3",self.status()["open"])
        self.assertEqual(self.cli("status")["tier3_gate"]["pending"],["R6"])
        self.assertNotIn("tier",self.assist("brief","--id","R6")["selected"]["R6"].get("row") or {})

    def test_audited_counter_does_not_cover_basic_then_own_player_proof_allows_release(self):
        self.begin()
        self.grade()
        self.verify(**{"R6.3":self.counter()})
        self.audit()
        self.assertNotIn("R6.3",self.status()["open"])
        self.assertIn("R6",self.status()["open"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.verify(R6=self.player())
        self.audit()
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.sweep()
        self.assertFalse(self.status()["open"])
        self.assertTrue(self.cli("finish")["closed"])
        self.assertEqual(self.cli("verify")["tier3_gate"]["results"]["反例"],["R6"])
        self.assertEqual(self.read().data["seal"]["open"],{})

    def test_mismatch_keeps_only_the_disputed_branch_open(self):
        self.begin()
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.audit(["R6.3"])
        self.audit(["R6"],"mismatch",gap="只有邻港风机",next="先在北岸放置我方风机")
        self.assertIn("北岸",str(self.status()["open"]["R6"]))
        self.assertNotIn("R6.3",self.status()["open"])
        self.assertEqual(self.inspect()["packets"],{})
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_targeted_replacement_and_cosmetic_change(self):
        self.begin()
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.audit()
        self.put(R6={"review":"改排版，不改变主张"})
        self.assertEqual(self.inspect()["packets"],{})
        self.verify(**{"R6.3":dict(self.counter(),refs=[dict(REF,at="L4")])})
        self.assertEqual([p["task"] for p in self.inspect()["packets"].values()],["R6.3"])
        self.assertIn("R6.3",self.status()["open"])
        self.assertNotIn("R6",self.status()["open"])

    def test_dispute_is_not_wiped_by_representing_identical_material(self):
        self.begin()
        self.grade()
        self.verify(**{"R6.3":self.counter()})
        self.audit(["R6.3"],"mismatch",gap="未查内嵌附件",next="核对 APK 资源目录")
        self.verify(**{"R6.3":self.counter()})
        self.assertIn("APK",self.status()["open"]["R6.3"])
        self.assertEqual(self.inspect()["packets"],{})

    def test_a_limited_branch_is_neither_a_counterexample_nor_a_success_for_its_alternative(self):
        original=dict(key="original",tier=2,quote="旧端对照",goal="核实迁移前版本",alternative="source")
        snapshot=dict(original,key="snapshot",goal="核实已公开的旧端镜像")
        self.begin(basic=[original,snapshot])
        self.grade(inferred="无旧工程，镜像尚待核验")
        limit=dict(outcome="limited",refs=[REF],finding="旧工程不在本包，不涉及公开镜像",
                   premise="只检查交付目录",attempts="核对包清单",limit="工程不可得",resume="提交工程后复核")
        self.verify(**{"R6":limit,"R6.3":self.counter()})
        self.audit()
        board=self.read()
        self.assertFalse(board.tasks["R6"].get("counterexample"))
        self.assertTrue(board.tasks["R6.3"]["counterexample"])
        self.assertIn("R6.2.snapshot",self.status()["open"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_qualified_constraint_can_end_exploration_but_remains_explicit(self):
        self.begin(basic=[dict(key="original",tier=2,quote="旧端对照",goal="核实迁移前版本")])
        self.grade(inferred="旧端版本缺失，无法对照")
        exception=dict(outcome="limited",refs=[REF],finding="原件仅含迁移后版本，旧端对照未证实",
                       premise="源端工程不在本单可见范围",attempts="检查包内清单与内嵌文件",
                       limit="原产品不可访问",resume="取到旧端样本时复核")
        self.verify(**{"R6":exception,"R6.3":self.counter()})
        self.assertIn("R6",self.status()["open"])
        self.audit()
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])
        self.assertIn("对照未证实",(self.frozen/"review.md").read_text())
        self.assertNotIn("R6",self.status()["verified"])


class VisibleOutcome(AuditCase,unittest.TestCase):
    def view(self):
        import progress_view
        data=progress_view.build_state(self.root)
        self.assertNotIn("fatal_error",data)
        return data["review"],data["records"]["test"]["items"]["R6"]

    def test_progress_panel_and_finish_share_the_exact_live_gaps(self):
        self.begin()
        self.grade()
        self.verify(**{"R6.3":self.counter()})
        self.audit()
        live,item=self.view()
        current=self.status()["open"]
        self.assertEqual(live["verification"]["open"],current)
        self.assertEqual(item["condition_gaps"],current)
        self.assertNotIn("R6.3",item["condition_gaps"])
        self.assertEqual(item["tier3"]["outcome"],"反例")
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_screenshot_and_recording_are_separate_even_when_analysts_agree(self):
        self.begin(evidence=["采集同状态真实运行截图","采集连续录屏"])
        self.grade(visual_gap="录像未就绪，仅使用树")
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.audit()
        missing=self.status()["open"]
        self.assertIn("R6.image",missing)
        self.assertIn("R6.video",missing)
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_open_recording_request_does_not_point_back_to_a_disabled_legacy_command(self):
        self.begin(evidence=["采集连续录屏"])
        original=self.cli("status")["capture"]
        self.assertEqual(original["items"],["R6"])
        self.assertIn("单应用",original["hint"])
        self.assertNotIn("review_mobile record",original["hint"])

    def test_first_dynamic_action_cannot_be_issued_when_a_required_recording_is_unavailable(self):
        from test_review_segment import Double
        self.begin(evidence=["采集连续录屏"])
        self.dev=Double("adb")
        self.dev.adb=True
        page,target,_=self.remember(self.dev.generate())
        out=self.act("--page",page,"--tap",target,rid="R6",rc=1)
        self.assertFalse(self.dev.actions)
        self.assertFalse(out.get("sent"))
        self.assertIn("采集",str(out))
        self.assertIsNone(self.read().data["pending"])

    def test_counter_is_bound_to_actual_grade_material_and_not_just_a_token(self):
        self.begin()
        self.grade()
        (self.ev/"elsewhere.log").write_text("other evidence\n")
        wrong=dict(self.counter(),refs=[dict(file="evidence/elsewhere.log",at="L1")])
        result=self.verify(**{"R6.3":wrong})
        self.assertIn("gap",result["R6.3"])

    def test_changed_raw_evidence_invalidates_the_same_draft_without_reopening_others(self):
        self.begin()
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.audit()
        self.sweep()
        self.assertFalse(self.status()["open"])
        (self.ev/"p1.xml").write_text("replaced")
        gaps=self.status()["open"]
        self.assertIn("R6",gaps)
        self.assertNotIn("R6.3",gaps)
        self.assertFalse(self.cli("finish",rc=1)["closed"])


class MissingDeliverable(AuditCase,unittest.TestCase):
    def dependent(self,*,alternative=False,chain=False):
        first=[EXTRA]
        if alternative:
            first=[dict(EXTRA,alternative="files"),dict(EXTRA,key="inline",alternative="files")]
        self.begin(extra=first+[dict(EXTRA,key="open",goal="可独立打开",requires=["audit"]),
                                dict(EXTRA,key="content",goal="内容完整",requires=["open" if chain else "audit"])])
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.unavailable=dict(outcome="prerequisite",via="R6.3",premise="只有实际交付文件才能打开或核内容",
                              finding="缺交付件，未作打开或内容验证")

    def test_absent_file_can_finish_without_fabricating_open_or_content_tests(self):
        self.dependent()
        self.assertIn("gap",self.verify(**{"R6.3.open":self.unavailable})["R6.3.open"])
        self.audit()
        self.assertIn("prerequisite",self.status()["open"]["R6.3.open"])
        result=self.verify(**{key:self.unavailable for key in ("R6.3.open","R6.3.content")})
        self.assertFalse(any("gap" in r for r in result.values()))
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.assertEqual(set(self.status()["audit_due"]),{"R6.3.open","R6.3.content"})
        self.audit()
        status=self.status()
        self.assertEqual(status["prerequisites"],{"R6.3.open":"R6.3","R6.3.content":"R6.3"})
        self.assertEqual(status["verified"],["R6"])
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])

    def test_repeated_counter_under_a_disproved_condition_remains_open_with_a_way_forward(self):
        self.dependent()
        self.audit()
        self.verify(**{"R6.3.open":self.counter()})
        self.audit()
        self.assertIn("via=R6.3",self.status()["open"]["R6.3.open"])
        self.assertNotIn("R6.3.open",self.status()["verified"])
        self.verify(**{"R6.3.open":self.unavailable})
        self.assertIn("R6.3.open",self.status()["audit_due"])
        self.assertIn("R6.3.content",self.status()["open"])

    def test_all_alternate_file_locations_must_be_excluded_first(self):
        self.dependent(alternative=True)
        self.audit()
        self.assertIn("gap",self.verify(**{"R6.3.open":self.unavailable})["R6.3.open"])
        self.assertIn("R6.3.open",self.status()["open"])
        self.verify(**{"R6.3.inline":self.counter()})
        self.audit()
        self.assertNotIn("gap",self.verify(**{"R6.3.open":self.unavailable})["R6.3.open"])
        self.assertIn("R6.3.content",self.status()["open"])

    def test_a_chained_dependency_keeps_the_source_and_reopens_on_change(self):
        self.dependent(chain=True)
        self.audit()
        self.verify(**{"R6.3.open":self.unavailable})
        self.audit()
        self.verify(**{"R6.3.content":dict(self.unavailable,via="R6.3.open")})
        packet=next(iter(self.inspect()["packets"].values()))
        self.assertTrue(packet["files"])
        self.audit()
        self.assertEqual(set(self.status()["open"]),{"sweep"})
        (self.ev/"run.log").write_text("新增说明文件\\n")
        status=self.status()
        self.assertTrue({"R6.3.open","R6.3.content","R6.3"}<=set(status["open"]))
        self.assertFalse(status["prerequisites"])
        self.assertNotIn("R6",status["open"])

    def test_a_counter_in_the_upper_tier_cannot_release_a_live_lower_or_an_unrelated_branch(self):
        self.dependent()
        self.audit()
        result=self.verify(**{"R6":self.unavailable,"R6.3.open":dict(self.unavailable,via="R6.3.content")})
        self.assertTrue(all("gap" in r for r in result.values()))
        self.assertIn("R6.3.open",self.status()["open"])


class ConditionEdges(AuditCase,unittest.TestCase):
    def test_failed_base_is_usable_only_for_a_dependent_extra_requirement(self):
        self.begin(extra=[dict(EXTRA,requires=["player"])])
        self.put(R6=self.row(1,tier3=self.claim("前提失败")))
        outcome=dict(outcome="prerequisite",via="R6",premise="审计必须在实际部署后生成",finding="必要前提不成立")
        self.assertIn("gap",self.verify(**{"R6.3":outcome})["R6.3"])
        ref=self.op(after="待部署 1  玩家 0  提示合法泊位失败",verdict="mismatch")
        negative=dict(outcome="counter",premise="合法地块和已付订单",scope="合法半径内可用地块",
                      finding="合法部署失败",conflict="放置后对应玩家存量仍为零",op=ref)
        self.verify(R6=negative)
        self.audit()
        self.verify(**{"R6.3":outcome})
        self.audit()
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])

    def test_accidentally_reusing_a_static_file_as_a_timing_or_view_counter_stays_open(self):
        self.begin(extra=[dict(EXTRA,kind="timing"),dict(EXTRA,key="overlay",kind="view")])
        self.grade()
        result=self.verify(**{"R6.3":self.counter(),"R6.3.overlay":self.counter()})
        self.assertIn("gap",result["R6.3"])
        self.assertIn("gap",result["R6.3.overlay"])
        self.assertIn("R6.3.overlay",self.status()["open"])

    def test_the_first_failure_of_an_alternative_cannot_close_other_paths(self):
        self.begin(extra=[dict(EXTRA,alternative="ways"),dict(EXTRA,key="resources",alternative="ways")])
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.audit()
        self.assertIn("R6.3.resources",self.status()["open"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_an_equivalent_success_exempts_other_paths_but_not_a_protected_site(self):
        self.begin(extra=[dict(EXTRA,alternative="ways"),dict(EXTRA,key="resources",alternative="ways")])
        self.put(R6=self.row(3,tier3=self.claim("通过")))
        self.verify(**{"R6":self.player(),"R6.3":dict(outcome="verified",refs=[REF],finding="归档含审计附件")})
        self.audit()
        self.assertNotIn("R6.3.resources",self.status()["open"])
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])

    def test_same_conflict_cannot_be_reset_by_rephrasing_or_another_ticket(self):
        self.begin()
        self.grade()
        self.verify(**{"R6.3":self.counter()})
        self.audit(["R6.3"],"mismatch",gap="遗漏另一目录",next="检查内嵌目录")
        self.verify(**{"R6.3":dict(self.counter(),finding="换个说法，仍无审计文件")})
        self.assertFalse(self.inspect()["packets"])
        self.assertIn("目录",self.status()["open"]["R6.3"])

    def test_order_is_time_based_and_incomplete_paths_do_not_destroy_other_coverage(self):
        self.begin(basic=[dict(BASIC,phases=["before","after"]),
                          dict(key="worker",tier=2,quote="作业恢复",kind="effect",goal="作业恢复后继续")])
        younger=self.op(name="x")
        older=self.op(name="y")
        bad=self.verify(R6=dict(outcome="verified",ops=[older,younger],finding="按时间成功"))
        self.assertIn("gap",bad["R6"])
        self.verify(R6=dict(outcome="verified",op=younger,finding="玩家部署完成"))
        self.audit()
        self.assertNotIn("R6",self.status()["open"])
        self.assertIn("R6.2.worker",self.status()["open"])

    def test_manual_external_command_cannot_send_while_skipping_per_step_receipts(self):
        self.begin()
        import sys
        marker=self.root/"should-not-exist"
        self.cli("run","--id","R6","--node","external","--external","--manual-reason","一次性操作",
                 "--",sys.executable,"-c",f"open({str(marker)!r},'w').close()",rc=1)
        self.assertFalse(marker.exists())


class AdditionalScope(AuditCase,unittest.TestCase):
    def test_a_new_prerequisite_reopens_only_its_own_work_and_never_leaks_into_reuse(self):
        self.begin()
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.audit()
        self.sweep()
        self.assertFalse(self.status()["open"])
        exported=self.flow("export")
        result=self.flow("supplement",id="R6",condition=dict(key="refund",tier=2,quote="退款",
                         goal="退款是否入账",kind="effect"),premise="已有待部署订单",test="撤销后比较余额")
        self.assertEqual(result["task"],"R6.2.refund")
        after=self.status()
        self.assertEqual(list(after["open"]),["R6.2.refund"])
        self.assertIn("R6",after["verified"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.assertEqual(self.flow("export")["checksum"],exported["checksum"])

    def test_no_out_of_scope_supplement_even_by_the_owner(self):
        self.begin()
        self.flow("supplement",id="R6",condition=dict(key="other",tier=2,quote="网络同步",goal="跨设备"),
                  premise="同一账号",test="另一设备",rc=1)
        self.assertNotIn("R6.2.other",self.status()["open"])

    def test_a_lone_picture_does_not_document_both_sides_of_an_operation(self):
        self.begin(evidence=["采集操作前后截图"])
        agent=self.player()
        name=self.picture(agent["op"],"after",2)
        self.grade(evidence={REF["file"]:"包目录",name:"结果"},checked_media=[name])
        self.verify(**{"R6":agent,"R6.3":self.counter()})
        self.audit()
        self.assertIn("R6.image",self.status()["open"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def picture(self,ref,phase,n):
        import struct,zlib
        import review_flow_io as flow
        from review_lane import folder,rel,receipt
        def chunk(t,v):
            return struct.pack(">I",len(v))+t+v+struct.pack(">I",zlib.crc32(t+v))
        place=folder(self.root,"shot")
        file=place/"screen.png"
        file.write_bytes(b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",4,4,8,2,0,0,0))+
                         chunk(b"IDAT",zlib.compress((b"\0"+bytes([n])*12)*4))+chunk(b"IEND",b""))
        name=rel(self.root,file)
        with flow.edit(self.root,self.s) as b:
            op=b.data["ops"][ref]
            at=op["issued"]-0.00001 if phase=="before" else op["ended"]
            receipt(self.root,place,self.s,["R6"],"待核图",started=at,ended=at,frame_at=at,ready=True,
                    image=name,tree=op[phase],phase=phase)
            op.setdefault("media",{})["before_image" if phase=="before" else "image"]=name
        return name

    def test_matching_receipt_does_not_rescue_an_undecodable_original_image(self):
        import review_provenance as provenance
        self.begin(evidence=["采集操作前后截图"])
        op=self.player()["op"]
        image=self.picture(op,"before",1)
        path=self.root/image
        path.write_bytes(path.read_bytes()[:33])
        proofs=provenance.Proofs(self.read(),self.root,self.s)
        with self.assertRaises(ValueError):
            provenance.add_ref(proofs,{"gate":False},{"file":image,"at":"画面中央"})

    def test_reviewed_matched_pair_goes_to_independent_inspection_without_retyping_files(self):
        self.begin(evidence=["采集操作前后截图"])
        agent=self.player()
        a=self.picture(agent["op"],"before",1)
        z=self.picture(agent["op"],"after",2)
        self.grade(evidence={REF["file"]:"包目录",a:"玩家操作前",z:"玩家操作后"},checked_media=[a,z])
        self.verify(**{"R6":agent,"R6.3":self.counter()})
        packet=next(x for x in self.inspect()["packets"].values() if x["task"]=="R6")
        self.assertEqual(2,len([r for r in packet["files"] if r["form"]=="image"]))
        self.audit()
        self.assertNotIn("R6.image",self.status()["open"])
        self.assertNotIn("R6.media",self.status()["open"])
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])


class IndependentBrief(AuditCase,unittest.TestCase):
    def test_neutral_brief_and_final_sweep_have_enough_context_without_leaking_a_grade(self):
        self.begin()
        self.grade()
        x=self.assist("brief","--id","R6","--raw")
        self.assertNotIn("row",x["selected"]["R6"])
        self.assertNotIn("work",x)
        self.assertNotIn("实际选择",json.dumps(x,ensure_ascii=False))
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.audit()
        final=self.inspect()["sweep"]
        self.assertIn("玩家放置",str(final["conditions"]["R6"]["quote"]))
        self.assertTrue(final["operations"])
        self.assertIn("R6",final["original"])
        self.assertNotIn("why",str(final))

    def test_reviewers_cannot_use_the_neutral_video_reader_to_view_arbitrary_paths(self):
        self.begin()
        result=self.assist("frames","--ref","../key",rc=1)
        self.assertIn("原片",str(result))

    def test_assistant_can_flag_a_missing_premise_without_changing_the_lead_ledger(self):
        self.begin()
        before=(self.root/"review/state.json").read_bytes()
        issue=dict(id="R6",condition=dict(key="refund",tier=2,quote="退款",goal="是否返还"),
                   premise="订单成立",test="比较余额前后")
        ref=self.assist("supplement",data=issue)["ref"]
        self.assertEqual((self.root/"review/state.json").read_bytes(),before)
        self.assertIn(ref,self.status()["supplements"])
        self.assertTrue(any("退款" in note for note in self.status()["open"].values()))
        self.flow("supplement",ref=ref)
        self.assertIn("R6.2.refund",self.status()["open"])
        self.assertFalse(self.status()["supplements"])

class ActualAssertion(AuditCase,unittest.TestCase):
    def test_reviewer_can_compare_the_real_assertion_only_after_seeing_the_original(self):
        self.begin()
        self.grade(observed="主评只看到邻港的机械装置")
        self.verify(R6=self.player())
        before=self.inspect()["packets"]
        self.assertNotIn("邻港",str(before))
        response=self.assist("observe",data=dict(items={k:self.observe(p) for k,p in before.items()}))
        self.assertIn("邻港",str(response["compare"]))
        disclosed=self.inspect()["packets"]
        self.assertIn("邻港",str(disclosed))
        self.assertNotIn("为什么",str(disclosed))

    def test_rewriting_an_observation_cannot_inherit_a_review_of_a_different_fact(self):
        self.begin()
        self.grade(observed="已核北岸玩家放置")
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.audit()
        self.sweep()
        self.grade(observed="画面所见只有邻港风机，并未核实玩家放置")
        self.assertIn("R6",self.status()["open"])
        self.assertNotIn("R6.3",self.status()["open"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_a_single_unrelated_tree_does_not_establish_absence_from_a_package(self):
        self.begin()
        ref=self.op()
        name=self.read().data["ops"][ref]["after"]
        self.put(R6=self.row(2,evidence={name:"通用页面"},tier3=self.claim("反例")))
        check=self.verify(**{"R6.3":dict(self.counter(),refs=[dict(file=name,at="诊断页")])})
        self.assertIn("gap",check["R6.3"])
        self.assertFalse(self.inspect()["packets"])
        self.assertIn("R6.3",self.status()["open"])

    def test_a_positive_record_cannot_validate_an_incompatible_counter_grade(self):
        self.begin()
        self.grade()
        result=self.verify(**{"R6.3":dict(outcome="verified",refs=[REF],finding="已找到审计文件")})
        self.assertIn("gap",result["R6.3"])
        self.assertIn("R6.3",self.status()["open"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_identical_before_after_trees_do_not_prove_a_dynamic_change(self):
        self.begin()
        before="待部署 1 玩家 0"
        same=self.op(before=before,after=before,verdict="sent")
        result=self.verify(R6=dict(op=same,outcome="verified",finding="点过所以放置成功"))
        self.assertIn("gap",result["R6"])
        self.assertIn("R6",self.status()["open"])
        good=self.verify(R6=self.player(name="good"))
        self.assertIn("id",good["R6"])

    def test_renaming_a_snapshot_does_not_change_which_action_it_describes(self):
        self.begin()
        self.grade()
        proof=self.player()
        ref=proof["op"]
        before=self.read().data["ops"][ref]["before"]
        after=self.read().data["ops"][ref]["after"]
        first=self.verify(R6=proof)["R6"]["id"]
        (self.root/before).write_bytes((self.root/after).read_bytes())
        self.assertIn("R6",self.status()["open"])
        self.assertNotIn(first,str(self.inspect()["packets"]))


class ReleaseRace(AuditCase,unittest.TestCase):
    def ready(self):
        self.begin()
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})
        self.audit()
        self.sweep()
        self.assertFalse(self.status()["open"])

    def test_a_real_late_correction_between_release_check_and_commit_prevents_premature_publication(self):
        self.ready()
        original=m.finish
        def during_commit(*args,**kw):
            result=original(*args,**kw)
            self.assertFalse(result)
            self.assist("supplement",data=dict(id="R6",condition=dict(key="refund",tier=2,quote="退款",
                 goal="实际退回余额"),premise="用户已有待部署订单",test="核实撤销后余额"))
            return result
        with patch.object(m,"finish",side_effect=during_commit):
            answer=self.cli("finish",rc=1)
        self.assertFalse(answer["closed"])
        self.assertIn("退款",str(self.status()["open"]))
        self.assertFalse(self.read().data["seal"])

    def test_release_during_commit_by_support_retries_without_blocking_user_stop(self):
        import fcntl,review_workspace
        self.ready()
        with (review_workspace.home(self.root)/".support.lock").open("rb") as locked:
            fcntl.flock(locked,fcntl.LOCK_EX)
            self.assertFalse(self.cli("finish",rc=1)["closed"])
            self.assertTrue(self.cli("stop","--note","用户明确要求现在停止")["closed"])

    def test_a_handback_cannot_reuse_the_previous_final_sweep(self):
        self.ready()
        self.cli("handoff","--user")
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.cli("handoff","--release")
        self.assertIn("sweep",self.status()["open"])
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])


class PortableReading(Candidate,unittest.TestCase):
    def delivery(self):
        import review_requirements as req
        self.init(*[dict(spec(i,"建造审计文件"),anchors={"0":"缺失","1":"部分",
            "2":"玩家放置","3":"建造审计文件"}) for i in (6,7)])
        self.s,self.specs=m.snapshot(self.root)
        before=copy.deepcopy(self.specs)
        before["R7"]["anchors"]["1"]="旧版部分"
        old=req.freeze(before,"0"*64)
        a=dict(reader="第一次",rubric=old["rubric"],items={k:[BASIC,EXTRA] for k in before})
        b=dict(a,reader="第二次")
        return req.export(old,req.compare(old,a,b))

    def test_changed_fields_reopen_only_affected_items_and_do_not_import_history(self):
        packet=self.delivery()
        first=self.flow("carry",**packet)
        self.assertEqual(first["carried"],["R6"])
        self.assertEqual(first["unreviewed"],["R7"])
        self.assertFalse(self.read().data["verification"]["claims"])
        self.assertTrue(all(k in self.status()["open"] for k in ("R6","R6.3","R7","R7.3")))
        self.flow("export",rc=1)
        changed=dict(reader="本次主评",rubric=self.s["rubric_sha"],items={"R7":[BASIC,EXTRA]})
        self.flow("propose",reading=changed)
        self.assist("reading",data=dict(changed,reader="本次助手"))
        new=self.flow("export")
        self.assertEqual(set(new["record"]["approved"]),{"R6","R7"})
        self.assertEqual(new["record"]["rubric"],self.s["rubric_sha"])
        self.assertNotIn("evidence/",json.dumps(new))

    def test_reuse_cannot_restore_unapproved_or_tampered_conditions(self):
        packet=self.delivery()
        packet["record"]["approved"]["R6"][0]["goal"]="偷偷改动"
        self.flow("carry",rc=1,**packet)
        self.assertFalse(self.read().data["readings"].get("approved"))

    def test_renaming_the_local_key_is_not_a_dispute_but_changing_scope_is(self):
        import review_requirements as req
        self.begin(merged=False)
        source=req.freeze(self.specs,self.s["rubric_sha"])
        self.second["items"]["R6"][0]["key"]="deployment"
        self.assertTrue(req.compare(source,self.first,self.second)["reusable"])
        self.second["items"]["R6"][0]["when"]="只在已有测试存档时"
        self.assertIn("R6",req.compare(source,self.first,self.second)["disputes"])

    def test_a_supplement_must_not_silently_modify_an_imported_condition(self):
        self.begin()
        packet=self.flow("export")
        self.flow("reuse",rc=1,**packet)
        self.assertIn("R6",self.status()["open"])


class SameMaterial(AuditCase,unittest.TestCase):
    """Four outcomes, same R6 facts. No grading or review in test infrastructure."""
    def shared(self):
        self.begin()
        self.grade(inferred="专机试通，主机未核玩家")
        self.verify(**{"R6.3":self.counter()})
        self.audit()

    def surfaces(self,missing,*,can_close=False,deadline=False):
        import progress_view
        live=self.status()["open"]
        self.assertEqual(set(live),missing)
        aid=self.inspect()
        self.assertEqual(set(aid["needs"]),missing & {"R6","R6.3"})
        self.assertNotIn("推测",str(aid["needs"]))
        self.assertNotIn("专机试通",str(aid["needs"]))
        if missing:
            self.assertEqual(aid["needs"]["R6"]["quote"],"玩家放置")
        view=progress_view.build_state(self.root)
        self.assertEqual(view["review"]["verification"]["open"],live)
        self.assertEqual(view["records"]["test"]["items"]["R6"]["condition_gaps"],live)
        if deadline:
            before=m.snapshot(self.root)[0]
            with patch.object(m,"now",return_value=before["deadline"]+.1):
                self.cli("status")
        else:
            self.assertEqual(bool(self.cli("finish",rc=0 if can_close else 1)["closed"]),can_close)
        state=m.snapshot(self.root)[0]
        self.assertEqual(bool(state.get("closed")),can_close or deadline)
        self.assertEqual(state["items"]["R6"]["tier"],2)
        if state.get("closed"):
            self.assertEqual(state["verification"]["open"],live)

    def test_removed_inference_and_adoption_text_do_not_create_a_player_deployment(self):
        self.shared()
        self.grade(review="已采纳")
        self.surfaces({"R6"})

    def test_extra_delivery_counter_and_defer_leave_own_machine_opportunity_visible(self):
        self.shared()
        self.flow("defer",task="R6",reason="counterexample",missing="三档缺少建造审计文件",
                  resume="重新检查审计文件",evidence=["evidence/run.log"])
        self.surfaces({"R6"})

    def test_own_machine_success_and_current_check_release_without_180_minute_wait(self):
        self.shared()
        self.grade(observed="本机合法格的玩家数量由零变为一")
        self.verify(R6=self.player())
        self.audit()
        self.sweep()
        self.surfaces(set(),can_close=True)

    def test_deadline_carries_the_gap_and_scores_without_waiting_for_another_check(self):
        self.shared()
        self.surfaces({"R6"},deadline=True)


class IndependentReading(AuditCase,unittest.TestCase):
    def prepare_both(self):
        self.begin()
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter()})

    def test_legacy_sampling_does_not_disclose_rows_or_create_parallel_receipts(self):
        self.prepare_both()
        for cmd in [("sample",), ("checked","--file","evidence/run.log","--at","L2","--seen","清单未列附件"),
                    ("expand","--id","R6","--parent","001","--why","复核遗漏")]:
            with self.subTest(cmd=cmd):
                result=self.assist(*cmd,rc=1)
                self.assertIn("inspect",result["blocked"])
                self.assertNotIn("反例",json.dumps(result,ensure_ascii=False))
        self.assertEqual(len(self.inspect()["packets"]),2)

    def test_selected_observation_keeps_other_conditions_unseen_and_uncopied(self):
        self.prepare_both()
        import review_workspace as ws
        folder=ws.home(self.root)/"audit-material"
        result=self.assist("inspect","--id","R6.3")
        self.assertEqual(list(result["needs"]),["R6.3"])
        ref,packet=next(iter(result["packets"].items()))
        self.assertEqual(len(result["packets"]),1)
        self.assertNotIn("statement",packet)
        self.assist("observe",data={"items":{ref:self.observe(packet)}})
        self.assertEqual({p.stem for p in folder.iterdir()},{row["ref"] for row in packet["files"]})
        whole=self.assist("inspect","--id","R6")
        self.assertEqual({p["task"] for p in whole["packets"].values()},{"R6.3","R6"})
        self.assertTrue(all(("statement" in p)==(p["task"]=="R6.3") for p in whole["packets"].values()))
        self.assertIn("blocked",self.assist("inspect","--id","R67",rc=1))

    def test_unchanged_tree_plus_an_unrelated_delivery_log_is_not_a_completed_placement(self):
        self.begin()
        self.grade()
        before="待部署 1 玩家 0"
        op=self.op(before=before,after=before,verdict="sent")
        result=self.verify(R6=dict(op=op,outcome="verified",refs=[REF],finding="玩家已放置"))
        self.assertIn("gap",result["R6"])
        self.assertIn("R6",self.status()["open"])
        good=self.verify(R6=dict(self.player(name="actual"),refs=[REF]))
        self.assertIn("id",good["R6"])


class AlternativePrerequisites(AuditCase,unittest.TestCase):
    def prepare(self,*,either):
        common=dict(alternative="route") if either else {}
        left=dict(BASIC,**common)
        right=dict(BASIC,key="second",**common)
        self.begin(basic=[left,right],extra=[dict(EXTRA,requires=["player"] if either else ["player","second"])])
        self.put(R6=self.row(1,tier3=self.claim("前提失败")))
        failed=self.op(after="待部署 1  玩家 0  拒绝合法位置",verdict="mismatch")
        refusal=dict(outcome="counter",premise="合法位置、有订单",scope="当前付费对象",
                     finding="合法放置在本路径被拒绝",conflict="未能部署",op=failed)
        self.via=dict(outcome="prerequisite",via="R6",premise="审计由放置触发",finding="缺必要前提")
        self.verify(**{"R6":refusal,"R6.2.second":self.player(name="other")})
        self.audit()

    def test_one_failed_required_condition_is_sufficient_even_with_another_verified_one(self):
        self.prepare(either=False)
        self.verify(**{"R6.3":self.via})
        self.audit()
        self.assertNotIn("R6.3",self.status()["open"])
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])

    def test_failed_member_of_an_alternative_is_not_a_failed_necessary_condition(self):
        self.prepare(either=True)
        response=self.verify(**{"R6.3":self.via})
        self.assertIn("gap",response["R6.3"])
        self.assertIn("R6.3",self.status()["open"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_a_verified_equivalent_satisfies_the_dependency_without_a_false_exception(self):
        self.prepare(either=True)
        self.put(R6=self.row(3,tier3=self.claim("通过")))
        self.verify(**{"R6.3":dict(outcome="verified",finding="经另一路成功取得审计报告",refs=[REF])})
        self.audit()
        self.assertNotIn("R6.3",self.status()["open"])
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])

    def test_marking_two_paths_equivalent_does_not_abandon_a_live_onsite_opportunity(self):
        self.begin(extra=[dict(EXTRA,alternative="ways"),dict(EXTRA,key="archive",alternative="ways")])
        self.flow("scene",task="R6.3.archive",onsite=True,expensive=True,next_step="先保留本机已出现的原件")
        self.put(R6=self.row(3,tier3=self.claim("通过")))
        self.verify(**{"R6":self.player(),"R6.3":dict(outcome="verified",refs=[REF],finding="有交付附件")})
        self.audit()
        self.assertIn("R6.3.archive",self.status()["open"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])


    def test_all_failed_alternatives_remain_visible_when_the_upper_claim_attaches_its_own_log(self):
        self.begin(basic=[dict(BASIC,alternative="route"),dict(BASIC,key="second",alternative="route")],
                   extra=[dict(EXTRA,requires=["player"])])
        self.put(R6=self.row(1,tier3=self.claim("前提失败")))
        def counter(name):
            return dict(outcome="counter",premise="原订单",scope="两个合法泊位",
                        finding="实际未部署",conflict="合法放置被拒",
                        op=self.op(after="待部署 1 玩家 0 被拒 "+name,verdict="mismatch",name=name))
        self.verify(**{"R6":counter("A"),"R6.2.second":counter("B")})
        self.audit()
        self.verify(**{"R6.3":dict(outcome="prerequisite",via="R6",refs=[REF],premise="依赖实际部署",
                                       finding="两条必要替代路径都受阻")})
        packet=next(iter(self.inspect()["packets"].values()))
        self.assertEqual(sum(x["form"]=="tree" for x in packet["files"]),3)
        self.audit()
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])

class IndependentExposure(AuditCase,unittest.TestCase):
    def two(self,*,first=None,second=None):
        self.begin(basic=[BASIC,dict(BASIC,key="refund",quote="退款",goal="查退款")])
        self.grade(observed="部署完成。余额退回原值。")
        deployed=self.player()
        refund=self.player(before="玩家已付款 余额 400",after="玩家已取消 余额 1000",name="b")
        if first:
            deployed["excerpt"]=first
        if second:
            refund["excerpt"]=second
        self.verify(**{"R6":deployed,"R6.2.refund":refund})
        self.assertEqual(len(self.inspect()["packets"]),2)

    def disclose(self,*tasks):
        packets=self.inspect()["packets"]
        to_send={ref:self.observe(p) for ref,p in packets.items() if p["task"] in tasks}
        disclosed=self.assist("observe",data=dict(items=to_send))["compare"]
        return {p["task"]:p["known"] for p in disclosed.values()}

    def test_after_reading_full_statement_an_overlapping_excerpt_is_not_blind(self):
        self.two(second="余额退回原值")
        self.assertEqual(self.disclose("R6"),{"R6":False})
        self.assertEqual(self.disclose("R6.2.refund"),{"R6.2.refund":True})

    def test_distinct_excerpts_do_not_contaminate_an_unseen_claim_on_same_item(self):
        self.two(first="部署完成",second="余额退回原值")
        self.disclose("R6")
        self.assertFalse(self.disclose("R6.2.refund")["R6.2.refund"])

    def test_all_observations_in_one_submission_precede_disclosure(self):
        self.two()
        self.assertEqual(self.disclose("R6","R6.2.refund"),{"R6":False,"R6.2.refund":False})

    def test_inference_cannot_bypass_independent_review_via_ordinary_sampling(self):
        import review_audit
        self.begin(basic=[BASIC,dict(BASIC,key="refund",quote="退款",kind="state")])
        board=self.read()
        claim=dict(condition="0001",record=dict(outcome="verified"),evidence=dict(records=[]),
                   statement=dict(observed="只见到历史余额"))
        self.assertFalse(review_audit.required(board,"R6.2.refund",claim))
        claim["statement"]["inferred"]="预计重新进入后仍会到账"
        self.assertTrue(review_audit.required(board,"R6.2.refund",claim))

class WholeClaim(AuditCase,unittest.TestCase):
    def alternatives(self,*,either=True):
        common={"alternative":"locations"} if either else {}
        self.begin(extra=[dict(EXTRA,**common),dict(EXTRA,key="embedded",**common)])
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter(),
                       "R6.3.embedded":dict(outcome="verified",refs=[REF],finding="内嵌资源确有可读审计")})

    def test_missing_separate_file_cannot_disprove_a_report_available_inside_the_package(self):
        self.alternatives()
        self.audit()
        self.assertTrue(self.status()["open"])
        self.assertIsNone(self.inspect()["sweep"])
        self.assertIn("R6",self.cli("status")["tier3_gate"]["pending"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_failure_of_a_mandatory_part_still_refutes_the_conjunction(self):
        self.alternatives(either=False)
        self.audit()
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])
        self.assertEqual(self.cli("verify")["tier3_gate"]["results"]["反例"],["R6"])

    def test_an_equivalent_route_does_not_exempt_a_submitted_counter_from_review(self):
        self.alternatives()
        self.audit(["R6","R6.3.embedded"])
        self.assertIn("R6.3",self.status()["open"])
        self.assertIn("R6.3",self.status()["audit_due"])
        self.assertIsNone(self.inspect()["sweep"])

    def test_an_unreviewed_previously_reported_fact_cannot_disappear_behind_a_second_success(self):
        self.begin(basic=[dict(BASIC,alternative="ways"),dict(BASIC,key="second",alternative="ways")])
        self.grade()
        self.verify(**{"R6":self.player(),"R6.2.second":self.player(name="b"),"R6.3":self.counter()})
        self.audit(["R6.2.second","R6.3"])
        self.assertIn("R6",self.status()["open"])
        self.audit(["R6"],"mismatch",gap="第一条只看到 AI 放置",next="核玩家身份")
        self.assertIn("AI",str(self.status()["open"]))
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_late_equivalent_method_can_satisfy_the_original_without_a_duplicate_action(self):
        self.begin(basic=[dict(BASIC,alternative="site")])
        other=dict(BASIC,key="auto",goal="自动选址同样生成玩家风机",alternative="site")
        self.flow("supplement",id="R6",condition=other,premise="同一合法泊位允许两种选择方式",
                  test="核实生成后的所有者")
        self.grade()
        self.verify(**{"R6.2.auto":self.player(),"R6.3":self.counter()})
        self.audit()
        self.assertNotIn("R6",self.status()["open"])
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])

    def test_a_claimed_pass_cannot_cover_one_missing_mandatory_part(self):
        self.begin(extra=[EXTRA,dict(EXTRA,key="appendix")])
        trial=self.claim("通过")
        trial["checks"][0]["file"]=REF["file"]
        self.put(R6=self.row(3,tier3=trial))
        self.verify(**{"R6":self.player(),"R6.3":self.counter(),
                       "R6.3.appendix":dict(outcome="verified",refs=[REF],finding="有附件")})
        self.audit()
        self.assertIn("R6.tier3",self.status()["open"])
        self.assertIsNone(self.inspect()["sweep"])

    def test_ruling_out_both_valid_locations_supports_the_missing_delivery(self):
        self.begin(extra=[dict(EXTRA,alternative="locations"),dict(EXTRA,key="embedded",alternative="locations")])
        self.grade()
        self.verify(**{"R6":self.player(),"R6.3":self.counter(),
                       "R6.3.embedded":dict(self.counter(),scope="解包读取实际内嵌资源")})
        self.audit()
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])
