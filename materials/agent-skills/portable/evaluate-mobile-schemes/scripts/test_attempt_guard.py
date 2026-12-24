import json
from pathlib import Path
import tempfile
import sys
import contextlib
import io
import unittest
import attempt_guard as g


def attempts(keys):
    rows = []
    for i, key in enumerate(keys):
        t = i*30
        stage = key.split("/")[0]
        rows.extend([dict(key=key, stage=stage, at=t), dict(key=key, stage=stage, at=t+10,
                     started=t, seconds=10, ok=i < 2)])
    return rows


class Guard(unittest.TestCase):
    def setUp(self):
        self.base = ["channel/channel", "components/components"]
        self.note = dict(cause="scroll", evidence="dump", change="reset", minimal_result="located")

    def test_p04(self):
        key = "smoke/P04"
        rows = attempts(self.base+[key]*3)
        with self.assertRaisesRegex(ValueError, "approval"):
            g.decide(rows, "smoke", key, 160, dict(self.note, after=10))
        self.assertTrue(g.decide(rows, "smoke", key, 160, dict(self.note, after=10, approval="review"))[1])
        rows = attempts(self.base+[key]*4)
        rows[-2]["escalated"] = True
        with self.assertRaisesRegex(ValueError, "exhausted"):
            g.decide(rows, "smoke", key, 170, dict(self.note, after=12, approval="review"))

    def test_four_distinct(self):
        rows = attempts(self.base+["smoke/"+k for k in "abcd"])
        with self.assertRaisesRegex(ValueError, "approval"):
            g.decide(rows, "smoke", "smoke/e", 180, dict(self.note, after=12))

    def test_budget_and_notes(self):
        rows = attempts(self.base+["smoke/P04"])
        for seconds, key in [(661,"smoke/P04"), (4158,"smoke/M2")]:
            with self.assertRaisesRegex(ValueError, "budget"):
                g.decide(rows, "smoke", key, seconds, dict(self.note, after=6))
        with self.assertRaisesRegex(ValueError, "cause"):
            g.decide(rows, "smoke", "smoke/P04", 90, {})

    def test_replay(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            data = dict.fromkeys("artifact entry navigation recovery seed observation limitations evidence".split(), "x")
            data["download"] = False
            (folder/g.PROFILE).write_text(json.dumps(data))
            (folder/g.PROGRESS).write_text('{"elapsed_sec":2}')
            (folder/"channel-contract.json").write_bytes(b"ok")
            rows = []
            for i, key in enumerate(self.base+["smoke/one/a.py"]):
                stage = key.split("/")[0]
                g.append(folder, rows, at=i*10, event="start", key=key, stage=stage,
                         escalated=False, retry={}, remaining=600)
                g.append(folder, rows, at=i*10+1, started=i*10, event="end", key=key,
                         stage=stage, seconds=1, ok=True, elapsed=i, profile=g.profile(folder),
                         contract=g.hashlib.sha256(b"ok").hexdigest())
            spec = dict(elapsed_sec=2, probes={"one/a.py": {}})
            g.check_freeze(folder, spec)
            with self.assertRaisesRegex(ValueError, "untracked"):
                g.check_freeze(folder, dict(spec, probes={"two/a.py": {}}))
            with self.assertRaisesRegex(ValueError, "budget"):
                g.decide(rows, "smoke", "smoke/one/a.py", 815, {})
            rows[-1]["at"] = 2300
            (folder/g.LEDGER).write_text("".join(json.dumps(r)+"\n" for r in rows))
            with self.assertRaisesRegex(ValueError, "timing"):
                g.check_freeze(folder, spec)

    def test_accounting(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            rows = []
            g.append(folder, rows, event="start", key="components/components", stage="components")
            with self.assertRaises(ValueError):
                g.history(folder)
            g.append(folder, rows, event="end", key="components/components", stage="components",
                     ok=True, elapsed=1483.363)
            for text in ['{"elapsed_sec":0}', '{']:
                (folder/g.PROGRESS).write_text(text)
                with self.assertRaises(ValueError):
                    g.history(folder)

    def test_restart_and_single_retry(self):
        with tempfile.TemporaryDirectory() as td, contextlib.redirect_stderr(io.StringIO()):
            root = Path(td)
            folder = root/"preflight"
            folder.mkdir()
            data = dict.fromkeys("artifact entry navigation recovery seed observation limitations evidence".split(), "x")
            (folder/g.PROFILE).write_text(json.dumps(dict(data, download=False)))
            def fail():
                return g.supervise(root, "channel", "channel", [sys.executable, "-c", "raise SystemExit(42)"])
            self.assertEqual(fail(), 42)
            self.assertEqual(fail(), 1)
            for seq in (2, 4):
                (folder/"retry.json").write_text(json.dumps(dict(self.note, after=seq)))
                self.assertEqual(fail(), 42)
            (folder/"retry.json").write_text(json.dumps(dict(self.note, after=6)))
            self.assertEqual(fail(), 1)
            self.assertEqual(len(g.history(folder)), 6)
            (folder/"retry.json").write_text(json.dumps(dict(self.note, after=6, approval="review")))
            self.assertEqual(fail(), 42)
            (folder/"retry.json").write_text(json.dumps(dict(self.note, after=8, approval="review")))
            self.assertEqual(fail(), 1)
            self.assertEqual(len(g.history(folder)), 8)

    def test_manual_path(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            folder = root/"preflight"
            folder.mkdir()
            (folder/g.PROFILE).write_text('{"artifact":"build-A"}')
            key = "smoke/a.py"
            rows = attempts(self.base+[key]*2)
            note = dict(self.note, after=len(rows), node="open", route="manual")
            with self.assertRaises(ValueError):
                g.operation_bundle(folder, rows, key, self.note)
            with self.assertRaises(ValueError):
                g.operation_bundle(folder, rows, key, note)
            self.assertFalse(g.operation_bundle(folder, rows, key, dict(note,
                route="timing", route_reason="requires timestamps", route_evidence="trace")))
            base = root/"experience/operations/8"
            base.mkdir(parents=True)
            manual = dict(node="open", platform="android", artifact="build-A", initial="home",
                          expected="list", observed="list", cleanup="back", seconds=30, attempts=1,
                          steps=[dict(before="home", action="open", after="list")])
            script = b"def run(device): return device.open_list()"
            replay = dict(initial="home", observed="list", reset="back home", passed=True,
                          script_sha256=g.hashlib.sha256(script).hexdigest())
            (base/"operation.py").write_bytes(script)
            (base/"manual.log").write_text("t1: home -> list")
            (base/"replay.log").write_text("t2: home -> list")
            def validate(m, r):
                (base/"manual.json").write_text(json.dumps(m))
                (base/"replay.json").write_text(json.dumps(r))
                return g.operation_bundle(folder, rows, key, note)
            self.assertEqual(len(validate(manual, replay)), 5)
            for changes in (dict(attempts=3), dict(seconds=181), dict(artifact="build-B"),
                            dict(steps=[]), dict(observed="dialog")):
                with self.assertRaises(ValueError):
                    validate(dict(manual, **changes), replay)
            for changes in (dict(initial="other"), dict(passed=False), dict(observed="elsewhere")):
                with self.assertRaises(ValueError):
                    validate(manual, dict(replay, **changes))
            from reuse_operations import candidates, stage
            import hashlib
            (folder/g.PROGRESS).write_text('{"elapsed_sec":3}')
            (folder/g.LEDGER).write_text("")
            entries = []
            files = validate(manual, replay)
            for i, item in enumerate(rows[::2]+[dict(key=key,stage="smoke")]):
                g.append(folder,entries, event="start", at=i*10,key=item["key"],stage=item["stage"],
                         operation_files=files if i==4 else {},retry=note)
                g.append(folder,entries, event="end",at=i*10+1, key=item["key"],stage=item["stage"],
                         elapsed=3,ok=i in (0,1,4))
            audit = {n:hashlib.sha256((folder/n).read_bytes()).hexdigest()
                     for n in (g.PROGRESS,g.LEDGER,g.PROFILE)}
            manifest = root/"preflight-manifest.json"
            manifest.write_text(json.dumps(dict(calibration=dict(attempt_audit=audit), probes=files)))
            self.assertFalse(candidates(manifest, "harmonyos","open"))
            matches = candidates(manifest,"android","open")
            self.assertEqual(len(matches),1)
            dest = root/"other"
            (dest/"preflight").mkdir(parents=True)
            (dest/"preflight/exploration.json").write_text('{"artifact":"B"}')
            staged = stage(matches[0],dest)
            self.assertEqual((staged/"operation.reference.txt").read_bytes(),script)
            self.assertFalse((staged/"operation.py").exists())
            self.assertEqual(json.loads((staged/"origin.json").read_text())["usage"],"reference-only")
            same = root/"same"
            (same/"preflight").mkdir(parents=True)
            (same/"preflight/exploration.json").write_text('{"artifact":"build-A"}')
            self.assertEqual((stage(matches[0],same)/"operation.py").read_bytes(),script)
            with self.assertRaises(FileExistsError):
                stage(matches[0],dest)
            (base/"operation.py").write_bytes(script+b"\n")
            with self.assertRaises(ValueError):
                candidates(manifest,"android","open")
            with self.assertRaisesRegex(ValueError, "script changed"):
                validate(manual, replay)

    def test_manual_stop(self):
        with tempfile.TemporaryDirectory() as td, contextlib.redirect_stderr(io.StringIO()):
            root = Path(td)
            folder = root/"preflight"
            folder.mkdir()
            data = dict.fromkeys("artifact entry navigation recovery seed observation limitations evidence".split(), "x")
            (folder/g.PROFILE).write_text(json.dumps(dict(data, download=False)))
            def run(policy):
                return g.supervise(root, "channel", "channel",
                    [sys.executable, "-c", "raise SystemExit(42)"], manual_policy=policy)
            self.assertEqual(run(True), 42)
            (folder/"retry.json").write_text(json.dumps(dict(self.note, after=2)))
            self.assertEqual(run(True), 42)
            (folder/"retry.json").write_text(json.dumps(dict(self.note, after=4)))
            self.assertEqual(run(False), 1)
            self.assertEqual(len(g.history(folder)), 4)

    def test_download(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            data = dict.fromkeys("artifact entry navigation recovery seed observation limitations evidence".split(), "x")
            data["download"] = True
            (folder/g.PROFILE).write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "delay_control"):
                g.profile(folder)


if __name__ == "__main__":
    unittest.main()
