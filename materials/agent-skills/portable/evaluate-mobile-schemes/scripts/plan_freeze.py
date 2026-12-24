#!/usr/bin/env python3
"""清单冻结（v2.13 R-2-14）：校验覆盖/rubric/mp4 mid+window/预演/短冒烟，写 manifest（含探针 hash 与计划内重复容器）。
用法:
  python3 plan_freeze.py freeze --manifest M --plan P --rubric R --adapter A --contract C --probe-root DIR \
      --eval-artifact-sha SHA --deliverable-sha SHA --evidence-rehearsal FE --binder-rehearsal FB --runs-log RUNS
  python3 plan_freeze.py stamp-start --manifest M
失败 exit 1 且不改写 manifest。
"""
import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rubric_ids import canonical_id, index_rubrics  # noqa: E402
from calibration_rules import validate_calibration_files  # noqa: E402


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write_json_atomic(path, data):
    path = Path(path)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    os.replace(tmp, path)


def load_json(path):
    return json.loads(Path(path).read_text())


def cmd_freeze(a):
    errors = []
    raw_rub = load_json(a.rubric)
    rmap, rub_ids, rub_err = index_rubrics(raw_rub)
    if rub_err:
        errors.append("rubric-invalid: " + rub_err)
    plan = load_json(a.plan)
    plan_items = {canonical_id(k): v for k, v in (plan.get("items") or {}).items()}
    for rid in rub_ids:
        if rid not in plan_items:
            errors.append(f"plan item missing: {rid}")
    for rid in sorted(set(plan_items) - set(rub_ids)):
        errors.append(f"plan item unknown: {rid}")
    for rid, spec in plan_items.items():
        for ev in (spec or {}).get("evidence", []):
            if ev.get("kind") == "mp4":
                if ev.get("mid") is not True:
                    errors.append(f"mp4-mid-missing: {rid}")
                if ev.get("window") != "start_before_behavior":
                    errors.append(f"mp4-window-missing: {rid}")
    probing = plan.get("probing") or {}
    probe_files = probing.get("probe_files") or []
    smoke = probing.get("smoke") or []
    full_dirs = probing.get("full_chain_dirs") or []
    from assessment_modes import methods, manual_calibration
    try:
        routes = methods(plan_items, smoke, probe_files, full_dirs)
    except (ValueError, TypeError, KeyError) as exc:
        return finish([f"invalid-methods: {exc}"])
    manual_only = bool(routes.get("manual")) and not smoke
    if not probe_files and not manual_only:
        errors.append("plan probing.probe_files 为空")
    if not smoke and not manual_only:
        errors.append("plan probing.smoke 为空")
    if not full_dirs:
        errors.append("plan probing.full_chain_dirs 为空")
    for d in full_dirs:
        if not isinstance(d, str) or not d.strip():
            errors.append(f"full-chain-dir-invalid: {d!r}")
        elif d != "." and (d.startswith("/") or any(seg == ".." for seg in d.replace("\\", "/").split("/"))):
            errors.append(f"full-chain-dir-invalid: {d!r}")
    repeats = plan.get("planned_repeats") or []
    for rep in repeats:
        if not all(str(rep.get(k, "")).strip() for k in ("kind", "rule", "dir")):
            errors.append(f"planned-repeat-invalid: {rep}")
    probe_root = Path(a.probe_root)
    probes_sha = {}
    for rel in probe_files:
        p = probe_root / rel
        if not p.is_file():
            errors.append(f"probe-missing: {rel}")
        else:
            probes_sha[rel] = sha256(p)
    for label, p in (("adapter", a.adapter), ("contract", a.contract), ("rubric", a.rubric)):
        if not Path(p).is_file():
            errors.append(f"{label}-missing: {p}")
    if errors:
        return finish(errors)
    adapter_sha = sha256(a.adapter)
    contract = load_json(a.contract)
    if contract.get("passed") is not True:
        errors.append("preflight-failed: channel-contract.passed != true")
    ident = contract.get("identity") or {}
    if ident.get("match") is not True or ident.get("eval_sha") != a.eval_artifact_sha:
        errors.append("identity-mismatch: contract.identity 与 --eval-artifact-sha 不符")
    if contract.get("adapter_sha") != adapter_sha:
        errors.append("adapter-sha-mismatch: contract.adapter_sha != adapter sha")
    probe_root_res = probe_root.resolve()
    contract_res = Path(a.contract).resolve()
    try:
        contract_rel = contract_res.relative_to(probe_root_res).as_posix()
    except ValueError:
        contract_rel = None
        errors.append("contract-outside-probe-root: --contract 不在 --probe-root 内")
    adapter_res = Path(a.adapter).resolve()
    try:
        adapter_rel = adapter_res.relative_to(probe_root_res).as_posix()
    except ValueError:
        adapter_rel = None
        errors.append("adapter-outside-probe-root: --adapter 不在 --probe-root 内")
    for label, path in (("evidence", a.evidence_rehearsal), ("binder", a.binder_rehearsal)):
        try:
            res = load_json(path)
        except Exception as e:
            errors.append(f"rehearsal-failed: {label} 读不了 {e}")
            continue
        if res.get("passed") is not True:
            errors.append(f"rehearsal-failed: {label} passed != true")
    runs_ok = set()
    try:
        runs_path = Path(a.runs_log)
        # A fresh manual-only workspace has no smoke executions. Reset creates the log.
        lines = [] if manual_only and not runs_path.exists() else runs_path.read_text().splitlines()
        for ln in lines:
            if not ln.strip():
                continue
            r = json.loads(ln)
            if r.get("purpose") == "smoke" and r.get("exit") == 0:
                runs_ok.add(r.get("script"))
    except Exception as e:
        errors.append(f"runs-log-unreadable: {e}")
    for s in smoke:
        if s not in runs_ok:
            errors.append(f"smoke-missing: {s}")
    # v2.15 校准前置：组件自检 components.json + 逐项最小路径干跑 calibrate-paths.json
    cal_root = probe_root.resolve()
    comp_path = Path(a.components).resolve() if getattr(a, "components", None) else cal_root / "preflight/components.json"
    cal_path = (Path(a.calibrate_paths).resolve() if getattr(a, "calibrate_paths", None)
                else cal_root / "preflight/calibrate-paths.json")
    comp_rel = cal_rel = None
    try:
        comp_rel = comp_path.relative_to(cal_root).as_posix()
    except ValueError:
        errors.append(f"components-outside-probe-root: {comp_path}")
    try:
        cal_rel = cal_path.relative_to(cal_root).as_posix()
    except ValueError:
        errors.append(f"calibrate-paths-outside-probe-root: {cal_path}")
    if routes and not (cal_root/"preflight/attempts.jsonl").is_file():
        errors.append("methods require supervised preflight")
    replacements = {}
    if (cal_root/"preflight/attempts.jsonl").is_file() and not errors:
        from attempt_guard import history, retired_probes
        try:
            replacements = retired_probes(history(cal_root/"preflight"))
            for script, ids in replacements.items():
                if script in probe_files or any(rid not in routes.get("manual", {}) for rid in ids):
                    raise ValueError("retired script still active or missing manual plan: "+script)
        except (ValueError, TypeError, OSError, KeyError) as exc:
            return finish([f"calibration-failed: {exc}"])
    if (manual_only or replacements) and not errors:
        try:
            if cal_path != cal_root/"preflight/calibrate-paths.json" or Path(a.manifest).exists():
                raise ValueError("manual calibration requires new manifest and default path")
            write_json_atomic(cal_path, manual_calibration(cal_root/"preflight", smoke, replacements))
        except (ValueError, TypeError, OSError, KeyError, SyntaxError) as exc:
            return finish([f"manual-calibration: {exc}"])
    cal_errs, cal_loaded = validate_calibration_files(comp_path, cal_path, required_probes=list(smoke))
    errors.extend(cal_errs)
    audit = {}
    folder = cal_root / "preflight"
    data = cal_loaded.get("calibrate") or {}
    if (folder / "attempts.jsonl").exists() or isinstance(data, dict) and data.get("attempt_guard"):
        from attempt_guard import check_freeze, LEDGER, PROFILE, PROGRESS
        try:
            if (contract_res != (folder/"channel-contract.json").resolve()
                    or comp_path != (folder/"components.json").resolve()
                    or cal_path != (folder/"calibrate-paths.json").resolve()):
                raise ValueError("supervised preflight paths must match")
            probes_sha.update(check_freeze(folder, data, replacements))
            audit = {name: sha256(folder/name) for name in (LEDGER, PROFILE, PROGRESS)}
        except (ValueError, OSError, TypeError, KeyError, SyntaxError) as exc:
            errors.append(f"calibration-failed: {exc}")
    if errors:
        return finish(errors)
    calibration = {
        "attempt_audit": audit,
        "components_path": comp_rel,
        "components_sha": sha256(comp_path),
        "calibrate_paths_path": cal_rel,
        "calibrate_paths_sha": sha256(cal_path),
        "elapsed_sec": (cal_loaded.get("calibrate") or {}).get("elapsed_sec"),
        "passed": True,
    }
    manifest = {
        "schema_version": 1,
        "model": plan.get("model"),
        "task": plan.get("task"),
        "rubric_sha": sha256(a.rubric),
        "eval_artifact_sha": a.eval_artifact_sha,
        "deliverable_sha": a.deliverable_sha,
        "adapter_sha": adapter_sha,
        "adapter_path": adapter_rel,
        "contract_sha": sha256(a.contract),
        "contract_path": contract_rel,
        "runs_log": "runs.jsonl",
        "probes": probes_sha,
        "calibration": calibration,
        "full_chain_dirs": full_dirs,
        "planned_repeats": repeats,
        "smoke": {"required": smoke, "passed": True},
        "rehearsal": {"evidence": True, "binder": True},
        "items": plan_items,
        "methods": routes,
        "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "full_chain_started_at": None,
    }
    write_json_atomic(a.manifest, manifest)
    print(json.dumps({"passed": True, "manifest": str(a.manifest), "frozen_at": manifest["frozen_at"]},
                     ensure_ascii=False, indent=1))
    return 0


