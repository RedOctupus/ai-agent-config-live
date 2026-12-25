"""Exercise the same primary submission paths without an emulator or a model."""
from datetime import datetime, timezone
from pathlib import Path
import unittest
import mobile_review as m
from test_review_verification import AuditCase, BASIC, EXTRA
import test_review_media_scope as media

class Submissions(AuditCase, unittest.TestCase):
    def clip(self):
        self.begin(basic=[dict(BASIC,media=["image","video"])], extra=[dict(EXTRA,kind="effect")])
        self.video=media.MediaScope.stub_video(self,self.op())
        self.ref=dict(file=self.video,at="右上数字",interval=[0,.001])
        fact=dict(finding="右上数字增加",equivalent="同一片段能显示两项变化",refs=[self.ref])
        self.row=dict(tier=3,why="实测完成",facts={"R6,R6.3":fact})

    def test_without_seen_is_accepted_but_not_marked_read(self):
        self.clip()
        self.put(R6=self.row)
        self.assert_open_gap()

    def assert_open_gap(self):
        s,specs=m.snapshot(self.root)
        self.assertEqual(s["items"]["R6"]["tier"],3)
        self.assertFalse(s["items"]["R6"].get("checked_media"))
        self.assertNotIn("R6",m.visual.summary(s,specs)["checked"])
        self.assertIn("R6.lead_open",self.status()["open"])

    def test_seen_legacy_declaration_and_sweep_do_not_certify_an_unopened_movie(self):
        self.clip()
        self.ref["seen"]=True
        self.put(R6=self.row)
        self.assert_open_gap()
        self.put(R6=dict(checked_media=[self.video]))
        self.assert_open_gap()
        self.audit()
        self.sweep()
        out=self.cli("finish","--note","已核完业务差异，无进一步验证价值")
        self.assertFalse(out["closed"])
        self.assertTrue(out["awaiting_open_check"])
        self.assert_open_gap()
        self.assertNotIn("sweep",self.status()["open"])

    def test_confirm_cannot_forge_views_and_reword_cannot_reset_cutoff(self):
        self.clip()
        self.ref["seen"]=True
        draft=self.cli("draft","--input","-",batch=dict(R6=self.row))["drafts"]["R6"]
        self.cli("confirm","R6="+draft["token"],"--viewed")
        self.assert_open_gap()
        first=m.snapshot(self.root)[0]["media_submitted"]
        self.put(R6=dict(self.row,why="只更正说明"))
        self.assertEqual(first,m.snapshot(self.root)[0]["media_submitted"])

class Event(unittest.TestCase):
    def test_other_thread_failure_and_file_listing_are_not_reads(self):
        import review_opens as op
        root=Path('/test/root')
        name="evidence/shot-abc/screen.png"
        good=dict(position=9,updatedAt="2026-12-25T07:31:00.001Z",type="dynamic_tool",visibility="local",
                  status="completed",sourceThreadId="lead",title="Read "+str(root/name),
                  image=True)
        self.assertEqual(op.event(root,"lead",good)["file"],name)
        for wrong in (dict(visibility="inherited"),dict(sourceThreadId="assistant"),dict(status="failed"),
                      dict(title="Read /other/"+name),dict(type="command_execution"),dict(image=False),
                      dict(title="Read /test/root/../"+name),dict(updatedAt="2026-12-25T07:31:00")):
            self.assertIsNone(op.event(root,"lead",dict(good,**wrong)))

    def test_coverage_by_file_and_interval_only_before_claim(self):
        import review_opens as op
        ref=dict(file="clip",sha="one",binding="capture",interval=[1,3],dynamic=True,cutoff=14)
        view=dict(file="clip",sha="one",binding="capture",pts=[1,1,2.9],frames=["a","a","b"],at=13)
        self.assertTrue(op.covered(ref,[view]))
        for bad in (dict(at=15),dict(frames=["a","a","a"]),dict(frames=[]),dict(pts=[0,2,3.5]),dict(pts=[1,1]),dict(sha="other"),
                    dict(binding="other"),dict(file="other"),dict(pts=[])):
            self.assertFalse(op.covered(ref,[dict(view,**bad)]))
        self.assertTrue(op.covered(dict(ref,dynamic=False),[dict(view,pts=[1])]))
        self.assertFalse(op.covered(dict(ref,interval=[4,5]),[view]))
