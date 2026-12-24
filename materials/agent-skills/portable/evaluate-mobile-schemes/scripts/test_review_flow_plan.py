"""Contract for the new review workflow. No product-specific rules in the engine."""
from copy import deepcopy
from pathlib import Path
import json
import os
import unittest

import mobile_review as m
from review_objections import digest


def sheet():
    return {rid:{"rubric-id":rid[1:], "rubric":"观察对象"+rid, "weight":2,
                 "anchors":{"0":"不存在","1":"部分","2":"状态变化","3":"验证隔离，重复两轮"}}
            for rid in ("R2","R7","R12")}


def reading(source, author):
    return dict(rubric=source["rubric"], reader=author, items={
        k:[dict(key="change",tier=2,quote="状态变化",goal="核实变化"),
           dict(key="isolate",tier=3,quote="验证隔离，重复两轮",goal="核实隔离",rounds=2)]
        for k in source["items"]})


class Requirements(unittest.TestCase):
    def setUp(self):
        import review_requirements as r
        self.r=r
        self.specs=sheet()
        self.source=r.freeze(self.specs,digest(self.specs))

    def test_A01_sparse_version_full_independent_and_no_cross_product(self):
        r,s=self.r,self.source
        self.assertEqual(list(s["items"]),["R2","R7","R12"])
        a=reading(s,"lead")
        b=reading(s,"aid")
        draft=r.compare(s,a)
        self.assertFalse(draft["reusable"])
        self.assertFalse(r.compare(s,a,a)["reusable"])
        partial=deepcopy(b)
        partial["items"].pop("R7")
        self.assertEqual(r.compare(s,a,partial)["unreviewed"],["R7"])
        accepted=r.compare(s,a,b)
        self.assertEqual(r.reuse(s,accepted)["approved"],a["items"])
        bad=deepcopy(a)
        bad["items"]["R2"][0]["serial"]="other device"
        with self.assertRaises(ValueError):
            r.compare(s,bad,b)
        old=deepcopy(accepted)
        old["approved"]["R2"][0]["quote"]="偷换"
        with self.assertRaises(ValueError):
            r.reuse(s,old)
        other=deepcopy(self.specs)
        other["R7"]["anchors"]["3"]="三轮"
        other["R12"]["weight"]=4
        new=r.freeze(other,digest(other))
        self.assertEqual(r.diff(s,new),{"R7":["anchors.3"],"R12":["weight"]})
        with self.assertRaises(ValueError):
            r.reuse(new,accepted)

    def test_A02_disputed_semantics_and_invalid_sources(self):
        a,b=reading(self.source,"A"),reading(self.source,"B")
        b["items"]["R2"][1]["rounds"]=3
        x=self.r.compare(self.source,a,b)
        self.assertEqual(list(x["disputes"]),["R2"])
        self.assertEqual(set(x["approved"]),{"R7","R12"})
        fixed=self.r.compare(self.source,a,b,{"R2":{"choice":"first","reason":"原文写明两轮"}})
        self.assertTrue(fixed["reusable"])
        self.assertIn("原文",fixed["decisions"]["R2"]["reason"])
        for data in (dict(quote="必须先取消"),dict(rounds=0),dict(tier=5),dict(requires=["imagined"])):
            bad=deepcopy(a)
            bad["items"]["R2"][0].update(data)
            with self.assertRaises(ValueError):
                self.r.compare(self.source,bad,b)


