"""Short Android control windows need a real observation between the two inputs."""
import unittest
import json
from types import SimpleNamespace
from unittest.mock import patch
from test_review_verification import AuditCase
from test_review_script import Freight
from review_script import Controller

TREE="""  ACTIVITY app/.MainActivity a4 pid=180 userId=0
    View Hierarchy:
      android.DecorView{a1 V.E...... R....... 0,0-1080,2400}
        android.Layout{31 V.E...... ........ 10,2-900,310}
          android.TextView{8 VFED..C.. ........ 0,1-20,28 #7f020035 app:id/go}
"""
REQUEST=dict(op="pulse",target="id:go",file="files/state.json",field="paused",start=True,protect=["screen"],ms=0)


class ShortWindow(AuditCase,unittest.TestCase):
    def test_visible_unique_target_and_unchanged_absolute_bounds(self):
        from review_live import anchor
        self.assertEqual(anchor(TREE,"app","go"),("app/.MainActivity","a4",(10,3,30,30)))
        for raw in (TREE.replace("app/.Main","other/.Main"),TREE.replace("VFED","GFED"),
                    TREE.replace("VFED","VF.D"),TREE.replace("V.E...... ........","I.E...... ........"),
                    TREE+TREE.splitlines()[-1]+"\n",TREE.replace("app:id/go","app:id/gone")):
            with self.assertRaises(ValueError):
                anchor(raw,"app","go")

    def test_only_published_snapshot_beside_the_bound_package(self):
        from review_live import contract
        self.begin()
        f=self.a.parent/"instruction.md"
        f.write_text("### `files/state.json`\n")
        self.assertTrue(contract(self.s,"files/state.json"))
        for name in ("files/private.json","files/../secret.json","files/state.json;id","/data/settings.json"):
            with self.assertRaises(ValueError):
                contract(self.s,name)

    def begin_pair(self,states):
        self.begin()
        self.dev=Freight(fail=0)
        self.dev.prefix=("adb","-s","dev")
        self.dev.pkg="app"
        def stub(name,**opts):
            ctx=patch(name,**opts)
            self.addCleanup(ctx.stop)
            return ctx.start()
        stub("review_device.Device",side_effect=self.dev.make)
        stub("review_live.locate",return_value=("app/.MainActivity","a4",(3,4,31,24)))
        stub("review_live.contract",return_value="sha")
        data=iter(states)
        def snap(*args):
            row=next(data)
            if row is None:
                raise ValueError("设备读回失败")
            return json.dumps(dict(paused=row,screen="board")).encode()
        stub("review_live.fetch",side_effect=snap)
        session=Controller(self.root,self.s,self.specs,"R6","adb")
        session.capture=SimpleNamespace(before=lambda step:None,after=lambda step:None,projector=True)
        return session

    def test_missing_first_result_never_sends_the_second_or_retries(self):
        session=self.begin_pair([True,None])
        with self.assertRaises(ValueError):
            session.dispatch(REQUEST)
        self.assertEqual(len(self.dev.actions),1)
        self.assertTrue(self.read().data["pending"])
        self.assertEqual(session.confirmed,0)

    def test_confirmed_prefix_stays_confirmed_when_anchor_changes(self):
        session=self.begin_pair([True,False])
        import review_live
        review_live.locate.side_effect=[("app/.MainActivity","a4",(3,4,31,24)),("app/.MainActivity","b5",(3,4,31,24))]
        with self.assertRaises(ValueError):
            session.dispatch(REQUEST)
        self.assertEqual(len(self.dev.actions),1)
        self.assertEqual(session.confirmed,1)
        self.assertIsNone(self.read().data["pending"])
        self.assertEqual(session.left,1)

    def test_pair_records_actual_boolean_transition_and_return(self):
        session=self.begin_pair([True,False,True])
        session.dispatch(REQUEST)
        self.assertEqual(len(self.dev.actions),2)
        self.assertEqual(session.confirmed,2)
        self.assertIsNone(self.read().data["pending"])
        self.assertEqual(session.left,0)
        self.assertEqual([s["value"] for s in session.records],[False,True])

    def test_continuous_window_uses_the_clip_without_blocking_on_four_stills(self):
        from review_lane import Capture
        session=self.begin_pair([])
        capture=Capture(session)
        capture.projector=SimpleNamespace(check=lambda:None,binding={})
        self.base=self.op()
        step=dict(window=1,operation=self.base,before="unused",after="unused",issued=2,sent=2.2)
        with patch("review_lane.still",side_effect=AssertionError("window does not need a new still")):
            capture.before(step)
            capture.after(step)
        self.assertEqual(capture.issued[self.base],2)

    def test_public_read_is_raw_and_a_symlink_is_never_followed(self):
        from review_live import fetch
        self.begin()
        from unittest.mock import MagicMock
        dev=MagicMock()
        dev.pkg="app"
        dev.shell.return_value=b"/data/user/0/app/files/other.json"
        with self.assertRaises(ValueError):
            fetch(SimpleNamespace(device=dev),"files/state.json")
        dev.run.assert_not_called()

    def test_resume_only_has_one_checked_effect_and_no_second_input(self):
        session=self.begin_pair([True,False])
        session.dispatch(dict(REQUEST,op="toggle"))
        self.assertEqual(len(self.dev.actions),1)
        self.assertEqual(session.confirmed,1)
        self.assertFalse(self.read().data["pending"])
        self.assertEqual(session.left,0)
