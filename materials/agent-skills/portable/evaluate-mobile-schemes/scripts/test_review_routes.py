"""Offline product adapters, lifecycle, negative controls, no scoring or helper input in lead proofs."""
import json
import unittest
from unittest.mock import patch
import review_probe as probe

import mobile_review as m
import review_routes as routes
import review_workspace as store
from test_review_segment import Job
from test_review_targets import xml,item,harmony


class Adapters(Job,unittest.TestCase):
    def prepare(self,device="adb",independent=False,swipe=False):
        self.start(kind=device)
        self.state,self.specs=m.snapshot(self.root)

        def scene(mode="before",change=""):
            nodes=[item("page","menu",bounds="[1,2][200,300]"),
                   item("item","edit"+change,bounds="[20,4][65,44]" if mode=="variant" else "[3,4][31,24]",
                        clickable="true" if swipe else "false",enabled="false" if mode=="counter" else "true"),
                   item("status","saved" if mode=="after" else "waiting",bounds="[80,4][155,44]")]
            if device=="adb":
                return xml(*nodes)
            tree=json.loads(harmony(*nodes))
            tree["attributes"]["focused"]="true"
            return json.dumps(tree)
        self.scene=scene
        self.dev.generate=lambda:scene("after" if self.dev.actions else "before")
        folder=store.home(self.root) if independent else self.root
        pref="samples" if independent else "evidence"
        (folder/pref).mkdir(parents=True,exist_ok=True)
        self.paths={name:pref+"/"+name+".xml" for name in routes.TRIAL}
        for name,path in self.paths.items():
            if independent:
                self.dev.generate=lambda:scene(name)
                with patch("review_device.Device",self.dev.make):
                    self.paths[name]=probe.capture(self.root,self.state,device,"other",self.a)["file"]
            else:
                (folder/path).write_text(scene(name))
        self.dev.generate=lambda:scene("after" if self.dev.actions else "before")
        self.page,self.edit,self.stat=self.remember(scene(),"menu.xml")
        self.rule=dict(name="edit",ids=["R2"],device=device,page="id:page",target="id:item",
                       op="tap",label=True,result=["id:status","text","saved"],tests=self.paths,
                       serial="other" if independent else "dev",artifact=self.state["identity"]["sha"])
        if swipe:
            self.rule.pop("label")
            self.rule.update(op="swipe",ms=960,to="id:status")

    def publish_method(self,**overrides):
        return routes.publish(self.root,self.state,self.specs,dict(self.rule,**overrides))

    def test_late_new_version_take_effect_next_segment_without_replay(self):
        self.prepare()
        self.segment(dict(tap=self.edit),rc=1)
        self.assertFalse(self.dev.actions)
        one=self.publish_method()
        self.assertEqual(self.cli("status")["adapters"][0]["version"],one["version"])
        self.dev.on_send=lambda:self.publish_method(target="text:edit")
        a=self.segment(dict(tap=self.edit))
        self.assertEqual(a["last"]["method"]["version"],one["version"])
        self.assertTrue(a["last"]["method"]["matched"])
        self.assertEqual(len(self.dev.actions),1)
        b=self.segment(dict(tap=self.edit),rc=1)
        self.assertNotEqual(b["pinned_methods"]["edit"],one["version"])
        self.assertEqual(b["sent"],0)  # result already reached
        with self.assertRaises(ValueError):
            routes.retire(self.root,self.state,"edit",one["version"])
        routes.retire(self.root,self.state,"edit",b["pinned_methods"]["edit"])
        self.assertNotIn("adapters",self.cli("status"))

    def test_independent_harmony_not_a_source_of_score_or_origin(self):
        self.prepare("hdc",independent=True)
        self.publish_method()
        self.segment(dict(tap=self.edit),ids=("R3",),rc=1)
        self.assertFalse(self.dev.actions)
        self.assertTrue(self.segment(dict(tap=self.edit))["last"]["method"]["matched"])
        self.assertEqual(len(self.dev.actions),1)
        self.put(R2=self.row(evidence={self.paths["after"]:"现场"}),rc=1)
        self.assertIsNone(m.snapshot(self.root)[0]["items"]["R2"]["tier"])

    def test_no_overriding_explicit_duration(self):
        self.prepare(swipe=True)
        self.publish_method()
        self.segment(dict(swipe=[self.edit,self.stat]))
        self.assertEqual(self.dev.actions[0][-1],960)
        self.dev.actions.clear()
        self.segment(dict(swipe=[self.edit,self.stat],ms=750))
        self.assertEqual(self.dev.actions[0][-1],750)

    def test_refuse_aliases_changed_objects_mutated_samples_other_identity_and_cross_run(self):
        self.prepare()
        self.publish_method()
        with self.assertRaises(ValueError):
            self.publish_method(name="same")
        with self.assertRaises(ValueError):
            self.publish_method(artifact="0"*64)
        with self.assertRaises(ValueError):
            self.publish_method(cmd="anything")
        with self.assertRaises(ValueError):
            store.read(self.root,dict(self.state,serial="another"),"routes")
        self.dev.generate=lambda:self.scene(change=" lesson")
        self.segment(dict(tap=self.edit),rc=1)
        self.dev.generate=lambda:self.scene()
        (self.root/self.paths["variant"]).write_text(self.scene())
        x=self.segment(dict(tap=self.edit),rc=1)
        self.assertFalse(self.dev.actions)
        self.assertIn("method_warning",x)
        with self.assertRaises(ValueError):
            self.publish_method()

    def test_mismatch_is_not_retried_and_counters_must_discriminate(self):
        self.prepare()
        (self.root/self.paths["counter"]).write_text(self.scene()+"\n")
        with self.assertRaisesRegex(ValueError,"反例"):
            self.publish_method()
        (self.root/self.paths["counter"]).write_text(self.scene("counter"))
        self.publish_method()
        self.dev.generate=lambda:self.scene()
        a=self.segment(dict(tap=self.edit),dict(tap=self.edit),rc=1)
        self.assertEqual(a["sent"],1)
        self.assertFalse(a["last"]["method"]["matched"])
        self.assertTrue(self.cli("status")["tool_pending"])

    def test_malformed_advisory_does_not_block_vanilla_and_no_path_escape(self):
        self.prepare(independent=True)
        self.publish_method()
        (store.home(self.root)/"routes.json").write_text("{")
        self.assertIn("method_warning",self.segment(dict(tap=self.stat)))
        self.assertEqual(len(self.dev.actions),1)
        with self.assertRaises(ValueError):
            store.material(self.root,self.state,"samples/../routes.json")
        other=store.home(self.root)/"samples"/"other.xml"
        other.symlink_to(self.ev/"menu.xml")
        with self.assertRaises(ValueError):
            store.material(self.root,self.state,"samples/other.xml")

    def test_refuse_same_device_and_stop_during_independent_probe(self):
        self.prepare()
        with patch("review_device.Device",self.dev.make):
            with self.assertRaises(ValueError):
                probe.capture(self.root,self.state,"adb","dev",self.a)
            self.dev.override=lambda:(self.frozen/".user-control").write_text("now")
            with self.assertRaises(ValueError):
                probe.capture(self.root,self.state,"adb","other",self.a)
        self.assertFalse(self.dev.actions)
        self.assertEqual(self.dev.reads,0)
        self.assertFalse(store.read(self.root,self.state,"samples"))

    def test_no_publish_after_takeover(self):
        self.prepare()
        with patch.object(m,"user_controls",return_value=True),self.assertRaises(ValueError):
            self.publish_method()


if __name__=="__main__":
    unittest.main()