class Scenes(unittest.TestCase):
    def setUp(self):
        import review_flow as flow
        self.f=flow
        self.b=flow.Board.new(sheet(),{})

    def test_A03_expensive_now_beats_ordinary_and_preserves_open_grade(self):
        b=self.b
        b.scene("R7.3",window=True,locks=["pair"],next_step="先暂停其中一个")
        b.scene("R2.3",onsite=True)
        b.grade("R7",2)
        self.assertEqual(b.next()["task"],"R7.3")
        self.assertNotEqual(b.tasks["R7.3"]["status"],"done")
        self.assertEqual(b.policy("R7.3",effects=["pair"])["level"],"conditional")
        self.assertEqual(b.policy("R2",leave=True)["level"],"conditional")
        self.assertEqual(b.policy("R7.3",effects=["pair"],exception={"why":"太贵"})["level"],"conditional")
        b.defer("R7.3",reason="external",missing="需另一账号",resume="取得第二个账号",evidence=["baseline"])
        self.assertEqual(b.next()["task"],"R2.3")
        self.assertIn("R7.3",b.data["deferred"])

    def test_A04_ambiguity_and_uncalibrated_batch(self):
        b=self.b
        for flag in ("ambiguous","conflict","unfamiliar","occluded","visual"):
            self.assertEqual(b.policy("R7",**{flag:True})["level"],"conditional")
            self.assertEqual(b.policy("R7",probe=True,**{flag:True})["level"],"allow")
        self.assertEqual(b.policy("R7",mode="batch")["level"],"conditional")
        self.assertEqual(b.policy("R7",probe=True,effects=["*"],ambiguous=True)["level"],"conditional")

    def test_A05_dependency_cycle_and_wait_keeps_lock(self):
        b=self.b
        b.plan({"R2":{"after":["R7"]},"R7":{"after":["R12"]}})
        self.assertNotIn(b.next()["task"],["R2","R7"])
        for dep in ("R2","R999"):
            with self.assertRaises(ValueError):
                b.plan({"R12":{"after":[dep]}})
        b.move("R12","exploring")
        b.wait("R12","job-1","done",["pair"])
        self.assertEqual(b.policy("R7",effects=["pair"])["level"],"conditional")
        self.assertEqual(b.policy("R7",effects=["editor"])["level"],"conditional")
        self.assertEqual(b.policy("R7.3",effects=["editor"])["level"],"allow")
        with self.assertRaises(ValueError):
            b.wake("R12","job-2","done",b.epoch)
        b.wake("R12","job-1","done",b.epoch)
        self.assertEqual(b.tasks["R12"]["status"],"preparing")
        with self.assertRaises(ValueError):
            b.move("R12","done")

    def test_A15_no_progress_counts_attempts_not_clicks(self):
        b=self.b
        for _ in range(4):
            b.attempt("R7","target","tap","p",outcome="step")
        self.assertFalse(b.data["failures"])
        for n in (1,2):
            self.assertEqual(b.attempt("R7","target","tap","p",outcome="empty")["count"],n)
        b.scene("R12",onsite=True)
        self.assertEqual(b.policy("R7",target="target",method="tap",premise="p")["level"],"conditional")
        self.assertEqual(b.policy("R7",target="target",method="drag",premise="p")["level"],"allow")
        b.attempt("R7","target","drag","p",outcome="empty")
        self.assertNotEqual(b.next()["task"],"R7")
        self.assertEqual(b.policy("R7",target="target",method="tap",premise="p2")["level"],"allow")
        self.assertTrue(b.data["events"])
        b.attempt("R7","target","tap","p2",outcome="progress",basis="读回已聚焦的空框")
        self.assertEqual(b.tasks["R7"]["status"],"exploring")


# Optional sealed, read-only corpus. CI still exercises the portable cases above.
CORPUS=os.environ.get("MOBILE_FLOW_REPLAY")


@unittest.skipUnless(CORPUS,"set MOBILE_FLOW_REPLAY to the sealed replay manifest")
class RealReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest=m.read(Path(CORPUS))
        cls.root=Path(__file__).resolve().parents[3]/cls.manifest["base"]
        cls.specs=m.rubric(cls.root/"review/rubric.json")
        for name,sha in cls.manifest["sha256"].items():
            if m.sha(cls.root/name)!=sha:
                raise AssertionError(name)
        if m.sha(cls.root/"review/rubric.json")!=cls.manifest["rubric"]:
            raise AssertionError("冻结原文变化")

    def nodes(self,filename):
        def visit(node):
            yield node["attributes"]
            for child in node["children"]:
                yield from visit(child)
        return list(visit(m.read(self.root/"evidence"/filename)))

    def test_A07_before_first_cancel(self):
        from review_flow import Board
        b=Board.new(self.specs,{})
        nodes=self.nodes("r9-two-downloads.json")
        self.assertEqual(sum(n["text"].startswith("DOWNLOADING") for n in nodes),2)
        b.scene("R9.3",window=True,locks=["parallel"],next_step="留两条进度，先暂停一本")
        self.assertEqual(b.next()["task"],"R9.3")
        notice=b.policy("R9",effects=["parallel"])
        self.assertEqual(notice["level"],"conditional")
        self.assertIn("暂停",notice["reason"])

    def test_A08_both_input_attempts_have_two_missing_preconditions(self):
        from review_flow import input_gaps
        for part in ("part-z82ueg36","part-hit_ybyi"):
            nodes=self.nodes(part+"/step001.json")
            box,=[n for n in nodes if n["id"]=="language_search"]
            self.assertEqual(input_gaps(box["text"],box["focused"]=="true"),["已有内容","未聚焦"])

    def test_A09_one_observation_cannot_count_as_capacity(self):
        from review_flow import Board
        b=Board.new(self.specs,{})
        self.assertTrue(self.nodes("r6-suggest.json"))
        self.assertEqual(b.policy("R6",mode="batch")["level"],"conditional")
        self.assertIn("上限",b.tasks["R6.3"]["goal"])
        self.assertNotIn("R3",b.tasks)
