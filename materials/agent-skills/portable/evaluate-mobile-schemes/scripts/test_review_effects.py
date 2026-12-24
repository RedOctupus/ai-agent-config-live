"""Business checks run on local trees only."""
import json
import unittest

import review_effects as e
from review_targets import Layout
from test_review_targets import item,xml,harmony


def scene(*nodes):
    layout=Layout(xml(*nodes),"app")
    layout.foreground("app")
    return layout


class Effects(unittest.TestCase):
    def test_ambiguous_numbers_and_unstable_labels(self):
        for label in ["","1 / 20","5.6","-1","+2","5 of 9","1,000","机位 3 新增 2","Twelve",False,1]:
            with self.subTest(label=label), self.assertRaises(ValueError):
                e.number(label)
        self.assertEqual(e.number("已保存 101 项"),("已保存 ",101," 项"))
        rules=e.parse(["count n +1"])
        diff=e.compare(rules,{"n@text":"收藏 1"},{"n@text":"推荐 2"},["x"])
        self.assertEqual(diff[0]["expected"],"收藏 2")

    def test_unsupported_ambiguous_or_static_checks(self):
        for checks in [[],["same page"],["count x +2"],["count n@checked -1"],["changed x@id"],
                       ["unchanged x"],["appears x@text"],["latest x","changed x"],
                       ["equals x@selected 1"],["same page","run ./file"],["count <n> +1"]]:
            with self.subTest(checks=checks),self.assertRaises(ValueError):
                e.parse(checks)
        for checks in [["count n +1"],["count n -1","latest row"],["latest row"]]:
            with self.assertRaises(ValueError):
                e.parse(checks,100)
        checks=e.parse(["same page","equals btn@checked true"])
        with self.assertRaises(ValueError):
            e.ready(checks,{"page@text":"P","btn@checked":True},["one"])

    def test_visibility_focus_privacy_and_ambiguity(self):
        r=e.parse(["changed key"])
        for nodes in [[item("key","",password="true")],[item("key","",visible="false")],
                      [item("key","",bounds="[1,1][1,1]")],[item("key","a"),item("key","b")],
                      [item("key","ab"),item("key","",password="true")]]:
            with self.subTest(nodes=nodes),self.assertRaises(ValueError):
                e.observe(scene(item("page","anchor"),*nodes),r)
        raw=json.loads(harmony(item("key","hidden",hostWindowId="3")))
        raw["attributes"].update(focused="true",hostWindowId="4")
        layout=Layout(json.dumps(raw),"app")
        layout.foreground("app")
        with self.assertRaises(ValueError):
            e.observe(layout,r)

    def test_not_in_tree_is_not_an_empty_list(self):
        r=e.parse(["count size +1","latest row_0","same title"])
        for n in (1,62,99):
            before=e.observe(scene(item("size",str(n)),item("title","C")),r)
            with self.subTest(n=n),self.assertRaisesRegex(ValueError,"不可见"):
                e.ready(r,before,["new"])
        b=e.observe(scene(item("size","0"),item("title","C")),r)
        a=e.observe(scene(item("size","1"),item("row_0","new"),item("title","C")),r)
        e.ready(r,b,["new"])
        self.assertEqual(e.compare(r,b,a,["new"]),[])
        with self.assertRaises(ValueError):
            e.ready(r,a,["new"])

    def test_visible_transitions(self):
        r=e.parse(["appears good","gone wait","equals state 已 完成","changed go@selected"])
        b=e.observe(scene(item("wait"),item("state","等待"),item("go",selected="false")),r)
        a=e.observe(scene(item("good"),item("state","已 完成"),item("go",selected="true")),r)
        e.ready(r,b,[1])
        self.assertEqual(e.compare(r,b,a,[1]),[])
        self.assertEqual(len(e.compare(r,b,b,[1])),4)
        with self.assertRaises(ValueError):
            e.ready(r,a,[2])
        self.assertEqual(e.window(r,b,101,5,20,None),1)

    def test_cap_requires_fresh_value_on_every_boundary(self):
        r=e.parse(["count n +1","latest x"],100)
        b={"n@text":"100","x@text":"a"}
        self.assertEqual(e.window(r,b,101,5,20,100),1)
        self.assertEqual([x["field"] for x in e.compare(r,b,b,["b"],100)],["x@text"])
        for n in (98,99,100):
            self.assertEqual(e.window(r,{"n@text":str(n)},100,5,20,100),1)
        self.assertEqual(e.window(r,{"n@text":"93"},101,5,20,100),5)
        self.assertEqual([e.window(r,{"n@text":"8"},100,i,20,100) for i in range(4)],[1,3,10,20])
        with self.assertRaises(ValueError):
            e.ready(e.parse(["count n -1"]),{"n@text":"0"},[1])

    def test_input_trace_does_not_copy_unrelated_or_private_content(self):
        event=dict(op="input",outcome="observed",after="earlier.xml",observed=["jade"],by=["id","box"])
        for node,state in [(item("box","jade"),"仍在"),(item("box",""),"已清空"),
                           (item("box","secret"),"已变化"),(item("box","secret",password="true"),"无法核对")]:
            out=e.input_state(scene(node),event)
            self.assertNotIn("secret",str(out))
            self.assertEqual(out["state"],state)
        self.assertIsNone(e.input_state(scene(item("box","")),dict(event,outcome="mismatch")))
