import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import assessment_modes as m
import attempt_guard as g
from test_deliver_mobile import prepare, run, write_preflight

D = Path(__file__).parent


def call(script, *args):
    result = subprocess.run([sys.executable, D/script, *args], text=True, capture_output=True)
    if result.returncode:
        raise AssertionError(result.stdout+result.stderr)


class Modes(unittest.TestCase):
    def test_manual(self):
        self.exercise(False)

    def test_hybrid(self):
        self.exercise(True)

    def test_retire_manual(self):
        self.exercise(False, True)

    def test_retire_hybrid(self):
        self.exercise(True, True)

    def exercise(self, hybrid, retire=False):
        with tempfile.TemporaryDirectory() as td:
            root = prepare(td).resolve()
            write_preflight(root, "android")
            manifest = root/"preflight-manifest.json"
            manifest.unlink()
            folder = root/"preflight"
            adapter = root/"adapter.py"
            adapter.write_text("# fixture")
            contract = folder/"channel-contract.json"
            c = m.load(contract)
            c["adapter_sha"] = m.sha(adapter)
            c["serial"] = "dev"
            contract.write_text(json.dumps(c))
            profile = dict.fromkeys("artifact entry navigation recovery seed observation limitations evidence".split(),"x")
            (folder/g.PROFILE).write_text(json.dumps(dict(profile,download=False)))
            (folder/g.PROGRESS).write_text(json.dumps(dict(elapsed_sec=100, started_at="2026-12-15T09:59:00",
                                                          ended_at="2026-12-15T10:00:30")))
            scripts = ["probe/run.py"] if hybrid else []
            if not hybrid:
                (folder/"calibrate-paths.json").unlink()
            rows = []
            for i, key in enumerate(["channel/channel","components/components"]+["smoke/"+s for s in scripts]):
                stage = key.split("/")[0]
                g.append(folder, rows, at=i*10, event="start", key=key, stage=stage,
                         escalated=False, retry={}, remaining=600)
                g.append(folder, rows, at=i*10+1, started=i*10, event="end", key=key,
                         stage=stage, seconds=1, ok=True, elapsed=100, profile=g.profile(folder),
                         contract=m.sha(contract))
            log = root/"runs.jsonl"
            reset, smoke = log.read_text().splitlines()[:2]
            if hybrid:
                log.write_text(smoke+"\n")
            else:
                log.unlink()
            if retire:
                from unittest.mock import patch
                with patch.object(g.time, "time", return_value=40):
                    self.assertEqual(g.supervise(root, "smoke", "bad.py",
                        [sys.executable, "-c", "exit(1)"], manual_policy=True), 1)
                (folder/"raw.log").write_text("t1 home visible")
                (folder/"retire.json").write_text(json.dumps(dict(serial="dev", eval_sha=c["identity"]["eval_sha"],
                    initial="start", action="open", observed="home", raw="preflight/raw.log", items=["R1"])))
                (folder/"retry.json").write_text(json.dumps(dict(after=len(rows)+2, cause="selector",
                    evidence="raw", change="manual", minimal_result="home")))
                with patch.object(g.time, "time", return_value=42):
                    self.assertEqual(g.supervise(root, "smoke", "bad.py", None,
                        review="preflight/retire.json", manifest=manifest), 0)
                with self.assertRaises(ValueError):
                    m.manual_calibration(folder, scripts)
            plan = root/"plan.json"
            spec = dict(mode="hybrid" if hybrid else "manual", scripts=scripts, why="visible",
                        initial="start", action="open", observable="home", evidence=[dict(kind="png")])
            plan.write_text(json.dumps(dict(model="solo",task="fixture",items=dict(R1=spec),
                probing=dict(probe_files=scripts,smoke=scripts,full_chain_dirs=["manual","probe"]))))
            rehearsal = folder/"check.json"
            rehearsal.write_text('{"passed":true}')
            identity = c["identity"]["eval_sha"]
            call("plan_freeze.py","freeze","--manifest",manifest,"--plan",plan,"--rubric",root/"rub.json",
                 "--adapter",adapter,"--contract",contract,"--probe-root",root,"--eval-artifact-sha",identity,
                 "--deliverable-sha",identity,"--evidence-rehearsal",rehearsal,"--binder-rehearsal",rehearsal,
                 "--runs-log",log)
            args = ["--eval-root",root,"--manifest",manifest]
            with self.assertRaises(ValueError):
                m.manual(root,manifest,"R1","begin")
            with log.open("a") as f:
                f.write(reset+"\n")
            call("guard_preflight.py",*args,"--phase","start")
            call("plan_freeze.py","stamp-start","--manifest",manifest)
            if hybrid:
                with log.open("a") as f:
                    f.write(json.dumps(dict(stage="full",purpose="full",script="run.py",dir="probe",
                              start=m.load(manifest)["full_chain_started_at"],exit=0))+"\n")
            call("assessment_modes.py","begin",*args,"--rid","R1")
            with self.assertRaises(FileExistsError):
                m.manual(root,manifest,"R1","begin")
            out = root/"manual/R1"
            (out/"act.log").write_text('{"ts":"12:00:00","msg":"open home"}\n')
            art = out/"x.png"
            art.write_bytes((root/"x.png").read_bytes())
            call("assessment_modes.py","finish",*args,"--rid","R1","--observed","home","--evidence","x.png")
            for p in (root/"records/solo/R1.json",root/"report.md"):
                p.write_text(p.read_text().replace(str(Path(td)/"x.png"),str(art)))
            code, result = run(root, ["solo"], "android", prepared=True)
            self.assertEqual(code, 0, result["errors"])
            if retire:
                self.assertNotIn("bad.py", m.load(manifest)["smoke"]["required"])
                (folder/"raw.log").write_text("changed")
                with self.assertRaisesRegex(AssertionError, "probe-hash-drift"):
                    call("guard_preflight.py",*args,"--phase","deliver","--records",root/"records")
            art.write_bytes(b"changed")
            with self.assertRaisesRegex(AssertionError, "method-invalid"):
                call("guard_preflight.py",*args,"--phase","deliver","--records",root/"records")

    def test_bad_plan(self):
        with self.assertRaises(ValueError):
            m.methods({"R1": {"mode":"script","why":"stress","evidence":["png"]}},[],[],[])
        with self.assertRaises(ValueError):
            m.methods({"R1": {"mode":"manual","why":"view","evidence":["png"]}},[],[],["manual"])


if __name__ == "__main__":
    unittest.main()
