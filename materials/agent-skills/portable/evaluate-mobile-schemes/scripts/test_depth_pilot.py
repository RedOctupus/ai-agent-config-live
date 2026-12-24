"""Isolated opt-in checks. All rows are synthetic; no device or server is needed."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import depth_pilot
import mobile_review as m
import progress_view as view


def spec(rid, anchor, **extra):
    return dict(id=rid, anchors={"0": "无", "1": "部分", "2": "基本", "3": anchor}, **extra)


class DepthPilot(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.rubric = self.base/"rubric.json"
        self.specs = [
            spec("R1", "同一环境独立复现", type="hard-gate"),
            spec("R2", "重复三次，内容一致"),
            spec("R6", "在五种朝向间反复切换和横竖屏后仍保存同一朝向与业务状态。"),
            spec("R19", "在快速连续操作和横竖屏切换后仍不丢当前进度。"),
            spec("R20", "在导航中反复横竖屏和改动字号后仍无需重算路线。"),
            spec("R21", "横屏时控件文字完整"),
            spec("R22", "已核实反例"),
            spec("R23", "缺失"),
            dict(id="R24", anchors={str(i):"等级" for i in range(5)}),
        ]
        m.write(self.rubric, self.specs)
        self.app = self.base/"app.apk"
        self.app.write_text("fixture")
        self.row = dict(tier=2, why="初评",observed="加速切换前的观察",
                        evidence={"evidence/f.txt":"初始记录"})

    def call(self, *args, batch=None, rc=0):
        out = io.StringIO()
        with patch("sys.stdin",io.StringIO(json.dumps(batch))), contextlib.redirect_stdout(out):
            code = m.main(["--root",str(self.root),*map(str,args)])
        self.assertEqual(code,rc,out.getvalue())
        return json.loads(out.getvalue())

    def begin(self, pilot=True):
        self.root = self.base/("trial" if pilot else "standard")
        result = self.call("init","--model","test","--serial","dev","--pkg","app",
                           "--rubric",self.rubric,*(["--depth-pilot"] if pilot else []))
        ev = self.root/"evidence"
        sig = m.sha(self.app)
        m.write(ev/"id.json", dict(pkg="app",serial="dev",identity=dict(
            match=True, installed_sha=sig, eval_sha=sig)))
        (ev/"install.log").write_text("installed")
        (ev/"f.txt").write_text("observation")
        self.call("bind","--artifact",self.app,"--identity","evidence/id.json","--raw","evidence/install.log")
        return result

    def initial(self):
        return self.call("put",batch={
            "R1":self.row, "R2":self.row, "R6":self.row,
            "R19":dict(self.row,tier=3,inferred="可能保持进度"),
            "R20":dict(self.row,tier=3),
            "R21":dict(self.row,tier=3,inferred="待验证"),
            "R22":dict(self.row,cause="已确认的反例"),
            "R23":dict(self.row,tier=1), "R24":self.row})

    def test_time_detection(self):
        for phrase in ("下载中暂停后继续","快速连点","请求并发","旧请求迟到","行驶中改动字号",
                       "计时动画期间点击","倒计时中切换方向","逐帧核对", "按住后 200ms 内触发"):
            self.assertTrue(depth_pilot.needs_script(spec("R2","普通动作",action=phrase)),phrase)
        for phrase in ("连续三次打开静态页面","附录屏和截图","横屏下按钮可见","滚动查看所有书目"):
            self.assertFalse(depth_pilot.needs_script(spec("R2",phrase)),phrase)

    def test_isolated(self):
        default = self.begin(False)
        self.assertIn("R6",default["tier3_hints"]["若补三档·实测"])
        self.assertNotIn("R6",default["tier3_hints"].get("若补三档·核实可否推断",[]))
        result = self.initial()
        self.assertNotIn("depth_pilot",result)
        self.assertNotIn("depth_pilot",m.read(self.root/"review/state.json"))
        self.assertNotIn("depth_pilot",view.build_state(self.root)["review"])
        self.assertEqual(result["phase"],"三档复查")
        self.assertNotIn("R24",result["tier3_gate"]["pending"])
        before = (self.root/"review/review.md").read_bytes()
        trial = self.begin()
        self.assertEqual(trial["depth_pilot"]["script_first"],["R6","R19","R20"])
        self.assertFalse(set(sum(trial["tier3_hints"].values(),[])) & {"R6","R19","R20"})
        self.assertEqual((self.base/"standard/review/review.md").read_bytes(),before)
        self.assertEqual(self.initial()["score"],result["score"])

    def test_automatic_revisit_and_read_only_view(self):
        self.begin()
        early = self.call("put",batch={"R1":self.row,"R6":self.row})
        self.assertFalse(early["depth_pilot"]["revisiting"])
        self.assertNotEqual(early["phase"],"三档复测")
        done = self.initial()
        self.assertEqual(done["phase"],"三档复测")
        self.assertEqual(done["depth_pilot"]["candidates"], ["R19","R6","R21","R2","R1"])
        self.assertIn("局部脚本",done["hint"])
        before={p:p.stat().st_mtime_ns for p in self.root.rglob("*")}
        data=view.build_state(self.root)
        self.assertEqual(before,{p:p.stat().st_mtime_ns for p in self.root.rglob("*")})
        entries=data["records"]["test"]["items"]
        self.assertTrue(entries["R19"]["script_first"])
        self.assertFalse(entries["R20"]["revisit"])
        self.assertTrue(entries["R6"]["revisit"])
        # Bad input and status calls cannot discard a current opportunity.
        self.call("put",batch={"R19":dict(self.row,evidence={})},rc=1)
        self.assertEqual(self.call("status")["depth_pilot"],done["depth_pilot"])
        self.call("feedback","--id","R6","--tier",2,"--note","用户定为二档")
        self.call("put",batch={"R19":dict(self.row,tier=3,observed="补证后确认")})
        self.call("put",batch={"R2":dict(review="已核对轮次，未达到三档")})
        after=self.call("status")
        self.assertEqual(after["depth_pilot"]["candidates"],["R21","R1"])
        self.assertEqual(after["kinds"]["实测＋推测"],1)
        # Marking a suggestion as read never satisfies the evidence requirement.
        early = self.call("finish",rc=1)
        self.assertFalse(early["closed"])
        self.assertIn("R2",early["tier3_gate"]["pending"])
        self.assertTrue(self.call("stop","--note","用户叫停测试")["closed"])
        self.assertNotIn("depth_pilot",self.call("verify"))

    def test_gaps_and_stop(self):
        self.begin()
        self.call("put",batch={"R1":self.row,"R6":dict(gap="尚未核对",follow="补画面")})
        self.initial()
        self.call("put",batch={"R23":dict(gap="缺画面",follow="另行核对")})
        result=self.call("status")
        self.assertEqual(result["phase"],"补缺与三档复测")
        self.assertEqual(result["pending"],["R23"])
        self.assertIn("R6",result["depth_pilot"]["candidates"])
        halt=self.call("put",batch={"R1":dict(self.row,tier=0)},rc=2)
        self.assertNotIn("depth_pilot",halt)
        self.assertEqual(halt["phase"],"硬门槛停手")

    def test_until_deadline(self):
        self.begin()
        self.initial()
        state=m.read(self.root/"review/state.json")
        end=state["deadline"]
        self.assertEqual(end-state["start"],10800)
        with patch.object(m,"now",return_value=end-1):
            result=self.call("status")
            self.assertEqual(result["collect"],1)
            self.assertEqual(result["phase"],"三档复测")
            self.call("put",batch={"R6":dict(self.row,tier=3,observed="核实旋转和连续切换")})
        with patch.object(m,"now",return_value=end):
            result=self.call("status")
            self.assertTrue(result["expired"])
            self.assertNotIn("depth_pilot",result)
            self.call("put",batch={"R6":self.row},rc=1)
            self.assertIn("核实旋转和连续切换",(self.root/"review/review.md").read_text())
            self.call("verify")


if __name__ == "__main__":
    unittest.main()
