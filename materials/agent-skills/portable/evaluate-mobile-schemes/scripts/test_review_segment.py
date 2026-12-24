"""Stateful command tests in disposable reviews, with explicit device doubles."""
from pathlib import Path
import contextlib
import io
import json
import sys
import time
import unittest
from unittest.mock import patch

import mobile_review as m
import review_segment as segment
import review_device as device
import test_tier3_review as f
from test_tier3_review import spec
from test_review_targets import item, xml, harmony, scene


class Double:
    def __init__(self,kind):
        self.kind=kind
        self.actions=[]
        self.checks=0
        self.reads=0
        self.generate=lambda:scene(kind, self.active)
        self.active=False
        self.apply=True
        self.on_send=None
        self.override=None

    def inspect(self,path):
        self.guard()
        self.reads+=1
        raw=self.generate()
        if self.kind=="hdc":
            data=json.loads(raw)
            data["attributes"]["focused"]="true"
            raw=json.dumps(data)
        path.write_text(raw)
        self.guard()

    def focus(self):
        self.guard()
        self.checks+=1
        if self.override:
            self.override()

    def send(self,op,at,endpoint=None,argument=None):
        self.guard()
        self.actions.append((op,at,endpoint,argument))
        if self.apply and op=="tap" and at==(17,14):
            self.active=not self.active
        if self.on_send:
            self.on_send()
        self.guard()

    def make(self,device,state,guard):
        assert self.kind==device
        self.guard=guard
        return self


class Job:
    setUp=f.ThirdTier.setUp
    cli=f.ThirdTier.cli
    init=f.ThirdTier.init
    put=f.ThirdTier.put
    row=f.ThirdTier.row
    claim=f.ThirdTier.claim

    def start(self,kind="adb",gate=True):
        self.dev=Double(kind)
        self.init(spec(1,"硬门槛",type="hard-gate"),
                  spec(2,"两次改父级后撤销，再拖同一卡，再提交"),
                  spec(3,"交替选择两次，逐次记录"))
        if gate:
            self.put(R1=self.row())
        self.refs=self.remember(self.dev.generate())
        self.page,self.pick,self.go=self.refs
        self.before=(self.frozen/"state.json").read_bytes()

    def remember(self,raw,filename="test.xml"):
        (self.ev/filename).write_text(raw)
        data=self.cli("targets","--tree","evidence/"+filename)
        return [p["ref"] for p in data["targets"]]

    def segment(self,*steps,rc=0,ids=("R2",),**opts):
        args=[x for rid in ids for x in ("--id",rid)]
        cfg=dict(dict(page=self.page,steps=list(steps)),**opts)
        with patch.object(device,"Device",self.dev.make),patch("review_objections.read",side_effect=AssertionError):
            out=self.cli("segment",self.dev.kind,*args,batch=cfg,rc=rc)
        self.assertEqual(self.before,(self.frozen/"state.json").read_bytes())
        return out

    def records(self,result):
        filename=self.root/result["log"]
        return [json.loads(line) for line in filename.read_text().splitlines()]


