"""Disposable multi-product job. No real scoring or user feedback."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import mobile_review as m
import review_support as s
import review_workspace as book
import test_tier3_review as trial
from test_tier3_review import spec


class Support(unittest.TestCase):
    setUp=trial.ThirdTier.setUp
    cli=trial.ThirdTier.cli
    init=trial.ThirdTier.init
    put=trial.ThirdTier.put
    row=trial.ThirdTier.row

    def lead(self,size=21,judge=True):
        self.init(spec(1,"门槛",type="hard-gate"),*(spec(k,"两次切换并记录") for k in range(2,size+2)))
        self.put(R1=self.row())
        if judge:
            self.put(**{"R"+str(i):self.row(3 if i%2 else 2) for i in range(2,size+2)})

    def support(self,*args,rc=0):
        buf=io.StringIO()
        with patch("review_objections.read",side_effect=AssertionError), contextlib.redirect_stdout(buf):
            res=s.main(["--root",str(self.root),*map(str,args)])
        self.assertEqual(res,rc,buf.getvalue())
        return json.loads(buf.getvalue())

    def alert(self,rid,level="yellow",**kwargs):
        return self.support("alert","--id",rid,"--level",level,"--file","evidence/run.log",
                "--at","第 4 行","--gap","前后状态缺少对照","--next","对比保存前后计数",**kwargs)

    def check(self,ref,*more,rc=0):
        return self.support("checked","--ref",ref,"--file","evidence/run.log",
                            "--at","第 2 行","--seen","确认对象标签",*more,rc=rc)

    def test_pregrade_unresolved_alert_uses_risk_not_random_budget(self):
        self.lead(judge=False)
        marker=self.alert("R2")
        self.put(R2=self.row(),R3=self.row())
        import review_sampling
        state,specs=m.snapshot(self.root)
        self.assertIn("R2",review_sampling.candidates(self.root,state,specs)[2])
        draws=self.support("sample")["cases"][str(self.root)]["draws"]
        self.assertEqual([(x["kind"],x["id"]) for x in draws],[("random","R3"),("risk","R2")])
        self.support("resolve",marker["ref"],"--reason","已核本轮结果")
        self.assertNotIn("R2",review_sampling.candidates(self.root,state,specs)[2])

    def test_A21_risk_only_no_random_and_material_finding_does_not_rescore(self):
        self.lead(judge=False)
        self.put(R2=self.row())
        before=m.sha(self.frozen/"state.json")
        marker=self.alert("R2")
        case=self.support("sample")["cases"][str(self.root)]
        draw,=case["draws"]
        self.assertEqual(draw["kind"],"risk")
        self.check(draw["ref"],"--finding",marker["ref"])
        result=self.support("sample")["cases"][str(self.root)]
        self.assertIn("随机缺口",str(result["notes"]))
        self.assertFalse(result["random_done"])
        self.assertEqual(result["verified"],{"risk":1})
        self.assertEqual(result["material"],["R2"])
        self.assertEqual(m.sha(self.frozen/"state.json"),before)

    def test_advice_urgency_no_grading_or_user_inbox_and_no_repeated_duplicates(self):
        self.lead()
        before={p:m.sha(p) for p in self.root.rglob("*") if p.is_file()}
        urgent=self.alert("R2","red")
        ordinary=self.alert("R3")
        self.assertEqual(self.alert("R3")["ref"],ordinary["ref"])
        self.alert("R4","green")
        raw=self.support("brief","--id","R3","--raw")
        self.assertIn("timeline",raw)
        self.assertEqual(len(raw["alerts"]),3)
        self.assertEqual(before,{p:m.sha(p) for p in self.root.rglob("*") if p.is_file()})
        status=self.cli("status")
        self.assertEqual([x["id"] for x in status["support"]["notes"]],["R2","R3"])
        self.support("resolve",urgent["ref"],"--reason","已核原件")
        self.assertEqual([x["id"] for x in self.cli("status")["support"]["notes"]],["R3"])
        self.put(R3=self.row(2,why="依据新现场补充"))
        self.assertNotIn("support",self.cli("status"))
        closing=self.cli("finish",rc=1)
        self.assertEqual({x["id"] for x in closing["support"]["notes"]},{"R3","R4"})
        self.assertFalse(self.cli("status")["closed"])
        with patch("review_objections.read",side_effect=AssertionError):
            self.assertNotIn("entries",self.cli("inbox"))

    def test_risk_pool_skips_flagged_random_sticky_and_no_hard_gate(self):
        self.lead()
        self.alert("R2")
        draw=self.support("sample")
        self.assertEqual(draw,self.support("sample"))
        self.assertEqual(draw["reference"],3)
        picks=draw["cases"][str(self.root)]["draws"]
        self.assertEqual(len(picks),3)
        self.assertNotIn("R1",[x["id"] for x in picks])
        self.assertEqual(picks[0]["kind"],"random")
        self.assertNotEqual(picks[0]["id"],"R2")
        self.assertEqual(picks[1]["id"],"R2")
        self.assertFalse(self.support("brief")["sample"]["random_done"])
        self.check(picks[0]["ref"])
        self.check(picks[0]["ref"],rc=1)
        self.assertTrue(self.support("brief")["sample"]["random_done"])
        self.assertEqual(self.support("sample")["cases"][str(self.root)]["verified"],dict(random=1))
        self.put(**{picks[0]["id"]:self.row(1,why="更新原判")})
        self.assertFalse(self.support("brief")["sample"]["random_done"])
        changed=self.support("sample")["cases"][str(self.root)]["draws"]
        self.assertEqual(changed[0]["status"],"原判已变")
        self.assertEqual(len(changed),4)

    def test_multi_product_shared_pool_missing_candidate_and_same_rubric(self):
        self.lead(15)
        second=Support()
        second.setUp()
        self.addCleanup(second.doCleanups)
        second.lead(15,False)
        batch=self.support("--root",second.root,"sample")
        self.assertEqual((batch["reference"],batch["risk_slots"]),(3,1))
        self.assertTrue(batch["cases"][str(second.root)]["notes"])
        second.put(R2=second.row())
        second.alert("R2")
        batch=self.support("--root",second.root,"sample")
        self.assertFalse(batch["cases"][str(second.root)]["draws"])
        second.put(R3=second.row())
        batch=self.support("--root",second.root,"sample")
        self.assertEqual(batch["cases"][str(second.root)]["draws"][0]["id"],"R3")
        self.assertEqual(sum(len(x["draws"]) for x in batch["cases"].values()),3)
        third=Support()
        third.setUp()
        self.addCleanup(third.doCleanups)
        third.lead(2)
        self.support("--root",third.root,"sample",rc=1)
        self.support("--root",self.root,"sample",rc=1)
        self.support("--root",second.root,"brief",rc=1)

    def test_verified_only_credit_no_substitute_for_random(self):
        self.lead(12)
        samples=book.home(self.root)/"samples"
        samples.mkdir(parents=True,exist_ok=True)
        rev=self.support("brief","--id","R3")["selected"]["R3"]["revision"]
        args=("checked","--id","R3","--file","evidence/run.log","--independent","samples/demo.log",
              "--at","第 1 行","--seen","两台相同对象均可见","--revision",rev)
        self.support(*args,rc=1)
        demo=samples/"demo.log"
        demo.write_bytes((self.ev/"run.log").read_bytes())
        self.support(*args,rc=1)
        demo.write_text("independent")
        self.support(*args,rc=1)  # a user-written file has no provenance
        from test_review_segment import Double
        dev=Double("adb")
        with patch("review_device.Device",dev.make):
            probe=self.support("probe","adb","--serial","other","--artifact",self.a)
        args=[probe["file"] if v=="samples/demo.log" else v for v in args]
        demo=book.home(self.root)/probe["file"]
        self.support(*args)
        draw=self.support("sample")
        self.assertEqual(draw["credits"],1)
        self.assertEqual([x["kind"] for x in draw["cases"][str(self.root)]["draws"]],["credit","random"])
        demo.write_text("edited")
        self.assertEqual(self.support("sample")["credits"],0)

    def test_material_additions_require_related_alert_prevent_recursive_review(self):
        self.lead()
        picks=self.support("sample")["cases"][str(self.root)]["draws"]
        parent=picks[0]
        remaining=[f"R{i}" for i in range(2,23) if f"R{i}" not in {x["id"] for x in picks}]
        args=("expand","--parent",parent["ref"],"--id",remaining[0],"--id",remaining[1],"--why","同类切换")
        self.support(*args,rc=1)
        green=self.alert(parent["id"],"green")
        self.check(parent["ref"],"--finding",green["ref"],rc=1)
        note=self.alert(parent["id"])
        self.check(parent["ref"],"--finding",note["ref"])
        self.support(*args,"--id",remaining[2],rc=1)
        extras=self.support(*args)["extra"]
        self.assertEqual(len(extras),2)
        self.support(*args,rc=1)
        self.assertEqual(len(self.support("sample")["cases"][str(self.root)]["draws"]),5)

    def test_does_not_block_deadline_or_require_approval(self):
        self.lead(1)
        state,specs=m.snapshot(self.root)
        pending=dict(state,gate_pending={"R1":{"tier":0}})
        self.assertFalse(s.brief(self.root,pending,specs)["can_explore"])
        with self.assertRaises(ValueError):
            book.active(self.root,pending)
        self.support("sample")
        self.alert("R2")
        (book.home(self.root)/"alerts.json").write_text("{")
        self.assertIn("support_warning",self.cli("status"))
        (book.home(self.root)/"alerts.json").unlink()
        state,_=m.snapshot(self.root)
        with patch("mobile_review.now",return_value=state["deadline"]+1):
            self.assertTrue(self.cli("status")["closed"])
            info=self.support("brief")
            self.assertFalse(info["can_explore"])
            self.assertEqual(info["sample"]["pending"],["R2"])
            self.check(info["sample"]["draws"][0]["ref"])
            self.assertTrue(self.support("brief")["sample"]["random_done"])
            self.assertTrue(self.cli("status")["closed"])

    def test_stale_or_cross_product_refs_cannot_acknowledge(self):
        self.lead(3)
        self.support("alert","--id","R2","--level","red","--at","第 2 行","--file","evidence/run.log",
                      "--gap","漏","--next","补","--revision","stale",rc=1)
        self.alert("R99",rc=1)
        self.check("fake",rc=1)
        pick=self.support("sample")["cases"][str(self.root)]["draws"][0]
        self.put(**{pick["id"]:self.row(2,why="新版本")})
        self.check(pick["ref"],rc=1)


if __name__=="__main__":
    unittest.main()
