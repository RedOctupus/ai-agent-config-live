"""The consent belongs to one foreground application instance, not a title or display."""
import unittest

from unittest.mock import Mock

from review_harmony import foreground, select_window


ROWS = """WindowName           DisplayId Pid     WinId Type Mode Flag ZOrd Orientation [ x    y    w    h    ]
SCBDesktop1          0         2665    3     2109 1    0    100  0           [ 0    0    1256 2760 ]
berth0               0         22133   85    1    1    0    102  0           [ 0    0    1256 2760 ]
Focus window: 85
All Focus window:
DisplayId: 0 WindowId: 85
"""
MISSIONS = """User ID #100
  current mission lists:{
    Mission ID #85  mission name #[#cn.lab.berth:entry:EntryAbility]  lockedState #0  mission affinity #[]
      AbilityRecord ID #148
        app name [cn.lab.berth]
        main name [EntryAbility]
        bundle name [cn.lab.berth]
        ability type [PAGE]
        state #FOREGROUND  start time [1269255]
        app state #FOREGROUND
 }
"""


class Foreground(unittest.TestCase):
    def subject(self,rows=ROWS,pids="22133\n",missions=MISSIONS,expected=None):
        return select_window(rows,pids,missions,"cn.lab.berth",expected)

    def test_invalid_bundle_is_rejected_offline(self):
        device=Mock(adb=False,pkg='invalid\nname')
        with self.assertRaises(ValueError):
            foreground(device)
        device.shell.assert_not_called()

    def test_title_is_not_the_identity(self):
        actual=self.subject(ROWS.replace("berth0","renamed title"))
        self.assertEqual((actual["task"],actual["pid"],actual["ability"]),(85,22133,"EntryAbility"))

    def test_changed_or_ambiguous_foreground_cannot_supply_a_single_pixel(self):
        for rows in (ROWS.replace("Focus window: 85","Focus window: 3"),
                     ROWS+"Focus window: 85\n",ROWS.replace("22133","99101"),
                     ROWS.replace("85    1","85    2"),ROWS.replace(" 0         22133"," 1         22133"),
                     ROWS.replace("berth0",ROWS.splitlines()[2]+"\nberth0"),
                     ROWS.replace("1256 2760", "2760 1256"), ROWS.replace("[ 0    0", "[ 1    0"),
                     ROWS.replace("1256 2760", "608 1380"),
                     ROWS.replace("Focus window: 85","Focus window: 850")):
            with self.subTest(rows=rows),self.assertRaises(ValueError):
                self.subject(rows=rows)
        for pids in ("","0","22133 6510","[Fail]"):
            with self.subTest(pids=pids),self.assertRaises(ValueError):
                self.subject(pids=pids)

    def test_same_name_or_recycled_number_cannot_take_over_the_previous_consent(self):
        old=self.subject()
        for mission in (MISSIONS.replace("berth","berth2"),MISSIONS.replace("#85","#850"),
                        MISSIONS.replace("FOREGROUND","BACKGROUND"),MISSIONS+MISSIONS):
            with self.assertRaises(ValueError):
                self.subject(missions=mission)
        with self.assertRaises(ValueError):
            self.subject(ROWS.replace("22133","7007"),"7007",expected=old)
        with self.assertRaises(ValueError):
            self.subject(ROWS.replace("85","99"),missions=MISSIONS.replace("#85","#99"),expected=old)
        with self.assertRaises(ValueError):
            self.subject(missions=MISSIONS.replace("EntryAbility","AnotherAbility"),expected=old)


class Consent(unittest.TestCase):
    def setUp(self):
        self.title=dict(text="允许“窗口核验”使用你的屏幕？",hostWindowId="20",type="Text")
        self.yes=dict(text="允许",id="advanced_dialog_button_1",type="Button",hostWindowId="20",
                      clickable="true",enabled="true",bounds="[654,1653][1152,1783]")
        self.no=dict(self.yes,text="不允许",id="advanced_dialog_button_0",bounds="[104,1653][602,1783]")
        self.system=ROWS.replace("berth0","SCBSysDialogDefault1").replace("22133","1752").replace(
            "85    1","20    2104").replace("window: 85","window: 20").replace("WindowId: 85","WindowId: 20")

    def test_an_app_copy_or_a_stale_sheet_is_not_a_system_grant(self):
        from review_harmony import permission
        nodes=[self.title,self.yes,self.no]
        self.assertEqual(permission(nodes,self.system,"1752\n"),(903,1718))
        for altered,wm,pid in ((nodes,ROWS,"22133"),(nodes,self.system,""),
                               (nodes,self.system,"222"),(nodes,self.system.replace("window: 20","window: 21"),"1752"),
                               ([self.title,self.yes],self.system,"1752")):
            with self.assertRaises(ValueError):
                permission(altered,wm,pid)

    def test_an_unknown_or_protected_scope_is_not_silently_changed(self):
        from review_harmony import permission
        for node in (dict(self.yes,id="other"),dict(self.yes,hostWindowId="2"),
                     dict(self.yes,clickable="false"),dict(self.yes,enabled="false")):
            with self.assertRaises(ValueError):
                permission([self.title,node,self.no],self.system,"1752")
        for add in (self.yes,{"text":"整个屏幕"},{"text":"共享系统声音"}):
            with self.assertRaises(ValueError):
                permission([self.title,self.no,self.yes,add],self.system,"1752")


