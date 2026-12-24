#!/usr/bin/env python3
"""Canonical rubric IDs and dict/list fail-closed regressions."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

S = Path(__file__).resolve().parent
sys.path.insert(0, str(S))
from rubric_ids import canonical_id, index_rubrics


def expect(cond, message):
    if not cond:
        raise AssertionError(message)


def make_evidence_fixture(root, rubric, item="R1"):
    root = Path(root)
    (root / "records" / "m").mkdir(parents=True)
    (root / "artifacts").mkdir()
    (root / "artifacts" / "x.png").write_bytes(b"png")
    (root / "rub.json").write_text(json.dumps(rubric))
    rec = {
        "claim_id": item, "model": "m", "depth_class": "shallow",
        "rounds_source": "manual",
        "steps": [{"op": "启动", "rounds": 1, "target": "首屏", "readout_human": "首屏渲染"}],
        "negative": [], "ineffective_diagnosis": [],
        "artifacts": [{"kind": "png", "path": str(root / "artifacts" / "x.png"), "step": 1}],
        "verdict": {"tier": 1, "reason_human": "首屏可启动。硬门槛明确。判为缺陷。所以 1 档。复核见 R1", "pointer": "R1"},
        "rubric_flags": [],
    }
    rec["verdict"]["reason_human"] = rec["verdict"]["reason_human"].replace("R1", item)
    rec["verdict"]["pointer"] = item
    (root / "records" / "m" / f"{item}.json").write_text(json.dumps(rec))
    (root / "report.md").write_text(
        "## 逐项分数与证据\n| 编号 | 维度 | 权重 | m | 证据 | 理由 |\n| --- | --- | --- | --- | --- | --- |\n"
        f"| {item} | 硬门槛 | 等权 | 1 | 首屏证据 | 首屏可启动。硬门槛明确。判为缺陷。所以 1 档。复核见 {item} |\n"
        "## 仲裁与待拍板\n")


def run_evidence(root, extra=()):
    p = subprocess.run([
        sys.executable, str(S / "check_evidence_mobile.py"), str(Path(root) / "report.md"),
        "--records", str(Path(root) / "records"), "--models", "m", "--task-root", str(root),
        "--rubric", str(Path(root) / "rub.json"), "--allow-unfrozen", *extra,
    ], capture_output=True, text=True)
    expect(p.stdout.strip(), "evidence stdout missing; stderr=" + p.stderr[-300:])
    return p.returncode, json.loads(p.stdout)


def main():
    for raw in (1, "1", "R1", "R-1"):
        expect(canonical_id(raw) == "R1", f"canonical_id({raw!r}) != R1")
    expect(canonical_id("SEM-2") == "SEM2", "prefix normalization broke")
    expect(canonical_id("custom") == "custom", "unknown identifier mangled")

    base = {"type": "hard-gate", "action": "硬门槛 可启动首屏",
            "anchors": {"0": "坏", "1": "坏", "2": "好", "3": "好"}}
    _, list_ids, list_err = index_rubrics([dict(base, **{"rubric-id": "1"})])
    _, dict_ids, dict_err = index_rubrics({"items": [dict(base, id="R1")]})
    expect(list_err is None and dict_err is None, f"index errors: {list_err} / {dict_err}")
    expect(list_ids == dict_ids == ["R1"], f"list/dict ids differ: {list_ids} / {dict_ids}")

    _, _, err = index_rubrics({"items": []})
    expect(bool(err), "empty dict items must not pass")
    _, _, err = index_rubrics([{"rubric-id": "1"}, {"rubric-id": "R1"}])
    expect(err and "重复" in err, "canonical duplicate must fail")

    for rubric in ([dict(base, **{"rubric-id": "1"})], {"items": [dict(base, id="R1")]}):
        with tempfile.TemporaryDirectory() as td:
            make_evidence_fixture(td, rubric)
            code, result = run_evidence(td)
            expect(code == 2, f"hard-gate should exit2: code={code}, result={result}")
            expect(result["halt_required"] is True, f"dict/list hard-gate fail-open: {result}")

    with tempfile.TemporaryDirectory() as td:
        make_evidence_fixture(td, [dict(base, **{"rubric-id": "1"}), dict(base, **{"rubric-id": "10"})], item="R2")
        code, result = run_evidence(td, ["--items", "R1,R2", "--allow-partial"])
        expect(code == 1 and any("找不到 rubric 项" in e for e in result["errors"]),
               f"missing target rubric failed open: {result}")
    print("RUBRIC-IDS OK")


if __name__ == "__main__":
    main()
