#!/usr/bin/env python3
"""guard_preflight 回归：start/deliver 两阶段、17 类违规码红绿。"""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

S = Path(__file__).resolve().parent


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write_json(p, data):
    Path(p).write_text(json.dumps(data, ensure_ascii=False, indent=1))


def setup(td, started=False):
    td = Path(td).resolve()
    (td / "preflight").mkdir(parents=True)
    (td / "probes").mkdir()
    (td / "probes/x.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (td / "probe_run.py").write_text("# probe\n")
    contract = {
        "schema_version": 1, "passed": True,
        "identity": {"installed_sha": "a" * 64, "eval_sha": "a" * 64, "match": True},
        "adapter_sha": "b" * 64,
    }
    write_json(td / "preflight/channel-contract.json", contract)
    # minimal records (deliver artifact check)
    (td / "records/m").mkdir(parents=True)
    write_json(td / "records/m/R1.json", {"claim_id": "R1", "model": "m", "artifacts": [
        {"kind": "png", "path": "probes/x.png", "step": 1, "caption": "证首屏：看首屏，结论成立"}]})
    runs = [
        {"ts": "t0", "stage": "reset", "purpose": "reset", "exit": 0, "start": "2026-12-15T09:59:00"},
        {"ts": "t1", "stage": "smoke", "purpose": "smoke", "script": "probe_run.py", "exit": 0, "start": "2026-12-15T09:59:30"},
    ]
    if started:
        runs.append({"ts": "t2", "stage": "full", "purpose": "full", "chain": "chain1", "exit": 0,
                     "start": "2026-12-15T10:00:05", "end": "2026-12-15T10:05:00"})
    (td / "runs.jsonl").write_text("\n".join(json.dumps(x) for x in runs) + "\n")
    # v2.15 校准产物（组件自检 + 最小路径干跑）
    cats = ("text_input_exact", "tap_state_change", "scroll_locate",
            "screenshot_container", "recording_fresh", "timing_window")
    comp = td / "preflight/components.json"
    write_json(comp, {"schema_version": 1,
                      "categories": {c: {"passed": True, "observed": {"s": "ok"}} for c in cats}})
    calp = td / "preflight/calibrate-paths.json"
    write_json(calp, {"schema_version": 1, "passed": True, "elapsed_sec": 100, "limit_sec": 1500,
                      "started_at": "2026-12-15T09:59:00", "ended_at": "2026-12-15T10:00:30",
                      "probes": {"probe_run.py": {
                          "required_paths": ["row_tap"], "executed_paths": ["row_tap"],
                          "paths": {"row_tap": {"ok": True, "sample": "opened"}},
                          "exit": 0, "secs": 2}}})
    manifest = {
        "schema_version": 1, "model": "m", "task": "t",
        "rubric_sha": "r" * 64, "eval_artifact_sha": "a" * 64, "deliverable_sha": "d" * 64,
        "adapter_sha": "b" * 64, "contract_sha": sha(td / "preflight/channel-contract.json"),
        "contract_path": "preflight/channel-contract.json", "runs_log": "runs.jsonl",
        "calibration": {"components_path": "preflight/components.json", "components_sha": sha(comp),
                        "calibrate_paths_path": "preflight/calibrate-paths.json",
                        "calibrate_paths_sha": sha(calp), "elapsed_sec": 100, "passed": True},
        "probes": {"probe_run.py": sha(td / "probe_run.py")},
        "full_chain_dirs": ["probes", "probes-supp"],
        "planned_repeats": [
            {"kind": "spotcheck", "rule": "R-4-04", "dir": "spotcheck/"},
            {"kind": "clean-rebuild", "rule": "R-2-06", "dir": "clean-rebuild-run*"},
        ],
        "smoke": {"required": ["probe_run.py"], "passed": True},
        "rehearsal": {"evidence": True, "binder": True},
        "items": {}, "frozen_at": "2026-12-15T09:58:00",
        "full_chain_started_at": "2026-12-15T10:00:00" if started else None,
    }
    write_json(td / "manifest.json", manifest)
    return td


def update_manifest(td, fn):
    p = Path(td) / "manifest.json"
    m = json.loads(p.read_text()); fn(m); write_json(p, m)


def update_contract(td, fn, resync=True):
    cp = Path(td) / "preflight/channel-contract.json"
    c = json.loads(cp.read_text()); fn(c); write_json(cp, c)
    if resync:
        update_manifest(td, lambda m: m.__setitem__("contract_sha", sha(cp)))


def add_run(td, entry):
    p = Path(td) / "runs.jsonl"
    with open(p, "a") as f:
        f.write(json.dumps(entry) + "\n")


def guard(td, phase="deliver", records=True):
    cmd = [sys.executable, str(S / "guard_preflight.py"), "--manifest", str(Path(td) / "manifest.json"),
           "--phase", phase, "--eval-root", str(td)]
    if records:
        cmd += ["--records", str(Path(td) / "records"), "--report", str(Path(td) / "report.md")]
    p = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return p.returncode, json.loads(p.stdout)
    except Exception:
        return p.returncode, {"passed": False, "violations": [{"code": "CRASH", "detail": p.stdout + p.stderr}]}


def codes(out):
    return [v["code"] for v in out.get("violations", [])]


def test_green_start_and_deliver(td):
    env = setup(Path(td) / "s", started=False)
    rc, out = guard(env, "start", records=False)
    assert rc == 0 and out.get("passed") is True, out
    env2 = setup(Path(td) / "d", started=True)
    rc2, out2 = guard(env2, "deliver")
    assert rc2 == 0 and out2.get("passed") is True, out2


def test_preflight_missing_and_contract_tamper(td):
    env = setup(Path(td) / "a", started=True)
    (env / "preflight/channel-contract.json").unlink()
    rc, out = guard(env, "deliver")
    assert rc == 1 and "preflight-missing" in codes(out), out

    env = setup(Path(td) / "b", started=True)
    p = env / "preflight/channel-contract.json"; p.write_text(p.read_text() + " ")
    rc, out = guard(env, "deliver")
    assert rc == 1 and "contract-hash-mismatch" in codes(out), out

    env = setup(Path(td) / "c", started=True)
    update_contract(env, lambda c: c.__setitem__("passed", False))
    rc, out = guard(env, "deliver")
    assert rc == 1 and "preflight-failed" in codes(out), out


def test_identity_mismatch(td):
    env = setup(Path(td) / "a", started=True)
    def bad(c):
        c["identity"]["eval_sha"] = "c" * 64
    update_contract(env, bad)
    rc, out = guard(env, "deliver")
    assert rc == 1 and "identity-mismatch" in codes(out), out
    env = setup(Path(td) / "b", started=True)
    update_contract(env, lambda c: c["identity"].__setitem__("match", False))
    rc, out = guard(env, "deliver")
    assert rc == 1 and "identity-mismatch" in codes(out), out


def test_rehearsal_and_smoke_missing(td):
    env = setup(Path(td) / "a", started=True)
    update_manifest(env, lambda m: m["rehearsal"].__setitem__("evidence", False))
    rc, out = guard(env, "deliver")
    assert rc == 1 and "format-rehearsal-missing" in codes(out), out

    env = setup(Path(td) / "b", started=True)
    lines = [ln for ln in (env / "runs.jsonl").read_text().splitlines()
             if json.loads(ln).get("purpose") != "smoke"]
    (env / "runs.jsonl").write_text("\n".join(lines) + "\n")
    rc, out = guard(env, "deliver")
    assert rc == 1 and "smoke-missing" in codes(out), out


def test_probe_hash_drift(td):
    env = setup(Path(td) / "a", started=True)
    (env / "probe_run.py").write_text("# changed after freeze\n")
    rc, out = guard(env, "deliver")
    assert rc == 1 and "probe-hash-drift" in codes(out), out
    env = setup(Path(td) / "b", started=True)
    update_manifest(env, lambda m: m.__setitem__("adapter_sha", "e" * 64))
    rc, out = guard(env, "deliver")
    assert rc == 1 and "probe-hash-drift" in codes(out), out


def test_start_phase_rejects_started(td):
    env = setup(Path(td) / "a", started=True)
    rc, out = guard(env, "start", records=False)
    assert rc == 1 and "full-chain-already-started" in codes(out), out
    env = setup(Path(td) / "b", started=False)
    add_run(env, {"ts": "t3", "stage": "full", "purpose": "full", "chain": "chain1", "exit": 0,
                  "start": "2026-12-15T10:00:01"})
    rc, out = guard(env, "start", records=False)
    assert rc == 1 and "full-chain-already-started" in codes(out), out


def test_unplanned_and_planned_runs(td):
    env = setup(Path(td) / "a", started=True)
    add_run(env, {"ts": "t3", "stage": "x", "purpose": "unplanned", "exit": 0, "start": "2026-12-15T10:01:00"})
    rc, out = guard(env, "deliver")
    assert rc == 1 and "unplanned-run" in codes(out), out

    env = setup(Path(td) / "b", started=True)
    add_run(env, {"ts": "t3", "stage": "planned", "purpose": "planned:spotcheck", "dir": "spotcheck/",
                  "rule": "R-4-04", "exit": 0, "start": "2026-12-15T10:10:00"})
    rc, out = guard(env, "deliver")
    assert rc == 0 and out.get("passed") is True, out

    env = setup(Path(td) / "c", started=True)
    add_run(env, {"ts": "t3", "stage": "planned", "purpose": "planned:spotcheck", "dir": "tmp/",
                  "rule": "R-4-04", "exit": 0, "start": "2026-12-15T10:10:00"})
    rc, out = guard(env, "deliver")
    assert rc == 1 and "unplanned-run" in codes(out), out

    env = setup(Path(td) / "d", started=True)
    add_run(env, {"ts": "t3", "stage": "planned", "purpose": "planned:spotcheck", "dir": "spotcheck/",
                  "rule": "R-9-99", "exit": 0, "start": "2026-12-15T10:10:00"})
    rc, out = guard(env, "deliver")
    assert rc == 1 and "unplanned-run" in codes(out), out

    env = setup(Path(td) / "e", started=True)
    add_run(env, {"ts": "t3", "stage": "planned", "purpose": "planned:clean-rebuild", "dir": "clean-rebuild-run1",
                  "rule": "R-2-06", "exit": 0, "start": "2026-12-15T10:10:00"})
    rc, out = guard(env, "deliver")
    assert rc == 0 and out.get("passed") is True, out


def test_reset_missing_and_deliver_not_started(td):
    env = setup(Path(td) / "a", started=False)
    lines = [ln for ln in (env / "runs.jsonl").read_text().splitlines()
             if json.loads(ln).get("purpose") != "reset"]
    (env / "runs.jsonl").write_text("\n".join(lines) + "\n")
    rc, out = guard(env, "start", records=False)
    assert rc == 1 and "reset-missing" in codes(out), out

    env = setup(Path(td) / "b", started=False)
    rc, out = guard(env, "deliver")
    assert rc == 1 and "full-chain-not-started" in codes(out), out


def test_artifact_outside_allowed_run_and_missing(td):
    env = setup(Path(td) / "a", started=True)
    (env / "preflight/smoke").mkdir(parents=True)
    (env / "preflight/smoke/x.png").write_bytes(b"x")
    write_json(env / "records/m/R1.json", {"claim_id": "R1", "model": "m", "artifacts": [
        {"kind": "png", "path": "preflight/smoke/x.png", "step": 1, "caption": "证首屏：看首屏，结论成立"}]})
    rc, out = guard(env, "deliver")
    assert rc == 1 and "artifact-outside-allowed-run" in codes(out), out

    env = setup(Path(td) / "b", started=True)
    (env / "probes-old").mkdir()
    (env / "probes-old/y.png").write_bytes(b"x")
    write_json(env / "records/m/R1.json", {"claim_id": "R1", "model": "m", "artifacts": [
        {"kind": "png", "path": "probes-old/y.png", "step": 1, "caption": "证首屏：看首屏，结论成立"}]})
    rc, out = guard(env, "deliver")
    assert rc == 1 and "artifact-outside-allowed-run" in codes(out), out

    env = setup(Path(td) / "c", started=True)
    write_json(env / "records/m/R1.json", {"claim_id": "R1", "model": "m", "artifacts": [
        {"kind": "png", "path": "probes/nope.png", "step": 1, "caption": "证首屏：看首屏，结论成立"}]})
    rc, out = guard(env, "deliver")
    assert rc == 1 and "artifact-missing" in codes(out), out

    env = setup(Path(td) / "d", started=True)
    (env / "spotcheck").mkdir()
    (env / "spotcheck/out.png").write_bytes(b"x")
    write_json(env / "records/m/R1.json", {"claim_id": "R1", "model": "m", "artifacts": [
        {"kind": "png", "path": "spotcheck/out.png", "step": 1, "caption": "证首屏：看首屏，结论成立"}]})
    rc, out = guard(env, "deliver")
    assert rc == 0 and out.get("passed") is True, out


def test_timestamp_malformed_and_smoke_reset_masquerade(td):
    env = setup(Path(td) / "a", started=True)
    p = env / "runs.jsonl"
    lines = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    lines.append({"ts": "t3", "stage": "full", "purpose": "full", "chain": "c", "exit": 0, "start": None})
    p.write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    rc, out = guard(env, "deliver")
    assert rc == 1 and "unplanned-run" in codes(out), out

    env = setup(Path(td) / "b", started=True)
    add_run(env, {"ts": "t3", "stage": "full", "purpose": "smoke", "script": "probe_run.py", "exit": 0,
                  "start": "2026-12-15T10:01:00"})
    rc, out = guard(env, "deliver")
    assert rc == 1 and "unplanned-run" in codes(out), out

    env = setup(Path(td) / "c", started=True)
    add_run(env, {"ts": "t3", "stage": "reset", "purpose": "reset", "exit": 0, "start": "2026-12-15T10:01:00"})
    rc, out = guard(env, "deliver")
    # deliver 允许 reset 吗？reset 是 pre-start only；晚于 started_at 必报
    assert rc == 1 and "unplanned-run" in codes(out), out


def test_malformed_record_fails(td):
    env = setup(Path(td) / "a", started=True)
    (env / "records/m/R2.json").write_text("{not json")
    rc, out = guard(env, "deliver")
    assert rc == 1 and "record-invalid" in codes(out), out


def test_planned_container_escape(td):
    for i, (kind, d, rule) in enumerate([
        ("spotcheck", "spotcheck/../../escaped", "R-4-04"),
        ("clean-rebuild", "clean-rebuild-runX/../../escaped", "R-2-06"),
        ("clean-rebuild", "/clean-rebuild-runX", "R-2-06"),
    ]):
        env = setup(Path(td) / str(i), started=True)
        add_run(env, {"ts": "t3", "stage": "planned", "purpose": f"planned:{kind}", "dir": d,
                      "rule": rule, "exit": 0, "start": "2026-12-15T10:10:00"})
        rc, out = guard(env, "deliver")
        assert rc == 1 and "unplanned-run" in codes(out), (d, out)


def test_dot_probes_and_nested_spotcheck(td):
    env = setup(Path(td) / "a", started=True)
    (env / ".probes").mkdir()
    (env / ".probes/z.png").write_bytes(b"x")
    write_json(env / "records/m/R1.json", {"claim_id": "R1", "model": "m", "artifacts": [
        {"kind": "png", "path": ".probes/z.png", "step": 1, "caption": "证首屏：看首屏，结论成立"}]})
    rc, out = guard(env, "deliver")
    assert rc == 1 and "artifact-outside-allowed-run" in codes(out), out

    env = setup(Path(td) / "b", started=True)
    (env / "spotcheck/sub").mkdir(parents=True)
    (env / "spotcheck/sub/z.png").write_bytes(b"x")
    write_json(env / "records/m/R1.json", {"claim_id": "R1", "model": "m", "artifacts": [
        {"kind": "png", "path": "spotcheck/sub/z.png", "step": 1, "caption": "证首屏：看首屏，结论成立"}]})
    add_run(env, {"ts": "t3", "stage": "planned", "purpose": "planned:spotcheck", "dir": "spotcheck/sub",
                  "rule": "R-4-04", "exit": 0, "start": "2026-12-15T10:10:00"})
    rc, out = guard(env, "deliver")
    assert rc == 0 and out.get("passed") is True, out


def test_adapter_path_drift(td):
    env = setup(Path(td) / "a", started=True)
    (env / "adapter.py").write_text("# adapter v1\n")
    update_manifest(env, lambda m: m.update({"adapter_path": "adapter.py", "adapter_sha": sha(env / "adapter.py")}))
    update_contract(env, lambda c: c.__setitem__("adapter_sha", sha(env / "adapter.py")))
    # resync manifest adapter_sha to contract's updated value
    update_manifest(env, lambda m: m.__setitem__("adapter_sha", sha(env / "adapter.py")))
    rc, out = guard(env, "deliver")
    assert rc == 0 and out.get("passed") is True, out
    (env / "adapter.py").write_text("# adapter v2\n")
    rc, out = guard(env, "deliver")
    assert rc == 1 and "probe-hash-drift" in codes(out), out


def test_calibration_missing_and_tamper(td):
    env = setup(Path(td) / "a", started=True)
    update_manifest(env, lambda m: m.pop("calibration", None))
    rc, out = guard(env, "deliver")
    assert rc == 1 and "calibration-missing" in codes(out), out
    env = setup(Path(td) / "b", started=True)
    (env / "preflight/components.json").unlink()
    rc, out = guard(env, "deliver")
    assert rc == 1 and "calibration-missing" in codes(out), out
    env = setup(Path(td) / "c", started=True)
    p = env / "preflight/calibrate-paths.json"
    p.write_text(p.read_text() + " ")
    rc, out = guard(env, "deliver")
    assert rc == 1 and "calibration-hash-mismatch" in codes(out), out
    env = setup(Path(td) / "d", started=True)
    lp = env / "preflight/calibrate-paths.json"
    d = json.loads(lp.read_text()); d["passed"] = False; write_json(lp, d)
    update_manifest(env, lambda m: m["calibration"].__setitem__("calibrate_paths_sha", sha(lp)))
    rc, out = guard(env, "deliver")
    assert rc == 1 and "calibration-failed" in codes(out), out
    env = setup(Path(td) / "e", started=True)
    lp = env / "preflight/calibrate-paths.json"
    d = json.loads(lp.read_text()); d["elapsed_sec"] = 1600; write_json(lp, d)
    update_manifest(env, lambda m: m["calibration"].__setitem__("calibrate_paths_sha", sha(lp)))
    rc, out = guard(env, "deliver")
    assert rc == 1 and "calibration-failed" in codes(out), out


def main():
    tests = [test_green_start_and_deliver, test_preflight_missing_and_contract_tamper, test_identity_mismatch,
             test_rehearsal_and_smoke_missing, test_probe_hash_drift, test_start_phase_rejects_started,
             test_unplanned_and_planned_runs, test_reset_missing_and_deliver_not_started,
             test_artifact_outside_allowed_run_and_missing,
             test_timestamp_malformed_and_smoke_reset_masquerade, test_malformed_record_fails,
             test_planned_container_escape, test_dot_probes_and_nested_spotcheck, test_adapter_path_drift,
             test_calibration_missing_and_tamper]
    for fn in tests:
        with tempfile.TemporaryDirectory() as td:
            fn(td)
        print("PASS", fn.__name__)
    print("GUARD-PREFLIGHT OK")


if __name__ == "__main__":
    main()
