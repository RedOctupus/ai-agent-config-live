#!/usr/bin/env python3
"""评测进度视件回归：状态派生、records/证据URL、official/gates/stages、alerts、HTTP/Range/只读、CLI。"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import http.client
from pathlib import Path
from urllib.parse import urlparse

S = Path(__file__).resolve().parent
sys.path.insert(0, str(S))

from progress_view import build_state, create_server  # noqa: E402

_TMP_DIRS = []


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


def make_ws():
    root = Path(tempfile.mkdtemp(prefix="pv-"))
    _TMP_DIRS.append(root)
    ws = root / "2026-12-15" / "offline-navigation" / "eval-runs"
    ws.mkdir(parents=True)
    return ws


RUBRIC3 = [
    {"rubric-id": "1", "dimension": "硬门槛", "type": "hard-gate", "rubric": "交付物完整", "anchors": {"0": "a", "3": "b"}},
    {"rubric-id": "2", "dimension": "G1", "type": "prompt", "rubric": "三种策略", "anchors": {"0": "a", "3": "b"}},
    {"rubric-id": "3", "dimension": "G1", "type": "prompt", "rubric": "导航主链路", "anchors": {"0": "a", "3": "b"}},
]


def write_rubric(ws, items=None):
    p = ws / "frozen" / "offline-navigation-rubric-v1.1.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(items if items is not None else RUBRIC3, ensure_ascii=False))
    return p


def write_record(ws, model, rid, tier=2, artifacts=None, flags=None, **extra):
    d = ws / "records" / model
    d.mkdir(parents=True, exist_ok=True)
    rec = {
        "claim_id": rid,
        "model": model,
        "verdict": {"tier": tier, "reason_human": "做了啥看到啥所以2档。复核见 " + rid, "pointer": rid},
        "rubric_flags": flags or [],
        "artifacts": artifacts or [],
    }
    rec.update(extra)
    p = d / f"{rid}.json"
    p.write_text(json.dumps(rec, ensure_ascii=False))
    return p


def test_empty_workspace_state():
    ws = make_ws()
    s = build_state(ws)
    expect(s["read_only"] is True, "read_only must be True")
    expect(s["batch"] == "2026-12-15 offline-navigation", f"batch mismatch: {s['batch']}")
    expect(s["models"] == [], f"models should be empty: {s['models']}")
    expect(s["rubric"]["count"] == 0 and s["rubric"]["items"] == [], f"empty rubric expected: {s['rubric']}")
    expect(s["records"] == {}, f"records should be empty: {s['records']}")
    expect(s["stages"]["source"] == "artifacts", f"stages source: {s['stages']}")
    expect(s["alerts"] == [], f"alerts should be empty: {s['alerts']}")


def test_rubric_discovery_skips_draft_and_models():
    ws = make_ws()
    write_rubric(ws)
    (ws / "frozen" / "rubric-bundled-draft-NOT-USED.json").write_text(json.dumps(
        [{"rubric-id": "1", "dimension": "x", "type": "prompt", "rubric": "draft", "anchors": {"0": "a"}}],
        ensure_ascii=False))
    (ws / "qwen-c4" / "official").mkdir(parents=True)
    (ws / "records" / "qwen-c4").mkdir(parents=True)
    s = build_state(ws)
    expect(s["rubric"]["path"].endswith("offline-navigation-rubric-v1.1.json"),
           f"wrong rubric picked: {s['rubric']['path']}")
    expect(s["rubric"]["count"] == 3, f"rubric count: {s['rubric']['count']}")
    ids = [it["id"] for it in s["rubric"]["items"]]
    expect(ids == ["R1", "R2", "R3"], f"item ids: {ids}")
    expect(s["rubric"]["items"][0]["hard_gate"] is True, "R1 must be hard_gate")
    expect(s["rubric"]["items"][1]["hard_gate"] is False, "R2 must not be hard_gate")
    expect(len(s["rubric"]["sha256"]) == 64, f"sha length: {s['rubric']['sha256']}")
    expect(s["rubric"]["scale"] == [0, 1, 2, 3], f"scale: {s['rubric']['scale']}")
    expect(s["models"] == ["qwen-c4"], f"models: {s['models']}")


def test_malformed_rubric_is_tolerated():
    ws = make_ws()
    p = ws / "frozen" / "offline-navigation-rubric-v1.1.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("{bad json")
    s = build_state(ws)
    expect(bool(s["rubric"].get("error")), f"rubric error expected: {s['rubric']}")
    expect(s["rubric"]["count"] == 0, f"rubric count on bad json: {s['rubric']['count']}")


def test_halfway_fixture_records_and_artifacts():
    ws = make_ws()
    write_rubric(ws)
    (ws / "qwen-c4" / "probes").mkdir(parents=True)
    png = ws / "qwen-c4" / "probes" / "a.png"
    mp4 = ws / "qwen-c4" / "probes" / "v.mp4"
    png.write_bytes(b"PNGDATA")
    mp4.write_bytes(b"0123456789abcdef")
    write_record(ws, "qwen-c4", "R2", tier=2, flags=["ambiguous-anchor"], artifacts=[
        {"kind": "png", "path": str(png), "step": 1},
        {"kind": "mp4", "path": str(mp4), "step": 1},
        {"kind": "png", "path": "/tmp/outside-nope.png", "step": 1},
    ])
    s = build_state(ws)
    expect("qwen-c4" in s["records"], f"model records missing: {s['records'].keys()}")
    rec = s["records"]["qwen-c4"]
    sm = rec["summary"]
    expect(sm["total"] == 3, f"total: {sm}")
    expect(sm["with_record"] == 1, f"with_record: {sm}")
    write_record(ws, "qwen-c4", "R3", tier=None)
    other = build_state(ws)["records"]["qwen-c4"]["summary"]
    expect(other["with_record"] == 2 and other["judged"] == 1, f"gap counted as scored: {other}")
    expect(sm["tier_distribution"] == {"0": 0, "1": 0, "2": 1, "3": 0}, f"tier dist: {sm['tier_distribution']}")
    expect(sm["missing"] == ["R1", "R3"], f"missing: {sm['missing']}")
    expect(sm["flags"] == ["ambiguous-anchor"], f"flags: {sm['flags']}")
    expect(sm["evidence_count"] == 2, f"evidence_count: {sm['evidence_count']}")
    it = rec["items"]["R2"]
    expect(it["present"] is True and it["tier"] == 2, f"R2 item: {it}")
    expect(bool(it["reason_human"]), "reason_human must be present")
    arts = it["artifacts"]
    expect(arts[0]["url"] == "/eval-runs/qwen-c4/probes/a.png" and arts[0]["exists"] is True, f"png art: {arts[0]}")
    expect(arts[1]["url"] == "/eval-runs/qwen-c4/probes/v.mp4", f"mp4 art: {arts[1]}")
    expect(arts[2]["url"] is None and arts[2]["exists"] is False, f"outside art: {arts[2]}")
    expect(rec["items"]["R1"]["present"] is False and rec["items"]["R1"]["tier"] is None, f"R1 missing: {rec['items']['R1']}")


def test_multi_model_discovery():
    ws = make_ws()
    write_rubric(ws)
    write_record(ws, "m1", "R1", tier=1)
    write_record(ws, "m2", "R2", tier=3)
    s = build_state(ws)
    expect("m1" in s["records"] and "m2" in s["records"], f"multi records: {list(s['records'])}")
    expect(s["records"]["m1"]["items"]["R1"]["tier"] == 1, "m1 tier")
    expect(s["records"]["m2"]["items"]["R2"]["tier"] == 3, "m2 tier")
    only = build_state(ws, model=["m1"])
    expect(only["models"] == ["m1"], f"model filter: {only['models']}")
    expect(list(only["records"].keys()) == ["m1"], f"filtered records: {list(only['records'])}")


def test_malformed_record_is_tolerated():
    ws = make_ws()
    write_rubric(ws)
    d = ws / "records" / "qwen-c4"
    d.mkdir(parents=True, exist_ok=True)
    (d / "R1.json").write_text("{bad")
    s = build_state(ws)
    expect("qwen-c4" in s["records"], f"records missing: {s['records']}")
    it = s["records"]["qwen-c4"]["items"]["R1"]
    expect(it["present"] is True, f"present flag: {it}")
    expect(bool(it["error"]), f"error expected: {it}")
    expect(it["tier"] is None, f"tier must be None: {it}")
    expect(s["records"]["qwen-c4"]["items"]["R2"]["present"] is False, "other items still render")


def test_official_checks_gates_report():
    ws = make_ws()
    write_rubric(ws)
    off = ws / "qwen-c4" / "official"
    (off / "artifacts").mkdir(parents=True)
    (off / "verifier").mkdir(parents=True)
    (off / "artifacts" / "check-summary.json").write_text(json.dumps(
        {"reward": 0.8, "groups": {"routes": True, "nav": False}, "failures": ["NAV:FAIL"]}, ensure_ascii=False))
    (off / "verifier" / "reward.txt").write_text("0.8\n")
    (off / "verifier" / "failure.txt").write_text("NAV:FAIL\n")
    cr = ws / "clean-rebuild"
    cr.mkdir()
    (cr / "exit-code.txt").write_text("exit_code=0\n")
    (cr / "build.log").write_text("BUILD SUCCESSFUL in 8s\n")
    (cr / "apk-sha256.txt").write_text("abc123  /path/app-debug.apk\n")
    (ws / "coverage.json").write_text(json.dumps({"matrix": {"1": {}, "2": {}}, "tie_scan_public_fixture": []}))
    (ws / "coverage-matrix.md").write_text("# cov\n")
    (ws / "gate-delivery.json").write_text(json.dumps({"passed": True, "checks": [
        {"name": "evidence", "exit": 0, "output": {"passed": True}},
        {"name": "delivery", "exit": 1, "output": {"passed": False}}], "errors": []}))
    (ws / "gate-evidence.json").write_text(json.dumps({"passed": False, "errors": ["e1"]}))
    (ws / "REPORT-20261215-demo.md").write_text("# report\n")
    s = build_state(ws)
    o = s["official"]["qwen-c4"]
    expect(o["groups"] == {"routes": True, "nav": False}, f"official groups: {o}")
    expect(o["failures"] == ["NAV:FAIL"], f"official failures: {o}")
    expect(o["reward"] == 0.8, f"official reward: {o}")
    expect(any("check-summary.json" in x for x in o["sources"]), f"official sources: {o['sources']}")
    cl = s["checks"]["clean"]
    expect(len(cl) == 1 and cl[0]["name"] == "clean-rebuild" and cl[0]["exit"] == "0" and cl[0]["sha"] == "abc123",
           f"clean checks: {cl}")
    cv = s["checks"]["coverage"]
    expect(cv["json"] is True and cv["items"] == 2 and cv["tie_scan"] == [] and cv["md"] is True, f"coverage: {cv}")
    gf = {g["file"]: g for g in s["gates"]["files"]}
    expect("gate-delivery.json" in gf and gf["gate-delivery.json"]["passed"] is True, f"gate files: {s['gates']}")
    expect([c["name"] for c in gf["gate-delivery.json"]["checks"]] == ["evidence", "delivery"], f"gate checks: {gf}")
    expect(gf["gate-delivery.json"]["checks"][1]["passed"] is False, f"delivery check should fail: {gf}")
    expect("gate-evidence.json" in gf and gf["gate-evidence.json"]["passed"] is False
           and gf["gate-evidence.json"]["errors_count"] == 1, f"gate evidence: {gf}")
    rp = s["report"]
    expect(rp["name"] == "REPORT-20261215-demo.md" and rp["url"] == "/eval-runs/REPORT-20261215-demo.md",
           f"report: {rp}")
    expect((ws / rp["path"]).is_file(), f"report path: {rp}")


def test_hard_gate_halt():
    ws = make_ws()
    write_rubric(ws)
    (ws / "records" / "qwen-c4").mkdir(parents=True)
    s = build_state(ws)
    hg = s["gates"]["hard_gate"]
    expect(hg["halt"] is False and hg["halt_items"] == [], f"no records must not halt: {hg}")
    expect(hg["by_model"]["qwen-c4"]["R1"] is None, f"missing tier must be None: {hg}")
    write_record(ws, "qwen-c4", "R1", tier=1)
    hg = build_state(ws)["gates"]["hard_gate"]
    expect(hg["halt"] is True and hg["halt_items"] == ["R1"], f"tier1 must halt: {hg}")
    write_record(ws, "qwen-c4", "R1", tier=2)
    hg = build_state(ws)["gates"]["hard_gate"]
    expect(hg["halt"] is False and hg["halt_items"] == [], f"tier2 must not halt: {hg}")


def test_stage_precedence_progress_over_plan_over_artifacts():
    ws = make_ws()
    (ws / "PLAN.md").write_text("# P\n- [x] 冻结\n- [ ] 官方全量\n- [ ] 记录\n")
    st = build_state(ws)["stages"]
    expect(st["source"] == "PLAN.md", f"PLAN source: {st}")
    expect(st["done"] == 1 and st["total"] == 3, f"PLAN counts: {st}")
    expect(st["items"][0]["status"] == "done" and st["items"][1]["status"] == "todo", f"PLAN states: {st['items']}")
    (ws / "progress.json").write_text(json.dumps(
        {"stages": [{"name": "A", "status": "active"}, {"name": "B", "status": "done"}],
         "current": "探针链 3/4", "notes": "n", "error": ""}, ensure_ascii=False))
    st = build_state(ws)["stages"]
    expect(st["source"] == "progress.json", f"progress source: {st}")
    expect(st["items"][0]["status"] == "active" and st["items"][1]["status"] == "done", f"progress states: {st['items']}")
    expect(st["current"] == "探针链 3/4" and st["notes"] == "n", f"progress current/notes: {st}")
    (ws / "progress.json").write_text("{bad")
    st = build_state(ws)["stages"]
    expect(st["source"] == "PLAN.md", f"bad progress must fallback to PLAN: {st}")
    ws2 = make_ws()
    st2 = build_state(ws2)["stages"]
    expect(st2["source"] == "artifacts" and st2["total"] == 8, f"fallback milestones: {st2}")


def test_activity_recent_files_and_ps():
    ws = make_ws()
    (ws / "workspace" / "app" / "build").mkdir(parents=True)
    (ws / "workspace" / "app" / "build" / "big.bin").write_bytes(b"x")
    (ws / "__pycache__").mkdir()
    (ws / "__pycache__" / "x.pyc").write_bytes(b"x")
    (ws / "a.log").write_text("line1\nline2\n")
    png = ws / "qwen-c4" / "probes" / "p.png"
    png.parent.mkdir(parents=True)
    png.write_bytes(b"PNGDATA")
    ps_text = (f"111 00:12 python3 probe_run.py --model qwen-c4\n"
               f"222 00:01 python3 {ws}/probe.py\n"
               f"333 00:02 python3 /x/progress_view.py\n")
    from progress_view import discover_activity
    act = discover_activity(ws, ps_text=ps_text)
    pids = [r["pid"] for r in act["running"]]
    expect("111" in pids and "222" in pids and "333" not in pids, f"ps filter: {act['running']}")
    paths = [f["path"] for f in act["recent_files"]]
    expect(not any(x.startswith("workspace/") or x.startswith("__pycache__/") for x in paths),
           f"pruned dirs leaked: {paths}")
    pngs = [f for f in act["recent_files"] if f["path"] == "qwen-c4/probes/p.png"]
    expect(bool(pngs) and pngs[0]["url"] == "/eval-runs/qwen-c4/probes/p.png", f"recent png: {act['recent_files']}")
    expect(act["log_tail"]["path"] == "a.log", f"log tail: {act['log_tail']}")


def test_alerts_exit_traceback_zero_and_explicit():
    ws = make_ws()
    write_rubric(ws)
    (ws / "chain2.log").write_text("CHAIN1_EXIT=0\nCHAIN2_EXIT=1\n")
    (ws / "chain3.log").write_text("Traceback (most recent call last)\n  File x\nValueError: boom\n")
    (ws / "progress.json").write_text(json.dumps({"error": "脚本链中断"}, ensure_ascii=False))
    alerts = build_state(ws)["alerts"]
    kinds = [a["kind"] for a in alerts]
    expect("exit" in kinds, f"exit alert missing: {alerts}")
    ex = [a for a in alerts if a["kind"] == "exit"][0]
    expect(ex["severity"] == "error" and "CHAIN2_EXIT=1" in ex["message"], f"exit alert detail: {ex}")
    expect("traceback" in kinds, f"traceback alert missing: {alerts}")
    expect("explicit" in kinds, f"explicit alert missing: {alerts}")
    expl = [a for a in alerts if a["kind"] == "explicit"][0]
    expect("脚本链中断" in expl["message"], f"explicit message: {expl}")
    ws2 = make_ws()
    write_rubric(ws2)
    (ws2 / "ok.log").write_text("CHAIN1_EXIT=0\nALL_DONE\n")
    kinds2 = [a["kind"] for a in build_state(ws2)["alerts"]]
    expect("exit" not in kinds2 and "traceback" not in kinds2, f"zero exit must not alert: {kinds2}")


def test_alert_stall():
    ws = make_ws()
    write_rubric(ws)
    log = ws / "a.log"
    log.write_text("working...\n")
    now = time.time()
    old = now - 300
    os.utime(log, (old, old))
    ps_text = f"456 00:12 python3 {ws}/probe.py\n"
    s = build_state(ws, ps_text=ps_text, stall_sec=120)
    stalls = [a for a in s["alerts"] if a["kind"] == "stall"]
    expect(len(stalls) == 1 and stalls[0]["severity"] == "warn", f"stall alert missing: {s['alerts']}")
    os.utime(log, (now, now))
    s2 = build_state(ws, ps_text=ps_text, stall_sec=120)
    expect(not [a for a in s2["alerts"] if a["kind"] == "stall"], f"fresh log must not stall: {s2['alerts']}")


def test_attempt_alert():
    ws = make_ws()
    write_rubric(ws)
    log = ws / "preflight/attempts.jsonl"
    log.parent.mkdir(exist_ok=True)
    rows = []
    for i in range(3):
        rows.extend([dict(key="smoke/P04", stage="smoke", event="start", remaining=600, at=time.time()),
                     dict(key="smoke/P04", stage="smoke", event="end", ok=False, at=time.time())])
    log.write_text("".join(json.dumps(row)+"\n" for row in rows))
    alerts = [a for a in build_state(ws, ps_text="")["alerts"] if a["kind"] == "preflight"]
    expect(len(alerts) == 1 and alerts[0]["severity"] == "error" and "连败 3" in alerts[0]["message"], str(alerts))
    log.write_text("{")
    expect(any("台账异常" in a["message"] for a in build_state(ws, ps_text="")["alerts"]), "broken ledger")


def test_alert_faststop():
    ws = make_ws()
    write_rubric(ws)
    marker = ws / "CHAIN-ABORT.json"
    marker.write_text(json.dumps({"chain": "chain2", "script": "probe_p08.py",
                                  "reason": "consecutive-failed-taps", "exit": 42}, ensure_ascii=False))
    alerts = [a for a in build_state(ws, ps_text="")["alerts"] if a["kind"] == "faststop"]
    expect(len(alerts) == 1, f"faststop alert missing: {alerts}")
    expect(alerts[0]["severity"] == "error" and "consecutive-failed-taps" in alerts[0]["message"],
           f"faststop detail: {alerts[0]}")
    expect(alerts[0]["file"] == "CHAIN-ABORT.json", f"faststop file: {alerts[0]}")
    pa = ws / "probes" / "P08" / "ABORT.json"
    pa.parent.mkdir(parents=True, exist_ok=True)
    pa.write_text(json.dumps({"reason": "probe-budget-exceeded"}))
    alerts2 = [a for a in build_state(ws, ps_text="")["alerts"] if a["kind"] == "faststop"]
    expect(len(alerts2) == 2, f"probe ABORT.json alert missing: {alerts2}")
    marker.unlink(); pa.unlink()
    alerts3 = [a for a in build_state(ws, ps_text="")["alerts"] if a["kind"] == "faststop"]
    expect(alerts3 == [], f"faststop alert must clear: {alerts3}")


def test_log_tail_binary_safe():
    ws = make_ws()
    write_rubric(ws)
    (ws / "bin.log").write_bytes(b"\xff\xfeTraceback (most recent call last)\n")
    s = build_state(ws)
    lt = s["activity"]["log_tail"]
    expect(lt is not None and all(isinstance(x, str) for x in lt["lines"]), f"binary log tail: {lt}")


def test_alert_official_failure_and_gate_failed():
    ws = make_ws()
    write_rubric(ws)
    off = ws / "qwen-c4" / "official" / "artifacts"
    off.mkdir(parents=True)
    (off / "check-summary.json").write_text(json.dumps({"groups": {"nav": False}, "failures": ["NAV:FAIL"]}))
    (ws / "gate-evidence.json").write_text(json.dumps({"passed": False, "errors": ["e1"]}))
    alerts = build_state(ws)["alerts"]
    kinds = {a["kind"]: a for a in alerts}
    expect("official" in kinds and kinds["official"]["severity"] == "warn", f"official alert: {alerts}")
    expect("gate" in kinds and kinds["gate"]["severity"] == "error", f"gate alert: {alerts}")


def _write_derived_fixture(ws):
    write_rubric(ws)
    (ws / "env-check").mkdir(parents=True)
    (ws / "env-check" / "a.json").write_text("{}")
    (ws / "records" / "qwen-c4").mkdir(parents=True)
    off = ws / "qwen-c4" / "verifier"
    off.mkdir(parents=True)
    (off / "reward.txt").write_text("0.65\n")
    (off / "failure.txt").write_text("CHECK_FAILED_S2_I1_I3\n")
    pre = ws / "preflight"
    pre.mkdir(parents=True)
    (pre / "channel-contract.json").write_text(json.dumps({"passed": True}))
    plan_items = {
        "R1": {"probes": ["P01", "clean-rebuild"],
               "evidence": [{"kind": "json", "path": "probes/P01-x/R1-a.json"}]},
        "R2": {"probes": ["P01"], "evidence": []},
        "R3": {"probes": ["P02", "P03"], "evidence": []},
    }
    (ws / "plan.json").write_text(json.dumps({"model": "qwen-c4", "items": plan_items,
        "planned_repeats": [{"kind": "clean-rebuild", "dir": "clean-rebuild"}]}))
    manifest = {"model": "qwen-c4", "items": plan_items,
                "planned_repeats": [{"kind": "clean-rebuild", "dir": "clean-rebuild"}],
                "smoke": {"passed": True}, "rehearsal": {"evidence": True, "binder": True},
                "frozen_at": "2026-12-15T16:35:28", "full_chain_started_at": "2026-12-15T16:35:51"}
    (ws / "preflight-manifest.json").write_text(json.dumps(manifest))
    rows = [
        {"stage": "full", "chain": "P01", "start": "2026-12-15T16:36:00", "end": "2026-12-15T16:40:00", "exit": 0},
        {"stage": "full", "chain": "P02", "start": "2026-12-15T16:40:00", "end": "2026-12-15T16:50:00", "exit": 0},
    ]
    (ws / "runs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n{broken\n")
    (ws / "PLAN.md").write_text("- [x] 开工冻结\n- [ ] 证据服务 8797 起＋progress_view 起\n- [ ] 记忆同步＋VERIFY\n")
    (ws / "progress-view.log").write_text("log\n")


def test_pipeline_derived_basic():
    ws = make_ws()
    _write_derived_fixture(ws)
    ps = ("  1 00:25 python3 runner_ns.py run-full --chain P03 --dir probes -- python3 ../probe_p03.py\n"
          "  2 00:25 python3 ../probe_p03.py\n")
    s = build_state(ws, ps_text=ps)
    p = s["pipeline"]
    expect(p["source"] == "derived", f"source: {p}")
    keys = [it["key"] for it in p["items"]]
    expect(keys == ["freeze", "env", "official", "channel", "smoke", "plan-freeze", "start-gate",
                    "full-chain", "planned", "records", "report", "gates", "delivery"], f"keys: {keys}")
    by = {it["key"]: it for it in p["items"]}
    expect(by["official"]["status"] == "done" and "3 项未过" in by["official"]["detail"], f"official: {by['official']}")
    expect(by["full-chain"]["status"] == "active" and "2/3 完成" in by["full-chain"]["detail"]
           and "P03" in by["full-chain"]["detail"], f"full-chain: {by['full-chain']}")
    expect(p["chain"]["total"] == 3 and p["chain"]["completed"] == 2 and p["chain"]["failed"] == 0, f"chain: {p['chain']}")
    expect(p["chain"]["running"]["chain"] == "P03" and p["chain"]["running"]["elapsed"] == "0:25", f"running: {p['chain']}")
    expect(p["chain"]["avg_chain_sec"] == 420 and p["chain"]["eta_sec"] == 420, f"eta: {p['chain']}")
    expect(p["current_stage"]["key"] == "full-chain", f"current: {p['current_stage']}")
    expect(by["planned"]["status"] == "todo" and "clean-rebuild —" in by["planned"]["detail"], f"planned: {by['planned']}")
    expect(p["plan"]["present"] and p["plan"]["done"] == 1 and p["plan"]["total"] == 3, f"plan: {p['plan']}")
    expect(p["plan"]["unchecked_satisfied"] == ["证据服务 8797 起＋progress_view 起"], f"plan sat: {p['plan']}")
    expect(s["stages"]["source"] == "PLAN.md", "legacy stages field must stay unchanged")


def test_pipeline_legacy_and_unknown_total_and_blocked():
    ws = make_ws()
    write_rubric(ws)
    p = build_state(ws)["pipeline"]
    expect(p["source"] == "legacy" and p["items"] == [] and p["chain"] is None, f"legacy: {p}")
    ws2 = make_ws()
    write_rubric(ws2)
    (ws2 / "runs.jsonl").write_text(json.dumps({"stage": "full", "chain": "P01", "start": "2026-12-15T16:00:00",
                                               "end": "2026-12-15T16:01:00", "exit": 1}) + "\n")
    p2 = build_state(ws2, ps_text="")["pipeline"]
    expect(p2["source"] == "derived", f"runs-only derived: {p2}")
    by2 = {it["key"]: it for it in p2["items"]}
    expect("planned" not in by2, f"planned row must be omitted: {by2.keys()}")
    expect(p2["chain"]["total"] is None and p2["chain"]["eta_sec"] is None, f"unknown total: {p2['chain']}")
    expect(by2["full-chain"]["status"] == "blocked", f"failed chain blocked: {by2['full-chain']}")
    expect(p2["current_stage"]["key"] == "full-chain", f"blocked current stage: {p2['current_stage']}")
    with open(ws2 / "runs.jsonl", "a") as fh:
        fh.write(json.dumps({"stage": "full", "chain": "P01", "start": "2026-12-15T16:02:00",
                             "end": "2026-12-15T16:03:00", "exit": 0}) + "\n")
    by3 = {it["key"]: it for it in build_state(ws2, ps_text="")["pipeline"]["items"]}
    expect(by3["full-chain"]["status"] != "blocked", f"retry success clears blocked: {by3['full-chain']}")


def test_named_steps_and_concurrent_workspaces():
    ws = make_ws()
    (ws/"chain.json").write_text(json.dumps({"steps":[{"name":x} for x in ["P00","P01","M1","P99"]]}))
    rows = [dict(stage="full",step=s,chain=g,exit=c,start="2026-12-16T10:00:00",end="2026-12-16T10:01:00")
            for s,g,c in [("P99","old",0),("P00","new",0),("P01","new",0)]]
    def save():
        (ws/"runs.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))
    save()
    ps = (f"20 1 05:00 python3 run.py --root {ws}-review\n"
          "21 20 00:20 python3 probe_p02.py\n"
          f"10 1 05:00 python3 runner.py --eval-root {ws}\n"
          "11 10 00:40 python3 probe_m1.py\n")
    state = build_state(ws,ps_text=ps)
    c = state["pipeline"]["chain"]
    expect((c["completed"],c["total"],c["running"]["chain"]) == (2,4,"M1"),str(c))
    expect({r["pid"] for r in state["activity"]["running"]} == {"10","11"},"sibling process leak")
    rows.append(dict(stage="full",step="M1",chain="new",exit=42))
    save()
    c = build_state(ws,ps_text="")["pipeline"]["chain"]
    expect(c["failed"]==1 and c["completed"]==2 and c["eta_sec"] is None,str(c))


def test_item_probe_states_and_summary():
    ws = make_ws()
    write_rubric(ws)
    (ws / "records" / "qwen-c4").mkdir(parents=True)
    (ws / "plan.json").write_text(json.dumps({"model": "qwen-c4", "items": {
        "R1": {"probes": ["P01", "clean-rebuild"],
               "evidence": [{"kind": "json", "path": "probes/P01-delivery/R1-a.json"}, {"kind": "log", "path": "missing/b.log"}]},
        "R2": {"probes": ["P01"], "evidence": []},
        "R3": {"probes": ["P02"], "evidence": []},
    }}))
    d1 = ws / "probes" / "P01-delivery"
    d1.mkdir(parents=True)
    (d1 / "R1-a.json").write_text("{}")
    (d1 / "results.json").write_text(json.dumps({
        "R1": {"tier2_ok": True, "tier3_ok": False, "note": "n1"},
        "R2": {"tier2_ok": True, "tier3_ok": None},
    }))
    (ws / "runs.jsonl").write_text(json.dumps({"stage": "full", "chain": "P01", "start": "2026-12-15T16:00:00",
                                               "end": "2026-12-15T16:01:00", "exit": 0}) + "\n")
    s = build_state(ws, ps_text=" 9 00:10 python3 ../probe_p02.py\n")
    ip = s["items_progress"]["qwen-c4"]
    expect(ip["counts"] == {"pending": 0, "probing": 1, "partial": 1, "probe_ready": 1, "judged": 0}, f"counts: {ip}")
    expect(ip["has_probe_result"] == 2 and ip["partial_count"] == 1 and ip["plan_mapped"] is True, f"ip: {ip}")
    r1 = s["records"]["qwen-c4"]["items"]["R1"]
    expect(r1["probe_state"] == "partial" and r1["probe_done"] == 1 and r1["probe_total"] == 2, f"R1 state: {r1}")
    expect(r1["probes"][0]["status"] == "done" and r1["probes"][0]["summary"]["tier2_ok"] is True
           and r1["probes"][0]["summary"]["tier3_ok"] is False and r1["probes"][0]["summary"]["note"] == "n1", f"probe0: {r1['probes'][0]}")
    expect(r1["probes"][0]["result_url"] == "/eval-runs/probes/P01-delivery/results.json", f"url: {r1['probes'][0]}")
    expect(r1["probes"][1]["status"] == "pending" and r1["probes"][1]["summary"]["tier2_ok"] is None, f"probe1: {r1['probes'][1]}")
    expect(r1["planned_evidence"][0]["exists"] is True and r1["planned_evidence"][1]["exists"] is False, f"ev: {r1['planned_evidence']}")
    expect(s["records"]["qwen-c4"]["items"]["R2"]["probe_state"] == "probe_ready", "R2 all probes done => probe_ready")
    expect(s["records"]["qwen-c4"]["items"]["R3"]["probe_state"] == "probing", f"R3: {s['records']['qwen-c4']['items']['R3']}")
    write_record(ws, "qwen-c4", "R2", tier=2)
    s2 = build_state(ws, ps_text="")
    expect(s2["records"]["qwen-c4"]["items"]["R2"]["probe_state"] == "judged", "record present => judged")
    expect(s2["items_progress"]["qwen-c4"]["counts"]["judged"] == 1, "judged count")


def test_item_progress_other_model_and_bad_json():
    ws = make_ws()
    write_rubric(ws)
    (ws / "records" / "qwen-c4").mkdir(parents=True)
    (ws / "plan.json").write_text(json.dumps({"model": "qwen-c4", "items": {"R1": {"probes": ["P01"]}}}))
    write_record(ws, "glm-c4", "R1", tier=1)
    (ws / "probes" / "P01-x").mkdir(parents=True)
    (ws / "probes" / "P01-x" / "results.json").write_text("{bad")
    s = build_state(ws, ps_text="")
    ip = s["items_progress"]
    expect(ip["qwen-c4"]["plan_mapped"] is True and ip["glm-c4"]["plan_mapped"] is False, f"plan_mapped: {ip}")
    expect(ip["glm-c4"]["counts"]["judged"] == 1 and ip["glm-c4"]["has_probe_result"] == 0, f"glm counts: {ip['glm-c4']}")
    r = s["records"]["glm-c4"]["items"]["R1"]
    expect(r["probe_state"] == "judged" and r["probes"] == [] and r["probe_total"] == 0, f"other model item: {r}")
    expect(s["records"]["qwen-c4"]["items"]["R1"]["probe_state"] == "pending", "bad results json => pending, no crash")


def test_runs_failure_alerts_dedupe_and_clear():
    ws = make_ws()
    write_rubric(ws)
    rows = [
        {"stage": "full", "chain": "P01", "start": "2026-12-15T16:00:00", "end": "2026-12-15T16:01:00", "exit": 1},
        {"stage": "planned", "purpose": "planned:clean-rebuild", "dir": "clean-rebuild", "start": "2026-12-15T16:01:00", "end": "2026-12-15T16:02:00", "exit": 2},
        {"stage": "planned", "purpose": "planned:clean-rebuild", "dir": "clean-rebuild", "start": "2026-12-15T16:03:00", "end": "2026-12-15T16:04:00", "exit": 2},
    ]
    (ws / "runs.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    alerts = [a for a in build_state(ws, ps_text="")["alerts"] if a["kind"] == "exit"]
    expect(len(alerts) == 2, f"one per chain/kind: {alerts}")
    expect(all(a["severity"] == "error" and a["file"] == "runs.jsonl" for a in alerts), f"sev/file: {alerts}")
    expect(any("P01" in a["message"] and "exit=1" in a["message"] for a in alerts), f"P01 msg: {alerts}")
    expect(any("clean-rebuild" in a["message"] and "exit=2" in a["message"] for a in alerts), f"planned msg: {alerts}")
    with open(ws / "runs.jsonl", "a") as fh:
        fh.write(json.dumps({"stage": "full", "chain": "P01", "start": "2026-12-15T16:05:00", "end": "2026-12-15T16:06:00", "exit": 0}) + "\n")
        fh.write(json.dumps({"stage": "planned", "purpose": "planned:clean-rebuild", "dir": "clean-rebuild", "start": "2026-12-15T16:06:00", "end": "2026-12-15T16:07:00", "exit": 0}) + "\n")
    alerts2 = [a for a in build_state(ws, ps_text="")["alerts"] if a["kind"] == "exit"]
    expect(alerts2 == [], f"later success clears alerts: {alerts2}")


def test_html_glance_pipeline_and_title():
    import progress_view as pv
    html = pv.HTML_TEMPLATE
    for i in ["glance", "glance-current", "glance-chain", "glance-bars", "glance-eta", "plan-aux"]:
        expect(f'id="{i}"' in html, f"missing id={i}")
    for fn in ["function renderGlance", "function progressTitle", "unchecked_satisfied", "已出探针结果", "预计剩余"]:
        expect(fn in html, f"missing {fn!r}")
    expect('id="summary"' in html and 'id="stages"' in html, "legacy ids must stay")


def test_html_filters_and_probe_detail():
    import progress_view as pv
    html = pv.HTML_TEMPLATE
    for token in ['id="filters"', "function renderFilters", "S.filter", "probe_state", "tier2_ok",
                  "tier3_ok", "planned_evidence", "部分结果", "待判档"]:
        expect(token in html, f"missing {token!r}")


def test_plan_evidence_service_from_raw_ps():
    ws = make_ws()
    _write_derived_fixture(ws)
    (ws / "progress-view.log").unlink()
    ps = f" 77 00:05 python3 /x/progress_view.py --workspace {ws} --port 8897 --no-open\n"
    p = build_state(ws, ps_text=ps)["pipeline"]
    expect(p["plan"]["unchecked_satisfied"] == ["证据服务 8797 起＋progress_view 起"],
           f"raw ps evidence-service detection: {p['plan']}")


def test_plan_aux_items_with_progress_json():
    import progress_view as pv
    ws = make_ws()
    _write_derived_fixture(ws)
    (ws / "progress.json").write_text(json.dumps({"stages": [{"name": "进展X", "status": "done"}]}))
    p = build_state(ws, ps_text="")["pipeline"]
    names = [x["name"] for x in p["plan"].get("items", [])]
    expect(names == ["开工冻结", "证据服务 8797 起＋progress_view 起", "记忆同步＋VERIFY"], f"plan items: {p['plan']}")
    expect("arr(pl.items)" in pv.HTML_TEMPLATE, "PLAN aux must render pipeline.plan.items, not d.stages.items")


def test_html_official_warn_styling():
    import progress_view as pv
    html = pv.HTML_TEMPLATE
    expect("function officialStatCls" in html, "official summary needs warn-aware class helper")
    expect('ok ? "t-good" : "t-mid"' in html, "official failed groups must be amber, not red t-bad")


def _req(port, method, path, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request(method, path, headers=headers or {})
    resp = conn.getresponse()
    body = resp.read()
    status = resp.status
    hdrs = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return status, hdrs, body


def _start_srv(ws, **kw):
    srv, url = create_server(ws, port=0, **kw)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, urlparse(url).port


def test_http_routes_range_traversal_methods():
    ws = make_ws()
    write_rubric(ws)
    probes = ws / "qwen-c4" / "probes"
    probes.mkdir(parents=True)
    (probes / "a.png").write_bytes(b"PNGDATA")
    (probes / "v.mp4").write_bytes(b"0123456789abcdef")
    (ws.parent / "secret.txt").write_bytes(b"TOPSECRET")
    srv, port = _start_srv(ws)
    try:
        st, hdrs, body = _req(port, "GET", "/")
        expect(st == 200 and "text/html" in hdrs.get("content-type", ""), f"GET /: {st} {hdrs}")
        st, hdrs, body = _req(port, "GET", "/api/state")
        expect(st == 200 and "application/json" in hdrs.get("content-type", ""), f"GET state: {st} {hdrs}")
        expect(json.loads(body.decode("utf-8"))["read_only"] is True, "state read_only")
        st, hdrs, body = _req(port, "GET", "/eval-runs/qwen-c4/probes/a.png")
        expect(st == 200 and body == b"PNGDATA", f"static png: {st} {body!r}")
        st, hdrs, body = _req(port, "GET", "/eval-runs/qwen-c4/probes/v.mp4", {"Range": "bytes=4-7"})
        expect(st == 206 and body == b"4567", f"range body: {st} {body!r}")
        expect(hdrs.get("content-range") == "bytes 4-7/16", f"content-range: {hdrs}")
        expect(hdrs.get("accept-ranges") == "bytes", f"accept-ranges: {hdrs}")
        for bad in ("/eval-runs/../secret.txt", "/eval-runs/%2e%2e/secret.txt"):
            st, hdrs, body = _req(port, "GET", bad)
            expect(st in (403, 404) and b"TOPSECRET" not in body, f"traversal allowed: {bad} -> {st}")
        st, hdrs, body = _req(port, "POST", "/api/state")
        expect(st == 405, f"POST must be 405: {st}")
    finally:
        srv.shutdown()
        srv.server_close()


def test_read_only_no_workspace_writes():
    ws = make_ws()
    write_rubric(ws)
    (ws / "qwen-c4" / "probes").mkdir(parents=True)
    (ws / "qwen-c4" / "probes" / "a.png").write_bytes(b"PNGDATA")

    def snap(root):
        out = {}
        for p in sorted(root.rglob("*")):
            if p.is_file():
                st = p.stat()
                out[str(p.relative_to(root))] = (st.st_mtime_ns, st.st_size)
        return out

    before = snap(ws.parent)
    srv, port = _start_srv(ws)
    try:
        _req(port, "GET", "/")
        _req(port, "GET", "/api/state")
        _req(port, "GET", "/eval-runs/qwen-c4/probes/a.png")
        _req(port, "GET", "/eval-runs/qwen-c4/probes/a.png", {"Range": "bytes=0-2"})
    finally:
        srv.shutdown()
        srv.server_close()
    after = snap(ws.parent)
    expect(before == after, f"workspace changed: {set(after) ^ set(before)}")


def test_cli_dump_state():
    ws = make_ws()
    write_rubric(ws)
    before = sorted(str(p) for p in ws.rglob("*"))
    p = subprocess.run([sys.executable, "progress_view.py", "--workspace", str(ws), "--dump-state"],
                       cwd=str(S), capture_output=True, text=True, timeout=30)
    expect(p.returncode == 0, f"dump-state rc={p.returncode} stderr={p.stderr[-300:]}")
    data = json.loads(p.stdout)
    expect(data["read_only"] is True, "dump-state read_only")
    expect(sorted(str(x) for x in ws.rglob("*")) == before, "dump-state must not write workspace")


def test_top_level_non_model_dir_excluded():
    ws = make_ws()
    write_rubric(ws)
    (ws / "qwen-c4" / "official").mkdir(parents=True)
    (ws / "design-png").mkdir()
    (ws / "design-png" / "D-01.png").write_bytes(b"PNG")
    s = build_state(ws)
    expect(s["models"] == ["qwen-c4"], f"non-model top-level dir leaked into models: {s['models']}")


def test_report_plain_filename_supported():
    ws = make_ws()
    write_rubric(ws)
    (ws / "REPORT.md").write_text("# report\n")
    rp = build_state(ws)["report"]
    expect(rp["name"] == "REPORT.md", f"plain REPORT.md should be found: {rp}")


def test_html_contains_required_sections():
    import progress_view as pv
    html = pv.HTML_TEMPLATE
    for i in ["alerts", "stages", "summary", "hardgate", "model-tabs", "grid", "detail",
              "official", "gates", "checks", "log-tail", "recent-files", "last-updated",
              "pause-btn", "readonly-badge"]:
        expect(f'id="{i}"' in html, f"missing id={i}")
    for token in ["fetch('/api/state'", "2000", "document.title", "⚠"]:
        expect(token in html, f"missing token {token!r}")
    expect("<script src" not in html and 'rel="stylesheet" href="http' not in html and "https://" not in html,
           "external assets/links not allowed")
    ws = make_ws()
    write_rubric(ws)
    srv, port = _start_srv(ws)
    try:
        st, hdrs, body = _req(port, "GET", "/")
        expect(st == 200 and body.decode("utf-8") == html, "served page must equal HTML_TEMPLATE")
    finally:
        srv.shutdown()
        srv.server_close()


def test_record_field_types_tolerated():
    ws = make_ws()
    write_rubric(ws)
    d = ws / "records" / "qwen-c4"
    d.mkdir(parents=True)
    rec = {
        "verdict": {"tier": 2, "reason_human": 123, "pointer": None},
        "rubric_flags": "ambiguous-anchor",
        "untested": "yes",
        "artifacts": 7,
    }
    (d / "R2.json").write_text(json.dumps(rec, ensure_ascii=False))
    rec3 = {"verdict": {"tier": 3, "reason_human": "ok", "pointer": "R3"},
            "rubric_flags": 123, "untested": 7,
            "artifacts": [{"kind": "png", "path": None, "step": 1}]}
    (d / "R3.json").write_text(json.dumps(rec3, ensure_ascii=False))
    s = build_state(ws)
    items = s["records"]["qwen-c4"]["items"]
    it2 = items["R2"]
    expect(it2["flags"] == ["ambiguous-anchor"], f"flags normalize: {it2['flags']}")
    expect(it2["untested"] == ["yes"], f"untested normalize: {it2['untested']}")
    expect(it2["artifacts"] == [], f"bad artifacts type should be empty: {it2['artifacts']}")
    expect(bool(it2["error"]), f"bad artifacts type should record error: {it2}")
    expect(isinstance(it2["reason_human"], str), f"reason_human must be str: {it2['reason_human']!r}")
    it3 = items["R3"]
    expect(it3["flags"] == ["123"], f"int flags normalize: {it3['flags']}")
    expect(it3["untested"] == ["7"], f"int untested normalize: {it3['untested']}")
    sm = s["records"]["qwen-c4"]["summary"]
    expect(all(isinstance(f, str) for f in sm["flags"]) and "ambiguous-anchor" in sm["flags"],
           f"summary flags: {sm['flags']}")


def test_state_endpoint_fallback_on_internal_error():
    import progress_view as pv
    ws = make_ws()
    write_rubric(ws)
    srv, port = _start_srv(ws)
    orig = pv.build_state
    try:
        def boom(*_a, **_k):
            raise RuntimeError("boom-internal")
        pv.build_state = boom
        st, hdrs, body = _req(port, "GET", "/api/state")
        expect(st == 200, f"fallback status: {st}")
        data = json.loads(body.decode("utf-8"))
        kinds = [a.get("kind") for a in data.get("alerts", [])]
        expect("internal" in kinds, f"internal alert missing: {data.get('alerts')}")
        expect("boom-internal" in json.dumps(data, ensure_ascii=False), "internal detail missing")
    finally:
        pv.build_state = orig
        srv.shutdown()
        srv.server_close()


def test_malformed_progress_and_summary_show_error():
    ws = make_ws()
    write_rubric(ws)
    (ws / "progress.json").write_text("{bad")
    off = ws / "qwen-c4" / "official" / "artifacts"
    off.mkdir(parents=True)
    (off / "check-summary.json").write_text("{bad")
    s = build_state(ws)
    expect(bool(s["stages"].get("error")), f"stages error expected: {s['stages']}")
    expect(s["stages"]["source"] == "artifacts", f"bad progress must fallback: {s['stages']['source']}")
    kinds = [a["kind"] for a in s["alerts"]]
    expect("explicit" in kinds, f"progress parse error alert missing: {s['alerts']}")
    o = s["official"]["qwen-c4"]
    expect(bool(o.get("error")), f"official error expected: {o}")
    expect(any("check-summary.json" in x for x in o["sources"]), f"sources should list broken file: {o['sources']}")
    official_stage = [it for it in s["stages"]["items"] if it["name"] == "官方全量"]
    expect(not official_stage or official_stage[0]["status"] == "todo", f"broken summary must not count done: {official_stage}")


def test_html_detail_preservation_and_error_guard():
    import progress_view as pv
    html = pv.HTML_TEMPLATE
    for token in ["lastDetailSig", "Array.isArray", 'querySelectorAll("video")', "区块渲染异常"]:
        expect(token in html, f"missing detail/guard token {token!r}")


def test_main_serves_pid_and_terminates():
    ws = make_ws()
    write_rubric(ws)
    before = sorted(str(p) for p in ws.rglob("*"))
    logdir = Path(tempfile.mkdtemp(prefix="pv-cli-"))
    _TMP_DIRS.append(logdir)
    log = logdir / "serve.log"
    with open(log, "w+") as fh:
        proc = subprocess.Popen(
            [sys.executable, "progress_view.py", "--workspace", str(ws), "--no-open", "--port", "0"],
            cwd=str(S), stdout=fh, stderr=subprocess.STDOUT, text=True)
        url = None
        try:
            for _ in range(150):
                m = re.search(r"PROGRESS_VIEW_URL=(\S+)", log.read_text())
                if m:
                    url = m.group(1)
                    break
                if proc.poll() is not None:
                    break
                time.sleep(0.1)
            expect(url is not None, f"server did not print URL; log={log.read_text()[-400:]}")
            port = urlparse(url).port
            pidfile = Path(tempfile.gettempdir()) / f"progress-view-{port}.pid"
            for _ in range(20):
                if pidfile.exists():
                    break
                time.sleep(0.1)
            expect(pidfile.exists() and pidfile.read_text().strip() == str(proc.pid),
                   f"pid file must hold server pid: {pidfile}")
            expect(not str(pidfile).startswith(str(ws)), "pid file must be outside workspace")
            st, hdrs, body = _req(port, "GET", "/api/state")
            expect(st == 200, f"lifecycle state status: {st}")
            expect(sorted(str(p) for p in ws.rglob("*")) == before, "serving must not write workspace")
            proc.terminate()
            proc.wait(timeout=10)
            for _ in range(20):
                if not pidfile.exists():
                    break
                time.sleep(0.1)
            expect(not pidfile.exists(), f"pid file not removed after SIGTERM: {pidfile}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def main():
    tests = [
        test_empty_workspace_state,
        test_rubric_discovery_skips_draft_and_models,
        test_malformed_rubric_is_tolerated,
        test_halfway_fixture_records_and_artifacts,
        test_multi_model_discovery,
        test_malformed_record_is_tolerated,
        test_official_checks_gates_report,
        test_hard_gate_halt,
        test_stage_precedence_progress_over_plan_over_artifacts,
        test_activity_recent_files_and_ps,
        test_alerts_exit_traceback_zero_and_explicit,
        test_alert_stall,
        test_attempt_alert,
        test_alert_faststop,
        test_log_tail_binary_safe,
        test_alert_official_failure_and_gate_failed,
        test_http_routes_range_traversal_methods,
        test_read_only_no_workspace_writes,
        test_cli_dump_state,
        test_report_plain_filename_supported,
        test_top_level_non_model_dir_excluded,
        test_html_contains_required_sections,
        test_record_field_types_tolerated,
        test_state_endpoint_fallback_on_internal_error,
        test_malformed_progress_and_summary_show_error,
        test_html_detail_preservation_and_error_guard,
        test_main_serves_pid_and_terminates,
        test_pipeline_derived_basic,
        test_pipeline_legacy_and_unknown_total_and_blocked,
        test_named_steps_and_concurrent_workspaces,
        test_item_probe_states_and_summary,
        test_item_progress_other_model_and_bad_json,
        test_runs_failure_alerts_dedupe_and_clear,
        test_html_glance_pipeline_and_title,
        test_html_filters_and_probe_detail,
        test_plan_evidence_service_from_raw_ps,
        test_plan_aux_items_with_progress_json,
        test_html_official_warn_styling,
    ]
    try:
        for t in tests:
            t()
            print("PASS", t.__name__)
        print(f"ALL_PASS {len(tests)}/{len(tests)}")
    finally:
        for d in _TMP_DIRS:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    main()
