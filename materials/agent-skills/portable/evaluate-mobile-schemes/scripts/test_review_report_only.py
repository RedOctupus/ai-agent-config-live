"""New jobs have one report. Use only temporary fixtures, never a live workspace."""
import unittest
from unittest.mock import patch

import mobile_review as m
import progress_view
import test_review_audit as fixture
from test_tier3_review import spec


class SingleReport(unittest.TestCase):
    setUp = fixture.Audit.setUp
    cli = fixture.Audit.cli
    init = fixture.Audit.init
    put = fixture.Audit.put
    row = fixture.Audit.row
    claim = fixture.Audit.claim
    state = fixture.Audit.state
    page = fixture.Audit.page
    gate = fixture.Audit.gate

    def assert_single(self, result):
        report = self.frozen/"review.md"
        self.assertEqual(result.get("read_first"),str(report))
        self.assertNotIn("gallery",result)
        for name in ("visual.html","visual.md","gallery-integrity.json","screens.json"):
            self.assertFalse((self.frozen/name).exists(),name)
            self.assertNotIn(name,report.read_text())
            self.assertNotIn(name,str(result))
        self.assertEqual(m.read(self.frozen/"report-integrity.json")["files"]["review.md"],m.sha(report))
        shown = progress_view.build_state(self.root)
        self.assertEqual(shown["review"]["read_first"],str(report))
        self.assertTrue(shown["report"]["url"].endswith("/review.md"))
        self.assertTrue(self.state()["report_only"])
        return report.read_text()

    def test_finish_review_and_timer_still_show_verified_evidence(self):
        with patch.dict("sys.modules",{"review_gallery":None}):
            self.init(spec(1,"核对截图"))
            self.assertIn("进行中",self.cli("repair",rc=1)["blocked"])
            self.cli("task","--id","R1")
            self.put(R1=self.page())
            answer=self.cli("finish")
            self.assertIn("旧图已核黑色",self.assert_single(answer))
            self.assertIn("R1",answer["visual"]["checked"])
            self.assertTrue(answer["task_time"]["ended"])
            page=progress_view.build_state(self.root)
            self.assertTrue(page["review"]["task_time"]["ended"])
            self.assertTrue(page["records"]["test"]["items"]["R1"]["artifacts"][0]["exists"])
            self.assert_single(self.cli("verify"))
            revision=self.cli("feedback","--id","R1","--tier","1","--note","只见到首屏")
            self.assertIn("只见到首屏",self.assert_single(revision))
            self.assertIn("人工定档",self.assert_single(self.cli("verify")))

    def test_expiry_reopen_and_user_stop_never_generate_an_extra_edition(self):
        self.init(spec(1,"启动"))
        self.put(R1=self.row())
        with patch.object(m,"now",return_value=self.state()["deadline"]+1):
            last=self.cli("status")
            self.assertTrue(last["expired"])
            body=self.assert_single(last)
            self.assertIn("R1",last["tier3_gate"]["pending"])
            self.cli("resume","--minutes","1","--note","模拟授权")
            self.assertEqual((self.frozen/"before-resume-1.md").read_text(),body)
            self.assert_single(self.cli("stop","--note","现在停止"))
            self.assert_single(self.cli("verify"))

    def test_hard_stop_only_delivers_notice(self):
        self.init(spec(1,"启动",type="hard-gate"))
        result=self.put(R1=self.row(0,observed="启动崩溃"),rc=2)
        self.assertEqual(result["halt"],"R1")
        self.assertIn("启动崩溃",self.assert_single(result))
        self.assertIsNone(result["score"])
        self.assert_single(self.cli("repair"))

    def test_feedback_halt_and_missing_attachment(self):
        self.gate()
        self.put(R2=self.page("second.png"))
        self.assert_single(self.cli("finish"))
        attachment=self.base/"proof.txt"
        attachment.write_text("synthetic")
        halt=self.cli("feedback","--id","R1","--tier","0","--note","确认崩溃","--file",attachment,rc=2)
        self.assertNotIn("100.00%",self.assert_single(halt))
        attachment.unlink()
        self.assertIn("R1",self.cli("status",rc=2)["unavailable"])
        self.assertIn("反证原件待核",self.assert_single(self.cli("repair",rc=1)))
        self.assert_single(self.cli("status",rc=2))

    def test_repair_does_not_regrade_or_hide_missing_original(self):
        self.init(spec(1,"核对截图"))
        self.put(R1=self.page())
        self.assert_single(self.cli("finish"))
        orig=self.ev/"a.png"
        state=(self.frozen/"state.json").read_bytes()
        doc=self.frozen/"review.md"
        for path in (doc,self.frozen/"report-integrity.json",next((self.frozen/"media").iterdir()),orig):
            with self.subTest(file=path):
                path.write_bytes(b"changed")
                self.assertNotIn("read_first",self.cli("status"))
                self.assertFalse(progress_view.build_state(self.root)["report"]["url"])
                self.cli("verify",rc=1)
                if path==orig:
                    self.assertNotIn("旧图已核黑色",self.assert_single(self.cli("repair",rc=1)))
                    self.assertFalse(progress_view.build_state(self.root)["records"]["test"]["items"]["R1"]["artifacts"])
                    self.cli("verify",rc=1)
                    orig.write_bytes(fixture.png(0))
                self.assert_single(self.cli("repair"))
                self.assertIn("旧图已核黑色",self.assert_single(self.cli("verify")))
                self.assertEqual((self.frozen/"state.json").read_bytes(),state)

    def test_old_command_and_stale_names_cannot_resurrect_gallery(self):
        self.init(spec(1,"显示首页"))
        self.put(R1=self.page())
        self.cli("gallery","--input","-",batch={},rc=1)
        self.assert_single(self.cli("finish"))
        self.cli("gallery",rc=1)
        self.assert_single(self.cli("status"))
        for name in ("visual.html","visual.md","gallery-error.txt","gallery-warning.json"):
            (self.frozen/name).write_text("not part of this edition")
        self.cli("resume","--keep-deadline","--note","继续在原时限内核实")
        for cmd in ("finish","repair","verify","status"):
            result=self.cli(cmd)
            self.assertNotIn("gallery",result)
            self.assertNotIn("gallery_warning",result)
            self.assertEqual(result["read_first"],str(self.frozen/"review.md"))
        for name in ("visual.html","visual.md","gallery-error.txt","gallery-warning.json"):
            self.assertEqual((self.frozen/name).read_text(),"not part of this edition")

    def test_existing_review_remains_a_legacy_edition(self):
        self.init(spec(1,"显示首页"))
        fixture.legacy_editions(self.root)
        self.put(R1=self.page())
        self.assertTrue(self.cli("finish")["read_first"].endswith("/visual.html"))
        self.cli("repair",rc=1)
        self.cli("verify")
        self.assertTrue((self.frozen/"visual.md").exists())


if __name__=="__main__":
    unittest.main()
