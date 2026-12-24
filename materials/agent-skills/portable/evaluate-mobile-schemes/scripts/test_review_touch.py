"""A visual touch must stay inside its live, unambiguous, authorized application view."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from test_review_first_case import Projection
from test_review_segment import Double
from test_review_targets import item,xml
from test_review_verification import Candidate


@unittest.skipUnless(sys.platform=="darwin","受管脚本使用 macOS 系统沙盒")
class Canvas(Candidate,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.begin()
        self.dev=Double("adb")
        self.dev.generate=lambda:xml(item("board",description="港图",bounds="[0,50][700,950]",type="android.view.View"),
                          item("balance","已布设" if self.dev.actions else "未布设",bounds="[0,970][690,1040]"))
        self.script='touch("desc:港图",bounds=[0,50,700,950],at=[145,606],context="核西岸的实际放置"'

    def invoke(self,code,*,ok=True,photo=True):
        source=self.root/"gesture.py"
        source.write_text(code)
        with patch("review_device.Device",self.dev.make),patch("review_lane.authorized",return_value=Projection(),
                 side_effect=None if photo else ValueError("单应用采集未授权")):
            return self.cli("script","adb","--id","R6","--input",source,rc=0 if ok else 1)

    def test_actual_noncentral_target_and_effect_can_be_checked_without_arbitrary_shell(self):
        inspected=self.invoke("print(inspect('desc:港图')['bounds'])")
        self.assertIn("[0, 50, 700, 950]",inspected["output"])
        self.assertEqual(self.dev.actions,[])
        result=self.invoke(self.script+',expect={"id:balance":"已布设"})')
        self.assertEqual(self.dev.actions,[("tap",(145,606),None,None)])
        self.assertEqual(result["confirmed"],1)
        op=self.read().data["ops"][result["attempts"][0]["operation"]]
        self.assertIn("145,606",op["target"])
        self.assertEqual(op["status"],"observed")
        self.assertTrue(op["media"]["before_image"])
        self.assertIn("R6",self.status()["open"])

    def test_drag_is_one_observed_action_with_both_points_and_actual_duration(self):
        self.invoke(self.script+',to=[505,606],ms=760,drag=True)')
        self.assertEqual(self.dev.actions,[("drag",(145,606),(505,606),760)])
        self.assertEqual(len(self.read().data["ops"]),1)

    def test_the_approving_reviewer_sees_the_one_drag_not_a_different_controls_hold_or_the_grade(self):
        send=self.dev.send
        def transmit(*args):
            send(*args)
            return dict(hold_ms=820,host_hold_ms=823,travel_ms=350,moves=6)
        with patch.object(self.dev,"send",transmit):
            done=self.invoke(self.script+',to=[505,606],ms=350,hold_ms=820,drag=True)')
        ref=done["attempts"][0]["operation"]
        self.grade()
        self.verify(**{"R6":dict(outcome="verified",op=ref,object="玩家",finding="不可泄露的主评结论")})
        packet=next(iter(self.assist("inspect")["packets"].values()))
        self.assertNotIn("不可泄露",str(packet))
        self.assertNotIn("核西岸",str(packet))
        motion,=packet["gestures"]
        self.assertEqual(motion["operation"],ref)
        self.assertEqual((motion["at"],motion["to"]),([145,606],[505,606]))
        self.assertEqual((motion["host_hold_ms"],motion["travel_ms"]),(823,350))

    def test_no_measured_hold_on_the_referenced_drag_does_not_substantiate_a_product_failure(self):
        result=self.invoke(self.script+',to=[505,606],ms=2250,drag=True)')
        ref=result["attempts"][0]["operation"]
        self.grade()
        counter=dict(outcome="counter",op=ref,object="玩家",premise="另一控件能长按",
                     scope="当前位置",conflict="没有放置",finding="声称长按失败")
        self.assertIn("gap",self.verify(**{"R6":counter})["R6"])
        self.assertIn("R6",self.status()["open"])

    def test_stationary_hold_can_be_longer_than_travel_and_is_bound_to_the_attempt(self):
        self.invoke(self.script+',to=[505,606],ms=260,hold_ms=820,drag=True)')
        self.assertEqual(len(self.dev.actions),1)
        self.assertIn("hold=820",self.read().data["ops"][self.read().data["last_op"]]["target"])

    def test_continuous_motion_records_the_path_under_one_operation(self):
        result=self.invoke(self.script+',to=[505,606],via=[[145,740],[505,740]],ms=800,expect={"id:balance":"已布设"})')
        self.assertEqual(len(self.dev.actions),1)
        self.assertEqual(result["confirmed"],1)
        receipt=self.read().data["ops"][result["attempts"][0]["operation"]]["gesture"]
        self.assertEqual((receipt["action"],receipt["via"]),("path",[[145,740],[505,740]]))

    def test_pinch_needs_provisioning_and_keeps_both_points_for_audit(self):
        cmd=self.script+',to=[115,606],second=[[410,606],[470,606]],ms=680)'
        with patch("review_lane.source",return_value={}),patch("review_gestures.ready",side_effect=ValueError("缺助手")):
            self.invoke(cmd,ok=False)
        self.assertFalse(self.dev.actions)
        self.assertFalse(self.read().data["pending"])
        with patch("review_lane.source",return_value={"pinch_sha":"a"*64}),patch("review_gestures.ready"):
            result=self.invoke(cmd)
        self.assertEqual(len(self.dev.actions),1)
        self.assertEqual(self.dev.actions[0][0],"pinch")
        receipt=self.read().data["ops"][result["attempts"][0]["operation"]]["gesture"]
        self.assertEqual(receipt["second"],[[410,606],[470,606]])

    def test_a_stale_or_ambiguous_drag_duration_must_not_issue_a_touch(self):
        for suffix in (",hold_ms=700)",",to=[505,606],hold_ms=700)",
                       ",to=[505,606],drag=True,hold_ms=True)",
                       ",to=[505,606],drag=True,hold_ms=499)",
                       ",to=[505,606],drag=True,hold_ms=2501)"):
            self.invoke(self.script+suffix,ok=False)
        self.assertFalse(self.dev.actions)

    def test_interrupted_drag_stays_uncertain_in_both_receipt_and_state_without_a_second_send(self):
        def interrupted():
            raise RuntimeError("按住后前台切换")
        self.dev.on_send=interrupted
        command=self.script+',to=[505,606],ms=330,drag=True)'
        result=self.invoke(command,ok=False)
        previous=result["attempts"][0]
        self.assertEqual(previous["outcome"],"uncertain")
        self.assertEqual(self.read().data["pending"],previous["operation"])
        self.dev.on_send=None
        self.invoke(command,ok=False)
        self.assertEqual(len(self.dev.actions),1)

    def test_long_press_and_horizontal_swipe_are_not_a_pair_of_taps(self):
        self.invoke(self.script+',ms=800)')
        self.invoke(self.script+',to=[505,606])')
        self.assertEqual(self.dev.actions,[("swipe",(145,606),(145,606),800),
                                          ("swipe",(145,606),(505,606),400)])

    def test_stale_rectangle_offscreen_and_unsafe_input_never_move_the_device(self):
        for text in (self.script.replace("700,950","600,920")+")",self.script+",to=[700,606])",
                     self.script.replace("145,606","14,23")+")",self.script+",ms=True)",
                     self.script+",drag=True)",self.script.replace("145,606","True,606")+")"):
            self.invoke(text,ok=False)
        self.assertFalse(self.dev.actions)

    def test_disabled_or_obscured_view_cannot_accept_a_touch(self):
        original=self.dev.generate()
        for view in (original.replace('enabled="true"','enabled="false"'),
                     original.replace('</hierarchy>', '<node class="Button" clickable="true" enabled="true" '
                                      'package="app" bounds="[335,575][363,720]"/></hierarchy>')):
            self.dev.generate=lambda:view
            self.invoke(self.script+',to=[538,606])',ok=False)
        self.assertFalse(self.dev.actions)

    def test_no_fresh_application_frame_means_no_gesture_even_on_a_non_video_question(self):
        self.invoke(self.script+")",ok=False,photo=False)
        self.assertFalse(self.dev.actions)
        self.assertFalse(self.read().data["pending"])

    @unittest.skipUnless(os.getenv("MOBILE_TIECHAO_RUN"),"需铁潮原件")
    def test_real_canvas_is_targetable_off_center_but_never_in_the_neighboring_panel(self):
        from review_targets import Layout
        from review_script import gesture
        import mobile_review as m
        root=Path(os.environ["MOBILE_TIECHAO_RUN"]).resolve()
        state,_=m.snapshot(root)
        self.assertTrue(state["closed"])
        file=root/"evidence/r6-ghost1.xml"
        sha=m.sha(file)
        layout=Layout(file.read_text(),state["pkg"])
        layout.foreground(state["pkg"])
        node=layout.nodes[layout.index["id",state["pkg"]+":id/game_canvas"][0]]
        request=dict(at=[387,330],bounds=[128,205,1712,875],context="离线选择画布中的区域")
        self.assertEqual(gesture(layout,node,request)[1],(387,330))
        with self.assertRaises(ValueError):
            gesture(layout,node,dict(request,to=[1880,410]))
        self.assertEqual(m.sha(file),sha)

    def test_a_read_only_frame_is_available_before_either_party_chooses_a_canvas_point(self):
        import ast
        import review_workspace
        class Photo(Projection):
            def start(self,photo):
                if not photo:
                    raise AssertionError("read-only preview must not start a movie")
            def stop(self):
                self.finished=True
        for lead in (True,False):
            photo=Photo()
            role=self.root if lead else review_workspace.home(self.root)
            source=role/"take.py"
            source.write_text("print(inspect('desc:港图',photo=True))")
            with patch("review_device.Device",self.dev.make),patch("review_lane.authorized",return_value=photo):
                args=("adb","--id","R6","--input",source)
                out=self.cli("script",*args) if lead else self.assist("explore",*map(str,args))
            scene=ast.literal_eval(out["output"])
            home=role if lead else role/"samples"
            self.assertTrue((home/scene["image"]).is_file())
            self.assertTrue((home/scene["tree"]).is_file())
            self.assertEqual(scene["bounds"],[0,50,700,950])
            self.assertTrue(photo.finished)
        self.assertFalse(self.dev.actions)
        self.assertEqual(self.read().data["ops"],{})

class HeldMovement(unittest.TestCase):
    """A fake receiver checks the stationary interval, not the shell command's exit status."""
    def setUp(self):
        import review_device
        self.events=[]
        self.now=0.
        self.limit=20.
        self.foreground=True
        self.delivered=False
        self.device=review_device.Device("adb",dict(serial="simulated",pkg="sample"),self.guard)
        self.device.shell=self.receive
        self.device.focus=self.focus
        for name,fn in [("monotonic",lambda:self.now),("sleep",self.advance)]:
            context=patch("review_device.time."+name,fn)
            context.start()
            self.addCleanup(context.stop)

    def advance(self,interval):
        self.now+=interval

    def guard(self):
        if self.now>=self.limit:
            raise InterruptedError("用户接管")

    def focus(self):
        self.guard()
        if not self.foreground:
            raise ValueError("已离开本包")

    def receive(self,*args,**kwargs):
        self.guard()
        if "motionevent" not in args:
            # Time spent in the system drag helper is not proof of its initial stationary period.
            self.events.append(("opaque",self.now,args))
            return b""
        kind,x,y=args[-3:]
        self.events.append((kind,self.now,(x,y)))
        if kind=="UP":
            moves=[t for action,t,_ in self.events if action=="MOVE"]
            self.delivered=bool(self.events[0][0]=="DOWN" and moves and
                      moves[0]-self.events[0][1]>=.50 and (x,y)==(30,190))
        self.advance(.013)
        return b""

    def test_short_travel_after_the_required_hold_still_moves_the_intended_item(self):
        receipt=self.device.send("drag",(350,190),(30,190),(230,670))
        self.assertTrue(self.delivered)
        self.assertEqual(sum(k=="DOWN" for k,_,_ in self.events),1)
        self.assertEqual(sum(k=="UP" for k,_,_ in self.events),1)
        self.assertTrue(all(y==190 and 30<=x<=350 for _,_,(x,y) in self.events))
        self.assertGreaterEqual(receipt["host_hold_ms"],670)
        self.assertEqual(receipt["travel_ms"],230)
        self.assertFalse(receipt.get("verified"))

    def test_segment_drag_obeys_the_existing_accepted_range(self):
        for ms in (50,3000):
            receipt=self.device.send("drag",(350,190),(30,190),ms)
            self.assertEqual(receipt["travel_ms"],ms)

    def test_default_drag_preserves_stationary_time_instead_of_lengthening_only_the_move(self):
        receipt=self.device.send("drag",(350,190),(30,190),160)
        self.assertTrue(self.delivered)
        self.assertGreaterEqual(receipt["host_hold_ms"],650)

    def test_takeover_while_holding_must_not_finish_a_drag_or_replay_it(self):
        self.limit=.22
        with self.assertRaises(InterruptedError):
            self.device.send("drag",(350,190),(30,190),(280,700))
        self.assertLess(self.now,.33)
        self.assertEqual([kind for kind,_,_ in self.events],["DOWN"])

    def test_foreground_loss_mid_gesture_never_sends_input_to_the_new_task(self):
        original=self.receive
        def switched(*args,**kwargs):
            result=original(*args,**kwargs)
            if "MOVE" in args:
                self.foreground=False
            return result
        self.device.shell=switched
        with self.assertRaisesRegex(ValueError,"已离开"):
            self.device.send("drag",(350,190),(30,190),(700,540))
        self.assertEqual([kind for kind,_,_ in self.events],["DOWN","MOVE"])
