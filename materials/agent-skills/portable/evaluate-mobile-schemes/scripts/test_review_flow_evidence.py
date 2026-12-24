"""N11–N14. Match claims with observations, do not re-grade or transcribe evidence."""
import os
from pathlib import Path
import tempfile
import unittest

import mobile_review as m
from review_flow import Board
from test_review_flow_plan import sheet, CORPUS


class Claims(unittest.TestCase):
    def setUp(self):
        from review_flow_evidence import Proofs
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        (self.root/"evidence").mkdir()
        self.state=dict(start=m.now()-12,deadline=m.now()+120,pkg="book.app",serial="abc",
                        format=m.FORMAT,root=str(self.root),model="sim",rubric_sha="f"*64)
        self.board=Board.new(sheet(),{})
        for name,text in [("a","pause"),("b","done"),("copy","pause"),("c","else")]:
            (self.root/"evidence"/name).write_text(text)
        self.p=Proofs(self.board,self.root,self.state)

    def fact(self,name="a",**kw):
        return self.p.add(**dict(dict(task="R7",files=["evidence/"+name],subject="A",
                                action="pause",effect="stopped",level="verified"),**kw))

    def test_A23_adequate_short_claim_stops_here(self):
        f=self.fact()
        ok=self.p.cite("R7",[f],{"subject":"A","action":"pause"},answer="一停一走")
        self.assertEqual(ok["fit"],"yes")
        self.assertEqual(self.board.tasks["R7"]["status"],"done")
        bad=self.p.cite("R7.3",[f],{"action":"notify"},answer="两条通知")
        self.assertEqual(bad["fit"],"mismatch")
        self.assertIn("action",bad["wrong"])
        self.assertEqual(self.board.tasks["R7"]["status"],"done")
        self.assertFalse(self.board.data["events"])
        self.assertFalse(self.board.data["grades"])

    def test_A08_or_A11_probe_is_not_delivery(self):
        for level in ("observed","hypothesis"):
            f=self.fact(level=level)
            self.assertEqual(self.p.cite("R7",[f],{"subject":"A"})["fit"],"uncertain")
        f=self.fact(delivery="not_sent")
        self.assertEqual(self.p.cite("R7",[f],{"action":"pause"})["fit"],"mismatch")
        with self.assertRaises(ValueError):
            self.fact(files=["../a"])
        with self.assertRaises(ValueError):
            self.fact(files=["samples/assistant.png"])
        with self.assertRaises(ValueError):
            self.fact(files=[])

    def test_A10_two_captures_do_not_make_one(self):
        f=self.fact(series="restart-1")
        g=self.fact("b",series="restart-2")
        self.assertIn("series",self.p.cite("R7",[f,g],{"series":"restart-1"})["wrong"])
        self.assertEqual(self.p.cite("R7",[g],{"subject":"B"})["fit"],"mismatch")
        (self.root/"evidence/b").write_text("changed")
        self.assertIn("file",self.p.cite("R7",[g],{"subject":"A"})["wrong"])

    def test_A12_distinguish_static_from_increase(self):
        for current in ("duplicate","unchanged"):
            f=self.fact(effect=current)
            result=self.p.cite("R7",[f],{"effect":"added"})
            self.assertEqual(result["fit"],"mismatch")
            self.assertEqual(result["next"],"换引用或收窄主张")

    def test_A13_only_reopen_dependent_evidence_keep_grade(self):
        a=self.fact()
        b=self.fact("b",task="R2",depends=[a])
        c=self.fact("c",task="R12")
        for k,f in (("R7",a),("R2",b),("R12",c)):
            self.p.cite(k,[f],{"action":"pause"},answer="暂停")
            self.board.grade(k,2)
        self.p.challenge(a,"重启后条件丢失")
        self.assertEqual(self.board.tasks["R2"]["status"],"checking")
        self.assertEqual(self.board.tasks["R12"]["status"],"done")
        self.assertEqual(self.board.data["grades"]["R7"],dict(status="review",tier=2))
        self.assertEqual(self.board.data["grades"]["R12"]["status"],"open")

    def test_A14_rounds_and_epochs(self):
        a=self.fact()
        copy=self.fact("copy")
        b=self.fact("b")
        self.board.tasks["R7.3"]["rounds"]=2
        x=self.p.cite("R7.3",[a,copy],{"effect":"stopped"},answer="暂停")
        self.assertEqual((x["fit"],x["rounds"],x["missing"]),("yes",1,1))
        self.assertEqual(self.board.tasks["R7.3"]["status"],"gap")
        y=self.p.cite("R7.3",[a,b],{"effect":"stopped"},answer="暂停")
        self.assertEqual(y["missing"],0)
        self.board.invalidate("reinstall")
        self.assertFalse(self.p.current(a))
        self.assertEqual(self.p.cite("R2",[a],{"action":"pause"})["fit"],"yes")
        self.assertEqual(self.p.cite("R2",[a],{"action":"pause"},live=True)["fit"],"uncertain")

    def test_A22_sample_and_restore_must_be_current(self):
        for checks in ({"responds":True},{"readable":False,"discriminates":True}):
            self.assertFalse(self.p.sample("business","mock",checks,["evidence/a"])["ready"])
        ok=self.p.sample("business","candidate",dict(readable=True,discriminates=True),["evidence/b"])
        self.assertTrue(ok["ready"])
        self.assertEqual(self.p.restore()["business"],"candidate")
        self.p.sample("official","checker",dict(responds=True),["evidence/c"])
        self.assertEqual(self.p.restore()["business"],"candidate")
        self.board.invalidate("source")
        self.assertNotIn("business",self.p.restore())

    def test_A13_orphaned_dependency_and_plain_json_are_not_live_ui_proof(self):
        p=self.root/"evidence/config.json"
        p.write_text('{"status":"ok"}')
        cause=self.fact("config.json")
        self.assertEqual(self.p.cite("R7",[cause],{"form":"tree"})["fit"],"mismatch")
        fact=self.fact("b",depends=[cause])
        p.write_text("{}")
        self.assertEqual(self.p.cite("R7",[fact],{"subject":"A"})["fit"],"uncertain")
        self.assertFalse(self.p.current(fact))

    def test_A10_A14_scope_and_control_types_are_explicit(self):
        f=self.fact("a")
        for args in (dict(live="false"),dict(counterexample="false")):
            with self.assertRaises(ValueError):
                self.p.cite("R7",[f],{"subject":"A"},**args)
        with self.assertRaises(ValueError):
            self.p.cite("R7",[f],{"series":None})
        with self.assertRaises(ValueError):
            self.fact("a",series=["one","two"])