class AfterPermission(unittest.TestCase):
    def test_consent_must_not_redirect_a_pending_tap_or_change_its_preconditions(self):
        import json
        from test_review_targets import item
        from review_targets import Layout
        from review_harmony import same_targets
        def layout(label="靠岸",win=85,tick=7,**kw):
            root=dict(attributes=dict(type="root",focused="true",bundleName="app",hostWindowId=str(win)),
                      children=[item("button",label,**kw),item("clock",str(tick))])
            data=Layout(json.dumps(root),"app")
            data.foreground("app")
            return data
        before=layout()
        same_targets(before,layout(tick=11),85,[before.nodes[1]])
        for scene in (layout("退出"),layout(win=86),layout(bounds="[33,45][135,75]"),layout(enabled="false"),
                      layout(clickable="false"),layout(focused="true"),layout(checked="true")):
            with self.assertRaises(ValueError):
                same_targets(before,scene,85,[before.nodes[1]])

class VFR(unittest.TestCase):
    def test_unobserved_changes_and_an_input_during_an_idle_gap_cannot_be_credited(self):
        from review_harmony import idle_interval
        from review_lane import covers
        self.assertIsNone(idle_interval(0,0,3_001,b"b",b"c"))
        self.assertIsNone(idle_interval(3_001,3_001,113_001,b"b",b"c"))
        gap=idle_interval(1_000_000,1_250_000,3_270_000,b"b",b"b")
        self.assertEqual(gap,[.25,2.27])
        with self.assertRaises(ValueError):
            idle_interval(1_000_000,1_250_000,3_270_000,b"b",b"c")
        with self.assertRaises(ValueError):
            idle_interval(1_000_000,1_250_000,6_270_000,b"b",b"b")
        result=dict(duration=4,idle_intervals=[gap])
        self.assertTrue(covers(result,5,5.1,5.2))
        self.assertFalse(covers(result,5,5.1,6))
        self.assertFalse(covers(result,5,5.1,7.3))
        self.assertTrue(covers(result,5,5.1,7.5))
        self.assertFalse(covers(result,5,5.1,9.1))

class IncompleteStill(unittest.TestCase):
    def test_an_acknowledged_stop_during_handoff_cannot_certify_the_last_image(self):
        from unittest.mock import patch
        from review_harmony import HarmonyProjector
        target=Mock(adb=False,pkg="cn.lab.test",prefix=["hdc","-t","dev"])
        grant=dict(mode="harmony-window",serial="dev",target=target.pkg,auto_window=True,
                   task=30,port=35031,pid=380,helper_pid=199,ticket="a"*48)
        guard=Mock()
        capture=HarmonyProjector(grant,target,guard)
        capture.clock=(5,5.01)
        capture.origin=capture.last=capture.first=240
        def closing(path):
            capture.ended=True
            guard.side_effect=InterruptedError("移交")
        capture._finish=closing
        with patch("review_harmony.foreground"),self.assertRaises(InterruptedError):
            capture.stop()

    def test_abort_at_shutdown_keeps_the_png_as_diagnostic_only(self):
        from pathlib import Path
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        from review_lane import Capture
        import review_origin
        import mobile_review as m
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            (root/"evidence").mkdir()
            state=dict(root=str(root),serial="test",model="test",pkg="app",
                       start=m.now(),rubric_sha="demo",workflow_release="3.2.0")
            capture=Capture(SimpleNamespace(root=root,state=state,ids=["R1"],specs={"R1":{}},
                                            device=Mock(adb=False),check=lambda:None))
            def save(path):
                path.write_bytes(b"temporary")
                return dict(elapsed=0,elapsedNow=0)
            owner=Mock(binding=dict(device="hdc",mode="harmony-window",window=35,window_pid=321))
            owner.image.side_effect=save
            owner.stop.side_effect=InterruptedError("接管")
            with patch("review_lane.authorized",return_value=owner),self.assertRaises(InterruptedError):
                capture.preview(None)
            path,=(root/"evidence").glob("shot-*/screen.png")
            with self.assertRaises(ValueError):
                review_origin.receipt(root,state,str(path.relative_to(root)))
