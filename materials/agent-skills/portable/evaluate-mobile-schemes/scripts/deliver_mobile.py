#!/usr/bin/env python3
"""Single fail-closed delivery entry. Does not judge scoring correctness."""
import argparse
import json
import subprocess
import sys
from pathlib import Path
from rubric_ids import coverage, index_rubrics

S = Path(__file__).resolve().parent


def run(name, cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    try:
        output = json.loads(p.stdout) if p.stdout.strip() else {"error": "no-json-output"}
    except json.JSONDecodeError:
        output = {"error": "invalid-json-output", "stdout": p.stdout[-300:], "stderr": p.stderr[-300:]}
    return {"name": name, "exit": p.returncode, "output": output}


def main():
    if sys.argv[1:2] == ["review"]:
        # Separate, explicitly labelled human-review output. No formal pass or exemptions.
        from mobile_review import main as review
        return review(sys.argv[2:])
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--records", required=True)
    ap.add_argument("--models", required=True)
    ap.add_argument("--rubric", required=True)
    ap.add_argument("--task-root", required=True)
    ap.add_argument("--eval-root", required=True)
    ap.add_argument("--frozen-sha", required=True)
    ap.add_argument("--preview", choices=["mixed", "service", "native"], default="mixed")
    ap.add_argument("--probe-dir", action="append")
    ap.add_argument("--identity-platform", choices=["android", "harmonyos"])
    ap.add_argument("--serial")
    ap.add_argument("--pkg")
    ap.add_argument("--adb")
    ap.add_argument("--hdc")
    ap.add_argument("--guard-exemption")
    ap.add_argument("--preflight-manifest", default=None)
    ap.add_argument("--ledger")
    a = ap.parse_args()
    root = Path(a.eval_root)
    # Existing workspaces and combined reports must not acquire unrelated notes.
    if (root / "experience/EVAL-EXPERIENCE.md").is_file() and "," not in a.models:
        from eval_experience import track
        return track(root, "统一交付", lambda: deliver(a))
    return deliver(a)


def assessment_counts(rubric, records, models):
    """Report coverage independently of the legacy consistency check exit code."""
    specs, _, error = index_rubrics(json.loads(Path(rubric).read_text()))
    if error:
        return {}
    result = {}
    for model in models:
        judged = []
        for rid in specs:
            try:
                rec = json.loads((Path(records)/model/(rid+".json")).read_text())
                tier = rec["verdict"]["tier"]
                if type(tier) is int:
                    judged.append(rid)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        result[model] = coverage(specs, judged)
    return result


def deliver(a):
    report = Path(a.report).read_text()

    if a.guard_exemption:
        if len(a.guard_exemption.strip()) < 8:
            print(json.dumps({"passed": False, "errors": ["guard 豁免原因过短（须≥8字实质说明）"]}, ensure_ascii=False))
            return 1
        if "## 仲裁" not in report or a.guard_exemption not in report.split("## 仲裁")[-1]:
            print(json.dumps({"passed": False, "errors": ["guard 豁免原因未列入报告仲裁"]}, ensure_ascii=False))
            return 1
    elif not a.probe_dir or not a.identity_platform or not a.serial or not a.pkg:
        print(json.dumps({"passed": False,
                          "errors": ["缺 guard 参数：--probe-dir/--identity-platform/--serial/--pkg 均必须提供；豁免须显式原因并入仲裁"]},
                         ensure_ascii=False))
        return 1

    models = a.models.split(",")
    checks = [
        run("evidence", [sys.executable, str(S / "check_evidence_mobile.py"), a.report,
                         "--records", a.records, "--models", a.models, "--task-root", a.task_root,
                         "--rubric", a.rubric, "--frozen-sha", a.frozen_sha]),
        run("delivery", [sys.executable, str(S / "check_delivery_mobile.py"), a.report,
                         "--models", a.models, "--task-root", a.task_root,
                         "--records", a.records, "--rubric", a.rubric]),
        run("binder", [sys.executable, str(S / "bind_report.py"), "--records", a.records, *(["--ledger", a.ledger] if a.ledger else []),
                       "--models", a.models, "--report", a.report,
                       "--eval-root", a.eval_root, "--rubric", a.rubric, "--http-check"]),
    ]
    if not a.guard_exemption:
        for d in a.probe_dir:
            checks.append(run("guard_channel", [sys.executable, str(S / "guard_channel.py"), "--probe-dir", d]))
        if a.preflight_manifest:
            checks.append(run("guard_preflight", [sys.executable, str(S / "guard_preflight.py"),
                                                  "--manifest", a.preflight_manifest, "--phase", "deliver",
                                                  "--eval-root", a.eval_root, "--records", a.records,
                                                  "--report", a.report]))
        else:
            checks.append({"name": "guard_preflight", "exit": 1,
                           "output": {"passed": False,
                                      "errors": ["缺 --preflight-manifest：新批次须开工预检+清单冻结；旧批走 --guard-exemption 理由入仲裁"]}})
        for model in models:
            cmd = [sys.executable, str(S / "guard_identity.py"), "--platform", a.identity_platform,
                   "--serial", a.serial, "--model", model, "--root", a.eval_root, "--pkg", a.pkg]
            if a.adb:
                cmd += ["--adb", a.adb]
            if a.hdc:
                cmd += ["--hdc", a.hdc]
            checks.append(run("guard_identity:" + model, cmd))

    failures = [c for c in checks if c["exit"] != 0 or c["output"].get("passed") is not True]
    passed = not failures
    result = {"passed": passed,
              "coverage": assessment_counts(a.rubric, a.records, models) if passed else {},
              "errors": [{"check": c["name"], "exit": c["exit"], "detail": c["output"]} for c in failures],
              "checks": checks,
              "guard_exemption": a.guard_exemption,
              "scope": "passed 仅表示交付检查结果。实际判档数见 coverage，缺口不算已判，检查不证明评分正确。"}
    print(json.dumps(result, ensure_ascii=False, indent=1))
    if any(c["name"] == "evidence" and c["exit"] == 2 for c in checks):
        return 2
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
