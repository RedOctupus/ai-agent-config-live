"""Rubric-only notes may arrive late, independently of snapshots and grades."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import mobile_review as m
import review_guidance as guide
import test_tier3_review as fixture
from test_tier3_review import spec


class Guidance(unittest.TestCase):
    setUp = fixture.ThirdTier.setUp
    cli = fixture.ThirdTier.cli
    init = fixture.ThirdTier.init
    put = fixture.ThirdTier.put
    row = fixture.ThirdTier.row
    claim = fixture.ThirdTier.claim

    def workspace(self):
        return self.init(spec(1,"启动",type="hard-gate"),
                         spec(2,"连续两次改父级，撤销一次，再拖同一卡。重启后逐次检查。"),
                         spec(3,"在三次重启后检查位置"),
                         spec(4,"独立对比颜色"))

    def sample(self):
        return {"groups":[{"ids":["R2","R3"],"kind":"reuse","term":"重启"}],
                "items":{"R2":{"quote":"再拖同一卡","sequence":["改父级","改父级","撤销","再拖"],
                               "same":[2,4],"continuous":True}}}

    def publish(self,doc=None,status=0):
        args=["--rubric",str(self.rub)]
        if doc is not None:
            args.extend(["--input","-"])
        out=io.StringIO()
        with patch("sys.stdin",io.StringIO(json.dumps(doc))),contextlib.redirect_stdout(out):
            self.assertEqual(guide.main(args),status,out.getvalue())
        return json.loads(out.getvalue())

    def test_shared_late_availability_does_not_change_scores_and_plans(self):
        info=self.workspace()
        self.assertFalse(info["guidance"]["available"])
        location=guide.location(self.rub,m.sha(self.rub))
        base=self.publish()
        self.assertGreaterEqual(base["items"]["R2"]["rounds"],2)
        self.assertIn("再拖同一卡",base["items"]["R2"]["anchor"])
        self.assertFalse(location.exists())
        self.assertFalse(self.cli("methods","--id","R2")["guidance"]["available"])
        before={p:p.read_bytes() for p in self.frozen.glob("*") if p.is_file()}
        original=self.rub.read_bytes()
        self.publish(self.sample())
        with patch("review_objections.read", side_effect=AssertionError):
            self.assertEqual(self.cli("status")["guidance"]["groups"], self.sample()["groups"])
            item=self.cli("methods","--id","R2")["guidance"]["items"]["R2"]
            self.assertEqual(item["notes"]["same"],[2,4])
            self.assertEqual(set(self.cli("guide","--id","R4")["items"]),{"R4"})
            self.assertNotIn("R1",self.cli("guide")["items"])
        self.assertTrue(all(p.read_bytes()==data for p,data in before.items()))
        self.assertEqual(self.rub.read_bytes(),original)
        self.assertTrue(self.put(R1=self.row(2))["guidance"]["available"])
        self.root=self.base/"elsewhere"
        self.frozen=self.root/"review"
        self.ev=self.root/"evidence"
        other=self.workspace()
        self.assertTrue(other["guidance"]["available"])
        self.assertEqual(info["tier3_policy"],other["tier3_policy"])

    def test_untrusted_or_wrong_notes_never_block_the_run(self):
        self.workspace()
        path=guide.location(self.rub,m.sha(self.rub))
        self.publish(self.sample())
        content=m.read(path)
        for broken in [dict(content,rubric_sha256="0"*64), dict(content,items={}),
                       [], "str", "{ malformed", "a"*270000]:
            m.write(path,broken)
            r=self.cli("status")["guidance"]
            self.assertFalse(r["available"])
            self.assertIn("warning",r)
            self.assertNotIn("notes", self.cli("guide","--id","R2")["items"]["R2"])
        path.unlink()
        path.symlink_to(self.rub)
        self.assertIn("warning",self.cli("status")["guidance"])
        self.publish(self.sample(),1)
        self.assertTrue(path.is_symlink())

    def test_no_product_payload_or_private_gates(self):
        self.workspace()
        for change in [{"quote":"模型得到三档"}, {"notes":"运行其他文件"}, {"same":[2,8]},
                       {"continuous":"yes"},{"same":[True,4]}, {"sequence":["重启","假动作"]}]:
            obj=self.sample()
            obj["items"]["R2"].update(change)
            self.publish(obj,1)
        for ids in [["R1","R2"],["R3","R3"],["R2","R9"],["R2","R4"]]:
            obj=self.sample()
            obj["groups"][0].update(ids=ids)
            self.publish(obj,1)
        self.publish({"items":{"R2":{"quote":"再拖同一卡","each":True}},
                      "private":"notes"},1)
        self.assertFalse(self.cli("status")["guidance"]["available"])
        self.cli("guide","--id","R99",rc=1)

    def test_unrecognized_existing_sidecar_is_never_overwritten(self):
        self.workspace()
        path=guide.location(self.rub,m.sha(self.rub))
        path.write_text("not a guide")
        self.publish(self.sample(),1)
        self.assertEqual(path.read_text(),"not a guide")
        self.assertFalse(self.cli("guide")["available"])

    def test_new_rubric_bytes_and_settled_subjects(self):
        self.workspace()
        self.publish(self.sample())
        self.put(R1=self.row(2),R2=self.row(2,tier3=self.claim("反例")))
        self.assertNotIn("R2",self.cli("status")["guidance"]["ids"])
        self.assertEqual(self.cli("status")["guidance"]["groups"],[])
        self.assertIn("notes", self.cli("guide","--id","R2")["items"]["R2"])
        self.root=self.base/"other"
        self.frozen=self.root/"review"
        self.ev=self.root/"evidence"
        self.assertFalse(self.init(spec(2,"同一题号，已换量表"))["guidance"]["available"])


if __name__=="__main__":
    unittest.main()
