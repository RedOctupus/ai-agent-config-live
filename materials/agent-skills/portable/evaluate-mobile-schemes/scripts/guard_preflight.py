#!/usr/bin/env python3
"""开工预检/清单冻结/零重跑机械门（v2.13 R-2-14；fail-closed）。
用法:
  python3 guard_preflight.py --manifest M --phase start|deliver --eval-root DIR [--records DIR] [--report FILE]
--phase start: 全链开跑前检查（预检产物/身份/预演/冒烟/探针hash/已reset/尚无全链）。
--phase deliver: 交付前检查（同上 + 已开全链 + 被引产物在允许运行目录内）。
输出 JSON {passed, phase, violations:[{code,detail}]}；exit 1 有违规。
"""
import argparse
import fnmatch
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from calibration_rules import validate_components, validate_calibrate  # noqa: E402

ALLOWED_PURPOSES_PREFIX = "planned:"


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def path_allowed(rel, patterns):
    rel = rel.replace("\\", "/")
    if rel.startswith("./"):
        rel = rel[2:]
    for pat in patterns:
        pat = str(pat).replace("\\", "/").strip()
        if pat in ("",):
            continue
        if pat in (".", "./"):
            return True  # 显式声明 eval-root 全树（仅旧批/测试夹具；见 channel-preflight.md）
        if pat.startswith("/") or any(seg == ".." for seg in pat.split("/")):
            continue
        if pat.startswith("./"):
            pat = pat[2:]
        pat = pat.rstrip("/")
        if any(ch in pat for ch in "*?["):
            if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel, pat + "/*"):
                return True
            base = pat.split("*")[0].rstrip("/")
            if base and (rel == base or rel.startswith(base + "/")):
                return True
        else:
            if rel == pat or rel.startswith(pat + "/"):
                return True
    return False


def parse_ts(v):
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except Exception:
        return None


def safe_rel(root, d):
    if not isinstance(d, str) or not d.strip():
        return None
    p = Path(d)
    if p.is_absolute() or any(seg == ".." for seg in p.parts):
        return None
    try:
        return (Path(root).resolve() / p).resolve().relative_to(Path(root).resolve()).as_posix()
    except Exception:
        return None


