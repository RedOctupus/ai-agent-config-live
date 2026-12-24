import json
from pathlib import Path
import tempfile
import time
import unittest

import attempt_guard as g
from assessment_modes import manual_calibration, sha
from calibration_rules import COMPONENT_CATEGORIES
from preflight_evidence import resolve_channel


class Review(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = self.root/"preflight"
        self.folder.mkdir()
        self.manifest = self.root/"preflight-manifest.json"
        profile = dict.fromkeys("artifact entry navigation recovery seed observation limitations evidence".split(),"x")
        self.save(g.PROFILE, dict(profile, download=False))
        contract = dict(identity=dict(match=True, eval_sha="build"), serial="dev", passed=False,
                        measurements={}, channels=dict(dump_ticking="ok"), issues=["observation-effect-inconclusive"])
        self.save("channel-contract.json",contract)
        for name in ("a","b"):
            self.save(name,dict(trace=name))
        self.sample = dict(start=100, end=104, before=5, after=15, action_verified=True,
                           raw="preflight/a", tool="none")
        self.pair = dict(subject="gamma", initial="seed", action="scroll", metric="percent", tool="dump",
            control=self.sample, observed=dict(self.sample, start=110, end=114, raw="preflight/b", tool="dump"))
        self.proof = dict(serial="dev", eval_sha="build", raw="preflight/a",
                          initial="seed", action="scroll", observed="progress", pair=self.pair)
        self.record_failure()

    def save(self, name, obj):
        (self.folder/name).write_text(json.dumps(obj))

    def record_failure(self):
        rows = g.history(self.folder)
        t = time.time()
        note = dict(after=len(rows),cause="idle",change="paired",evidence="log",minimal_result="advanced")
        both = dict(key="channel/channel",stage="channel")
        g.append(self.folder,rows,event="start",at=t,escalated=False,retry=note,**both)
        g.append(self.folder,rows,event="end",started=t,seconds=0.001,elapsed=0,ok=False,
                 contract=sha(self.folder/"channel-contract.json"), profile=g.profile(self.folder),**both)
        self.save("retry.json",dict(note,after=len(rows)))

    def review(self, stage="channel"):
        self.save(stage+"-proof.json",self.proof)
        return g.supervise(self.root,stage,stage,None,review="preflight/"+stage+"-proof.json",manifest=self.manifest)

    def test_existing_only(self):
        self.record_failure()
        (self.folder/"retry.json").unlink()
        self.assertEqual(self.review(),0)
        self.assertEqual(g.history(self.folder)[-1]["reason"],"observed")
        cats = {k:dict(passed=True,observed="measured",raw="preflight/a") for k in COMPONENT_CATEGORIES}
        self.proof["categories"] = cats
        cats["timing_window"]["passed"] = False
        self.assertEqual(self.review("components"),1)
        cats["timing_window"]["passed"] = True
        self.assertEqual(self.review("components"),0)
        self.assertFalse(manual_calibration(self.folder)["probes"])
        from eval_experience import snapshot
        self.assertIn("重试 1 次",snapshot(self.root))
        self.save("b",dict(trace="other"))
        with self.assertRaises(ValueError):
            manual_calibration(self.folder)

    def test_admission(self):
        for key, value in (("serial","other"),("eval_sha","other"),("raw","preflight/../outside")):
            old = self.proof[key]
            self.proof[key] = value
            self.assertEqual(self.review(),1)
            self.proof[key] = old
        self.pair["observed"]["after"] = 5
        self.sample["after"] = 5
        self.assertEqual(self.review(),1)
        self.sample["after"] = 15
        for key, value in (("action_verified",False),("raw","preflight/a"),("end",113),("before",6),("tool","none")):
            old = self.pair["observed"][key]
            self.pair["observed"][key] = value
            self.assertEqual(self.review(),1)
            self.pair["observed"][key] = old
        self.assertEqual(len(g.history(self.folder)),2)
        self.assertEqual(self.review(),0)
        self.assertEqual(g.read(self.folder/"channel-contract.json")["channels"]["dump_ticking"],"forbidden")

    def test_stop(self):
        self.record_failure()
        self.record_failure()
        self.assertEqual(self.review(),1)
        note = g.read(self.folder/"retry.json")
        self.save("retry.json",dict(note,after=2,approval="stale decision"))
        self.assertEqual(self.review(),1)
        self.save("retry.json",dict(note,approval="test decision"))
        self.manifest.touch()
        self.assertEqual(self.review(),1)
        self.manifest.unlink()
        self.assertEqual(self.review(),0)
        self.assertTrue(g.history(self.folder)[-2]["escalated"])

    def test_android(self):
        self.pair["tool"] = self.pair["observed"]["tool"] = "save"
        contract = dict(passed=False, issues=["missing-control: base/x",
            "channel-unresolved: observation_effect inconclusive（idle 无推进）"],
            measurements=dict(reachability=dict(base=dict(x="missing"))), channels={})
        self.proof["controls"] = {"base/x":dict(state="scroll",raw="preflight/b")}
        result = resolve_channel(contract,self.proof,str)
        self.assertEqual(result["channels"]["continuous_save"],"allowed")
        self.assertEqual(result["measurements"]["reachability"]["base"]["x"],"scroll")
        with self.assertRaises(ValueError):
            resolve_channel(dict(contract,passed=False,issues=["reset-failed"]),self.proof,str)


if __name__ == "__main__":
    unittest.main()
