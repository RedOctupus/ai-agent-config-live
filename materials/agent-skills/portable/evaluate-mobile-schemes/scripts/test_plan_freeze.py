#!/usr/bin/env python3
"""plan_freeze 回归：冻结清单/manifest 字段、缺项、mp4 mid/window、预演与冒烟前置、stamp-start 一次。"""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

S = Path(__file__).resolve().parent


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def setup(td):
    td = Path(td)
    rubric = td / "rub.json"
    rubric.write_text(json.dumps([
        {"rubric-id": "R1", "type": "prompt", "action": "首屏展示", "anchors": {"0": "坏", "1": "次", "2": "好", "3": "强"}},
        {"rubric-id": "R2", "type": "prompt", "action": "动态过程", "anchors": {"0": "坏", "1": "次", "2": "好", "3": "强"}},
    ], ensure_ascii=False))
    root = td / "eval"; root.mkdir()
    (root / "preflight").mkdir()
    (root / "probes").mkdir()
    contract = root / "preflight/channel-contract.json"
    contract.write_text(json.dumps({
        "schema_version": 1, "passed": True,
        "identity": {"installed_sha": "a" * 64, "eval_sha": "a" * 64, "match": True},
        "channels": {"snapshot": "live_snap"}, "adapter_sha": "b" * 64,
    }))
    for f in ("probe_run.py", "probe_core.py"):
        (root / f).write_text(f"# {f}\n")
    adapter = root / "adapter.py"; adapter.write_text("# adapter\n")
    cdata = json.loads(contract.read_text()); cdata["adapter_sha"] = sha(adapter)
    contract.write_text(json.dumps(cdata))
    fe = root / "preflight/fe.json"; fe.write_text(json.dumps({"passed": True, "errors": []}))
    fb = root / "preflight/fb.json"; fb.write_text(json.dumps({"passed": True, "errors": []}))
    # v2.15 校准产物：组件自检 + 最小路径干跑
    cats = ("text_input_exact", "tap_state_change", "scroll_locate",
            "screenshot_container", "recording_fresh", "timing_window")
    (root / "preflight/components.json").write_text(json.dumps({
        "schema_version": 1,
        "categories": {c: {"passed": True, "observed": {"sample": "ok"}} for c in cats},
    }, ensure_ascii=False))
    (root / "preflight/calibrate-paths.json").write_text(json.dumps({
        "schema_version": 1, "passed": True, "elapsed_sec": 120, "limit_sec": 1500,
        "started_at": "2026-12-15T18:00:00", "ended_at": "2026-12-15T18:02:00",
        "probes": {
            "probe_run.py": {"required_paths": ["row_tap"], "executed_paths": ["row_tap"],
                             "paths": {"row_tap": {"ok": True, "sample": "detail opened"}},
                             "exit": 0, "secs": 5},
            "probe_supp.py": {"required_paths": ["import_parse"], "executed_paths": ["import_parse"],
                              "paths": {"import_parse": {"ok": True, "sample": "counters parsed"}},
                              "exit": 0, "secs": 3},
        },
    }, ensure_ascii=False))
    runs = root / "runs.jsonl"
    runs.write_text("\n".join(json.dumps(x) for x in [
        {"ts": "t1", "stage": "smoke", "purpose": "smoke", "script": "probe_run.py", "exit": 0},
        {"ts": "t2", "stage": "smoke", "purpose": "smoke", "script": "probe_supp.py", "exit": 0},
    ]) + "\n")
    plan = root / "plan.json"
    plan.write_text(json.dumps({
        "model": "qwen-c4",
        "task": "offline-navigation",
        "probing": {
            "probe_files": ["probe_run.py", "probe_core.py", "adapter.py"],
            "smoke": ["probe_run.py", "probe_supp.py"],
            "full_chain_dirs": ["probes", "probes-supp"],
        },
        "items": {
            "R1": {"probes": ["P1"], "evidence": [{"kind": "png", "caption_plan": "证首屏：看首屏，结论成立"}]},
            "R2": {"probes": ["P2"], "evidence": [{"kind": "mp4", "mid": True, "window": "start_before_behavior",
                                                     "caption_plan": "录屏结论：动态成立"}]},
        },
        "planned_repeats": [
            {"kind": "clean-rebuild", "rule": "R-2-06", "dir": "clean-rebuild-run*"},
            {"kind": "spotcheck", "rule": "R-4-04", "dir": "spotcheck/"},
        ],
    }, ensure_ascii=False))
    return td, root, rubric, plan, contract, adapter, fe, fb, runs


