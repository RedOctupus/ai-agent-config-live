"""New jobs only. Local transports, disposable evidence, no live device or scoring changes."""
import contextlib
import io
from pathlib import Path
import shlex
import sys
import unittest
from unittest.mock import patch

import mobile_review as m
import review_template
import test_review_repeat as repeat
import test_review_repeat_transport as transport


class BatchFirst(repeat.World, unittest.TestCase):
    def proposal(self, delta="+1"):
        self.support("suggest","--id","R2","--quote","再提交","--risk","仅发令",
                     "--check","count count "+delta,"--check","same book")

    def test_first_action_supplies_checked_script_once_without_replay(self):
        self.setup_world("hdc")
        self.proposal()
        a=self.segment(dict(tap=self.button,page=self.p))
        self.assertEqual(next(iter(a)),"next_step")
        b=a["batch_template"]
        self.assertTrue(b["first_check"]["matched"])
        self.assertEqual(b["sources"],[a["part"]])
        self.assertEqual(self.dev.reads,2)
        self.assertEqual(len(self.calls),1)
        self.assertFalse(b["executed"])
        path=Path(b["path"])
        path.write_text(path.read_text()+"\n# 保留主评改动\n")
        self.sample()
        self.assertEqual(len(list(path.parent.glob("repeat_*.py"))),1)
        self.assertIn("保留主评改动",path.read_text())
        self.assertEqual(self.cli("status")["business_judged"],0)
        self.assertEqual(self.support("brief")["batch_review"]["generated_only"],["R2"])

    def test_first_action_with_mismatched_suggestion_preserves_gap_no_script(self):
        self.setup_world()
        self.proposal("-1")
        failed=self.segment(dict(tap=self.button,page=self.p))
        self.assertFalse(failed["batch_template"]["first_check"]["matched"])
        self.assertNotIn("command",failed["batch_template"])
        self.assertEqual(self.calls,[1])
        self.proposal()
        ok=self.segment(dict(tap=self.button,page=self.p))
        self.assertTrue(ok["batch_template"]["first_check"]["matched"])
        self.assertEqual(ok["batch_template"]["sources"],[ok["part"]])

    def test_manual_short_entry_auto_blank_keeps_checks_and_reuses_path(self):
        self.setup_world("hdc")
        self.proposal()
        args=("task","--id","R2","--brief","--device","hdc")
        first=self.cli(*args)
        self.assertEqual(first["batch_template"]["checks"],["count count +1","same book"])
        self.assertIn("再提交",first["next_step"]["tier3"])
        self.assertEqual(first["next_step"]["zone"],"预算内")
        self.assertEqual(first["next_step"]["rounds"],2)
        path=Path(first["batch_template"]["path"])
        self.assertIn("def action(value)",path.read_text())
        self.assertEqual(self.cli(*args)["next_step"]["template"],str(path))
        self.assertEqual(self.dev.reads,0)
        self.assertEqual(self.before,(self.frozen/"state.json").read_bytes())
        self.assertNotIn("next_step",self.cli("task","--pause"))

    def test_bad_optional_index_cannot_turn_a_successful_tap_into_a_retry(self):
        self.setup_world()
        (self.frozen/"repeat_templates").symlink_to(self.base)
        result=self.segment(dict(tap=self.button,page=self.p))
        self.assertIn("batch_warning",result)
        self.assertEqual(self.calls,[1])
        self.assertFalse(list(self.base.glob("repeat*.json")))

    def test_do_not_offer_old_window_or_disturb_legacy_or_hard_gate(self):
        self.setup_world()
        self.sample()
        import review_batch
        state,specs=m.snapshot(self.root)
        old=dict(state,start=state["start"]+1)
        self.assertFalse(review_batch.summary(self.root,old,specs)["generated_only"])
        state.pop("batch_first")
        m.save(self.root,state,specs)
        self.assertNotIn("next_step",self.cli("task","--id","R2"))
        self.assertNotIn("batch_review",self.cli("status"))
        self.assertNotIn("batch_template",self.cli("task","--id","R1","--device","adb"))

    def test_overdue_and_pending_put_steer_to_existing_evidence_not_retest(self):
        self.setup_world()
        now=m.now()
        self.cli("task","--id","R2")
        with patch.object(m,"now",return_value=now+650):
            step=self.cli("task","--id","R2","--brief")["next_step"]
            self.assertEqual(step["zone"],"超时")
            self.assertGreater(step["used_s"],step["limit_s"])
            self.assertIn("换题",step["advice"])
            out=self.put(R2=self.row())
            self.assertIn("R2",out["tier3_gate"]["pending"])
            self.assertEqual(out["next_step"]["pending_here"],["R2"])
            self.assertIn("draft",out["next_step"]["advice"])
            self.assertIn("R2",self.support("brief")["batch_review"]["attention"])

    def test_block_before_spawn_even_after_silent_task_or_node_rename(self):
        self.setup_world()
        self.cli("task","--id","R2")
        done=self.base/"sent"
        cmd=("--",sys.executable,"-c",f"open({str(done)!r},'w').close()")
        for flags in [("--id","R2","--node","try1"),("--node","try2")]:
            out=self.cli("run",*flags,*cmd,rc=1)
            self.assertIn("repeat --id R2",out["blocked"])
            self.assertFalse(done.exists())
        self.assertFalse(m.snapshot(self.root)[0]["runs"])
        self.assertFalse(self.cli("inbox")["reports"])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(m.main(["--root",str(self.root),"run","--id","R2","--node","standalone",
                                      "--manual-reason","单次定时采样，不能插读树",*cmd]),0)
        self.assertTrue(done.exists())
        info=self.cli("status")["batch_review"]
        self.assertIn("单次定时",info["manual"]["R2"][0])
        self.assertFalse(info["verified"])

    def test_non_repeat_command_is_free_and_gate_never_creates_a_template(self):
        self.setup_world()
        out=self.cli("task","--id","R1","--device","adb","--brief")
        self.assertNotIn("batch_template",out)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(m.main(["--root",str(self.root),"run","--id","R1","--node","build",
                                     "--",sys.executable,"-c","pass"]),0)

    def test_auto_example_runs_on_two_transports_and_only_checkpoint_counts(self):
        for kind in ["adb","hdc"]:
            with self.subTest(kind=kind):
                c=transport.Managed()
                c.setUp()
                self.addCleanup(c.doCleanups)
                c.fixture(kind)
                first=c.invoke("act",kind,"--id","R2","--page",c.pg,"--tap",c.target)
                b=first["batch_template"]
                self.assertIn("changed pick@checked",b["candidates"])
                self.assertFalse(b["checks"])
                cmd=shlex.split(b["command"])[1:]
                cmd[cmd.index("python3")]=sys.executable
                cmd+=["--check","changed pick@checked","--times","2"]
                self.assertEqual(c.invoke(*cmd,"--stop-after","1",rc=3)["confirmed"],1)
                during=c.invoke("task","--id","R2","--brief","--device",kind)
                self.assertNotIn("batch_template",during)
                self.assertIn("--resume",during["next_step"]["advice"])
                self.assertEqual(c.invoke(*cmd,"--resume")["confirmed"],2)
                status=c.invoke("status")
                self.assertEqual(status["batch_review"]["verified"],["R2"])
                self.assertFalse(status["batch_review"]["generated_only"])
                self.assertEqual(status["business_judged"],0)

    def test_frozen_plan_routes_single_round_boundary_and_timing_only_after_gates(self):
        from test_tier3_review import spec
        self.init(spec(1,"安装成功",type="hard-gate"),spec(2,"检查记录",tier3_strategy=dict(types=["边界"])),
                  spec(3,"下载暂停",tier3_strategy=dict(types=["时序"])),spec(4,"显示颜色"))
        self.assertNotIn("batch_template",self.cli("task","--id","R2","--device","hdc"))
        self.put(R1=self.row())
        for rid in ("R2","R3"):
            out=self.cli("run","--id",rid,"--node","sample","--",sys.executable,"-c","pass",rc=1)
            self.assertIn("--manual-reason",out["blocked"])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(m.main(["--root",str(self.root),"run","--id","R4","--node","other",
                                     "--",sys.executable,"-c","pass"]),0)
        self.assertEqual(len(m.snapshot(self.root)[0]["runs"]),1)

    def test_attempts_after_retry_are_not_confirmed_items(self):
        from review_checkpoints import summary
        out=summary(dict(status="完成",total=5,attempted=6,pending=5,confirmed=5))
        self.assertEqual((out["confirmed"],out["unconfirmed"],out["not_attempted"]),(5,0,0))
        self.assertIn("重试",out["attempt_note"])

    def test_takeover_precludes_prep_and_new_commands(self):
        self.setup_world()
        self.cli("handoff","--user")
        self.cli("task","--id","R2","--brief","--device","adb",rc=1)
        self.cli("run","--id","R2","--node","x","--manual-reason","单次只读核实",
                 "--",sys.executable,"-c","pass",rc=1)
        self.assertNotIn("next_step",self.cli("status","--id","R2"))
        self.assertFalse(list((self.root/"scripts").glob("repeat*.py")))
        self.assertEqual(self.dev.reads,0)

    def test_existing_candidate_is_recoverable_without_device_or_new_copy(self):
        self.setup_world("hdc")
        self.sample()
        got=self.cli("task","--id","R2","--brief")
        self.assertIn(got["next_step"]["template"],shlex.split(got["next_step"]["command"]))
        self.assertEqual(len(list((self.root/"scripts").glob("repeat*.py"))),1)
        self.assertEqual(len(self.calls),1)
        self.assertNotIn("batch_template",self.cli("task","--id","R3","--brief"))