def cmd_stamp_start(a):
    p = Path(a.manifest)
    if not p.is_file():
        print(json.dumps({"passed": False, "errors": ["manifest-missing"]}, ensure_ascii=False))
        return 1
    man = load_json(p)
    if man.get("full_chain_started_at"):
        print(json.dumps({"passed": False, "errors": [f"already-started: {man['full_chain_started_at']}"]},
                         ensure_ascii=False))
        return 1
    man["full_chain_started_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    write_json_atomic(p, man)
    print(json.dumps({"passed": True, "full_chain_started_at": man["full_chain_started_at"]}, ensure_ascii=False))
    return 0


def finish(errors):
    print(json.dumps({"passed": False, "errors": errors}, ensure_ascii=False, indent=1))
    return 1


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("freeze")
    for k in ("manifest", "plan", "rubric", "adapter", "contract", "probe-root",
              "eval-artifact-sha", "deliverable-sha", "evidence-rehearsal", "binder-rehearsal", "runs-log"):
        f.add_argument("--" + k, required=True)
    f.add_argument("--components", default=None)
    f.add_argument("--calibrate-paths", default=None)
    s = sub.add_parser("stamp-start")
    s.add_argument("--manifest", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "freeze":
        return cmd_freeze(a)
    return cmd_stamp_start(a)


if __name__ == "__main__":
    raise SystemExit(main())
