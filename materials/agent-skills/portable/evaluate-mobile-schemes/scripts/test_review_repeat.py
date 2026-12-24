"""Only disposable roots, Android/Harmony doubles and bounded supervisor tests."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import mobile_review as m
import review_device as devices
import review_repeat as rr
import review_support
import review_template as tpl
from test_review_segment import Job
from test_review_targets import item, xml, harmony


class World(Job):
    def setup_world(self, kind="adb", gate=True):
        self.start(kind,gate)
        self.n = 0
        self.calls = []
        self.book = "Alpha"
        self.first = ""
        self.inc = 1
        self.last_count = []
        self.dev.generate = self.tree
        self.dev.on_send = lambda:self.act(self.n+1)
        self.p,self.button,self.number,self.title,self.top = self.remember(self.tree(),"current.xml")
        self.command = dict(root=str(self.root),id="R2",node="seq",pid=os.getppid(),until=m.now()+90)

    def tree(self):
        self.last_count.append(self.n)
        return (xml if self.dev.kind=="adb" else harmony)(
            item("page","here"),item("save","Save",bounds="[40,2][90,65]"),
            item("count","Recent "+str(self.n)),item("book",self.book),item("row",self.first))

    def act(self,value):
        self.calls.append(value)
        self.n += self.inc
        self.first = str(value)

    def sample(self):
        result = self.segment(dict(tap=self.button,page=self.p))
        self.assertIn("repeat_hint",result)
        return result["part"]

    def loop(self, n=13, *, action=None, inputs=None, check=None, flags=(), **kw):
        args = rr.options(["--go",*flags])
        with patch.dict(os.environ,MOBILE_REVIEW_RUN=json.dumps(self.command)), \
             patch.object(devices,"Device",self.dev.make):
            return rr.Loop(action or self.act,inputs if inputs is not None else list(range(1,n+1)),
                           check or ["count count +1","same book"],self.dev.kind,args,
                           **dict(dict(cap=None,rid=None,binding=None,sources=None,needs_clip=False,grouped=False),
                                  **kw)).run()

    def support(self,*args):
        return review_support.invoke(review_support.parser().parse_args(["--root",str(self.root),*args]))


class Template(World,unittest.TestCase):
    def test_generation_no_replay_fresh_refs_and_proposals(self):
        self.setup_world()
        key=self.sample()
        self.assertEqual(len(self.calls),1)
        self.support("suggest","--id","R2","--quote","再提交","--risk","仅发令",
                     "--check","count count +1","--check","same book")
        self.assertTrue(self.support("brief","--id","R2")["suggested_checks"]["R2"]["confirm"])
        self.assertNotIn("suggested_checks",self.support("brief","--id","R3"))
        out=self.cli("repeat","--id","R2","--times","6")
        self.assertEqual((out["sources"],out["candidates"],out["checks"]),
                         ([key],["count count +1"],["count count +1","same book"]))
        self.assertFalse(out["executed"])
        self.assertEqual(self.calls,[1])
        self.assertNotIn("65,",Path(out["path"]).read_text())
        self.assertEqual(self.before,(self.frozen/"state.json").read_bytes())
        self.support("suggest","--id","R2","--remove")
        fallback=self.cli("repeat","--id","R2")
        self.assertFalse(fallback["checks"])
        self.assertNotEqual(fallback["path"],out["path"])
        self.assertNotIn("suggested_checks",fallback)
        self.assertNotIn("suggested_checks",self.support("brief","--id","R2"))
        self.assertEqual(self.cli("status")["business_judged"],0)

    def test_selection_order_partial_and_tampered_are_rejected(self):
        self.setup_world("hdc")
        a,b=self.sample(),self.sample()
        out=self.cli("repeat","--id","R2","--last","2")
        self.assertEqual(out["sources"],[a,b])
        for flags in [("--part",b,"--part",a),("--part",a,"--part",a),("--last","3")]:
            self.cli("repeat","--id","R2",*flags,rc=1)
        self.cli("repeat","--id","R3","--part",a,rc=1)
        (self.ev/b/"events.jsonl").write_text("{}")
        self.cli("repeat","--id","R2",rc=1)
        self.assertEqual(len(self.calls),2)

    def test_first_check_and_protected_scope_before_sending(self):
        self.setup_world()
        self.sample()
        wrong=self.cli("repeat","--id","R2","--check","count count -1")
        self.assertFalse(wrong["first_check"]["matched"])
        commands=self.cli("repeat","--id","R2","--check","count count +1","--check","same book")
        self.assertTrue(commands["first_check"]["matched"])
        scope=m.snapshot(self.root)
        _,action,_,sources,*_=tpl.example(self.root,*scope,"R2",commands["sources"])
        reads=self.dev.reads
        with self.assertRaisesRegex(ValueError,"首例未能证实"):
            self.loop(action=action,check=wrong["checks"],sources=sources)
        self.assertEqual(self.dev.reads,reads)
        self.book="Other"
        mismatch=self.loop(action=action,check=commands["checks"],sources=sources)
        self.assertIn("首例保护对象",mismatch["reason"])
        self.assertEqual(mismatch["attempted"],0)
        self.assertEqual(self.calls,[1])

    def test_readonly_example_cannot_drive_a_repeat(self):
        self.setup_world()
        self.segment(dict(read=self.number,page=self.p))
        self.cli("repeat","--id","R2",rc=1)
        self.assertEqual(self.calls,[])

    def test_no_gate_no_symlink_no_bypass_via_stub(self):
        self.setup_world(gate=False)
        self.cli("repeat","--id","R2","--blank","adb",rc=1)
        self.put(R1=self.row())
        self.cli("repeat","--id","R1","--blank","adb",rc=1)
        foo=self.base/"elsewhere"
        foo.mkdir()
        (self.root/"scripts").symlink_to(foo)
        self.cli("repeat","--id","R2","--blank","adb",rc=1)
        self.assertFalse(list(foo.iterdir()))
        self.cli("handoff","--user")
        with self.assertRaises(InterruptedError):
            self.loop()
        self.assertEqual(self.dev.reads,0)

    def test_invalid_advice_stays_local_and_does_not_block(self):
        self.setup_world()
        for part in (["--quote","再提交","--check","same book"],["--quote","臆造","--check","count count +1"],
                     ["--quote","再提交","--check","run ./other"]):
            with self.assertRaises(ValueError):
                self.support("suggest","--id","R2","--risk","旧状态",*part)
        self.support("suggest","--id","R2","--quote","再提交","--risk","旧状态","--check","count count +1")
        from review_workspace import home
        (home(self.root)/"expectations.json").write_text("{}")
        self.sample()
        out=self.cli("repeat","--id","R2")
        self.assertFalse(out["checks"])
        self.assertIn("check_warning",out)
        self.assertEqual(len(self.calls),1)

    def test_bad_and_partial_inputs_rejected_before_loop(self):
        self.setup_world()
        self.segment(dict(tap=self.button,page=self.p,expect=[[self.number,"text","wrong"]]),rc=1)
        self.cli("repeat","--id","R2",rc=1)
        self.cli("repeat","--id","R2","--blank","hdc","--times","0",rc=1)
        self.cli("repeat","--id","R2","--blank","hdc","--check","same book",rc=1)
        self.assertEqual(self.calls,[1])

    def test_multiple_inputs_do_not_guess_the_variable(self):
        with self.assertRaises(ValueError):
            tpl.parameterize(dict(steps=[dict(input="a"),dict(input="b")]))
        config=dict(steps=[dict(input="x",value="previous",expect=[["x","text","previous"]]),
                           dict(tap="s",require=[["x","text","previous"],["s","text","previous"]])])
        self.assertTrue(tpl.parameterize(config))
        steps=rr.materialize(config,"new",None)["steps"]
        self.assertEqual((steps[0]["value"],steps[0]["expect"][0][2],steps[1]["require"][0][2]),
                         ("new","new","new"))
        self.assertEqual(steps[1]["require"][1][2],"previous")

    def test_eligibility_and_incidentals(self):
        self.setup_world()
        self.sample()
        self.cli("handoff","--user")
        self.cli("repeat","--id","R2","--blank","hdc",rc=1)
        self.assertEqual(len(self.calls),1)


class Progress(World,unittest.TestCase):
    def test_existing_script_checks_local_trees_only(self):
        self.setup_world()
        names=["evidence/pre.xml","evidence/post.xml","evidence/same.xml"]
        for n,key in enumerate(names):
            self.n=min(n,1)
            (self.root/key).write_text(self.tree())
        with patch.dict(os.environ,MOBILE_REVIEW_RUN=json.dumps(self.command)):
            out=rr.check_trees(*names[:2],check=["same book","count count +1"])
            self.assertTrue(out["matched"])
            self.assertIn("marker",out)
            bad=rr.check_trees(*names[1:],check=["same book","count count +1"])
            self.assertFalse(bad["matched"])
            self.assertEqual(bad["gaps"][0]["actual"],"Recent 1")
            self.assertEqual(len(m.read(self.root/bad["last"])["proof"]),2)
            with self.assertRaises(ValueError):
                rr.check_trees(names[0],names[0],check=["count count +1"])
            with self.assertRaises(ValueError):
                rr.check_trees(names[0],"../outside.xml",check=["count count +1"])
            self.cli("handoff","--user")
            with self.assertRaises(InterruptedError):
                rr.check_trees(*names[:2],check=["count count +1"])
        self.assertEqual(self.calls,[])
        self.assertEqual(self.dev.reads,0)
        self.assertEqual(self.cli("status")["business_judged"],0)

    def test_first_small_large_progress_without_scoring(self):
        self.setup_world()
        self.last_count.clear()
        out=self.loop(n=15)
        self.assertEqual(self.last_count,[0,1,4,14,15])
        self.assertEqual((out["confirmed"],out["attempted"],out["status"]),(15,15,"完成"))
        self.assertEqual(self.before,(self.frozen/"state.json").read_bytes())
        self.assertEqual(self.support("brief")["repeat_progress"]["R2"]["confirmed"],15)
        self.assertIn("marker",out)
        self.assertEqual(self.cli("status")["repeat_progress"]["R2"]["total"],15)
        with self.assertRaises(ValueError):
            self.loop(n=15)
        with self.assertRaises(ValueError):
            self.loop(n=15,flags=["--resume"])
        self.assertEqual(len(self.calls),15)

    def test_successful_return_and_zero_progress_pauses_first(self):
        self.setup_world("hdc")
        def noop(x):
            self.calls.append(x)
            return True
        out=self.loop(n=101,action=noop)
        self.assertEqual(self.calls,[1])
        self.assertEqual([out[k] for k in ("confirmed","unconfirmed","not_attempted")],[0,1,100])
        self.assertEqual(out["gaps"][0]["actual"],"Recent 0")
        record=m.read(self.root/out["last"])
        self.assertEqual(len(record["proof"]),2)
        self.assertEqual(record["result"],"差异待核")
        self.assertEqual(self.loop(n=101,flags=["--resume"])["status"],"暂停")
        self.assertEqual(self.calls,[1])

    def test_acknowledge_partial_then_resume_only_unapplied(self):
        self.setup_world()
        def subset(v):
            self.calls.append(v)
            if v<=2:
                self.n+=1
        out=self.loop(8,action=subset)
        self.assertEqual((out["confirmed"],out["unconfirmed"],out["not_attempted"]),(1,3,4))
        for flags in (["--resume"],["--resume","--verified","3","--retry"],["--resume","--verified","2"]):
            self.assertEqual(self.loop(8,flags=flags)["status"],"暂停")
            self.assertEqual(self.calls,[1,2,3,4])
        resumed=self.loop(8,flags=["--resume","--verified","2","--retry"])
        self.assertEqual(self.calls,[1,2,3,4,3,4,5,6,7,8])
        self.assertEqual((resumed["confirmed"],resumed["attempted"]),(8,10))

    def test_one_lost_reply_not_replayed(self):
        self.setup_world()
        def lost(x):
            self.act(x)
            raise RuntimeError("lost")
        result=self.loop(3,action=lost)
        self.assertEqual(result["unconfirmed"],1)
        self.assertEqual(m.read(self.root/result["last"])["after"]["count@text"],"Recent 1")
        self.assertEqual(self.loop(3,flags=["--resume","--verified","0","--retry"])["status"],"暂停")
        self.assertEqual(self.loop(3,flags=["--resume","--verified","1"])["confirmed"],3)
        self.assertEqual(self.calls,[1,2,3])

    def test_callback_failure_during_user_handoff_prohibits_readback(self):
        self.setup_world("hdc")
        def interrupted(value):
            self.act(value)
            (self.frozen/".user-control").touch()
            raise RuntimeError("lost")
        result=self.loop(action=interrupted)
        self.assertEqual((self.dev.reads,len(self.calls),result["unconfirmed"]),(1,1,1))

    def test_preserve_book_and_preexisting_result(self):
        self.setup_world()
        def drift(v):
            self.act(v)
            self.book = "Beta"
        result=self.loop(10,action=drift)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(result["gaps"][0]["field"],"book@text")
        self.command["node"]="second"
        no_op=self.loop(3,check=["equals book Beta","same count"])
        self.assertEqual(no_op["attempted"],0)
        self.assertEqual(len(self.calls),1)

    def test_boundary_not_approximated_or_confirmed_by_count_alone(self):
        self.setup_world("hdc")
        self.n=94
        groups=[]
        def add(batch):
            groups.append(batch)
            for value in batch:
                self.n=min(100,self.n+1)
                self.first=value
        inputs=list("abcdefgh")
        out=self.loop(action=add,inputs=inputs,check=["latest row","count count +1","same book"],cap=100,grouped=True)
        self.assertEqual([len(g) for g in groups],[1,3,1,1,1,1])
        self.assertEqual((out["confirmed"],self.n,self.first),(8,100,"h"))
        self.command["node"]="cap"
        bad=self.loop(action=lambda _:True,inputs=["missing"],check=["latest row","count count +1"],cap=100)
        self.assertEqual(bad["gaps"][0]["field"],"row@text")
        self.assertEqual(bad["confirmed"],0)

    def test_resume_detects_plan_and_current_state_drift(self):
        self.setup_world()
        first=self.loop(5,flags=["--stop-after","2"])
        self.assertEqual(first["confirmed"],2)
        with self.assertRaises(ValueError):
            self.loop(6,flags=["--resume"])
        self.book="Other"
        self.assertEqual(self.loop(5,flags=["--resume"])["status"],"暂停")
        self.assertEqual(self.calls,[1,2])
        self.book="Alpha"
        self.assertEqual(self.loop(5,flags=["--resume"])["confirmed"],5)
        self.assertEqual(self.calls,[1,2,3,4,5])

    def test_resume_rechecks_original_trees_and_sealed_journal(self):
        self.setup_world()
        first=self.loop(6,flags=["--stop-after","2"])
        tree=next(iter(m.read(self.root/first["last"])["proof"]))
        (self.root/tree).write_text("modified")
        with self.assertRaises(ValueError):
            self.loop(6,flags=["--resume"])
        progress=next((self.frozen/"repeats").glob("*.json"))
        progress.write_text("{}")
        with self.assertRaises(ValueError):
            self.loop(6,flags=["--resume"])
        self.assertEqual(self.calls,[1,2])

    def test_handoff_no_extra_read_or_cleanup_after_intent(self):
        self.setup_world()
        def take(v):
            self.act(v)
            (self.frozen/".user-control").touch()
        result=self.loop(101,action=take)
        self.assertEqual(self.dev.reads,1)
        self.assertEqual(self.calls,[1])
        self.assertEqual(result["unconfirmed"],1)
        self.assertEqual(result["status"],"暂停")
        self.assertEqual(self.cli("status")["business_judged"],0)

    def test_custom_function_needs_supervisor(self):
        self.setup_world()
        with patch.dict(os.environ,{},clear=True), self.assertRaises(ValueError):
            self.loop_unmanaged()
        self.assertEqual(self.dev.reads,0)

    def loop_unmanaged(self):
        rr.context()
