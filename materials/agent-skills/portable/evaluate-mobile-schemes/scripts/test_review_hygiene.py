"""Release regressions. Disposable jobs, mock transports and inert evidence only."""
import argparse
import sys
import unittest
from unittest.mock import patch

import mobile_review as m
import review_checkpoints as progress
import review_drafts as drafts
import review_template as template
import test_review_drafts
import test_review_offers
import test_review_repeat
import test_review_repeat_transport
import test_tier3_review


class Hygiene(unittest.TestCase):
    def fixture(self, cls):
        case = cls()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def template_loop(self, kind, readings, n=1):
        c=self.fixture(test_review_repeat.Progress)
        c.setup_world(kind)
        c.n=6
        key=c.sample()
        _,cfg,_,sources,*_=template.example(c.root,*m.snapshot(c.root),"R2",[key])
        c.last_count.clear()
        c.dev.actions.clear()
        def tree():
            c.n=readings[min(len(c.last_count),len(readings)-1)]
            return c.tree()
        c.dev.generate=tree
        c.dev.on_send=None
        result=c.loop(n,action=cfg,sources=sources)
        return c,result,m.read(c.root/result["last"])

    def test_drift_before_action_stops_without_pending_or_extra_probe(self):
        for kind in ("adb","hdc"):
            with self.subTest(kind=kind):
                c,d,row=self.template_loop(kind,[7,8,8])
                self.assertEqual((d["status"],d["attempted"],d["confirmed"],d["unconfirmed"]),("暂停",0,0,0))
                self.assertEqual(c.last_count,[7,8])
                self.assertFalse(c.dev.actions)
                self.assertEqual((row["before"]["count@text"],row["after"]["count@text"]),("Recent 7","Recent 8"))
                self.assertEqual(d["gaps"][0]["check"],"before")
                self.assertGreaterEqual(len(row["proof"]),2)
                self.assertNotIn("--verified",d["next"])

    def test_drift_between_iterations_keeps_verified_prefix(self):
        c,d,row=self.template_loop("adb",[7,7,8,9,9],2)
        self.assertEqual((d["attempted"],d["confirmed"],d["not_attempted"]),(1,1,1))
        self.assertEqual((len(c.dev.actions),c.last_count),(1,[7,7,8,9]))
        self.assertEqual(row["gaps"][0]["expected"],"Recent 8")

    def test_real_change_and_sent_noop_remain_distinct(self):
        for end,status,confirmed in ((7,"暂停",0),(8,"完成",1)):
            c,d,row=self.template_loop("hdc",[7,7,end])
            self.assertEqual((d["status"],d["attempted"],d["confirmed"],d["unconfirmed"]),(status,1,confirmed,1-confirmed))
            self.assertEqual((len(c.dev.actions),len(c.last_count)),(1,3))
            self.assertEqual(row["after"]["count@text"],"Recent "+str(end))

    def test_review_only_put_preserves_extension_and_invalidates_token(self):
        for pending in (True,False):
            with self.subTest(pending=pending):
                c=self.fixture(test_review_drafts.Drafts)
                c.put(R2=c.row())
                evidence={c.photo:"新增对照"}
                if pending:
                    evidence[c.movie]="待看"
                extra=dict(observed="新观察",review="核实对象",evidence=evidence)
                old=c.cli("draft","--extend","--input","-",batch={"R2":extra})["drafts"]["R2"]
                path=drafts.path_for(c.root,"R2")
                original=path.read_bytes()
                result=c.put(R2={"review":"核查选中对象"})
                self.assertTrue(path.is_file())
                self.assertEqual(original,path.read_bytes())
                self.assertEqual(result["drafts"]["changed"],["R2"])
                kept=c.cli("draft","--id","R2")["drafts"]["R2"]
                self.assertEqual((kept["row"],kept["waiting"]),(old["row"],old["waiting"]))
                self.assertNotIn("token",kept)
                if pending:
                    c.complete()
                else:
                    c.cli("confirm","R2="+old["token"],"--viewed",rc=1)
                self.assertEqual(m.snapshot(c.root)[0]["items"]["R2"]["review"],"核查选中对象")
                fresh=c.cli("draft","--reset","--extend","--input","-",batch={"R2":extra})["drafts"]["R2"]
                c.cli("confirm","R2="+fresh["token"],"--viewed")
                self.assertFalse(path.exists())
                self.assertEqual(m.snapshot(c.root)[0]["items"]["R2"]["observed"],"新观察")

    def test_full_put_needs_all_draft_fields_and_media(self):
        c=self.fixture(test_review_drafts.Drafts)
        row=c.row(evidence={c.photo:"图片","evidence/run.log":"原件"})
        c.cli("draft","--input","-",batch={"R2":row})
        c.put(R2=c.row())
        self.assertTrue(drafts.path_for(c.root,"R2").exists())
        c.put(R2=dict(row,checked_media=[c.photo]))
        self.assertFalse(drafts.path_for(c.root,"R2").exists())

    def test_unstored_fields_on_gap_do_not_retire_draft(self):
        c=self.fixture(test_review_drafts.Drafts)
        c.cli("draft","--input","-",batch={"R2":{"observed":"进度变化"}})
        c.put(R2=dict(tier=None,gap="缺少回放",follow="补核录像",observed="进度变化"))
        self.assertNotIn("observed",m.snapshot(c.root)[0]["items"]["R2"])
        self.assertTrue(drafts.path_for(c.root,"R2").exists())

    def test_media_and_tier3_patches_keep_draft_until_explicit_discard(self):
        c=self.fixture(test_review_drafts.Drafts)
        c.put(R2=c.row())
        c.cli("draft","--extend","--input","-",batch={"R2":{"observed":"待核的新内容"}})
        path=drafts.path_for(c.root,"R2")
        before=path.read_bytes()
        claim=c.claim("反例")
        claim["checks"][0]["file"]=next(iter(m.snapshot(c.root)[0]["items"]["R2"]["evidence"]))
        for change in (dict(add_media={c.photo:"附图"}),dict(checked_media=[c.photo]),
                       dict(tier3=claim)):
            out=c.put(R2=change)
            self.assertEqual(out["drafts"]["changed"],["R2"])
            self.assertEqual(path.read_bytes(),before)
        c.cli("draft","--discard","--id","R2")
        self.assertFalse(path.exists())

    def test_full_put_with_different_view_order_preserves_unsubmitted_preference(self):
        c=self.fixture(test_review_drafts.Drafts)
        c.complete()
        c.cli("draft","--input","-",batch={"R2":c.proposed})
        c.put(R2=dict(c.proposed,checked_media=[c.photo,c.movie]))
        preview=c.cli("draft","--id","R2")["drafts"]["R2"]
        self.assertEqual(preview["preferred_order"],[c.movie,c.photo])
        self.assertNotIn("token",preview)
        c.put(R2=c.proposed)
        self.assertFalse(drafts.path_for(c.root,"R2").exists())

    def test_corrupt_peer_isolated_from_pause_resume_and_detail(self):
        c=self.fixture(test_review_repeat_transport.Managed)
        c.prepare("adb")
        box=progress.folder(c.root)
        box.mkdir(exist_ok=True)
        (box/"another.json").write_text("{}")
        first=c.run_managed("--stop-after","1",rc=3)
        self.assertEqual(first["confirmed"],1)
        self.assertEqual(m.snapshot(c.root)[0]["runs"][-1]["exit"],0)
        status=c.cli("status")
        self.assertIn("repeat_warning",status)
        self.assertEqual(status["repeat_progress"]["R2"]["confirmed"],1)
        (c.base/"error").touch()
        last=c.run_managed("--resume",rc=3)
        self.assertEqual((last["confirmed"],last["unconfirmed"]),(1,1))
        state=m.snapshot(c.root)[0]
        self.assertEqual(state["runs"][-1]["checkpoint"]["status"],"暂停")
        self.assertEqual(state["runs"][-1]["exit"],0)
        self.assertNotIn("repeat_warning",progress.recent(c.root,state,["R2"],c.path.stem))

    def test_prior_window_does_not_mask_current_pause(self):
        c=self.fixture(test_review_repeat_transport.Managed)
        c.prepare("hdc")
        state=m.snapshot(c.root)[0]
        box=progress.folder(c.root)
        box.mkdir(exist_ok=True)
        old=dict(state,start=state["start"]-90)
        key=template.binding(old,"R2")
        row=dict(id="R2",binding=key,node=c.path.stem,status="完成",updated=old["start"],
                 total=2,pending=2,confirmed=2)
        m.write(box/(progress.digest([key,c.path.stem])+".json"),dict(row,checksum=progress.digest(row)))
        c.run_managed("--stop-after","1",rc=3)
        self.assertEqual(c.cli("status")["repeat_progress"]["R2"]["status"],"分段暂停")
        self.assertEqual(c.run_managed("--resume")["confirmed"],2)

    def test_pause_survives_missing_progress_summary_but_exit_3_alone_is_an_error(self):
        c=self.fixture(test_review_repeat_transport.Managed)
        c.prepare("adb")
        # Break only the supervisor's advisory lookup. The actual child remains a real CLI.
        with patch.dict("os.environ",c.env), patch.object(progress,"recent",return_value={}):
            state,specs=m.snapshot(c.root)
            args=argparse.Namespace(id=["R2"],node=c.path.stem,seconds=15,
                                    cmd=c.do[1:]+["--stop-after","1"])
            self.assertEqual(m.execute(c.root,state,args,specs),3)
            self.assertEqual(state["runs"][-1]["exit"],0)
            args.cmd=[sys.executable,"-B","-c","raise SystemExit(3)"]
            self.assertEqual(m.execute(c.root,state,args,specs),3)
            self.assertEqual(state["runs"][-1]["exit"],3)

    def inference(self, rounds, legacy=False):
        c=self.fixture(test_tier3_review.ThirdTier)
        c.init(test_tier3_review.spec(1,"重复赋值五轮仍只保留最后一次选择"))
        proof=dict(file="source/Map.kt",lines=[1,1],rule="赋值只取当前参数，与上次保存状态无关")
        checks=[dict(at="第 %d 行"%(i+2),result="观察 %d"%i,**({"round":n} if n else {}))
                for i,n in enumerate(rounds)]
        trial=c.claim("推断",proof=proof,checks=checks)
        c.put(R1=c.row(3,tier3=trial,observed="抽测输入并提交后选中 A",inferred="余下由同一规则推断",
                    review="输入不同值并核对",evidence={"evidence/run.log":"抽样","source/Map.kt":"更新函数"}))
        c.cli("finish")
        if legacy:
            # Model the bytes of a sealed pre-fix edition. No upgrade during read-only verify.
            state,specs=m.snapshot(c.root)
            state.update(report_version=4,workflow_release="2.30.0")
            m.write(c.frozen/"state.json",state)
            m.write(c.frozen/"state.sha256",m.sha(c.frozen/"state.json"))
            m.write(c.frozen/"review.md",m.render(c.root,state,specs))
            m.publication.published(c.root,m.publication.project(c.root,state,stage=True))
        before=(c.frozen/"review.md").read_bytes()
        c.cli("verify")
        self.assertEqual(before,(c.frozen/"review.md").read_bytes())
        return (c.frozen/"review.md").read_text()

    def test_sealed_v4_report_is_still_verifiable(self):
        self.assertIn("实际抽测 3 次",self.inference([1,1,1],legacy=True))

    def test_count_per_required_target_not_per_field(self):
        checks=[dict(target=x,round=1) for x in ("A","A","B")]
        self.assertEqual(m.report.sampling(checks,{"targets":["A","B"]}),"实际抽测 2 次")
        self.assertEqual(m.report.sampling(checks,{"targets":[]}),"实际抽测 1 次")

    def test_same_round_not_counted_per_observation(self):
        self.assertIn("实际抽测 1 次",self.inference([1,1,1]))
        self.assertIn("实际抽测 2 次",self.inference([1,1,2]))

    def test_ambiguous_rounds_show_only_observations(self):
        text=self.inference([1,None,None])
        self.assertIn("抽测观察点 3 条",text)
        self.assertNotIn("实际抽测",text)

    def test_task_and_blank_deliver_scoped_hints_and_never_run_tools(self):
        c=self.fixture(test_review_offers.Offers)
        c.prepare()
        item=c.publish()
        c.alert("R2","yellow")
        c.alert("R3","red")
        c.alert("R4","yellow")
        c.support("suggest","--id","R2","--quote","两次切换","--risk","仅发令",
                  "--check","count total +1","--check","same book")
        for cmd in (("task","--id","R2"),("repeat","--id","R2","--blank","hdc")):
            with self.subTest(cmd=cmd), patch.object(template,"hints",wraps=template.hints) as hints:
                result=c.cli(*cmd)
                self.assertIn("manual_tools",result)
                self.assertEqual(result["manual_tools"]["items"],[item])
                self.assertEqual({x["id"] for x in result["support"]["notes"]},{"R2","R3"})
                self.assertIn("focus",result)
                self.assertEqual(hints.call_count,1)
                self.assertIn("suggested_checks",result)
                if cmd[0]=="repeat":
                    self.assertEqual(result["checks"],result["suggested_checks"]["R2"]["checks"])
                    self.assertFalse(result["executed"])
        for args in (("task","--id","R3"),("task","--pause"),("task",)):
            self.assertNotIn("manual_tools",c.cli(*args))
        c.log.write_text("changed")
        for cmd in (("task","--id","R2"),("repeat","--id","R2","--blank","hdc")):
            out=c.cli(*cmd)
            self.assertIn("manual_tool_warning",out)
            self.assertNotIn("manual_tools",out)
        self.assertFalse(c.marker.exists())

    def test_generated_example_has_focus_even_with_broken_suggestion_book(self):
        import review_workspace as book
        c=self.fixture(test_review_repeat.Progress)
        c.setup_world()
        key=c.sample()
        box=book.home(c.root)
        box.mkdir(exist_ok=True,parents=True)
        (box/"expectations.json").write_text("{")
        out=c.cli("repeat","--id","R2","--part",key,"--check","count count +1")
        self.assertEqual(out["checks"],["count count +1"])
        self.assertIn("check_warning",out)
        self.assertIn("R2",out["focus"]["items"])
        self.assertEqual(c.calls,[1])
