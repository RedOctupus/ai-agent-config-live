"""Only disposable review records. No device or browser dependencies."""
from pathlib import Path
import tempfile
import time
import unittest

import mobile_review as review
import progress_view as view
import tier3_review


class RetestView(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        folder = self.root / "review"
        folder.mkdir()
        (self.root / "evidence").mkdir()
        for name in ("old", "new"):
            (self.root / "evidence" / name).write_text(name)
        rubric = folder / "rubric.json"
        anchors = {"0":"无", "1":"有缺陷", "2":"达标", "3":"额外入口"}
        review.write(rubric, [dict(id=f"R{i}", anchors=anchors) for i in range(1,8)] +
                     [dict(id="R8", anchors=dict(anchors, **{"4":"更多"}))])
        self.specs = review.rubric(rubric)
        self.first = int(time.time()) - 20
        self.state = dict(format=review.FORMAT, workflow="2.11", root=str(self.root),
                          model="test", serial="mock", pkg="example", rubric_sha=review.sha(rubric),
                          start=self.first-10, deadline=self.first+600, updated=self.first,
                          items={}, runs=[], changes=[], first_pass=self.first)
        self.old = dict(tier=2, observed="打开", why="达标", evidence={"evidence/old":"原件"},
                        hashes={"evidence/old":"a"})
        self.new = dict(self.old, observed="打开后返回", evidence={"evidence/new":"第二轮"},
                        hashes={"evidence/new":"b"})

    def read(self):
        folder = self.root / "review"
        review.write(folder / "state.json", self.state)
        review.write(folder / "state.sha256", review.sha(folder / "state.json"))
        review.write(folder / "review.md", "test")
        def files():
            return {p:p.stat().st_mtime_ns for p in self.root.rglob("*")}
        before = files()
        data = view.build_state(self.root)
        self.assertEqual(files(), before)
        self.assertNotIn("fatal_error", data)
        return data["review"], data["records"]["test"]["items"]

    def test_recorded_matches_gate_not_grades_or_revisions(self):
        self.state["tier3_plan"] = tier3_review.make_plan(self.specs)
        self.state["tier3_gate"] = {"total": 99, "done": 99}  # don't trust saved counters
        results = ["通过", "反例", "前提失败", "受阻", "进行中", "推断"]
        for i, label in enumerate(results, 1):
            rid = f"R{i}"
            trial = dict(outcome=label, action="打开", checks=[dict(file="evidence/new",at="第 2 行",result="返回")])
            if label == "受阻":
                trial.update(reason="未授权", next="获授权后重试")
            self.state["items"][rid] = dict(self.new, tier=[3,2,1,2,2,3][i-1], tier3=trial)
            if label == "推断":
                trial["proof"] = dict(file="source/demo.kt",lines=[1,2],rule="选中值等于输入")
                self.state["items"][rid]["inferred"] = "剩余轮次按同一规则推断"
            self.state["changes"].append([rid,self.old,review.stamp(self.first+i)])
        self.state["items"]["R8"] = self.old
        # A later editorial change must not reset the latest attempt time.
        self.state["changes"].append(["R2",dict(self.state["items"]["R2"],review="备注"),review.stamp(self.first+7)])
        summary, items = self.read()
        t = summary["retest"]
        self.assertEqual((t["mode"],t["counted"],t["total"]), ("recorded",5,7))
        self.assertEqual(t["counted"],summary["tier3_gate"]["done"])
        self.assertEqual(t["recent"][0]["id"],"R6")
        self.assertEqual(items["R2"]["retest"]["at"],review.stamp(self.first+2))
        self.assertEqual(items["R4"]["tier3"]["next"],"获授权后重试")
        self.assertEqual(items["R4"]["artifacts"][0]["path"],items["R4"]["tier3"]["checks"][0]["file"])
        self.assertTrue(items["R5"]["retest"]["pending"])
        self.assertEqual(items["R7"]["retest"]["status"],"待复测")
        self.assertNotIn("retest",items["R8"])
        self.state["items"]["R1"]["inferred"] = "尚未实测第二次"
        summary, items = self.read()
        self.assertEqual(summary["retest"]["counted"],4)
        self.assertEqual(items["R1"]["retest"]["status"],"待核实")
        self.assertIn("推测",items["R1"]["retest"]["reason"])
        self.assertNotIn("通过",summary["retest"]["counts"])
        self.state["items"]["R1"] = self.old
        self.state.update(closed=True, expired=True)
        summary, items = self.read()
        self.assertEqual(summary["retest"]["counted"],4)
        self.assertNotIn("at",items["R1"]["retest"])
        self.assertEqual(summary["remaining"],0)
        self.assertIn("到点",summary["phase"])

    def test_history_never_turns_an_edit_into_a_pass(self):
        self.state["items"] = dict(R1=dict(self.new,tier=3), R2=self.new,
                                   R3=dict(self.old,review="打算再试"), R4=dict(self.old,tier=3),
                                   R5=dict(self.new,hashes={"evidence/new":"a"}),
                                   R6=dict(self.new,observed="打开"), R7=dict(self.new,tier=1))
        self.state["changes"] = [[rid,self.old,review.stamp(self.first+i)]
                                 for i,rid in enumerate(self.state["items"],1)]
        self.state["feedback"] = [dict(id="R7",tier=1,note="人工定档")]
        summary, items = self.read()
        t = summary["retest"]
        self.assertEqual(t["mode"],"history")
        self.assertEqual(t["counts"],{"已补证":2,"未见补证":4})
        self.assertEqual(items["R1"]["retest"]["previous"],2)
        self.assertEqual(items["R2"]["retest"]["added"],["evidence/new"])
        self.assertNotIn("retest",items["R7"])
        self.assertNotIn("tier3_gate",summary)
        self.state.pop("first_pass")
        self.assertNotIn("retest",self.read()[0])

    def test_early_and_stopped_states(self):
        self.state.pop("first_pass")
        self.state["tier3_plan"] = tier3_review.make_plan(self.specs)
        summary, _ = self.read()
        self.assertEqual(summary["retest"]["counts"],{"待复测":7})
        (self.root / "review/.user-control").touch()
        summary, _ = self.read()
        self.assertTrue(summary["user_control"])
        self.state["halt"] = "R1"
        self.assertNotIn("retest",self.read()[0])


if __name__ == "__main__":
    unittest.main()