def freeze(root, rubric, plan, contract, adapter, fe, fb, runs, manifest=None):
    manifest = manifest or (Path(root) / "manifest.json")
    cmd = [sys.executable, str(S / "plan_freeze.py"), "freeze",
           "--manifest", str(manifest), "--plan", str(plan), "--rubric", str(rubric),
           "--adapter", str(adapter), "--contract", str(contract), "--probe-root", str(root),
           "--eval-artifact-sha", "a" * 64, "--deliverable-sha", "d" * 64,
           "--evidence-rehearsal", str(fe), "--binder-rehearsal", str(fb), "--runs-log", str(runs)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return p.returncode, json.loads(p.stdout)
    except Exception:
        return p.returncode, {"raw": p.stdout + p.stderr}


def test_freeze_green_manifest_fields(td):
    env = setup(td)
    td, root, rubric, plan, contract, adapter, fe, fb, runs = env
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 0 and out.get("passed") is True, out
    man = json.loads((root / "manifest.json").read_text())
    assert man["schema_version"] == 1
    assert man["model"] == "qwen-c4" and man["task"] == "offline-navigation"
    assert man["rubric_sha"] == sha(rubric)
    assert man["contract_sha"] == sha(contract)
    assert man["adapter_sha"] == sha(adapter)
    assert man["eval_artifact_sha"] == "a" * 64
    assert man["deliverable_sha"] == "d" * 64
    assert man["probes"]["probe_run.py"] == sha(root / "probe_run.py")
    assert man["smoke"] == {"required": ["probe_run.py", "probe_supp.py"], "passed": True}
    assert man["rehearsal"] == {"evidence": True, "binder": True}
    assert man["calibration"]["passed"] is True
    assert man["calibration"]["components_path"] == "preflight/components.json"
    assert man["calibration"]["components_sha"] == sha(root / "preflight/components.json")
    assert man["calibration"]["calibrate_paths_path"] == "preflight/calibrate-paths.json"
    assert man["calibration"]["calibrate_paths_sha"] == sha(root / "preflight/calibrate-paths.json")
    assert man["calibration"]["elapsed_sec"] == 120
    assert man["full_chain_dirs"] == ["probes", "probes-supp"]
    assert [x["kind"] for x in man["planned_repeats"]] == ["clean-rebuild", "spotcheck"]
    assert man["frozen_at"] and man["full_chain_started_at"] is None


def test_freeze_missing_item_fails(td):
    env = setup(td)
    td, root, rubric, plan, contract, adapter, fe, fb, runs = env
    data = json.loads(plan.read_text()); data["items"].pop("R2"); plan.write_text(json.dumps(data))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and out.get("passed") is False, out
    assert any("plan item missing: R2" in e for e in out["errors"]), out
    assert not (root / "manifest.json").exists()


def test_freeze_mp4_requires_mid_and_window(td):
    env = setup(td)
    td, root, rubric, plan, contract, adapter, fe, fb, runs = env
    data = json.loads(plan.read_text())
    data["items"]["R2"]["evidence"][0].pop("mid")
    plan.write_text(json.dumps(data))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("mp4-mid-missing" in e for e in out["errors"]), out
    data = json.loads(plan.read_text()); data["items"]["R2"]["evidence"][0]["mid"] = True
    data["items"]["R2"]["evidence"][0].pop("window")
    plan.write_text(json.dumps(data))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("mp4-window-missing" in e for e in out["errors"]), out


def test_freeze_requires_rehearsal_pass_and_smoke(td):
    env = setup(td)
    td, root, rubric, plan, contract, adapter, fe, fb, runs = env
    fe.write_text(json.dumps({"passed": False, "errors": ["bad"]}))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("rehearsal-failed" in e for e in out["errors"]), out
    fe.write_text(json.dumps({"passed": True, "errors": []}))
    lines = [json.loads(x) for x in runs.read_text().splitlines() if x.strip()]
    runs.write_text(json.dumps(lines[0]) + "\n")
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("smoke-missing" in e for e in out["errors"]), out
    lines[0]["exit"] = 1
    runs.write_text(json.dumps(lines[0]) + "\n" + json.dumps(lines[1] if len(lines) > 1 else {**lines[0], "script": "probe_supp.py", "exit": 0}) + "\n")
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("smoke-missing" in e for e in out["errors"]), out


def test_stamp_start_once(td):
    env = setup(td)
    td, root, rubric, plan, contract, adapter, fe, fb, runs = env
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 0, out
    manifest = root / "manifest.json"
    p = subprocess.run([sys.executable, str(S / "plan_freeze.py"), "stamp-start", "--manifest", str(manifest)],
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    man = json.loads(manifest.read_text())
    assert man["full_chain_started_at"]
    p2 = subprocess.run([sys.executable, str(S / "plan_freeze.py"), "stamp-start", "--manifest", str(manifest)],
                        capture_output=True, text=True)
    assert p2.returncode == 1 and "already-started" in (p2.stdout + p2.stderr), p2.stdout + p2.stderr


def test_freeze_contract_and_adapter_paths(td):
    env = setup(td)
    td, root, rubric, plan, contract, adapter, fe, fb, runs = env
    # 1) missing adapter_sha in contract must fail
    cdata = json.loads(contract.read_text()); cdata.pop("adapter_sha")
    contract.write_text(json.dumps(cdata))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("adapter-sha-mismatch" in e for e in out["errors"]), out
    # restore
    cdata["adapter_sha"] = sha(adapter); contract.write_text(json.dumps(cdata))
    # 2) contract outside probe-root must fail
    other = Path(td) / "other"; other.mkdir()
    c2 = other / "channel-contract.json"; c2.write_text(contract.read_text())
    rc, out = freeze(root, rubric, plan, c2, adapter, fe, fb, runs)
    assert rc == 1 and any("contract-outside-probe-root" in e for e in out["errors"]), out
    # 3) adapter outside probe-root must fail
    ad2 = other / "adapter.py"; ad2.write_text(adapter.read_text())
    c3 = root / "preflight/channel-contract.json"
    cd = json.loads(c3.read_text()); cd["adapter_sha"] = sha(ad2); c3.write_text(json.dumps(cd))
    rc, out = freeze(root, rubric, plan, c3, ad2, fe, fb, runs)
    assert rc == 1 and any("adapter-outside-probe-root" in e for e in out["errors"]), out
    # 4) green manifest records adapter_path/contract_path rel
    rc, out = freeze(root, rubric, plan, c3, adapter, fe, fb, runs)
    assert rc == 0, out
    man = json.loads((root / "manifest.json").read_text())
    assert man["adapter_path"] == "adapter.py"
    assert man["contract_path"] == "preflight/channel-contract.json"
    # 5) empty / absolute / .. full_chain_dirs rejected
    data = json.loads(plan.read_text()); data["probing"]["full_chain_dirs"] = [""]
    plan.write_text(json.dumps(data))
    rc, out = freeze(root, rubric, plan, c3, adapter, fe, fb, runs)
    assert rc == 1 and any("full-chain-dir-invalid" in e for e in out["errors"]), out


def test_freeze_calibration_artifacts(td):
    env = setup(td)
    td, root, rubric, plan, contract, adapter, fe, fb, runs = env
    comp = root / "preflight/components.json"
    cal = root / "preflight/calibrate-paths.json"
    c_ok, l_ok = comp.read_text(), cal.read_text()
    comp.unlink()
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("components-missing" in e for e in out["errors"]), out
    comp.write_text(c_ok)
    d = json.loads(c_ok); d["categories"].pop("timing_window"); comp.write_text(json.dumps(d))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("timing_window" in e for e in out["errors"]), out
    d = json.loads(c_ok); d["categories"]["tap_state_change"]["passed"] = False; comp.write_text(json.dumps(d))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("components-not-passed" in e for e in out["errors"]), out
    d = json.loads(c_ok); d["categories"]["scroll_locate"]["observed"] = {}; comp.write_text(json.dumps(d))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("components-unobserved" in e for e in out["errors"]), out
    comp.write_text(c_ok)
    cal.unlink()
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("calibrate-missing" in e for e in out["errors"]), out
    cal.write_text(l_ok)
    d = json.loads(l_ok); d["elapsed_sec"] = 1600; cal.write_text(json.dumps(d))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("calibrate-budget-exceeded" in e for e in out["errors"]), out
    d = json.loads(l_ok); d["probes"]["probe_run.py"]["executed_paths"] = []; cal.write_text(json.dumps(d))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("calibrate-path-unexecuted" in e for e in out["errors"]), out
    d = json.loads(l_ok); d["probes"]["probe_run.py"]["paths"]["row_tap"]["ok"] = False; cal.write_text(json.dumps(d))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("calibrate-path-failed" in e for e in out["errors"]), out
    d = json.loads(l_ok); d["probes"]["probe_run.py"]["required_paths"] = []; cal.write_text(json.dumps(d))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("calibrate-required-missing" in e for e in out["errors"]), out
    d = json.loads(l_ok); d["probes"].pop("probe_supp.py"); cal.write_text(json.dumps(d))
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 1 and any("calibrate-probe-missing" in e for e in out["errors"]), out
    cal.write_text(l_ok)
    rc, out = freeze(root, rubric, plan, contract, adapter, fe, fb, runs)
    assert rc == 0 and out.get("passed") is True, out


def main():
    tests = [test_freeze_green_manifest_fields, test_freeze_missing_item_fails,
             test_freeze_mp4_requires_mid_and_window, test_freeze_requires_rehearsal_pass_and_smoke,
             test_stamp_start_once, test_freeze_contract_and_adapter_paths,
             test_freeze_calibration_artifacts]
    for fn in tests:
        with tempfile.TemporaryDirectory() as td:
            fn(td)
        print("PASS", fn.__name__)
    print("PLAN-FREEZE OK")


if __name__ == "__main__":
    main()
