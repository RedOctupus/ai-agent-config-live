"""A lead looked again after re-reading a condition. The extra image never appeared on the grade."""
from unittest import TestCase
from unittest.mock import patch

import mobile_review as m
from test_review_verification import AuditCase
import test_review_verification as fixture


class ExtraViews(AuditCase,TestCase):
    picture=fixture.AdditionalScope.picture

    def sample(self):
        self.begin()
        step=self.player()
        name=self.picture(step["op"],"after",53)
        self.grade()
        self.verify(**{"R6":step,"R6.3":self.counter()})
        self.audit()
        self.sweep()
        self.assertFalse(self.status()["open"])
        return name

    def note(self,name,task="R6",level="observed"):
        return self.flow("fact",task=task,files=[name],subject="前台状态",
                         action="改拆后复读",effect="仅主评知道的判断",level=level)

    def test_new_fact_cannot_hide_behind_an_existing_sweep_or_supply_a_grade(self):
        name=self.sample()
        initial=self.read().data["verification"]["sweep"]["version"]
        self.note(name)
        self.note(name,"R6.3","verified")
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        self.assertNotIn(name,m.snapshot(self.root)[0]["items"]["R6"]["evidence"])
        event=self.assist("wait","--seconds","0")["event"]
        self.assertEqual(event["kind"],"audit")
        current=self.inspect()
        self.assertIsNone(current["sweep"])
        (ref,p),=current["packets"].items()
        self.assertTrue(p["observation_only"])
        self.assertNotIn("仅主评知道",str(p))
        self.assertNotIn("claim",p)
        self.assertEqual({f["ref"] for f in p["files"] if f["form"]=="image"},{m.sha(self.root/name)})
        seen=self.observe(p)
        self.assist("observe",data={"items":{ref:dict(seen,seen=[])}},rc=1)
        self.assertFalse(self.cli("finish",rc=1)["closed"])
        got=self.assist("observe",data={"items":{ref:seen}})
        self.assertEqual(got["observation_only"],[ref])
        self.assertNotIn(ref,got["compare"])
        self.assertEqual(self.inspect()["packets"],{})
        self.assertNotEqual(initial,self.inspect()["sweep"]["version"])
        self.sweep()
        self.assertTrue(self.cli("finish")["closed"])

    def test_an_explicit_shot_and_its_tree_are_shared_even_without_a_grade_attachment(self):
        self.begin()
        name=self.picture(self.op(),"after",12)
        self.assertFalse(self.inspect()["packets"])  # Automatic capture alone.
        row=m.read((self.root/name).with_name("capture.json"))
        with patch("review_capture.capture",return_value=row):
            self.cli("shot","adb","--tree","--id","R6")
        p,=self.inspect()["packets"].values()
        self.assertEqual({f["form"] for f in p["files"]},{"image","tree"})
        self.assertNotIn("R6",self.status()["verified"])
        self.assertFalse(self.cli("finish",rc=1)["closed"])

    def test_referenced_media_still_needs_a_separate_decision_after_an_observation(self):
        self.begin()
        step=self.player()
        name=self.picture(step["op"],"after",99)
        self.note(name)
        (ref,p),=self.inspect()["packets"].items()
        self.assist("observe",data={"items":{ref:self.observe(p)}})
        self.grade(evidence={fixture.REF["file"]:"包目录",name:"结果"},checked_media=[name])
        self.verify(R6=step)
        self.assertNotIn("R6",self.status()["verified"])
        pack,=self.inspect()["packets"].values()
        self.assertFalse(pack.get("observation_only"))
        self.audit()
        self.assertIn("R6",self.status()["verified"])

    def test_viewing_an_uncited_clip_cannot_be_satisfied_by_frames_from_another_clip(self):
        from test_review_media_scope import MediaScope
        self.begin()
        name=MediaScope.stub_video(self,self.op())
        with patch("review_frames.extract",return_value={"video":name,"frames":[]}):
            self.cli("frames",name)
        p,=self.inspect()["packets"].values()
        self.assertTrue(p["observation_only"])
        self.assertEqual([f["ref"] for f in p["files"] if f["form"]=="video"],[m.sha(self.root/name)])
        self.assist("frames","--ref","b"*64,rc=1)

class OwnFootage(AuditCase,TestCase):
    def record(self):
        from review_explore import Explorer
        from review_lane import folder,receipt,rel
        import review_workspace as ws
        import shutil,os
        self.begin()
        self.bridge=Explorer(self.root,self.s,self.specs,"original")
        movie=folder(self.bridge.root,"clip")/"record.mp4"
        src=os.getenv("MOBILE_CALIBRATION_MOVIE")
        if src:
            shutil.copyfile(src,movie)
        else:
            movie.write_bytes(b"0000ftyp"+bytes(256))
        self.path=movie
        at=m.now()
        with ws.edit(self.root,self.s,"exploration") as rows:
            rows["ops"]={"sample":dict(status="observed",task="R6",serial="assistant",issued=at)}
        name=rel(self.bridge.root,movie)
        files=receipt(self.bridge.root,movie.parent,self.bridge.state,["R6"],"待回看",
                      video=name,ready=True,audio=False,decoded=True,frames=42,operations=["sample"],
                      started=at-.3,start_window=[at-.31,at-.29],duration=1)
        self.bridge.media(dict(sample=dict(capture=files["capture_relative"],video=name)))

    def test_an_op_does_not_authorize_another_file_or_another_lane(self):
        self.record()
        self.assist("frames","--op","missing",rc=1)
        self.path.write_bytes(self.path.read_bytes()+b"changed")
        with patch("review_frames.tool",side_effect=AssertionError("改动原件不应送解码")):
            self.assist("frames","--op","sample",rc=1)

    def test_another_machine_or_rewritten_receipt_cannot_become_a_sample(self):
        import review_workspace as ws
        self.record()
        with patch("review_frames.tool",side_effect=AssertionError("错机或回执变化不应送解码")):
            with ws.edit(self.root,self.s,"exploration") as rows:
                rows["ops"]["sample"]["serial"]=self.s["serial"]
            self.assist("frames","--op","sample",rc=1)
            with ws.edit(self.root,self.s,"exploration") as rows:
                rows["ops"]["sample"]["serial"]="assistant"
            capture=self.path.with_name("capture.json")
            m.write(capture,dict(m.read(capture),operations=["unrelated"]))
            self.assist("frames","--op","sample",rc=1)

    def test_own_decoded_frames_stay_in_the_assistant_area_and_outside_grades(self):
        import os
        from pathlib import Path
        if not os.getenv("MOBILE_CALIBRATION_MOVIE"):
            self.skipTest("需要本机已校准的无声原片")
        self.record()
        initial=[m.sha(self.frozen/name) for name in ("flow.json","state.json")]
        result=self.assist("frames","--op","sample")
        self.assertTrue(result["unique_at_s"])
        self.assertEqual(result["sample_op"],"sample")
        self.assertTrue(all(Path(f["path"]).is_relative_to(self.bridge.root) for f in result["frames"]))
        self.assertEqual(initial,[m.sha(self.frozen/name) for name in ("flow.json","state.json")])
        self.assertEqual(self.inspect()["packets"],{})