class Segments(Job, unittest.TestCase):
    def test_new_selection_uses_one_extra_tree_per_real_action(self):
        self.start()
        result=self.segment(dict(ensure=self.pick,checked=True),dict(tap=self.go,
                            require=[[self.pick,"checked",True]]))
        self.assertEqual([a[1] for a in self.dev.actions],[(17,14),(150,45)])
        self.assertEqual(self.dev.reads,3)
        self.assertEqual(result["sent"],2)
        rows=self.records(result)
        self.assertEqual(rows[0]["after"],rows[1]["before"])
        self.assertTrue((self.root/rows[0]["after"]).is_file())
        self.assertEqual(rows[0]["observed"],[True])
        self.assertFalse(self.cli("inbox")["reports"])

    def test_preselected_on_other_platform_is_not_toggled(self):
        self.start("hdc")
        self.dev.active=True
        result=self.segment(dict(ensure=self.pick,checked=True),dict(tap=self.go))
        self.assertEqual(result["sent"],1)
        self.assertEqual(self.dev.reads,2)
        self.assertEqual(self.dev.actions,[("tap",(150,45),None,None)])
        self.assertEqual(self.records(result)[0]["outcome"],"already")
        self.assertEqual(self.segment(dict(tap=self.pick,expect=[[self.pick,"checked",False]]))["sent"],1)
        self.assertFalse(self.dev.active)

    def test_unexpected_effect_is_retained_and_never_retried(self):
        self.start()
        self.dev.apply=False
        out=self.segment(dict(tap=self.pick,expect=[[self.pick,"checked",True]]),dict(tap=self.go),rc=1)
        self.assertEqual(out["sent"],1)
        self.assertEqual(out["remaining"],1)
        self.assertEqual(len(self.dev.actions),1)
        self.assertIn("mismatch",str(self.records(out)))
        self.assertFalse(self.cli("inbox")["reports"])
        other=self.segment(dict(tap=self.pick,expect=[[self.pick,"checked",True]],independent=True),
                           dict(tap=self.go),rc=1)
        self.assertEqual((other["sent"],other["remaining"]),(2,0))
        self.assertEqual(other["issues"][0]["step"],1)

    def test_reject_malformed_tail_before_any_action(self):
        self.start()
        for bad in [dict(tap="e0000000000000000.1"),dict(run="force-stop"),dict(tap=self.go,random=True),
                    dict(tap=self.go,require=[[self.go,"clickable","true"]]),dict(ensure=self.go,checked=1),
                    dict(tap=self.go,independent=True),dict(tap=self.go,expect=[[self.go,"text",""]],event="opaque")]:
            self.segment(dict(tap=self.pick),bad,rc=1)
        self.assertEqual(self.dev.reads,0)
        self.assertEqual(len(self.dev.actions),0)

    def test_obscured_target_after_a_real_action_no_follow_up_command(self):
        self.start()
        self.dev.on_send=lambda:setattr(self.dev,"generate",lambda:xml(item("another")))
        out=self.segment(dict(tap=self.pick),dict(tap=self.go),rc=1)
        self.assertEqual(len(self.dev.actions),1)
        self.assertEqual(out["sent"],1)
        self.assertIn("reason",out)
        self.assertTrue((self.root/out["log"]).exists())
        self.assertEqual(self.records(out)[-1]["outcome"],"blocked")

    def test_user_handoff_interrupts_at_boundary(self):
        self.start()
        self.dev.on_send=lambda:m.write(self.frozen/".user-control","user")
        out=self.segment(dict(tap=self.pick),dict(tap=self.go),rc=1)
        self.assertIn("接管",out["reason"])
        self.assertEqual(self.dev.reads,1)
        self.assertEqual(len(self.dev.actions),1)
        self.assertEqual(self.records(out)[0]["outcome"],"interrupted")
        self.segment(dict(tap=self.pick),rc=1)
        self.assertFalse(self.cli("inbox")["reports"])

    def test_cannot_start_before_gates_after_stop_or_on_unbound_revision(self):
        self.start(gate=False)
        self.segment(dict(tap=self.pick),rc=1)
        self.put(R1=self.row())
        self.before=(self.frozen/"state.json").read_bytes()
        self.segment(dict(tap=self.pick),ids=("R1",),rc=1)
        self.a.write_bytes(b"changed")
        self.segment(dict(tap=self.pick),rc=1)
        self.a.write_bytes(b"mock")
        self.cli("stop","--note","结束")
        self.before=(self.frozen/"state.json").read_bytes()
        self.segment(dict(tap=self.pick),rc=1)
        self.assertFalse(self.dev.actions)
        self.assertEqual(self.dev.reads,0)

    def test_missing_state_no_retry_or_blind_click(self):
        self.start()
        out=self.segment(dict(ensure=self.go,checked=True),rc=1)
        self.assertEqual(out["sent"],0)
        self.assertFalse(self.dev.actions)
        self.assertTrue(self.cli("inbox")["reports"])
        out=self.segment(dict(tap=self.go,require=[[self.pick,"checked",True]]),rc=1)
        self.assertEqual(out["sent"],0)
        self.assertIn("前提",out["reason"])

    def test_group_preparation_selects_only_requested_checks(self):
        self.start()
        self.dev.active=False
        def tree():
            opts=[item("option-"+str(i),checked=str(v).lower(),checkable="true",
                       bounds=f"[{50*i},30][{50*i+20},50]") for i,v in enumerate(selected)]
            return xml(item("page","word"),*opts)
        selected=[False,True,True]
        self.dev.generate=tree
        def flip():
            selected[self.dev.actions[-1][1][0]//50]^=True
        self.dev.on_send=flip
        _,a,b,c=self.remember(tree(),"more.xml")
        result=self.segment(dict(only=[a,b,c],select=a))
        self.assertEqual(selected,[True,False,False])
        self.assertEqual(result["sent"],3)
        self.assertEqual(self.dev.reads,4)
        self.assertEqual(self.segment(dict(only=[a,b,c],select=a))["sent"],0)

    def test_observed_speed_is_not_simulated_by_plan(self):
        self.start()
        self.dev.on_send=lambda:time.sleep(.025)
        result=self.segment(dict(tap=self.pick),repeat=3,max_gap_ms=10,rc=1)
        self.assertEqual(result["sent"],1)
        self.assertIn("间隔",result["reason"])

    def test_ten_cycles_one_readback_per_real_navigation_and_compact_end(self):
        self.start()
        self.dev.generate=lambda:xml(item("page","word"),*[
            item(f"tab{i}",f"tab {i}",selected=str(current[0]==i).lower(),bounds=f"[{i*80},0][{i*80+50},40]")
            for i in range(3)])
        current=[0]
        self.dev.on_send=lambda:current.__setitem__(0,self.dev.actions[-1][1][0]//80)
        _,a,b,c=self.remember(self.dev.generate(),"tabs.xml")
        plan=[dict(tap=ref,expect=[[ref,"selected",True]]) for ref in (b,c,a)]
        result=self.segment(*plan,repeat=10)
        self.assertEqual((result["sent"],result["reads"],result["remaining"]),(30,31,0))
        self.assertEqual(len(self.dev.actions),30)
        self.assertEqual(current,[0])
        self.assertEqual(len(result["actions"])+result["omitted_lines"],30)
        self.assertEqual(len(self.records(result)),30)
        self.assertEqual([x["cycle"] for x in self.records(result)],[n for n in range(1,11) for _ in range(3)])
        self.assertFalse(result["summary"]["R2"]["issues"])
        self.assertNotIn("tier3",result)

    def test_blocked_click_after_anchor_change_does_not_decrement_the_target(self):
        self.start()
        self.dev.on_send=lambda:setattr(self.dev,"generate",lambda:scene(checked=True,title="a new word"))
        out=self.segment(dict(tap=self.pick,expect=[[self.pick,"checked",True]]),dict(tap=self.go),rc=1)
        self.assertEqual(out["sent"],1)
        self.assertEqual(len(out["pending"]),1)
        self.assertEqual(out["last"]["outcome"],"blocked")

    def test_gesture_rechecks_both_ends_and_never_degrades_drag_to_swipe(self):
        self.start()
        self.dev.generate=lambda:scene().replace("[3,4][31,24]","[20,4][40,24]").replace("[100,5][200,85]","[200,5][300,85]")
        result=self.segment(dict(swipe=[self.pick,self.go],ms=410),dict(drag=[self.go,self.pick],ms=530))
        self.assertEqual(self.dev.actions,[("swipe",(30,14),(250,45),410),("drag",(250,45),(30,14),530)])
        self.assertEqual(result["actions"][1]["to"],[30,14])
        self.assertEqual(result["actions"][0]["by"],["desc","pick"])
        self.dev=Double("hdc")
        self.page,self.pick,self.go=self.remember(self.dev.generate(),"h.json")
        self.segment(dict(drag=[self.go,self.pick]),rc=1)
        self.assertFalse(self.dev.actions)
        self.assertFalse(self.dev.reads)

    def test_slow_or_finished_recording_cannot_start_an_effect(self):
        self.start()
        folder=self.ev/"clip-123"
        folder.mkdir()
        for content in [dict(status="准备中"),dict(status="录制中",ready=False),dict(
                status="已发起设备录屏",seconds=0,started=m.now()),dict(status="待回看")]:
            m.write(folder/"capture.json",dict(content,pkg="app",serial="dev",device="adb"))
            out=self.segment(dict(tap=self.pick),clip="evidence/clip-123/capture.json",rc=1)
            self.assertEqual(out["sent"],0)
        self.assertFalse(self.dev.actions)
        self.assertFalse(self.dev.reads)

    def test_boolean_prerequisite_cannot_silently_move_to_a_different_item(self):
        self.start()
        # Same page and submit button, same selector and value, different visible option.
        self.dev.generate=lambda:scene(checked=True).replace('text="one"','text="another"')
        out=self.segment(dict(tap=self.go,require=[[self.pick,"checked",True]]),rc=1)
        self.assertFalse(out["sent"])
        self.assertFalse(self.dev.actions)
        self.assertIn("文字",out["reason"])
        # Text comparisons must still be able to require a new observed value.
        success=self.segment(dict(tap=self.go,require=[[self.pick,"text","another"]]))
        self.assertEqual(success["sent"],1)

    def test_preparation_and_boolean_check_cannot_cross_an_unexpected_page_change(self):
        self.start()
        def change():
            self.dev.generate=lambda:scene(checked=True,title="new page")
        self.dev.on_send=change
        out=self.segment(dict(ensure=self.pick,checked=True),rc=1)
        self.assertEqual(out["sent"],1)
        self.assertEqual(out["last"]["outcome"],"blocked")
        self.assertEqual(len(self.dev.actions),1)

    def test_wrong_foreground_halts_without_tap(self):
        self.start()
        def stop():
            raise ValueError("前台不符")
        self.dev.override=stop
        self.assertEqual(self.segment(dict(tap=self.go),rc=1)["sent"],0)

    def test_changed_anchor_gesture_target_and_non_editable_inputs(self):
        self.start()
        self.dev.generate=lambda:scene(title="a different word")
        a=self.segment(dict(tap=self.pick),dict(tap=self.go),rc=1)
        self.assertEqual(a["sent"],0)
        self.assertEqual(a["pending"][1]["op"],"tap")
        self.dev.generate=lambda:scene().replace('text="save"','text="cancel"')
        self.assertEqual(self.segment(dict(swipe=[self.pick,self.go]),rc=1)["sent"],0)
        self.dev.generate=lambda:xml(item("page","word"),item("input",focused="true"))
        _,ref=self.remember(self.dev.generate(),"input.xml")
        self.assertEqual(self.segment(dict(input=ref,value="test"),rc=1)["sent"],0)
        self.assertEqual(len(self.dev.actions),0)

    def test_read_is_a_new_sample_each_cycle_but_not_a_new_action(self):
        self.start()
        a=self.segment(dict(read=self.pick,field="checked"),repeat=3)
        self.assertEqual(a["reads"],3)
        self.assertEqual(a["sent"],0)
        self.assertEqual(a["summary"]["R2"]["action_lines"],[])

    def test_require_returns_actual_state_and_blocked_is_not_sent(self):
        self.start()
        a=self.segment(dict(tap=self.go,require=[[self.pick,"checked",True]]),rc=1)
        self.assertEqual(a["last"]["requires"],[[self.pick,"checked",True]])
        self.assertEqual(a["last"]["found"],[False])
        self.assertEqual(a["sent"],0)
        self.assertEqual(len(a["pending"]),1)

    def test_input_state_and_drift_remain_independently_checkable(self):
        self.start()
        def field(text):
            return xml(item("page","word"),item("field",text,focused="true",type="android.widget.EditText"))
        _,ref=self.remember(field(""),"field.xml")
        self.dev.generate=lambda:field("" if not self.dev.actions else "A B")
        a=self.segment(dict(input=ref,value=" A B "),dict(tap=self.go),rc=1)
        self.assertEqual(a["sent"],1)
        self.assertEqual(a["last"]["outcome"],"mismatch")
        self.assertEqual(a["last"]["expected"],[" A B "])
        self.assertEqual(a["last"]["observed"],["A B"])
        self.assertEqual(a["remaining"],1)

    def test_first_failed_action_is_not_listed_as_unsent(self):
        self.start()
        self.dev.on_send=lambda:setattr(self.dev,"generate",lambda:xml(item("another")))
        result=self.segment(dict(tap=self.pick,expect=[[self.pick,"checked",True]]),dict(tap=self.go),rc=1)
        self.assertEqual([p["step"] for p in result["pending"]],[2])
        self.assertEqual(result["last"]["outcome"],"blocked")
        self.assertEqual(result["remaining"],1)


class ChangedStatus(Job,unittest.TestCase):
    """Measure the result of one issued HarmonyOS tap even if its label was the only selector."""

    def setup_status(self,mutate=None):
        self.start("hdc")
        self.change=mutate
        def make():
            window="35"
            def entry(key,label,path,kind,**other):
                return item("",label,type=kind,hostWindowId=window,accessibilityId=str(key),
                            hashcode=window+":"+str(key),hierarchy="ROOT35"+path,description="",
                            displayId="0",**other)
            page=entry(0,"","","root",bundleName="app",abilityName="MainAbility",focused="true")
            page["children"]=[entry(4,"",",0","Column")]
            nodes=page["children"][0]["children"]
            nodes.append(entry(6,"已到站" if self.dev.actions else "在途",",0,0","Text",
                               clickable="false",bounds="[5,7][55,32]" if self.dev.actions else "[5,7][47,32]"))
            nodes.append(entry(8,"切换",",0,1","Button",bounds="[9,88][92,123]"))
            if self.dev.actions and self.change:
                self.change(page,nodes)
            return json.dumps(page)
        self.dev.generate=make
        self.page,self.go=self.remember(make(),"status.json")
        self.request=dict(tap=self.go,expect=[[self.page,"text","已到站"]])

    def test_same_window_status_change_is_measured_and_does_not_authorize_another_tap(self):
        self.setup_status()
        out=self.segment(self.request)
        self.assertEqual(out["last"]["values"],["已到站"])
        self.assertEqual(out["last"]["outcome"],"observed")
        self.assertNotIn("reported",out)
        self.assertEqual(len(self.dev.actions),1)
        # An old page reference is not a new authorization, even with the same node number.
        self.segment(dict(tap=self.go),rc=1)
        self.assertEqual(len(self.dev.actions),1)

    def test_the_expected_word_in_a_neighbor_does_not_hide_a_different_result(self):
        def wrong(page,nodes):
            nodes[0]["attributes"]["text"]="已取消"
            nodes[1]["attributes"]["text"]="已到站"
        self.setup_status(wrong)
        out=self.segment(self.request,dict(tap=self.go),rc=1)
        self.assertEqual(out["last"]["outcome"],"mismatch")
        self.assertEqual(out["last"]["values"],["已取消"])
        self.assertEqual(len(self.dev.actions),1)

    def test_reassigned_hidden_or_ambiguous_node_cannot_prove_success(self):
        self.setup_status()
        for failure in ("nested","focus","private","missing","window","identity","type","moved","double","role"):
            with self.subTest(failure=failure):
                def broken(page,nodes):
                    attrs=nodes[0]["attributes"]
                    if failure=="nested":page["children"][0]["attributes"].update(type="Menu")
                    if failure=="focus":page["attributes"].update(abilityName="OtherAbility")
                    if failure=="role":attrs.update(description="其他任务的状态")
                    if failure=="private":attrs.update(isPassword="true")
                    if failure=="missing":attrs.pop("accessibilityId")
                    if failure=="window":attrs.update(hostWindowId="49")
                    if failure=="identity":attrs.update(hashcode="35:77",accessibilityId="77")
                    if failure=="type":attrs.update(type="Button")
                    if failure=="moved":attrs.update(hierarchy="ROOT35,0,2")
                    if failure=="double":
                        nodes[1]["attributes"].update(accessibilityId="6",hashcode="35:6")
                self.change=broken
                self.dev.actions.clear()
                out=self.segment(self.request,dict(tap=self.go),rc=1)
                first,=self.records(out)
                self.assertEqual(first["outcome"],"blocked")
                self.assertFalse(first.get("values"))
                self.assertEqual(len(self.dev.actions),1)


class Transport(unittest.TestCase):
    def test_two_platforms_only_explicit_device(self):
        for kind in ("hdc","adb"):
            dev=device.Device(kind,{"serial":"only-job","pkg":"app"},lambda:None)
            issued=[]
            def command(*cmd,**kw):
                issued.append(cmd)
                return b"mCurrentFocus=Window{123 u0 app/.Screen}\n"
            with patch.object(dev,"run",command):
                dev.focus()
                dev.send("tap",(25,83))
            self.assertTrue(all(x[1:3]==(("-s" if kind=="adb" else "-t"),"only-job") for x in issued))
            self.assertTrue("25 83" in " ".join(issued[-1]))
            self.assertTrue("input tap" in " ".join(issued[-1]) if kind=="adb" else "uinput -T -c" in " ".join(issued[-1]))
        for raw in [b"mCurrentFocus=null",b"mCurrentFocus=Window{123 u0 app.other/.X}",
                    b"mFocusedApp=ActivityRecord{123 u0 app/.X}"]:
            with patch.object(dev,"run",return_value=raw),self.assertRaises(ValueError):
                dev.focus()


if __name__=="__main__":
    unittest.main()
