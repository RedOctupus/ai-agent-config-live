"""From a recorded, selected first action to an honest, reusable batch candidate."""
import json
import unittest
from unittest.mock import patch

import mobile_review as m
import review_bundle
from test_review_verification import Candidate
from test_review_script import Freight


class Projection:
    def start(self):
        return dict(elapsedNow=1000,lastFrame=999)

    def check(self):
        pass

    def image(self,path):
        path.write_bytes(b"\x89PNG\r\n\x1a\n"+path.parent.name.encode())
        return dict(elapsed=1000,elapsedNow=1000)

    def stop(self,path):
        path.write_bytes(b"mp4")
        return dict(reason="completed",elapsedNow=2000,first=998,duration=1.002,frames=3)


class FirstCase(Candidate,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.begin()
        self.dev=Freight(None)
        self.page,self.button,self.amount,self.account=self.remember(self.dev.generate())

    def shipment(self):
        with patch("review_lane.authorized",return_value=Projection()):
            result=self.act("--page",self.page,"--tap",self.button,rid="R6")
        self.assertEqual(self.dev.count,1)
        return result["part"]

    def test_single_act_with_automatic_media_generates_a_template_without_another_shipment(self):
        part=self.shipment()
        out=self.cli("repeat","--id","R6","--part",part)
        self.assertTrue((self.root/out["path"]).is_file())
        self.assertEqual(self.dev.count,1)
        index,rows=review_bundle.load_part(self.root,m.snapshot(self.root)[0],part,["R6"])
        self.assertEqual(len(rows),1)
        for field in ("before_image","image"):
            self.assertEqual(index["files"][rows[0][field]],m.sha(self.root/rows[0][field]))
        self.assertIn("R6",self.status()["open"])

    def test_a_multi_number_label_without_an_id_offers_whole_line_comparison(self):
        from test_review_targets import item,xml
        self.dev.generate=lambda:xml(item("","当前页"),item("","发运"),
            item("",f"请求 {self.dev.count}     已交付 {self.dev.count} 箱"),item("","保护对象"))
        self.page,self.button,self.amount,self.account=self.remember(self.dev.generate(),"noid.xml")
        out=self.cli("repeat","--id","R6","--part",self.shipment())
        self.assertNotIn("command",out)
        candidate=out["script_candidate"]
        self.assertEqual(candidate["changes"][0],dict(field="prefix:请求",before="请求 0     已交付 0 箱",
                                                     after="请求 1     已交付 1 箱"))
        self.assertEqual(candidate["target"],"发运")
        self.assertIn("batch",candidate["next"])
        self.assertEqual(self.dev.count,1)
        self.assertNotIn("R6",self.status()["verified"])

    def test_two_rows_that_share_a_text_prefix_do_not_mix_objects(self):
        from test_review_targets import item,xml
        from review_targets import Layout
        import review_effects
        tree=lambda n:Layout(xml(item("","请求 "+str(n)),item("","请求 9")),"app")
        self.assertEqual(review_effects.dynamic_text(tree(1),tree(2)),[])

    def test_invalidating_an_automatic_picture_does_not_replay_a_shipment(self):
        part=self.shipment()
        index=json.loads((self.root/"review/segments"/(part+".json")).read_bytes())
        row=json.loads((self.root/index["log"]).read_bytes())
        (self.root/row["image"]).write_bytes(b"other")
        failure=self.cli("repeat","--id","R6","--last","1",rc=1)
        self.assertIn("原件",str(failure))
        self.assertEqual(self.dev.count,1)

    def test_a_static_tail_is_not_an_after_photo_or_a_full_length_recording(self):
        class Frozen(Projection):
            def image(self,path):
                path.write_bytes(b"old")
                return dict(elapsedNow=10001,elapsed=3500)
            def stop(self,path):
                path.write_bytes(b"partial")
                return dict(reason="completed",elapsedNow=10001,first=2000,duration=1.0,frames=5)
        with patch("review_lane.authorized",return_value=Frozen()):
            result=self.act("--page",self.page,"--tap",self.button,rid="R6")
        ref=self.read().data["last_op"]
        op=self.read().data["ops"][ref]
        self.assertEqual(self.dev.count,1)
        self.assertEqual(op["status"],"observed")
        self.assertIn("after",op)
        self.assertFalse(op["media"].get("image"))
        self.assertFalse(op["media"].get("video"))
        self.assertIn(ref,result["media"]["gaps"])
        self.assertTrue((self.root/result["media"]["gaps"][ref]["stale_image"]).is_file())
        self.assertTrue((self.root/result["media"]["video"]).is_file())
        self.assertIn("R6",self.status()["open"])

    def test_late_file_transfer_cannot_make_a_pre_action_frame_look_new(self):
        class Delayed(Projection):
            def image(self,path):
                path.write_bytes(b"arrived-late")
                return dict(elapsedNow=1000,elapsed=1000,host_window=[m.now()-2.1,m.now()-2])
        with patch("review_lane.authorized",return_value=Delayed()):
            self.act("--page",self.page,"--tap",self.button,rid="R6")
        b=self.read()
        op=b.data["ops"][b.data["last_op"]]
        self.assertFalse(op["media"].get("image"))
        self.assertIn("stale_image",op["media"]["gap"])
        self.assertEqual(self.dev.count,1)

    def test_tree_read_duration_does_not_extend_the_time_of_its_earlier_frame(self):
        import review_flow_evidence as source
        pic=self.ev/"screen.png"
        pic.write_bytes(b"sample")
        tree=self.ev/"layout.xml"
        tree.write_text("<layout/>")
        m.write(self.ev/"capture.json",dict(image="evidence/screen.png",tree="evidence/layout.xml",
                    started=9.0,ended=13.0,frame_window=[8.0,8.1],tree_started=10.0,tree_at=12.0))
        self.assertEqual(source.span(self.root,"evidence/screen.png","image",None),[8.0,8.1])
        self.assertEqual(source.span(self.root,"evidence/layout.xml","tree",None),[10.0,12.0])
