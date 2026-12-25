"""Exercise the same put, audit and publication endpoints as the two roles."""
import unittest

import mobile_review as m
import review_report as report
from test_review_verification import AuditCase, BASIC, REF


def limit():
    return dict(outcome="limited",finding="高档路径暂无结论",attempts="已实走两种导出入口",
                limit="当前模拟器无授权导出组件",resume="补齐签名后复测",refs=[REF])


class Decisions(AuditCase,unittest.TestCase):
    def start_case(self, **kwargs):
        self.begin(**kwargs)
        self.base=dict(finding="玩家 0 变为 1",op=self.op())
        self.top=dict(finding="交付包缺建造审计文件",outcome="counter",refs=[REF],
                      premise="已安装完整交付包",scope="交付包和资源目录",conflict="目录没有审计文件")

    def submit(self,top=None,rc=0,**more):
        row=dict(tier=2,why="可以放置，未证实高档交付",facts={"R6":self.base,"R6.3":top or self.top})
        return self.put(R6=dict(row,**more),rc=rc)

    def test_alternative_requires_every_failure_before_claiming_a_counter(self):
        from test_review_verification import EXTRA
        self.start_case(extra=[dict(EXTRA,alternative="ways"),dict(EXTRA,key="resources",alternative="ways")])
        self.submit()
        self.assertEqual(m.snapshot(self.root)[0]["items"]["R6"]["assessment"],"待补")
        self.put(R6=dict(amend={"R6.3.resources":limit()}))
        self.assertEqual(m.snapshot(self.root)[0]["items"]["R6"]["assessment"],"高档未知")
        self.put(R6=dict(amend={"R6.3.resources":self.top}))
        self.assertEqual(m.snapshot(self.root)[0]["items"]["R6"]["assessment"],"反例")

    def test_unverified_alternative_cannot_hide_success_or_substitute_for_unknown(self):
        self.start_case(basic=[dict(BASIC,alternative="ways"),dict(BASIC,key="extra",alternative="ways")])
        self.submit(tier=None,facts={"R6":self.base,"R6.2.extra":limit(),"R6.3":limit()},rc=1)
        self.assertFalse(m.snapshot(self.root)[0]["items"])

    def test_one_entry_incremental_and_review_then_sweep(self):
        self.start_case(evidence="建议提供截图和连续录屏")
        self.submit()
        self.assertEqual(set(self.status()["audit_due"]),{"R6","R6.3"})
        self.assertNotIn("R6.image",self.status()["open"])
        self.audit()
        self.assertEqual(set(self.status()["open"]),{"sweep"})
        self.sweep()
        self.submit(why="修改措辞和排序")
        self.assertFalse(self.status()["open"])
        self.submit(dict(self.top,finding="资源目录也没有审计文件"))
        self.assertEqual(self.status()["audit_due"],["R6.3"])
        self.audit()
        self.sweep()
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.assertTrue(self.cli("finish","--note","已排除剩余路径，无可改变档次的补验")["closed"])
        self.cli("verify")
        self.assertIn("资源目录也没有审计文件",(self.frozen/"review.md").read_text())

    def test_wrong_tick_and_missing_effect_diagnostics_are_returned_together(self):
        self.start_case()
        m.write(self.ev/"tick120.json",dict(tick=363))
        self.base=dict(finding="玩家 0 变为 1",refs=[REF])
        top=dict(self.top,refs=[dict(file="evidence/tick120.json",at="tick",match={"tick":120})])
        result=self.submit(top,rc=1)
        self.assertIn("363",str(result["errors"]))
        self.assertIn("操作",str(result["errors"]))
        self.assertTrue(result.get("drafts"))
        self.assertIsNone(m.snapshot(self.root)[0]["items"].get("R6",{}).get("tier"))

    def test_no_source_only_promotion_partial_inference_and_range(self):
        self.start_case()
        proof=dict(outcome="inferred",finding="循环复用同一导出分支",scope="多次导出未覆盖",
                   cause="导出统一调用同一写入函数",reverse="第二轮遗漏文件即推翻",
                   refs=[dict(file="source/Map.kt",at="L1-L2")])
        self.submit(proof,tier=3,rc=1)
        proof.update(tested="首次导出事件已出现",refs=[REF,*proof["refs"]])
        self.submit(proof,tier=3,why="已实测单次且循环同路径")
        self.audit()
        self.sweep()
        result=self.cli("status")
        self.assertEqual(result["score"],"100.00%")
        self.assertEqual(result["tier3_gate"]["results"]["推断"],["R6"])
        self.assertIn("第二轮遗漏文件即推翻",(self.frozen/"review.md").read_text())
        self.assertTrue(self.cli("finish","--note","同一实现路径已核，无更高价值的独立样本")["closed"])

    def test_unknown_is_an_assessed_boundary_not_an_unearned_zero(self):
        self.start_case()
        self.submit(limit())
        data=self.cli("status")
        self.assertEqual(data["score_range"],["66.67%","100.00%"])
        self.assertEqual(data["provisional"],["R6"])
        self.put(R6=dict(tier=None,facts={"R6,R6.3":limit()}))
        self.assertFalse(self.cli("finish","--note","尚未查漏",rc=1)["closed"])
        self.audit()
        self.sweep()
        data=self.cli("finish","--note","实走已到设备边界，本轮缺必要组件")
        self.assertIsNone(data["score"])
        self.assertEqual(data["score_range"],["0.00%","100.00%"])
        self.assertEqual(data["unjudged"],["R6"])
        self.assertIn("未判",(self.frozen/"review.md").read_text())
        self.cli("verify")

    def test_factual_mismatch_vetoes_but_interpretation_can_be_carried_to_user(self):
        self.start_case()
        self.submit()
        self.audit(["R6"],decision="mismatch",gap="工厂遮挡了目标",next="补可见开口")
        self.put(R6=dict(stand={"R6":"即使有遮挡也坚持"}),rc=1)
        self.assertIn("遮挡",str(self.status()["open"]))
        self.base=dict(self.base,op=self.op(name="q",after="可见入口 玩家 1"))
        self.submit()
        self.audit(["R6"])
        self.audit(["R6.3"],decision="interpretation",basis_note="附件范围有两种合理解释",
                   gap="是否含演示附件",next="交用户解释附件范围")
        self.assertIn("R6.3",self.status()["open"])
        self.put(R6=dict(stand={"R6.3":"交付约定只含 APK，保持二档"}))
        self.sweep()
        self.assertTrue(self.cli("finish","--note","已核对全部原件，仅余附件定义分歧")["closed"])
        body=(self.frozen/"review.md").read_text()
        self.assertIn("演示附件",body)
        self.assertIn("只含 APK",body)

    def test_explicit_media_equivalence_and_independent_conflict(self):
        self.start_case(basic=[dict(BASIC,media=["image","video"])])
        self.submit(rc=1)
        self.base.update(equivalent="受管前后树完整显示同一对象状态与数量，覆盖操作和结果")
        self.submit()
        self.assertEqual(set(self.status()["audit_due"]),{"R6","R6.3"})
        self.assertNotIn("R6.video",self.status()["open"])

    def test_weighted_limits_and_human_resolution(self):
        specs={key:dict(weight=weight,anchors={str(i):str(i) for i in range(4)}) for key,weight in (("A",3),("B",1))}
        state=dict(workflow_release="3.3.1",flow="enforce",items={"A":dict(tier=2)},feedback=[])
        self.assertEqual(report.summary(state,specs)["score_range"],["50.00%","75.00%"])
        self.assertEqual(report.summary(state,specs)["assessed_contribution"],"50.00%")
        specs["B"]["anchors"].pop("0")
        self.assertEqual(report.summary(state,specs)["score_range"],["58.33%","75.00%"])
        self.assertEqual(report.summary(state,specs)["assessed_contribution"],"50.00%")
        state["feedback"].append(dict(id="B",tier=3))
        self.assertEqual(report.summary(state,specs)["revised_score"],"75.00%")

    def test_one_watched_clip_covers_two_conditions_without_quotas_or_duplicate_trees(self):
        from test_review_media_scope import MediaScope
        from test_review_verification import EXTRA
        self.start_case(basic=[dict(BASIC,media=["image","video"])],extra=[dict(EXTRA,kind="effect")])
        video=MediaScope.stub_video(self,self.base["op"])
        item=dict(finding="放置及建造审计已出现",equivalent="同一段记录看得到前后画面与操作",
                  refs=[dict(file=video,at="右侧数字 0 变 1",seen=True,interval=[0,.001])])
        batch=dict(tier=3,why="放置与审计记录均可见",facts={"R6,R6.3":item})
        self.put(R6=batch)
        saved=m.snapshot(self.root)[0]["items"]["R6"]
        self.assertEqual(list(saved["evidence"]),[video])
        self.assertNotIn("checked_media",saved)
        self.assertEqual(saved["media_order"],[video])
        self.assertEqual(saved["facts"]["R6"]["record"]["ops"],[self.base["op"]])
        self.assertTrue(all(len(p["files"])==1 for p in self.inspect()["packets"].values()))
        self.audit()
        self.sweep()
        self.assertTrue(self.cli("finish","--note","同一现场覆盖两个要求，已充分复核")["awaiting_open_check"])

    def test_wrong_interval_and_rounds_cannot_be_equivalent(self):
        from test_review_media_scope import MediaScope
        self.start_case(basic=[dict(BASIC,rounds=2,media=["video"])])
        video=MediaScope.stub_video(self,self.base["op"])
        self.base.update(equivalent="用同一片段指认两轮",refs=[dict(file=video,at="数字",seen=True,interval=[0,.001])])
        self.assertIn("轮次",str(self.submit(rc=1)["errors"]))
        self.base["refs"][0]["interval"]=[0,4]
        self.assertIn("越界",str(self.submit(rc=1)["errors"]))

    def test_amend_reuses_unchanged_review_even_when_an_unsuccessful_edit_was_staged(self):
        self.start_case()
        self.submit()
        self.audit()
        self.put(R6=dict(amend={"R6.3":dict(self.top,refs=[dict(REF,at="L100")])}),rc=1)
        self.assertEqual(set(self.status()["audited"]),{"R6","R6.3"})
        self.put(R6=dict(amend={"R6.3":limit()}))
        self.assertEqual(set(self.status()["audited"]),{"R6"})
        self.assertEqual(self.status()["audit_due"],["R6.3"])

    def test_unknown_cannot_hide_missing_work_or_a_missing_sample(self):
        self.start_case()
        self.put(R6=dict(tier=None,facts={"R6":limit()}))
        self.audit()
        self.assertIsNone(self.inspect()["sweep"])
        self.assertFalse(self.cli("finish","--note","已到边界",rc=1)["closed"])
        self.put(R6=dict(tier=None,facts={"R6,R6.3":dict(limit(),attempts="")}),rc=1)
        self.put(R6=dict(tier=0,why="设备受限",facts={"R6,R6.3":limit()}),rc=1)

    def test_inferred_requires_runtime_baseline_and_reversal(self):
        self.start_case(basic=[dict(BASIC,kind="delivery")])
        proof=dict(outcome="inferred",finding="多轮均可导出",scope="未覆盖全部",
                   cause="复用逻辑",tested="首轮导出",refs=[REF,dict(file="source/Map.kt",at="L1")])
        self.submit(proof,tier=3,rc=1)
        proof["reverse"]="任一轮遗漏"
        self.base=dict(finding="静态核源码",refs=[dict(file="source/Map.kt",at="L1")])
        self.submit(proof,tier=3,rc=1)

    def test_missing_level_cannot_temporarily_publish_a_high_rating(self):
        self.start_case()
        for tier,facts in ((3,{"R6":self.base}),(2,{"R6.3":self.top}),(0,{"R6":limit()})):
            self.put(R6=dict(tier=tier,why="不全",facts=facts),rc=1)
        self.assertNotIn("R6",m.snapshot(self.root)[0]["items"])

    def test_explicit_rubric_and_advisory_have_different_obligations(self):
        self.start_case(evidence="必须提供截图和连续录屏")
        self.assertIn("等效",str(self.submit(rc=1)["errors"]))
        self.base["equivalent"]="同机前后数量、部署控件与清单合起来覆盖操作和结果"
        self.submit()

    def test_clip_keeps_internal_operation_integrity_even_if_trees_are_hidden(self):
        from test_review_media_scope import MediaScope
        self.start_case()
        video=MediaScope.stub_video(self,self.base["op"])
        self.base["refs"]=[dict(file=video,at="玩家 0 变 1",seen=True,interval=[0,.001])]
        self.submit()
        self.audit()
        (self.ev/"p0.xml").write_text("changed")
        self.assertIn("原件",self.status()["open"]["R6"])

    def test_resolution_without_success_cannot_support_a_verified_effect(self):
        import review_flow_io as io
        self.start_case()
        for kind in ("safe_retry","counterexample"):
            with io.edit(self.root,self.s) as board:
                board.data["ops"][self.base["op"]]["resolution"]=kind
            self.submit(rc=1)

    def test_accidental_spelling_of_evidence_keys_is_not_silently_ignored(self):
        self.start_case()
        self.submit(dict(self.top,refs=[dict(REF,macth={"tick":120})]),rc=1)

    def test_bad_fact_can_be_corrected_in_place_and_confirmed_without_uploading_siblings(self):
        self.start_case()
        self.submit(dict(self.top,refs=[dict(REF,at="L100")]),rc=1)
        corrected=self.cli("draft","--input","-",batch={"R6":{"facts":{"R6.3":self.top}}})["drafts"]["R6"]
        self.assertIn("R6",corrected["row"]["facts"])
        self.cli("confirm","R6="+corrected["token"])
        self.assertEqual(set(self.status()["audit_due"]),{"R6","R6.3"})

    def test_confirm_decisive_media_uses_the_same_fields_as_direct_put(self):
        from test_review_media_scope import MediaScope
        self.start_case()
        video=MediaScope.stub_video(self,self.base["op"])
        self.base["refs"]=[dict(file=video,at="玩家 0 变 1",seen=True,interval=[0,.001])]
        row=dict(tier=2,why="部署完成但无附件",facts={"R6":self.base,"R6.3":self.top})
        d=self.cli("draft","--input","-",batch=dict(R6=row))["drafts"]["R6"]
        self.cli("confirm","R6="+d["token"],"--viewed")
        self.assertNotIn("checked_media",m.snapshot(self.root)[0]["items"]["R6"])

    def test_reordering_plain_references_and_switching_scene_does_not_invalidate_a_fact(self):
        self.start_case()
        alt=dict(file="source/Map.kt",at="L1")
        self.submit(dict(limit(),refs=[REF,alt]))
        self.audit()
        self.sweep()
        self.submit(dict(limit(),refs=[alt,REF]))
        self.assertFalse(self.status()["open"])
        self.flow("invalidate",reason="restart")
        self.assertNotIn("R6.3",self.status()["open"])

    def test_same_clip_observation_can_be_reused_when_mapped_to_the_same_range(self):
        from test_review_media_scope import MediaScope
        from test_review_verification import EXTRA
        self.start_case(extra=[dict(EXTRA,kind="effect")])
        video=MediaScope.stub_video(self,self.base["op"])
        item=dict(finding="放置状态及审计更新",refs=[dict(file=video,seen=True,interval=[0,.001],at="目标")])
        self.put(R6=dict(tier=3,why="目标与审计均更新",facts={"R6,R6.3":item}))
        packets=self.inspect()["packets"]
        one,two=packets
        self.assist("observe",data=dict(items={one+","+two:self.observe(packets[one])}))
        self.assist("audit",data=dict(items={k:dict(decision="fits",basis="同一任务的前后帧位置清晰可见") for k in packets}))
        self.assertEqual(set(self.status()["audited"]),{"R6","R6.3"})

    def test_no_generic_carrier_debt_before_any_decision(self):
        self.start_case(evidence="建议提供截图和连续录屏")
        opened=self.status()["open"]
        self.assertNotIn("R6.image",opened)
        self.assertNotIn("R6.video",opened)


class Gate(AuditCase,unittest.TestCase):
    def test_unresolved_gate_never_releases_business_and_failure_halts_immediately(self):
        from test_tier3_review import spec
        self.init(spec(1,"独立构建",type="hard-gate"),spec(6,"独立运行"))
        blocked=self.put(R6=self.row(2),rc=1)
        self.assertTrue(blocked.get("errors"))
        self.assertFalse(m.snapshot(self.root)[0]["items"])
        failure=dict(tier=1,why="官方构建报错",observed="编译器报告资源缺失",
                     evidence={"evidence/run.log":"编译输出行 2"})
        self.put(R1=failure,rc=2)
        self.assertTrue(m.snapshot(self.root)[0]["halt"])