def pattern_matches(pattern, rel):
    if not isinstance(pattern, str) or not pattern.strip():
        return False
    pat = pattern.replace("\\", "/").strip()
    if pat.startswith("/") or any(seg == ".." for seg in pat.split("/")):
        return False
    if pat in (".", "./"):
        return rel in (".", "")
    if pat.startswith("./"):
        pat = pat[2:]
    pat = pat.rstrip("/")
    return rel == pat or fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel, pat + "/*")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--phase", choices=["start", "deliver"], required=True)
    ap.add_argument("--eval-root", required=True)
    ap.add_argument("--records", default=None)
    ap.add_argument("--report", default=None)
    a = ap.parse_args(argv)
    root = Path(a.eval_root).resolve()
    violations = []

    def add(code, detail=""):
        violations.append({"code": code, "detail": detail})

    mp = Path(a.manifest)
    if not mp.is_file():
        add("manifest-missing", str(mp))
        return finish(a.phase, violations)
    try:
        man = json.loads(mp.read_text())
    except Exception as e:
        add("manifest-invalid", f"JSON: {e}")
        return finish(a.phase, violations)
    if man.get("schema_version") != 1 or not man.get("frozen_at"):
        add("manifest-invalid", "schema_version/frozen_at")
        return finish(a.phase, violations)

    # 1) preflight contract + identity
    cpath = root / man.get("contract_path", "preflight/channel-contract.json")
    contract = None
    if not cpath.is_file():
        add("preflight-missing", str(cpath))
    else:
        if sha256(cpath) != man.get("contract_sha"):
            add("contract-hash-mismatch", f"sha != manifest.contract_sha")
        try:
            contract = json.loads(cpath.read_text())
        except Exception as e:
            add("preflight-failed", f"contract JSON: {e}")
    if contract is not None:
        if contract.get("passed") is not True:
            add("preflight-failed", "contract.passed != true")
        ident = contract.get("identity") or {}
        if (ident.get("match") is not True or not ident.get("eval_sha")
                or ident.get("eval_sha") != man.get("eval_artifact_sha")
                or ident.get("installed_sha") != ident.get("eval_sha")):
            add("identity-mismatch", "contract.identity 与 manifest.eval_artifact_sha 不一致")
        if contract.get("adapter_sha") != man.get("adapter_sha"):
            add("probe-hash-drift", "adapter_sha: contract != manifest")

    # 1b) 校准产物（v2.15）：components.json + calibrate-paths.json hash/结构复核
    cal = man.get("calibration")
    if not isinstance(cal, dict):
        add("calibration-missing", "manifest.calibration 缺失")
    else:
        if cal.get("attempt_audit"):
            for name in ("attempts.jsonl", "exploration.json", "calibration-progress.json"):
                path = root / "preflight" / name
                if not path.is_file() or sha256(path) != cal["attempt_audit"].get(name):
                    add("calibration-hash-mismatch", name)
        req_probes = (man.get("smoke") or {}).get("required") or []
        for label, key_path, key_sha in (
                ("components", "components_path", "components_sha"),
                ("calibrate-paths", "calibrate_paths_path", "calibrate_paths_sha")):
            rel = cal.get(key_path)
            if not isinstance(rel, str) or not rel.strip():
                add("calibration-missing", f"manifest.calibration.{key_path}")
                continue
            cp = root / rel
            if not cp.is_file():
                add("calibration-missing", rel)
                continue
            if sha256(cp) != cal.get(key_sha):
                add("calibration-hash-mismatch", f"{rel} sha != manifest")
                continue
            try:
                cdata = json.loads(cp.read_text())
            except Exception as e:
                add("calibration-failed", f"{rel} JSON: {e}")
                continue
            cerrs = (validate_components(cdata) if label == "components"
                     else validate_calibrate(cdata, required_probes=req_probes))
            if cerrs:
                add("calibration-failed", f"{rel}: {cerrs[0]}")
        if cal.get("passed") is not True:
            add("calibration-failed", "manifest.calibration.passed != true")

    # 2) rehearsal + smoke flag
    reh = man.get("rehearsal") or {}
    if reh.get("evidence") is not True or reh.get("binder") is not True:
        add("format-rehearsal-missing", "rehearsal.evidence/binder != true")
    smoke_req = (man.get("smoke") or {}).get("required") or []
    routes = man.get("methods") or {}
    manual_only = False
    if routes:
        from assessment_modes import methods
        try:
            expected = methods(man["items"], smoke_req, man["probes"], man["full_chain_dirs"])
            if expected != routes or not (cal or {}).get("attempt_audit"):
                raise ValueError("method/manifest mismatch")
            manual_only = bool(expected["manual"]) and not smoke_req
        except (KeyError, ValueError, TypeError, AttributeError) as exc:
            add("method-invalid", str(exc))
    if (man.get("smoke") or {}).get("passed") is not True or (not smoke_req and not manual_only):
        add("smoke-missing", "manifest.smoke.passed/required")

    # 3) probe hashes
    for rel, want in (man.get("probes") or {}).items():
        p = root / rel
        if not p.is_file():
            add("probe-hash-drift", f"{rel} 不存在")
        elif sha256(p) != want:
            add("probe-hash-drift", f"{rel} sha 变化")
    if man.get("adapter_path"):
        ap = root / man["adapter_path"]
        if not ap.is_file():
            add("probe-hash-drift", f"adapter {man['adapter_path']} 不存在")
        elif sha256(ap) != man.get("adapter_sha"):
            add("probe-hash-drift", f"adapter {man['adapter_path']} sha 变化")

    # 4) runs.jsonl
    runs = []
    rl = root / man.get("runs_log", "runs.jsonl")
    if not rl.is_file():
        add("runs-log-missing", str(rl))
    else:
        try:
            for ln in rl.read_text().splitlines():
                if ln.strip():
                    runs.append(json.loads(ln))
        except Exception as e:
            add("runs-log-missing", f"unreadable: {e}")
            runs = []
    started_at = man.get("full_chain_started_at")
    started_dt = parse_ts(started_at) if started_at else None
    if started_at and started_dt is None:
        add("manifest-invalid", f"full_chain_started_at 非 ISO 时间: {started_at!r}")
    smoke_ok = set()
    has_reset = False
    full_entries = []
    seen_full = False
    repeats = man.get("planned_repeats") or []
    for r in runs:
        purpose = str(r.get("purpose", ""))
        rstart = parse_ts(r.get("start"))
        if purpose == "smoke":
            if seen_full or (started_dt is not None and (rstart is None or rstart > started_dt)):
                add("unplanned-run", "smoke 记录晚于/无时间（smoke 仅允许全链前）")
            if r.get("stage") == "full":
                add("unplanned-run", "full 运行伪装成 smoke")
            elif r.get("exit") == 0:
                smoke_ok.add(r.get("script"))
        elif purpose == "reset":
            if seen_full or (started_dt is not None and (rstart is None or rstart > started_dt)):
                add("unplanned-run", "reset 记录晚于/无时间（reset 仅允许全链前）")
            if r.get("stage") == "full":
                add("unplanned-run", "full 运行伪装成 reset")
            elif r.get("exit") == 0:
                has_reset = True
        elif purpose == "full":
            seen_full = True
            full_entries.append(r)
            if rstart is None:
                add("unplanned-run", f"full run start 缺失/非法: {r.get('start')!r}")
            elif started_dt is not None and rstart < started_dt:
                add("unplanned-run", f"full run start {r.get('start')} < full_chain_started_at {started_at}")
        elif purpose.startswith(ALLOWED_PURPOSES_PREFIX):
            kind = purpose[len(ALLOWED_PURPOSES_PREFIX):]
            rel = safe_rel(root, r.get("dir"))
            matched = False
            if rel is not None:
                for rep in repeats:
                    if (rep.get("kind") == kind and rep.get("rule") == r.get("rule")
                            and pattern_matches(rep.get("dir", ""), rel)):
                        matched = True
                        break
            if not matched:
                add("unplanned-run", f"planned:{kind} dir={r.get('dir')} rule={r.get('rule')} 不在冻结容器内/路径非法")
        else:
            add("unplanned-run", f"purpose={purpose!r}")
    for req in smoke_req:
        if req not in smoke_ok:
            add("smoke-missing", f"无 {req} 的 exit0 smoke 记录")

    # 5) phase-specific
    if a.phase == "start":
        if started_at or full_entries:
            add("full-chain-already-started", "start 阶段要求尚未开全链")
        if not has_reset:
            add("reset-missing", "全链前须有 exit0 的 reset 记录")
    else:
        if not started_at:
            add("full-chain-not-started", "full_chain_started_at 为空")
        if not full_entries:
            add("full-chain-not-started", "runs.jsonl 无 full 记录")
        if routes:
            from assessment_modes import verify
            try:
                verify(root, man, full_entries, a.records, mp)
            except (KeyError, ValueError, TypeError, OSError, AttributeError) as exc:
                add("method-invalid", str(exc))
        allowed_dirs = list(man.get("full_chain_dirs") or []) + [str(x.get("dir", "")) for x in repeats]
        if a.records:
            rec_root = Path(a.records)
            for rp in sorted(rec_root.glob("*/*.json")):
                try:
                    rec = json.loads(rp.read_text())
                except Exception:
                    add("record-invalid", f"{rp.parent.name}/{rp.stem} JSON 解析失败")
                    continue
                for art in rec.get("artifacts", []):
                    raw = str(art.get("path", ""))
                    if not raw:
                        add("artifact-missing", f"{rp.parent.name}/{rp.stem}: 空 path")
                        continue
                    p = Path(raw)
                    if not p.is_absolute():
                        p = root / p
                    if not p.is_file():
                        add("artifact-missing", raw)
                        continue
                    try:
                        rel = p.resolve().relative_to(root).as_posix()
                    except ValueError:
                        add("artifact-outside-allowed-run", raw)
                        continue
                    if not path_allowed(rel, allowed_dirs):
                        add("artifact-outside-allowed-run", rel)
    return finish(a.phase, violations)


def finish(phase, violations):
    out = {"passed": not violations, "phase": phase, "violations": violations}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if out["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
