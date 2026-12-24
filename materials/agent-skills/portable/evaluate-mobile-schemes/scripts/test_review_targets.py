"""First example and per-run references. No ad hoc agent scripts or live devices."""
import json
from unittest.mock import patch
import unittest

import mobile_review as m
import review_targets as t
import test_tier3_review as f
from test_tier3_review import spec


def item(ident, label="", children=(), **extra):
    attrs=dict(id=ident, text=label, enabled="true", clickable="true", bounds="[3,4][31,24]", type="Button")
    attrs.update(extra)
    return dict(attributes=attrs,children=list(children))


def harmony(*nodes):
    return json.dumps(dict(attributes={"bundleName":"app"},children=nodes))


def xml(*nodes):
    import xml.etree.ElementTree as et
    root=et.Element("hierarchy")
    def add(parent,node):
        attrs=dict(package="app", **node["attributes"])
        for src,dest in [("id","resource-id"), ("description","content-desc"), ("type","class")]:
            if src in attrs:
                attrs[dest]=attrs.pop(src)
        n=et.SubElement(parent,"node",attrs)
        for child in node["children"]:
            add(n,child)
    for n in nodes:
        add(root,n)
    return et.tostring(root, encoding="unicode")


def scene(device="adb",checked=False,desc="pick",title="word"):
    return (xml if device=="adb" else harmony)(
        item("page",title,clickable="false",bounds="[0,0][260,300]"),
        item("", "one",description=desc, checkable="true", checked="true" if checked else "false"),
        item("go","save",bounds="[100,5][200,85]"))


