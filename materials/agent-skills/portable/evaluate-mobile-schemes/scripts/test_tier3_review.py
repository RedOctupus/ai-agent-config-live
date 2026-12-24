"""End-to-end early finish policy. Disposable materials only, no device tools."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mobile_review as m
import tier3_review as t3


def spec(i, top, **extra):
    return dict(id=f"R{i}", anchors={"0":"无","1":"有缺陷","2":"达标","3":top}, **extra)


class ThirdTier(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base/"job"
        self.frozen = self.root/"review"
        self.ev = self.root/"evidence"
        self.src = self.base/"code"
        self.src.mkdir()
        (self.src/"Map.kt").write_text("fun select(b: Int) = b\nval ok = true\n")
        self.a = self.base/"app"
        self.a.write_bytes(b"mock")
        self.rub = self.base/"rubric.json"

    def cli(self,*args,batch=None,rc=0):
        out = io.StringIO()
        with patch("sys.stdin",io.StringIO(json.dumps(batch))), contextlib.redirect_stdout(out):
            actual = m.main(["--root",str(self.root),*map(str,args)])
        self.assertEqual(actual,rc,out.getvalue())
        return json.loads(out.getvalue())

    def init(self,*specs):
        m.write(self.rub,specs)
        info = self.cli("init","--rubric",self.rub,"--model","test","--pkg","app","--serial","dev","--source",self.src)
        digest = m.sha(self.a)
        m.write(self.ev/"id.json",dict(pkg="app",serial="dev",identity=dict(match=True,installed_sha=digest,eval_sha=digest)))
        (self.ev/"install.log").write_text("mock install")
        (self.ev/"run.log").write_text("1: enter\n2: selected A\n3: selected B\n4: back A\n5: selected C\n6: restored\n")
        self.cli("bind","--artifact",self.a,"--identity","evidence/id.json","--raw","evidence/install.log")
        return info

    def put(self,rc=0,**rows):
        return self.cli("put",batch=rows,rc=rc)

    def row(self,tier=2,**changes):
        return dict(dict(tier=tier,observed="切换 A 到 B，核对界面与当前记录",why="选择结果可定位",
                         evidence={"evidence/run.log":"事件记录"}),**changes)

    def claim(self,outcome="通过",n=1,**kw):
        return dict(dict(outcome=outcome,action="切换选择并核实际目标",
                         checks=[dict(at=f"第 {i+2} 行",result=f"实际选择 {i+1}", round=i+1) for i in range(n)]),**kw)

    def test_no_rubric_holes_and_same_row_reuse(self):
        data = self.init(spec(1,"独立构建",type="hard-gate"),spec(2,"显示新控件"),
                         spec(3,"连续切换三次，附三次对照"),spec(4,"未提供入口"),spec(5,"读屏"),
                         dict(id="R6",anchors={str(i):str(i) for i in range(5)}))
        self.assertEqual(data["tier3_gate"]["total"],5)
        self.assertTrue((self.frozen/"tier3-plan.md").exists())
        self.assertEqual(self.rub.read_bytes(),(self.frozen/"rubric.json").read_bytes())
        self.put(R1=self.row(3), R2=self.row(), R3=self.row(3), R4=self.row(1), R5=self.row(), R6=self.row())
        self.put(R2=dict(review="下次再验证入口"))
        early = self.cli("finish",rc=1)
        self.assertFalse(early["closed"])
        self.assertEqual(early["tier3_gate"]["pending"],["R1","R2","R3","R4","R5"])
        self.assertIn("tier3",early["blocked"])
        self.put(R1=dict(tier3=self.claim()),R2=dict(tier3=self.claim("反例")),
                 R4=dict(tier3=self.claim("前提失败")),
                 R5=dict(tier3=self.claim("受阻",reason="系统没有朗读引擎",next="可用设备上启用朗读后核对")))
        self.put(R3=dict(tier3=self.claim("进行中")),rc=0)
        self.assertEqual(self.cli("finish",rc=1)["tier3_gate"]["pending"],["R3"])
        self.put(R3=dict(tier3=self.claim(n=2)),rc=1)
        self.put(R3=dict(tier3=self.claim(n=3)))
        self.assertTrue(self.cli("finish")["closed"])
        self.assertEqual(self.cli("verify")["tier3_gate"]["done"],5)
        text=(self.frozen/"review.md").read_text()
        self.assertIn("三档复查 5/5",text)
        self.assertIn("系统没有朗读引擎",text)
        self.assertIn("第 4 行",text)

    def test_counterexample_stops_and_regrade_reopens(self):
        self.init(spec(1,"重复操作 10 轮，附每轮实测报告"))
        self.put(R1=self.row(2,tier3=self.claim("反例")))
        self.assertEqual(self.cli("status")["tier3_gate"]["pending"],[])
        self.put(R1=self.row(1))
        self.assertEqual(self.cli("finish",rc=1)["tier3_gate"]["pending"],["R1"])
        self.put(R1=dict(tier3=self.claim("前提失败")))
        self.assertTrue(self.cli("finish")["closed"])

    def test_no_fake_or_lost_evidence(self):
        self.init(spec(1,"每组连续两轮"))
        self.put(R1=self.row(3))
        self.put(R1=dict(tier3=self.claim("受阻")),rc=1)
        self.put(R1=dict(tier3=self.claim("反例")),rc=1)
        for k in ("p1.png","p2.png"):
            (self.ev/k).write_bytes(b"same frame")
        names=["evidence/p1.png","evidence/p2.png"]
        check=self.claim(n=2)
        for c,p in zip(check["checks"],names):
            c["file"]=p
        self.put(R1=self.row(3,tier3=check,evidence=dict.fromkeys(names,"同帧")),rc=1)
        (self.ev/"desktop.json").write_text('{"attributes":{"bundleName":"com.ohos.sceneboard"}}')
        self.put(R1=self.row(3,tier3=self.claim(n=2),evidence={"evidence/desktop.json":"UI树"}),rc=1)
        self.put(R1=self.row(3,tier3=self.claim(n=2),evidence={"source/Map.kt":"源码"}),rc=1)
        self.put(R1=self.row(3,tier3=self.claim(n=2)))
        state=m.read(self.frozen/"state.json")
        proof=state["items"]["R1"]["tier3"]["checks"][0]["file"]
        self.assertTrue(proof.startswith("evidence/snapshots/"))
        (self.root/proof).write_text("changed")
        bad=self.cli("finish",rc=1)
        self.assertFalse(bad["closed"])
        self.assertEqual(bad["tier3_gate"]["pending"],["R1"])

    def test_mixed_record_cannot_be_presented_as_complete(self):
        self.init(spec(1,"逐帧核对提交和界面"))
        trial = self.claim()
        trial["checks"][0]["order"]=[1,2]
        self.put(R1=self.row(3,tier3=trial))
        # Simulate an older writer accepting an inferred observation as a full pass.
        s, specs = m.snapshot(self.root)
        s["items"]["R1"]["inferred"]="连拍采样点之间的状态未经观测"
        before = s["items"]["R1"]["hashes"]
        m.save(self.root,s,specs)
        self.assertEqual(self.cli("status")["tier3_gate"]["pending"],["R1"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        row = m.read(self.frozen/"state.json")["items"]["R1"]
        self.assertNotIn("tier3",row)
        self.assertEqual(row["hashes"],before)
        self.assertEqual(row["tier"],3)
        self.assertIn("未经观测",row["inferred"])

    def test_declared_blocker_is_not_a_high_score_or_an_excuse(self):
        self.init(spec(1,"读屏核对所有控件的焦点"))
        trial=self.claim("受阻",reason="设备无读屏服务",next="在可发声设备上重测")
        self.put(R1=self.row(3,tier3=trial,inferred="仅从源码猜测"),rc=1)
        self.put(R1=self.row(2,tier3=dict(trial,reason="没时间")),rc=1)
        self.put(R1=self.row(2,tier3=trial))
        self.assertTrue(self.cli("finish")["tier3_gate"]["complete"])
        self.cli("verify")

    def test_timer_during_verification_and_legacy_reports(self):
        self.init(spec(1,"增加一个入口"))
        s, specs=m.snapshot(self.root)
        s.pop("tier3_gate")
        s.pop("tier3_plan")
        # This fixture predates the single-report edition and its exact report checksum.
        s.pop("report_only")
        s.pop("workflow_release")
        s.pop("task_clock")
        s.update(closed=True,note="旧版稿")
        m.save(self.root,s,specs)
        before=(self.frozen/"review.md").read_bytes()
        self.assertNotIn("tier3_gate",self.cli("verify"))
        self.assertEqual((self.frozen/"review.md").read_bytes(),before)
        self.cli("resume","--note","用户要求用原时限继续","--keep-deadline")
        self.put(R1=self.row())
        s,specs=m.snapshot(self.root)
        self.assertTrue(s["tier3_compat"])
        with patch.object(m,"now",return_value=s["deadline"]):
            self.cli("status")
            # An already running session may still use the earlier renderer.
            s,specs=m.snapshot(self.root)
            m.write(self.frozen/"review.md",m.render(self.root,dict(s,tier3_plan={}),specs))
            info=self.cli("verify")
            self.assertTrue(info["expired"])
            self.assertFalse(info["tier3_gate"]["complete"])

    def test_timing_needs_actual_order(self):
        self.init(spec(1,"旧查询延迟更久再发新查询三轮，附三轮请求与列表对照"))
        c=self.claim(n=3)
        self.put(R1=self.row(3,tier3=c),rc=1)
        for i,check in enumerate(c["checks"]):
            check["order"]=[i*4+j for j in range(4)]
        c["checks"][1]["order"]=[4,5,7,6]
        self.put(R1=self.row(3,tier3=c),rc=1)
        c["checks"][1]["order"]=[4,5,6,7]
        self.put(R1=self.row(3,tier3=c))
        self.cli("finish")
        self.cli("verify")

    def test_targets_count_independently(self):
        self.init(spec(1,"输入和笔记各操作两轮",tier3_strategy=dict(types=["组合","重复"],targets=["输入","笔记"])))
        trial = self.claim(n=4)
        for check in trial["checks"]:
            check["target"]="输入"
        self.put(R1=self.row(3,tier3=trial),rc=1)
        for check in trial["checks"][2:]:
            check["target"]="笔记"
        self.put(R1=self.row(3,tier3=trial))
        self.cli("finish")
        self.cli("verify")

    def test_inference_needs_real_sample_and_code(self):
        self.init(spec(1,"重复赋值五轮仍只保留最后一次选择"))
        proof=dict(file="source/Map.kt",lines=[1,1],rule="赋值只取当前参数，与上次保存状态无关")
        trial=self.claim("推断",proof=proof)
        row=self.row(3,tier3=trial,inferred="余下四轮由相同写入规则推断",
                     review="输入不同值，检查是否仍显示上次选择",
                     evidence={"evidence/run.log":"抽样","source/Map.kt":"更新函数"})
        self.put(R1=dict(row,tier3=self.claim("推断")),rc=1)
        self.put(R1=dict(row,evidence={"source/Map.kt":"无抽测"}),rc=1)
        proof["lines"]=[1,5]
        self.put(R1=row,rc=1)
        proof["lines"]=[1,1]
        self.put(R1=row)
        done=self.cli("finish")
        self.assertEqual(done["tier3_gate"]["results"],{"推断":["R1"]})
        self.assertEqual(done["kinds"],{"实测＋推测":1})
        self.assertIn("实际抽测 1 次",(self.frozen/"review.md").read_text())
        self.cli("verify")
        (self.src/"Map.kt").write_text("changed")
        self.cli("verify",rc=1)

    def test_no_inference_for_live_or_explicit_evidence(self):
        specs=[spec(1,"连续重启三次"),spec(2,"重复提交 5 轮，附五轮对照"),spec(3,"重复切换，逐次实测"),
               spec(4,"重复切换",evidence=["每轮录屏"]),spec(5,"连续换行检查"),
               spec(6,"连续构建",type="hard-gate"),spec(7,"三次操作各附日志",evidence=["附三次日志"])]
        self.init(*specs)
        trial=self.claim("推断",proof={"file":"source/Map.kt","lines":[1,1],"rule":"只取当前参数"})
        row=self.row(3,tier3=trial,inferred="余下轮次推断",review="尝试另一输入",
                     evidence={"evidence/run.log":"样本","source/Map.kt":"实现"})
        result=self.put(**{s["id"]:row for s in specs},rc=1)
        self.assertEqual(set(result["errors"]),{s["id"] for s in specs})
        self.assertEqual(self.cli("finish",rc=1)["tier3_gate"]["done"],0)

    def test_timer_stop_halt_and_open_job_compatibility(self):
        self.init(spec(1,"连续对照两轮"))
        s=m.read(self.frozen/"state.json")
        s.pop("tier3_plan")
        s.pop("tier3_gate")
        m.save(self.root,s,m.rubric(self.rub))
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.cli("stop","--note"," ",rc=1)
        done=self.cli("stop","--note","用户明确要求停止本轮")
        self.assertTrue(done["closed"])
        self.assertIn("用户叫停",done["phase"])
        self.cli("resume","--keep-deadline","--note","按原截止继续")
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        with patch.object(m,"now",return_value=s["deadline"]):
            expired=self.cli("status")
            self.assertTrue(expired["expired"])
            self.assertEqual(expired["tier3_gate"]["pending"],["R1"])
            self.cli("verify")

    def test_numeric_objects_are_not_rounds(self):
        for text,n in [("两本书三种状态",1),("两处各两轮",2),("至少三次",3),
                       ("每轮连点三次，重开两轮",2),("第二次按键",1),("重复十二轮",12)]:
            self.assertEqual(t3.minimum(text),n,text)


if __name__ == "__main__":
    unittest.main()
