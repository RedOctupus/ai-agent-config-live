"""Exercise every registered check with an isolated, ungraded session."""
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import mobile_review as m
import review_methods as api
import review_signals as signals
import test_tier3_review as fixtures
from test_tier3_review import spec


class Cases(unittest.TestCase):
    cli=fixtures.ThirdTier.cli
    init=fixtures.ThirdTier.init

    def setUp(self):
        fixtures.ThirdTier.setUp(self)
        proof=self.base/"test-only.json"
        m.write(proof,dict(sha256=m.sha(Path(api.__file__)),verified=sorted(api.METHODS)))
        swap=patch.object(api,"RELEASE",proof)
        swap.start()
        self.addCleanup(swap.stop)
        self.started=self.init(spec(1,"触摸点击",type="hard-gate"),spec(2,"点击按钮切换，键盘避让，重启恢复"),
                               spec(3,"另一个页面"))
        self.methods=self.cli("methods","--id","R2")["methods"]
        self.before=(self.frozen/"state.json").read_bytes()

    def call(self,name,cfg,ok=True):
        body=dict(case=self.methods[name]["case"])
        body.update(cfg)
        res=self.cli("check","--id","R2","--method",name,batch=body,rc=0 if ok else 1)
        self.assertEqual(ok,res["matched"])
        if not ok:
            self.assertIn("reported",res)
        self.assertEqual(self.before,(self.frozen/"state.json").read_bytes())
        return res

    @staticmethod
    def node(key,text="",**kwargs):
        return dict(attributes=dict(dict(id=key,text=text,enabled="true",clickable="true",
                                         bounds="[100,100][200,180]"),**kwargs),children=[])

    def tree(self,*items,file="tree.json"):
        m.write(self.ev/file,dict(attributes={"bundleName":"app"},children=items))
        return "evidence/"+file

    def test_release_and_application_binding(self):
        self.assertEqual(set(self.started["methods"]),set(api.METHODS))
        self.assertNotIn("R1",self.started["methods"]["locate"])
        card=self.methods["locate"]
        other=self.cli("methods","--id","R3")["methods"]["locate"]
        self.assertNotEqual(card["case"],other["case"])
        good=dict(tree=self.tree(self.node("anchor"),self.node("go")),page="anchor",target="go")
        self.call("locate",good)
        mismatch=self.call("locate",dict(good,case=other["case"]),False)
        self.assertIn("本单参数",mismatch["reason"])
        m.write(api.RELEASE,{"verified":sorted(api.METHODS),"sha256":"changed"})
        self.assertIn("methods_warning",self.cli("methods","--id","R2"))
        self.call("locate",good,False)
        self.assertNotIn("methods",self.cli("methods"))

    def test_generic_evidence_or_unrelated_occlusion_never_requests_keyboard_or_storage(self):
        state,specs=m.snapshot(self.root)
        specs["R3"].update(evidence=["截图、UI 树或状态快照"],rubric="文字和控件不能被遮挡")
        specs["R3"]["anchors"]["0"]="重启后才恢复"
        methods=api.guide(state,specs)["methods"]
        self.assertNotIn("R3",methods["snapshot"])
        self.assertNotIn("R3",methods["ime"])
        self.assertIn("R3",methods["locate"])

    def test_locate_new_layout_missing_disabled_and_wrong_owner(self):
        page=self.node("anchor")
        reg=dict(tree=self.tree(page,self.node("go")),page="anchor",target="go")
        self.assertEqual(self.call("locate",reg)["observation"]["bounds"],[100,100,200,180])
        self.tree(page,self.node("go",bounds="[3,4][30,55]"))
        self.assertEqual(self.call("locate",reg)["observation"]["bounds"],[3,4,30,55])
        for children in [[],[self.node("go"),self.node("go")],[self.node("go",bundleName="system")],
                         [self.node("go",visible="false")],[self.node("go",enabled="false")],
                         [self.node("go",opacity="0.000000")],[self.node("go",opacity=0)],
                         [self.node("go",bounds="[1,5][1,7]")],[self.node("go",clickable="false")]]:
            self.tree(page,*children)
            self.call("locate",reg,False)

    def test_transition_same_element_or_distinct_screen(self):
        before=self.tree(self.node("start"),file="in.json")
        after=self.tree(self.node("end"),file="out.json")
        cfg=dict(before=before,after=after,start="start",target="end",start_text=None,target_text=None)
        self.call("transition",cfg)
        self.tree(self.node("end"),self.node("start"),file="out.json")
        self.call("transition",cfg,False)
        self.tree(self.node("start"),self.node("end"),file="in.json")
        self.tree(self.node("end"),file="out.json")
        self.call("transition",cfg,False)
        self.tree(self.node("status","A"),file="in.json")
        self.tree(self.node("status","B"),file="out.json")
        cfg.update(start="status",target="status",start_text="A",target_text="B")
        self.call("transition",cfg)
        for wrong in (dict(target_text="C"),dict(after=before),dict(start_text=None)):
            self.call("transition",dict(cfg,**wrong),False)

    def test_keyboard_uses_confirmed_input_window_and_both_axes(self):
        cfg=dict(tree="evidence/tree.json",target="box",ime_pkg="my.ime",canvas="canvas",overlap=False)
        system=self.node("keyboardPanel32",bundleName="com.ohos.sceneboard",bounds="[0,102][1080,1515]")
        for bounds,expected in (("[0,180][600,500]",False),("[310,123][510,210]",False),
                                ("[0,143][500,900]",True)):
            self.tree(self.node("box"),system,self.node("canvas",bundleName="my.ime",bounds=bounds))
            self.call("ime",dict(cfg,overlap=expected))
            self.call("ime",dict(cfg,overlap=not expected),False)
        self.call("ime",dict(cfg,ime_pkg="com.ohos.sceneboard",canvas="keyboardPanel32",overlap=True),False)
        self.tree(self.node("box"),system)
        self.call("ime",cfg,False)

    def test_snapshot_identity_wrong_type_missing_key_and_same_original(self):
        cfg=dict(before="evidence/start.json",after="evidence/end.json",entity=[0,"name"],identity="x",
                 path=[0,"value"],old=1,new=2)
        m.write(self.ev/"start.json",[dict(name="x",value=1)])
        for obj,ok in (([dict(name="x",value=2)],True),([dict(name="x",value=1)],False),
                       ([dict(name="x",value="2")],False),([dict(name="y",value=2)],False),
                       ([dict(name="x")],False)):
            m.write(self.ev/"end.json",obj)
            self.call("snapshot",cfg,ok)
        m.write(self.ev/"end.json",[dict(name="x",value=1,revision=2)])
        self.call("snapshot",dict(cfg,new=1))
        self.call("snapshot",dict(cfg,new=True),False)
        self.call("snapshot",dict(cfg,new=1,path=[-1,"value"]),False)
        (self.ev/"end.json").write_text('[{"name":"x","value":1,"value":2}]')
        self.call("snapshot",cfg,False)

    def test_android_full_id_and_invalid_tree(self):
        cfg=dict(tree="evidence/live.xml",target="app:id/button",page="app:id/page")
        path=self.ev/"live.xml"
        fields='package="app" clickable="true" enabled="true" bounds="[0,0][99,21]"'
        path.write_text('<hierarchy>'+''.join(f'<node resource-id="app:id/{i}" {fields}/>'
                                                 for i in ["button","page"])+'</hierarchy>')
        self.call("locate",cfg)
        self.call("locate",dict(cfg,target="button"),False)
        for invalid in ("<hierarchy>","<!DOCTYPE a><hierarchy/>","not json"):
            path.write_text(invalid)
            self.call("locate",cfg,False)
        path.unlink()
        path.symlink_to(self.a)
        for x in (cfg["tree"],"evidence/../app","evidence/capture.json","source/Map.kt","evidence/id.json"):
            self.call("locate",dict(cfg,tree=x),False)

    def test_receipt_mismatch_or_missing_and_same_case_new_identity(self):
        folder=self.ev/"shot-live"
        folder.mkdir()
        reg=dict(tree=self.tree(self.node("page"),self.node("go"),file="shot-live/layout.json"),
                 page="page",target="go")
        self.call("locate",reg,False)
        receipt=dict(pkg="app",tree=reg["tree"],serial="other",status="待核图")
        m.write(folder/"capture.json",receipt)
        self.call("locate",reg,False)
        m.write(folder/"capture.json",dict(receipt,serial="dev"))
        self.call("locate",reg)
        state,specs=m.snapshot(self.root)
        state["identity"]["sha"]="changed"
        self.assertNotEqual(api.guide(state,specs,"R2")["methods"]["locate"]["case"],
                            self.methods["locate"]["case"])

    def test_manual_bias_and_independent_resolution(self):
        issue=dict(tool="本地脚本",expected="按钮消失",actual="退出 0，按钮还在",impact="不能确认生效",
                   fallback="对照原图",evidence="evidence/run.log L2")
        self.cli("report","--id","R2",batch={},rc=1)
        ref=self.cli("report","--id","R2",batch=issue)["reported"]
        self.assertEqual(ref,self.cli("report","--id","R2",batch=issue)["reported"])
        self.assertEqual(len(self.cli("inbox")["reports"]),1)
        state=m.snapshot(self.root)[0]
        signals.update(self.root,state,ref=ref,resolution="改用截图")
        with self.assertRaises(ValueError):
            signals.update(self.root,state,ref=ref,resolution="覆盖")
        self.assertNotIn("tool_pending",self.cli("status"))
        self.assertNotEqual(ref,self.cli("report","--id","R2",batch=issue)["reported"])
        self.assertEqual(self.before,(self.frozen/"state.json").read_bytes())

    def test_managed_failure_auto_and_corrupt_queue(self):
        out=io.StringIO()
        with contextlib.redirect_stderr(out):
            self.assertEqual(m.main(["--root",str(self.root),"run","--node","step","--",
                                     sys.executable,"-c","raise SystemExit(7)"]),7)
        res=json.loads(out.getvalue())
        self.assertTrue(res.get("tool_pending"))
        self.assertEqual(res["tool_pending"][0]["kind"],"命令异常")
        self.assertEqual(self.cli("inbox")["reports"][0]["details"]["exit"],7)
        path=self.frozen/signals.FILE
        path.write_text("bad")
        self.assertIn("tool_warning",self.cli("inbox"))
        self.assertIn("tool_warning",self.cli("status"))
        self.assertEqual(path.read_text(),"bad")


if __name__=="__main__":
    unittest.main()
