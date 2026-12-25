"""Media scope is checked against the real event, even for accepted business results."""
from unittest import TestCase
from unittest.mock import patch

from test_review_verification import AuditCase, BASIC, REF
from test_review_segment import Double
import mobile_review as m
import review_flow_io as flow
from review_lane import folder, rel, receipt


class MediaScope(AuditCase,TestCase):
    def stub_video(self,op,*,includes=None):
        """Synthetic metadata fixture; encoding is independently exercised on Android."""
        place=folder(self.root,"clip")
        path=place/"record.mp4"
        path.write_bytes(b"\x00\x00\x00\x14ftypisom"+bytes(128))
        name=rel(self.root,path)
        with flow.edit(self.root,self.s) as b:
            action=b.data["ops"][op]
            at=action["issued"]-.00001
            receipt(self.root,place,self.s,["R6"],"待回看",started=at,ended=at+.001,
                    duration=.001,ready=True,video=name,decoded=True,frames=2,audio=False,
                    operations=[op] if includes is None else includes)
            action.setdefault("media",{})["video"]=name
        return name

    def test_a_harmony_movie_needs_its_own_window_and_a_live_interval(self):
        from review_origin import receipt as verify
        self.begin(basic=[dict(BASIC,media=["video"])])
        ref=self.op()
        name=self.stub_video(ref)
        path=(self.root/name).with_name("capture.json")
        valid=dict(m.read(path),device="hdc",window=13,window_pid=401,mode="harmony-window")
        for change in (dict(window=0),dict(window_pid=False),dict(mode="display"),dict(single_task=False)):
            m.write(path,dict(valid,**change))
            with self.assertRaises(ValueError):
                verify(self.root,self.s,name)
        m.write(path,dict(valid,idle_intervals=[[0,.001]]))
        self.grade(evidence={REF["file"]:"包目录",name:"静止时段"},checked_media=[name])
        result=self.verify(R6=dict(outcome="verified",finding="玩家已部署",op=ref))
        self.assertIn("gap",result["R6"])

    def test_same_clock_window_from_another_operation_is_not_this_trial(self):
        self.begin(basic=[dict(BASIC,media=["video"])])
        ref=self.op()
        name=self.stub_video(ref,includes=["elsewhere"])
        self.grade(evidence={REF["file"]:"包目录",name:"同秒的另一操作"},checked_media=[name])
        result=self.verify(R6=dict(outcome="verified",finding="玩家已部署",op=ref))
        self.assertIn("gap",result["R6"])
        self.assertNotIn("R6",self.status()["audit_due"])

    def test_a_valid_video_cannot_discharge_a_condition_that_also_requires_a_picture(self):
        from test_review_verification import AdditionalScope
        self.begin(basic=[dict(BASIC,media=["image","video"])])
        result=self.player()
        video=self.stub_video(result["op"])
        self.grade(evidence={REF["file"]:"包目录",video:"放置过程"},checked_media=[video])
        check=self.verify(R6=result)["R6"]
        self.assertIn("image",check.get("gap",""))
        self.assertIn("R6",self.status()["open"])
        self.assertNotIn("R6",self.status()["audit_due"])
        image=AdditionalScope.picture(self,result["op"],"after",2)
        self.grade(evidence={REF["file"]:"包目录",video:"放置过程",image:"同一地块的归属"},checked_media=[video,image])
        self.assertNotIn("gap",self.verify(**{"R6":result,"R6.3":self.counter()})["R6"])
        self.audit()
        self.sweep()
        self.assertTrue(self.cli("finish")["awaiting_open_check"])

    def test_round_two_cannot_borrow_the_first_round_video(self):
        self.begin(basic=[dict(BASIC,kind="timing",rounds=2,media=["video"])])
        first=self.op()
        second=self.op(name="q")
        a=self.stub_video(first)
        self.grade(evidence={REF["file"]:"包目录",a:"仅第一轮"},checked_media=[a])
        finding=dict(outcome="verified",finding="两次均实际部署",ops=[first,second])
        self.assertIn("gap",self.verify(R6=finding)["R6"])
        z=self.stub_video(second)
        self.grade(evidence={REF["file"]:"包目录",a:"第一轮",z:"第二轮"},checked_media=[a,z])
        self.assertNotIn("gap",self.verify(R6=finding)["R6"])
        self.audit()
        self.assertNotIn("R6",self.status()["open"])

    def denied(self):
        self.dev=Double("adb")
        self.dev.adb=True
        page,target,_=self.remember(self.dev.generate())
        result=self.act("--page",page,"--tap",target,rid="R6",rc=1)
        self.assertFalse(self.dev.actions)
        self.assertIn("采集",str(result))
        ledger=self.read().data
        op=ledger["last_op"]
        self.assertTrue(ledger["ops"][op]["media"]["error"])
        return op

    def test_condition_only_movie_is_protected_before_a_one_way_action(self):
        self.begin(basic=[dict(BASIC,media=["video"])])
        op=self.denied()
        self.assertEqual(self.read().data["ops"][op]["status"],"not_sent")
        self.assertIn("R6",self.status()["open"])

    def test_condition_only_photo_of_a_business_effect_requires_an_actual_source(self):
        self.begin(basic=[dict(BASIC,media=["image"])])
        self.denied()
        self.assertIsNone(self.read().data["pending"])

    def test_a_tree_only_action_can_proceed_even_if_a_later_branch_will_require_a_movie(self):
        self.begin(basic=[dict(BASIC,media=["tree"])],extra=[dict(key="check",tier=3,
                   quote="建造审计文件",kind="view",goal="核对文件显示",media=["video"])])
        self.dev=Double("adb")
        self.dev.adb=True
        page,target,_=self.remember(self.dev.generate())
        self.act("--page",page,"--tap",target,rid="R6")
        self.assertEqual(len(self.dev.actions),1)
        record=self.read().data
        self.assertEqual(record["ops"][record["last_op"]]["task"],"R6")

    def test_pre_and_post_picture_requirement_protects_the_first_action_even_without_video(self):
        self.begin(evidence=["采集操作前后截图"])
        self.denied()

    def exception(self,op,**updates):
        return dict(dict(outcome="blocked",finding="未能目验玩家部署，保留该缺口",premise="合格地块只能部署一次",
            attempts="发令前尝试启动授权通道，未能取得首帧",limit="本单缺少系统单应用授权且另无合法通道",
            resume="获授权后从相同地块复验",media_limit={"operation":op,"missing":["video"]}),**updates)

    def test_missing_material_needs_a_specific_blocked_action_and_independent_review(self):
        self.begin(evidence=["采集连续录屏"])
        op=self.denied()
        self.grade(visual_gap="未授权，不能录制")
        self.assertIn("gap",self.verify(R6=self.exception("made-up"))["R6"])
        result=self.verify(**{"R6":self.exception(op),"R6.3":self.counter()})
        self.assertNotIn("gap",result["R6"])
        self.assertIn("R6.video",self.status()["open"])
        packet=next(p for p in self.inspect()["packets"].values() if p["task"]=="R6")
        self.assertIn("failure",{r["form"] for r in packet["files"]})
        self.audit()
        self.assertNotIn("R6.video",self.status()["open"])
        self.assertNotIn("R6",self.status()["verified"])
        self.assertIn("R6",self.status()["exceptions"])
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])
        self.assertIn("未能目验玩家部署",(self.frozen/"review.md").read_text())

    def test_a_recording_limit_does_not_excuse_missing_stills_or_survive_new_authorization(self):
        self.begin(evidence=["采集连续录屏","采集真实截图"])
        op=self.denied()
        self.grade(visual_gap="单应用授权不足")
        self.verify(R6=self.exception(op))
        self.audit()
        self.assertIn("R6.image",self.status()["open"])
        self.assertNotIn("R6.video",self.status()["open"])
        path=self.root.parent/".mobile-capture"/(self.root.name+".json")
        path.parent.mkdir(exist_ok=True)
        m.write(path,{"new_grant":True})
        self.assertIn("R6.video",self.status()["open"])

    def test_failure_is_not_a_business_counterexample(self):
        self.begin(evidence=["采集连续录屏"])
        op=self.denied()
        self.grade(visual_gap="未授权")
        claim=self.exception(op,outcome="counter",conflict="没有录像",scope="本单")
        self.assertIn("gap",self.verify(R6=claim)["R6"])
        self.assertIn("R6",self.status()["open"])

    def test_an_explicit_choice_needs_one_reviewed_medium_but_not_two(self):
        self.begin(evidence=["采集截图或连续录屏"])
        agent=self.player()
        self.grade()
        self.verify(**{"R6":agent,"R6.3":self.counter()})
        self.audit()
        self.assertIn("R6.visual",self.status()["open"])
        video=self.stub_video(agent["op"])
        self.grade(evidence={REF["file"]:"包目录",video:"部署全程"},checked_media=[video])
        self.verify(**{"R6":agent})
        self.audit()
        self.assertFalse(any(s in self.status()["open"] for s in ("R6.visual","R6.video","R6.image")))
        self.sweep()
        self.assertTrue(self.cli("finish")["awaiting_open_check"])

    def test_negated_video_does_not_create_a_video_debt_or_excuse_a_real_requirement(self):
        self.begin(evidence=["无需录屏，需上传操作截图"])
        agent=self.player()
        self.grade()
        self.verify(R6=agent)
        self.assertIn("R6.image",self.status()["open"])
        self.assertNotIn("R6.video",self.status()["open"])
        import review_visual as visual
        inventory=visual.summary(m.snapshot(self.root)[0],self.specs)
        self.assertEqual(inventory["recording_required"],[])
        self.assertIn("R6",inventory["screenshot_required"])

    def test_choice_in_one_clause_does_not_cancel_another_video_obligation(self):
        self.begin(evidence=["界面用截图或录屏","发运动作须连续录屏"])
        self.grade()
        self.assertIn("R6.video",self.status()["open"])
        self.assertNotIn("R6.image",self.status()["open"])