class Targets(unittest.TestCase):
    setUp=f.ThirdTier.setUp
    init=f.ThirdTier.init
    cli=f.ThirdTier.cli

    def start(self):
        self.init(spec(1,"选择第一项后提交"),spec(2,"检查状态"))
        self.base_state=m.snapshot(self.root)[0]
        self.name="evidence/UI.xml"
        self.tree=self.root/self.name
        self.tree.write_text(scene())

    def test_android_description_fresh_bounds_and_live_state(self):
        self.start()
        with patch("subprocess.Popen",side_effect=AssertionError("offline")):
            report=self.cli("targets","--tree",self.name,"--match","pick")
        candidate,=report["targets"]
        self.assertEqual(candidate["by"],"desc")
        self.assertFalse(candidate["checked"])
        self.assertNotIn("bounds",candidate["ref"])
        self.assertEqual(candidate["ref"],self.cli("targets","--tree",self.name)["targets"][1]["ref"])
        self.assertEqual(self.base_state,m.snapshot(self.root)[0])
        binding=t.References(self.root,self.base_state,"adb")
        pick=binding.get(candidate["ref"])
        current=t.Layout(scene(checked=True).replace("[3,4][31,24]","[90,8][130,36]"),"app")
        live=current.resolve(pick,action=True)
        self.assertEqual(live.center(),(110,22))
        self.assertTrue(live.value("checked"))
        for bad in (scene(title="else").replace('text="one"','text="two"'),
                    scene().replace('clickable="true"','clickable="false"'),
                    scene().replace('enabled="true"','enabled="false"'),
                    scene().replace('package="app"','package="app.other"'),
                    scene().replace('class="Button"','class="Text"')):
            with self.assertRaises(ValueError):
                t.Layout(bad,"app").resolve(pick,action=True)

    def test_duplicate_or_hidden_reference_and_explicit_scope(self):
        for fixture in (xml,harmony):
            cell=item("","buy",description="buy")
            layout=t.Layout(fixture(cell,cell),"app")
            self.assertTrue(all(layout.choice(i) is None for i in layout.index[("desc","buy")]))
            common=item("","",children=[cell])
            tree=fixture(item("first",children=[common]),item("second",children=[cell]))
            layout=t.Layout(tree,"app")
            choice=layout.choice(layout.index[("desc","buy")][0])
            self.assertIn("first",str(choice))
            self.assertEqual(layout.resolve(choice,action=True).text,"buy")
            with self.assertRaises(ValueError):
                t.Layout(fixture(item("first",children=[cell,cell])),"app").resolve(choice,action=True)
            hidden=fixture(item("row",children=[cell],**{"visible-to-user":"false","visible":"false"}))
            self.assertNotIn(("desc","buy"),t.Layout(hidden,"app").index)
            with self.assertRaises(ValueError):
                unscoped=t.Layout(fixture(cell),"app")
                layout.resolve(unscoped.choice(unscoped.index[("desc","buy")][0]))

    def test_references_require_unchanged_run_and_evidence(self):
        self.start()
        ref=self.cli("targets","--tree",self.name)["targets"][1]["ref"]
        for change in [dict(serial="other"),dict(pkg="other"),dict(root="/other"),
                       dict(identity={"sha":"x"}),dict(start=123)]:
            with self.assertRaises(ValueError):
                t.References(self.root,dict(self.base_state,**change),"adb").get(ref)
        with self.assertRaises(ValueError):
            t.References(self.root,self.base_state,"hdc").get(ref)
        self.tree.write_text(scene(checked=True))
        with self.assertRaises(ValueError):
            t.References(self.root,self.base_state,"adb").get(ref)
        self.cli("targets","--tree","evidence/../review/rubric.json",rc=1)
        self.tree.unlink()
        self.tree.symlink_to(self.rub)
        self.cli("targets","--tree",self.name,rc=1)

    def test_harmony_fallback_and_no_guessing(self):
        self.start()
        self.tree.write_text(harmony(item("","hello"),item("",""),item("lock",password="true",label="sensitive")))
        out=self.cli("targets","--tree",self.name,"--point","6","9")
        self.assertEqual(out["device"],"hdc")
        self.assertNotIn("sensitive",str(out))
        self.assertEqual([v["by"] for v in out["targets"] if v.get("ref")],["text"])
        for invalid in ["<!DOCTYPE node><hierarchy/>","{}",'{"attributes":{},"attributes":{}}',"[", "{}\n{}"]:
            self.tree.write_text(invalid)
            self.cli("targets","--tree",self.name,rc=1)

    def test_read_only_locate_supports_explicit_desc(self):
        self.start()
        card=self.cli("methods","--id","R1")["methods"]["locate"]
        def check(page,target,code=0):
            return self.cli("check","--id","R1","--method","locate",rc=code,
                            batch=dict(case=card["case"],tree=self.name,page=page,target=target))
        self.assertTrue(check("page","desc:pick")["matched"])
        self.assertFalse(check("desc:pick","text:one",1)["matched"])
        self.tree.write_text(xml(item("page"),item("x","one",description="pick"),item("y","two",description="pick")))
        self.assertFalse(check("page","desc:pick",1)["matched"])

    def test_only_focused_window_and_known_visible_nodes_are_usable(self):
        def window(key,focused,control):
            return item("",type="root",focused=focused,hostWindowId=key,bundleName="app",children=[control])
        a=window("12","true",item("active"))
        b=window("16","false",item("old"))
        layout=t.Layout(harmony(a,b),"app")
        layout.foreground("app")
        choice=t.Layout(harmony(item("old")),"app").choice(1)
        with self.assertRaises(ValueError):
            layout.resolve(choice,action=True)
        for v in ("","yes","1"):
            layout=t.Layout(xml(item("bad",visible=v)),"app")
            self.assertNotIn(("id","bad"),layout.index)
        private=item("",password="true",children=[item("entry",label="sensitive",description="pin")])
        for kind in (xml,harmony):
            with self.subTest(kind=kind.__name__):
                from review_methods import nodes
                self.assertNotIn("sensitive",str(list(nodes(kind(private)))))
                self.assertNotIn(("desc","pin"),t.Layout(kind(private),"app").index)

    def test_unique_parent_checked_even_when_child_label_is_unchanged(self):
        child=item("shared","选择")
        tree=lambda label:xml(item("row",label,children=[child]),item("other",children=[child]))
        layout=t.Layout(tree("first"),"app")
        choice=layout.choice(1)
        with self.assertRaises(ValueError):
            t.Layout(tree("another"),"app").resolve(choice,action=True)

    def test_description_match_cannot_swap_underlying_id(self):
        layout=t.Layout(xml(item("same","go",description="target"),item("same","back")),"app")
        ref=layout.choice(0)
        self.assertEqual(ref.key,("desc","target"))
        with self.assertRaises(ValueError):
            t.Layout(xml(item("changed","go",description="target")),"app").resolve(ref,action=True)

    def test_same_label_and_spoofed_identifier_never_replace_description(self):
        self.start()
        self.tree.write_text(xml(item("page"),item("desc:pick",label="pick")))
        cfg=dict(case=self.cli("methods","--id","R1")["methods"]["locate"]["case"],
                 tree=self.name,page="page",target="desc:pick")
        self.assertFalse(self.cli("check","--id","R1","--method","locate",batch=cfg,rc=1)["matched"])
        cfg["target"]="id:desc:pick"
        self.assertTrue(self.cli("check","--id","R1","--method","locate",batch=cfg)["matched"])


if __name__=="__main__":
    unittest.main()