@unittest.skipUnless(CORPUS,"requires sealed manifest")
class OnDisk(unittest.TestCase):
    def setUp(self):
        from review_flow_evidence import Proofs
        self.manifest=m.read(Path(CORPUS))
        root=Path(__file__).resolve().parents[3]/self.manifest["base"]
        state,specs=m.snapshot(root)
        self.b=Board.new(specs,{})
        self.p=Proofs(self.b,root,state)

    def inputs(self,rid):
        return next(case["inputs"] for case in self.manifest["cases"] if case["rubric"]==rid)

    def ui(self,name):
        from review_targets import Layout
        tree=Layout((self.p.root/name).read_text(),self.p.state["pkg"])
        return {n.value("id"):n.text for n in tree.nodes if not n.private and n.value("id")}

    def test_A10_wrong_chain_and_A12_wrong_interval(self):
        for rid in ("R10","R14","R30"):
            with self.subTest(rid=rid):
                clip,tree,*_=self.inputs(rid)
                first=self.p.add(rid,[clip["file"]],"对象","查看","采样",
                                 interval=clip["interval_s"],level="verified")
                later=self.p.add(rid,[tree],"对象","查看","采样",level="verified")
                self.assertEqual(self.p.cite(rid,[later],{"form":"tree"})["fit"],"yes")
                self.assertEqual(self.p.cite(rid,[first,later],{"same_capture":True})["fit"],"mismatch")
                self.assertEqual(self.p.cite(rid,[first,later],{"subject":"对象"})["fit"],"yes")
        self.assertTrue(self.ui(self.inputs("R10")[1])["reader_tab_count"].endswith("selected 2"))
        for name in self.inputs("R30")[1:3]:
            self.assertEqual(self.ui(name)["bookmarks_count"],"Bookmarks 1")

    def test_A11_wrong_network_premise_and_identical_permissions(self):
        _,shot,audit=self.inputs("R22")
        reports=m.read(Path(CORPUS).parent/audit["audit_file"])["events"]
        report=next(item for item in reports if item["position"]==audit["position"])
        self.assertIn("not found",report["output_excerpt"])
        x=self.p.add("R22",[shot],"network","disconnect","unknown",delivery="not_sent",level="observed")
        self.assertIn("delivery",self.p.cite("R22",[x],{"action":"disconnect"})["wrong"])
        trees=self.inputs("R25")[1:5]
        self.assertEqual(len({m.sha(self.p.root/f) for f in trees}),1)
        refs=[self.p.add("R25",[name],"library","view","unchanged",level="verified") for name in trees]
        self.assertEqual(self.p.cite("R25",refs,{"subject":"notifications"})["fit"],"mismatch")
        self.assertEqual(self.p.cite("R25",refs,{"action":"view"})["rounds"],1)

    def test_A12_A13_reimport_and_scoped_filter_failure(self):
        before,after=self.inputs("R26")[-2:]
        self.assertEqual(self.ui(before)["library_count"],self.ui(after)["library_count"])
        self.assertEqual(self.ui(after)["library_status"],"Already in library")
        x=self.p.add("R26.3",[before,after],"same","import","already",level="verified")
        self.assertIn("effect",self.p.cite("R26.3",[x],{"effect":"new"})["wrong"])
        a,b,_=self.inputs("R12")
        self.assertTrue(self.ui(a)["bookmarks_filter"])
        self.assertFalse(self.ui(b)["bookmarks_filter"])
        x=self.p.add("R12",[a,b],"bookmarks","restart","empty",level="verified")
        self.assertEqual(self.p.cite("R12",[x],{"subject":"all"})["fit"],"mismatch")
        self.assertEqual(self.p.cite("R12",[x],{"subject":"bookmarks"},answer="本次过滤词为空",
                                     counterexample=True)["fit"],"yes")

    def test_A22_history_science_distinguishable_computing_not(self):
        names=self.inputs("R24")
        for i,query in enumerate(("history","science","computing")):
            fields=self.ui(names[i])
            self.assertEqual(fields["explore_search_input"],query)
            titles=[text.lower() for k,text in fields.items() if k.startswith("book_title_")]
            self.assertTrue(titles and all(query in s for s in titles))
            different=not (any("science" in s for s in titles) and any("history" in s for s in titles))
            item=self.p.sample("business",query,dict(readable=True,discriminates=different),[names[i]])
            self.assertEqual(item["ready"],i<2)

    def test_A23_only_the_supported_claim(self):
        names=["evidence/r9-"+x+".json" for x in ("two-parallel","paused-one","completed-other")]
        fact=self.p.add("R9.3",names,"two downloads","pause","isolated",level="verified")
        self.assertEqual(self.p.cite("R9.3",[fact],{"effect":"isolated"})["fit"],"yes")
        self.assertEqual(self.p.cite("R9.3",[fact],{"action":"notify"})["fit"],"mismatch")

    def test_A08_clip_and_trees_are_separate(self):
        rows=self.manifest["cases"][1]["inputs"]
        clip=rows[0]["file"]
        with self.assertRaises(ValueError):
            self.p.add("R17",[clip],"lock","show","clock",interval=[59,400])
        f=self.p.add("R17",[clip],"lock","show","clock",interval=rows[0]["interval_s"],level="verified")
        self.assertEqual(self.p.cite("R17",[f],{"subject":"intro"})["fit"],"mismatch")
        names=[x["file"] for x in rows[1:6]]
        g=self.p.add("R17",names,"intro","page","1→2→3→2→1",level="verified")
        self.assertEqual(self.p.cite("R17",[g],{"subject":"intro","action":"page"})["fit"],"yes")
        self.assertEqual(self.p.cite("R17",[g],{"action":"hold"})["fit"],"mismatch")


