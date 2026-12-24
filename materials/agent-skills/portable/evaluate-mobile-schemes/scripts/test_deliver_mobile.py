#!/usr/bin/env python3
"""Unified delivery gate: no skipped guards, Android/HarmonyOS identity."""
import hashlib
import json
import re
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from test_delivery_contract import fixture

S = Path(__file__).resolve().parent


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


def prepare(root, models=("solo",)):
    root = Path(root)
    fixture(root, mode="native")
    base_reason = "首屏可进入。首屏有渲染。证据已保存。所以 1 档。复核见 R1"
    for model in models[1:]:
        rec = json.loads((root / "records/solo/R1.json").read_text())
        rec["model"] = model
        (root / "records" / model).mkdir()
        (root / "records" / model / "R1.json").write_text(json.dumps(rec))
    if len(models) > 1:
        text = (root / "report.md").read_text()
        text = text.replace("solo 的数据契约", "solo other 的数据契约")
        text = text.replace("| 编号 | 维度 | 权重 | solo | 证据 | 理由 | 预览 |",
                            "| 编号 | 维度 | 权重 | solo | other | 证据 | solo理由 | other理由 | 预览 |")
        text = re.sub(r"\| R1 \| 首屏 \| 等权 \| 1 \| ([^|]*) \| ([^|]*) \| \[预览\]",
                      lambda m: f"| R1 | 首屏 | 等权 | 1 | 1 | {m.group(1)} | {m.group(2)} | {m.group(2)} | [预览]", text)
        text = text.replace("| --- | --- | --- | --- | --- | --- | --- |",
                            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        other = ("### other（≤2）\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n"
                 f"| R1 | 1 | [预览](workspace:x.png) `{root / 'x.png'}` | TXT1 核 dump 首屏行：为什么贴证首屏渲染，看状态标识与计数，结论首屏成立。 |\n\n"
                 "### other 0/1 档原图\n![R1 缺陷现场](workspace:x.png)\n\n")
        text = text.replace("### solo 0/1 档原图", other + "### solo 0/1 档原图")
        (root / "report.md").write_text(text)
    for model in models:
        recp = root / "records" / model / "R1.json"
        rec = json.loads(recp.read_text())
        rec["depth_class"] = "shallow"
        rec["rounds_source"] = "manual"
        recp.write_text(json.dumps(rec))
        (root / model / "deliverable").mkdir(parents=True, exist_ok=True)
        (root / model / "deliverable" / "app-debug.hap").write_bytes(b"hap")
        (root / model / "deliverable" / "app-debug.apk").write_bytes(b"apk")
    (root / "probe").mkdir()
    return root


def stubs(root, copy_from=None):
    root = Path(root)
    source = root / "solo/deliverable/app-debug.apk"
    adb = root / "adb"
    adb.write_text(f"""#!/bin/sh
if [ "$1" = "-s" ]; then shift 2; fi
if [ "$1" = "shell" ]; then echo 'package:/data/app/x/base.apk'; exit 0; fi
if [ "$1" = "pull" ]; then cp '{source}' "$3"; exit 0; fi
exit 1
""")
    adb.chmod(adb.stat().st_mode | stat.S_IXUSR)
    source_h = copy_from or (root / "solo/deliverable/app-debug.hap")
    hdc = root / "hdc"
    hdc.write_text(f"""#!/bin/sh
if [ "$1" = "-t" ]; then shift 2; fi
if [ "$1" = "shell" ]; then echo '{{"bundlePath":"/data/app/ns.hap"}}'; exit 0; fi
if [ "$1" = "file" ]; then cp '{source_h}' "$4"; exit 0; fi
exit 1
""")
    hdc.chmod(hdc.stat().st_mode | stat.S_IXUSR)
    return adb, hdc


def write_preflight(root, platform, model="solo", tamper=None):
    import hashlib as _h
    root = Path(root)

    def _sha(p):
        return _h.sha256(Path(p).read_bytes()).hexdigest()

    pf = root / "preflight"
    pf.mkdir(exist_ok=True)
    ident_file = root / model / "deliverable" / ("app-debug.apk" if platform == "android" else "app-debug.hap")
    ident_sha = _sha(ident_file)
    probe = root / "probe" / "run.py"
    probe.parent.mkdir(exist_ok=True)
    probe.write_text("# probe fixture\n")
    contract = {"schema_version": 1, "passed": True,
                "identity": {"installed_sha": ident_sha, "eval_sha": ident_sha, "match": True},
                "adapter_sha": "b" * 64}
    (pf / "channel-contract.json").write_text(json.dumps(contract))
    max_cats = ("text_input_exact", "tap_state_change", "scroll_locate",
                "screenshot_container", "recording_fresh", "timing_window")
    comp = pf / "components.json"
    comp.write_text(json.dumps({"schema_version": 1,
                                "categories": {c: {"passed": True, "observed": {"s": "ok"}} for c in max_cats}}))
    calp = pf / "calibrate-paths.json"
    calp.write_text(json.dumps({"schema_version": 1, "passed": True, "elapsed_sec": 100, "limit_sec": 1500,
                                "started_at": "2026-12-15T09:59:00", "ended_at": "2026-12-15T10:00:30",
                                "probes": {"probe/run.py": {
                                    "required_paths": ["p"], "executed_paths": ["p"],
                                    "paths": {"p": {"ok": True, "sample": "ok"}},
                                    "exit": 0, "secs": 1}}}))
    runs = [
        {"ts": "t0", "stage": "reset", "purpose": "reset", "exit": 0, "start": "2026-12-15T09:59:00"},
        {"ts": "t1", "stage": "smoke", "purpose": "smoke", "script": "probe/run.py", "exit": 0, "start": "2026-12-15T09:59:30"},
        {"ts": "t2", "stage": "full", "purpose": "full", "chain": "chain1", "exit": 0,
         "start": "2026-12-15T10:00:05", "end": "2026-12-15T10:05:00"},
    ]
    if tamper == "unplanned":
        runs.append({"ts": "t3", "stage": "x", "purpose": "unplanned", "exit": 0, "start": "2026-12-15T10:06:00"})
    (root / "runs.jsonl").write_text("\n".join(json.dumps(x) for x in runs) + "\n")
    manifest = {
        "schema_version": 1, "model": model, "task": "fixture",
        "rubric_sha": _sha(root / "rub.json"), "eval_artifact_sha": ident_sha, "deliverable_sha": ident_sha,
        "adapter_sha": "b" * 64, "contract_sha": _sha(pf / "channel-contract.json"),
        "contract_path": "preflight/channel-contract.json", "runs_log": "runs.jsonl",
        "calibration": {"components_path": "preflight/components.json", "components_sha": _sha(comp),
                        "calibrate_paths_path": "preflight/calibrate-paths.json",
                        "calibrate_paths_sha": _sha(calp), "elapsed_sec": 100, "passed": True},
        "probes": {"probe/run.py": _sha(probe)},
        "full_chain_dirs": ["probe", "."],
        "planned_repeats": [{"kind": "spotcheck", "rule": "R-4-04", "dir": "spotcheck/"}],
        "smoke": {"required": ["probe/run.py"], "passed": True},
        "rehearsal": {"evidence": True, "binder": True},
        "items": {}, "frozen_at": "2026-12-15T09:58:00", "full_chain_started_at": "2026-12-15T10:00:00",
    }
    (root / "preflight-manifest.json").write_text(json.dumps(manifest))
    if tamper == "probe":
        probe.write_text("# changed after freeze\n")


def run(root, models, platform, guard=True, copy_from=None, preflight=True, tamper=None, prepared=False):
    root = Path(root)
    adb, hdc = stubs(root, copy_from)
    cmd = [sys.executable, str(S / "deliver_mobile.py"), str(root / "report.md"),
           "--records", str(root / "records"), "--models", ",".join(models),
           "--rubric", str(root / "rub.json"), "--task-root", str(root),
           "--eval-root", str(root), "--frozen-sha", hashlib.sha256((root / "rub.json").read_bytes()).hexdigest(), "--preview", "mixed"]
    if guard:
        if not prepared:
            write_preflight(root, platform, tamper=tamper)
        cmd += ["--probe-dir", str(root / "probe"), "--identity-platform", platform,
                "--serial", "s", "--pkg", "p", "--hdc", str(hdc), "--adb", str(adb)]
        if preflight:
            cmd += ["--preflight-manifest", str(root / "preflight-manifest.json")]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if not p.stdout.strip():
        raise AssertionError("deliver no JSON: " + p.stderr)
    return p.returncode, json.loads(p.stdout)


def main():
    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo",))
        from eval_experience import record
        record(root, "开工", "完成")
        code, out = run(root, ["solo"], "android")
        expect(code == 0 and out["passed"], f"legal single model failed: {out}")
        expect("统一交付 · 完成" in (root/"experience/EVAL-EXPERIENCE.md").read_text(), "missing delivery note")

    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo", "other"))
        code, out = run(root, ["solo", "other"], "harmonyos")
        expect(code == 0 and out["passed"], f"legal multi-model HarmonyOS failed: {out}")
        expect(out["coverage"]["solo"]["judged"] == 1, "expected one scored item")
        from deliver_mobile import assessment_counts
        (root/"records/other/R1.json").write_text('{"verdict":{"tier":null}}')
        counts = assessment_counts(root/"rub.json",root/"records",["solo","other"])
        expect(counts["other"]["judged"] == 0 and counts["solo"]["judged"] == 1,
               "gap treated as scored or models mixed")
        expect(not (root/"experience").exists(), "combined report mixed product notes")

    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo",))
        recp = root / "records/solo/R1.json"
        rec = json.loads(recp.read_text())
        rec["artifacts"][0].pop("caption", None)
        recp.write_text(json.dumps(rec))
        # Prove old gates accept it; unified binder must still fail.
        for script, extra in (("check_evidence_mobile.py", ["--allow-unfrozen", "--rubric", str(root / "rub.json")]),
                              ("check_delivery_mobile.py", ["--records", str(root / "records"), "--rubric", str(root / "rub.json")])):
            p = subprocess.run([sys.executable, str(S / script), str(root / "report.md"),
                                "--records", str(root / "records"), "--models", "solo",
                                "--task-root", str(root), *extra], capture_output=True, text=True)
            assert json.loads(p.stdout)["passed"], f"fixture should pass old gate {script}: {p.stdout}"
        code, out = run(root, ["solo"], "android")
        expect(code != 0 and not out["passed"], "binder failure escaped unified gate")

    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo",))
        code, out = run(root, ["solo"], "android", guard=False)
        expect(code != 0 and not out["passed"], "missing guard parameters returned success")

    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo",))
        source = root / "solo/deliverable/app-debug.hap"
        good = root / "original-good.hap"
        good.write_bytes(source.read_bytes())
        source.write_bytes(b"wrong")
        code, out = run(root, ["solo"], "harmonyos", copy_from=good)
        expect(code != 0 and not out["passed"], "identity mismatch passed HarmonyOS guard")

    # M4: single-char / not-in-arbitration exemption must fail
    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo",))
        adb, hdc = stubs(root)
        base = [sys.executable, str(S / "deliver_mobile.py"), str(root / "report.md"),
                "--records", str(root / "records"), "--models", "solo", "--rubric", str(root / "rub.json"),
                "--task-root", str(root), "--eval-root", str(root),
                "--frozen-sha", hashlib.sha256((root / "rub.json").read_bytes()).hexdigest()]
        p = subprocess.run(base + ["--guard-exemption", "x"], capture_output=True, text=True)
        expect(p.returncode != 0, "single-char exemption passed")
        (root / "report.md").write_text((root / "report.md").read_text() + "\n## 仲裁\n- x\n")
        p = subprocess.run(base + ["--guard-exemption", "x"], capture_output=True, text=True)
        expect(p.returncode != 0, "too-short exemption reason passed")
        p = subprocess.run(base + ["--guard-exemption", "环境隔离豁免：本批在离线沙箱复核，身份与通道另行人工核对"],
                           capture_output=True, text=True)
        expect(p.returncode != 0, "long exemption not in arbitration passed")

    # M2/H2: hard-gate halt exit2 must pass through unified gate
    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo",))
        (root / "rub.json").write_text(json.dumps([{"rubric-id": "R1", "type": "hard-gate", "action": "硬门槛 首屏"}]))
        recp = root / "records/solo/R1.json"
        rec = json.loads(recp.read_text()); rec["verdict"]["tier"] = 1; recp.write_text(json.dumps(rec))
        adb, hdc = stubs(root)
        p = subprocess.run([sys.executable, str(S / "deliver_mobile.py"), str(root / "report.md"),
                            "--records", str(root / "records"), "--models", "solo", "--rubric", str(root / "rub.json"),
                            "--task-root", str(root), "--eval-root", str(root),
                            "--frozen-sha", hashlib.sha256((root / "rub.json").read_bytes()).hexdigest(),
                            "--probe-dir", str(root / "probe"), "--identity-platform", "android",
                            "--serial", "s", "--pkg", "p", "--adb", str(adb)], capture_output=True, text=True)
        expect(p.returncode == 2, f"hard-gate exit2 not passed through: {p.returncode}")

    # v2.13: new batch without preflight manifest must fail closed
    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo",))
        code, out = run(root, ["solo"], "android", preflight=False)
        expect(code != 0 and not out["passed"], "missing preflight-manifest passed")
        expect("preflight-manifest" in json.dumps(out, ensure_ascii=False), f"missing preflight manifest not named: {out}")

    # v2.13: probe hash drift after freeze must fail
    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo",))
        code, out = run(root, ["solo"], "android", tamper="probe")
        expect(code != 0 and not out["passed"] and "probe-hash-drift" in json.dumps(out), f"probe drift passed: {out}")

    # v2.13: unplanned run entry must fail
    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo",))
        code, out = run(root, ["solo"], "android", tamper="unplanned")
        expect(code != 0 and not out["passed"] and "unplanned-run" in json.dumps(out), f"unplanned run passed: {out}")

    # v2.13: legacy exemption (reason in ## 仲裁) still skips preflight
    with tempfile.TemporaryDirectory() as td:
        root = prepare(td, ("solo",))
        reason = "环境隔离豁免：本批在离线沙箱复核，身份与通道另行人工核对"
        (root / "report.md").write_text((root / "report.md").read_text() + f"\n## 仲裁\n- {reason}\n")
        p = subprocess.run([sys.executable, str(S / "deliver_mobile.py"), str(root / "report.md"),
                            "--records", str(root / "records"), "--models", "solo", "--rubric", str(root / "rub.json"),
                            "--task-root", str(root), "--eval-root", str(root),
                            "--frozen-sha", hashlib.sha256((root / "rub.json").read_bytes()).hexdigest(),
                            "--guard-exemption", reason], capture_output=True, text=True)
        out = json.loads(p.stdout)
        expect(p.returncode == 0 and out.get("passed") is True, f"legacy exemption failed: {out}")

    print("DELIVER-MOBILE OK")


if __name__ == "__main__":
    main()