class Branches(unittest.TestCase):
    setUp=Claims.setUp
    fact=Claims.fact

    def split(self):
        from test_review_flow_plan import reading
        import review_requirements as req
        source=req.freeze(sheet(),"f"*64)
        a=reading(source,"lead")
        rows=a["items"]["R7"]
        rows[0]["alternative"]="任选其一"
        rows.append(dict(rows[0],key="other"))
        rows.append(dict(rows[0],key="conditional",alternative="单独",when="前提成立时",requires=["change"]))
        rows.append(dict(rows[0],key="lower",alternative="较低档",tier=1,quote="部分"))
        self.board.apply(req.compare(source,a,dict(a,reader="assistant")))

    def test_A01_A02_reviewed_or_and_conditional_never_fabricate_missing_proof(self):
        from review_attention import unfinished
        self.split()
        b=self.board
        alt="R7.2.other"
        cond="R7.2.conditional"
        self.assertNotIn("R7.2.lower",b.tasks)
        b.plan({cond:{"after":[]}})
        self.assertIn("R7",b.tasks[cond]["after"])
        f=self.fact(task=alt)
        self.p.cite(alt,[f],{"subject":"A"},answer="由另一项证实")
        self.assertNotIn("R7",unfinished(b))
        self.assertEqual(b.policy(cond)["level"],"allow")
        self.assertNotEqual(b.tasks["R7"]["status"],"done")
        with self.assertRaises(ValueError):
            self.p.not_applicable("R2",[f],"没有条件分支")
        with self.assertRaises(ValueError):
            self.p.not_applicable(cond,[self.fact(level="hypothesis")],"仅推测")
        self.p.not_applicable(cond,[f],"当前对象未开启此能力")
        self.assertNotIn(cond,unfinished(b))
        self.p.challenge(f,"核错对象")
        self.assertIn("R7",unfinished(b))
        self.assertIn(cond,unfinished(b))
        self.assertFalse(b.data["grades"])

    def test_A02_negative_on_one_path_leaves_other_open(self):
        from review_attention import unfinished
        self.split()
        self.p.cite("R7",[self.fact()],{"action":"pause"},answer="此路径不能实现",counterexample=True)
        self.assertIn("R7.2.other",unfinished(self.board))
