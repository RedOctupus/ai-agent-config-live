#!/usr/bin/env python3
"""格式预演 --plan-check 回归（records 骨架 + 报告骨架，无真实证据文件）。"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

S = Path(__file__).resolve().parent

RUBRIC = [
    {"rubric-id": "R1", "type": "prompt", "action": "首屏展示", "anchors": {"0": "坏", "1": "次", "2": "好", "3": "强"}},
    {"rubric-id": "R2", "type": "prompt", "action": "计数 = 3 条", "anchors": {"0": "坏", "1": "次", "2": "好", "3": "强"}},
    {"rubric-id": "R3", "type": "prompt", "action": "重启后保留且失败拦截", "anchors": {"0": "坏", "1": "次", "2": "好", "3": "强"}},
]

CAP = {
    "R1": "证首屏渲染：看首屏文本，结论首屏成立",
    "R2": "证计数取值：看期望与实际差，结论计数一致",
    "R3": "录屏结论：重启后保留且失败拦截",
}


def build(td):
    td = Path(td)
    (td / "records" / "m").mkdir(parents=True)
    rub = td / "rub.json"
    rub.write_text(json.dumps(RUBRIC, ensure_ascii=False))
    recs = {
        "R1": {"claim_id": "R1", "model": "m", "steps": [{"op": "首屏打开", "rounds": 1}],
               "artifacts": [{"kind": "png", "path": "probes/R1-0.png", "step": 1,
                              "caption": "证首屏渲染：看首屏文本，结论首屏成立"}],
               "verdict": {"tier": None, "reason_human": "甲。乙。丙。丁。复核见 R1"}},
        "R2": {"claim_id": "R2", "model": "m", "steps": [{"op": "计数", "rounds": 1}],
               "artifacts": [{"kind": "txt", "path": "probes/R2-0.txt", "step": 1,
                              "caption": "证计数取值：看期望与实际差，结论计数一致"}],
               "oracle": {"expected": "3", "diff": "0", "source": "oracle"},
               "verdict": {"tier": None, "reason_human": "甲。乙。丙。丁。复核见 R2"}},
        "R3": {"claim_id": "R3", "model": "m", "steps": [{"op": "重启", "rounds": 1}],
               "artifacts": [{"kind": "mp4", "path": "probes/R3-0.mp4", "step": 1,
                              "caption": "录屏结论：重启后保留且失败拦截"}],
               "reconciliation": {"channel": "log", "pairs": []},
               "negative": [{"probe": "重启后失败提示未出现"}],
               "verdict": {"tier": None, "reason_human": "甲。乙。丙。丁。复核见 R3"}},
    }
    for rid, rec in recs.items():
        (td / "records" / "m" / f"{rid}.json").write_text(json.dumps(rec, ensure_ascii=False))
    report = (
        "## 逐项分数\n"
        "| 编号 | 维度 | 权重 | m | 证据 | 理由 | 预览 |\n"
        "| --- | --- | --- | --- | --- | --- | --- |\n"
        f"| R1 | 首屏 | 等权 | 待定 | 图1 {CAP['R1']} | 甲。乙。丙。丁。复核见 R1 | `probes/R1-0.png` |\n"
        f"| R2 | 计数 | 等权 | 待定 | TXT1 {CAP['R2']} | 甲。乙。丙。丁。复核见 R2 | `probes/R2-0.txt` |\n"
        f"| R3 | 保留 | 等权 | 待定 | 录屏1 {CAP['R3']} | 甲。乙。丙。丁。复核见 R3 | `probes/R3-0.mp4` |\n"
        "\n## 证据\n"
        "| 项 | 档 | 图/指针 | 说明 |\n"
        "| --- | --- | --- | --- |\n"
        f"| R1 | 待定 | `probes/R1-0.png` | {CAP['R1']} |\n"
        f"| R2 | 待定 | `probes/R2-0.txt` | {CAP['R2']} |\n"
        f"| R3 | 待定 | `probes/R3-0.mp4` | {CAP['R3']} |\n"
        "\n## 仲裁\n- 无\n"
    )
    (td / "report.md").write_text(report)
    return td, rub, td / "records", td / "report.md"


def checks(td, rub, records, report):
    ev = subprocess.run([sys.executable, str(S / "check_evidence_mobile.py"), str(report),
                         "--records", str(records), "--task-root", str(td), "--models", "m",
                         "--rubric", str(rub), "--plan-check"], capture_output=True, text=True)
    br = subprocess.run([sys.executable, str(S / "bind_report.py"), "--plan-check",
                         "--records", str(records), "--models", "m", "--report", str(report),
                         "--eval-root", str(td), "--rubric", str(rub)], capture_output=True, text=True)
    def parse(p):
        try:
            return json.loads(p.stdout)
        except Exception:
            return {"passed": False, "errors": [p.stdout + p.stderr]}
    return ev.returncode, parse(ev), br.returncode, parse(br)


def combined_text(ev, br):
    return " ".join((ev.get("errors") or []) + (br.get("errors") or []))


def test_good_skeleton_passes(td):
    td, rub, records, report = build(td)
    erc, ev, brc, br = checks(td, rub, records, report)
    assert erc == 0 and ev.get("passed") is True, ev
    assert brc == 0 and br.get("passed") is True, br


def test_missing_row_fails(td):
    td, rub, records, report = build(td)
    text = report.read_text().replace([l for l in report.read_text().splitlines() if l.startswith("| R2 | 计数")][0] + "\n", "")
    report.write_text(text)
    erc, ev, brc, br = checks(td, rub, records, report)
    assert erc == 1 and any("报告缺该项行" in e for e in ev["errors"]), ev


def test_bad_reason_template_fails(td):
    td, rub, records, report = build(td)
    rp = records / "m" / "R1.json"
    rec = json.loads(rp.read_text()); rec["verdict"]["reason_human"] = "甲。乙。丙。复核见 R1"; rp.write_text(json.dumps(rec, ensure_ascii=False))
    erc, ev, brc, br = checks(td, rub, records, report)
    assert erc == 1 and any("理由列模板不符" in e for e in ev["errors"]), ev


def test_missing_trigger_fields_fail(td):
    td, rub, records, report = build(td)
    rp = records / "m" / "R2.json"; rec = json.loads(rp.read_text()); rec.pop("oracle"); rp.write_text(json.dumps(rec, ensure_ascii=False))
    erc, ev, brc, br = checks(td, rub, records, report)
    assert erc == 1 and any("oracle.expected" in e for e in ev["errors"]), ev

    td, rub, records, report = build(Path(td) / "recon")
    rp = records / "m" / "R3.json"; rec = json.loads(rp.read_text()); rec["reconciliation"] = {}; rp.write_text(json.dumps(rec, ensure_ascii=False))
    erc, ev, brc, br = checks(td, rub, records, report)
    assert erc == 1 and any("reconciliation.channel" in e for e in ev["errors"]), ev

    td, rub, records, report = build(Path(td) / "neg")
    rp = records / "m" / "R3.json"; rec = json.loads(rp.read_text()); rec["negative"] = []; rp.write_text(json.dumps(rec, ensure_ascii=False))
    erc, ev, brc, br = checks(td, rub, records, report)
    assert erc == 1 and any("negative 为空" in e for e in ev["errors"]), ev


def test_bad_or_missing_section_fails(td):
    td, rub, records, report = build(td)
    report.write_text(report.read_text().replace("## 证据\n", "## 证据列\n"))
    erc, ev, brc, br = checks(td, rub, records, report)
    assert brc == 1 and any("缺节名 ## 证据" in e for e in br["errors"]), br


def test_caption_missing_elements_fails(td):
    td, rub, records, report = build(td)
    rp = records / "m" / "R1.json"; rec = json.loads(rp.read_text())
    rec["artifacts"][0]["caption"] = "证首屏渲染，结论首屏成立"
    rp.write_text(json.dumps(rec, ensure_ascii=False))
    erc, ev, brc, br = checks(td, rub, records, report)
    assert erc == 1 and any("图注缺要素或笼统" in e for e in ev["errors"]), ev

    td, rub, records, report = build(Path(td) / "noc")
    rp = records / "m" / "R1.json"; rec = json.loads(rp.read_text())
    rec["artifacts"][0]["caption"] = "证首屏渲染：看首屏文本"
    rp.write_text(json.dumps(rec, ensure_ascii=False))
    erc, ev, brc, br = checks(td, rub, records, report)
    assert erc == 1 and any("图注缺要素或笼统" in e for e in ev["errors"]), ev


def test_duplicate_caption_fails(td):
    td, rub, records, report = build(td)
    rp = records / "m" / "R2.json"; rec = json.loads(rp.read_text())
    rec["artifacts"][0]["caption"] = "证首屏渲染：看首屏文本，结论首屏成立"
    rp.write_text(json.dumps(rec, ensure_ascii=False))
    erc, ev, brc, br = checks(td, rub, records, report)
    assert erc == 1 and any("图注与" in e for e in ev["errors"]), ev


def test_mp4_path_ext_fails(td):
    td, rub, records, report = build(td)
    rp = records / "m" / "R3.json"; rec = json.loads(rp.read_text())
    rec["artifacts"][0]["path"] = "probes/R3-0.png"
    rp.write_text(json.dumps(rec, ensure_ascii=False))
    erc, ev, brc, br = checks(td, rub, records, report)
    assert erc == 1 and any("mp4 产物扩展名不符" in e for e in ev["errors"]), ev


def main():
    tests = [test_good_skeleton_passes, test_missing_row_fails, test_bad_reason_template_fails,
             test_missing_trigger_fields_fail, test_bad_or_missing_section_fails,
             test_caption_missing_elements_fails, test_duplicate_caption_fails, test_mp4_path_ext_fails]
    for fn in tests:
        with tempfile.TemporaryDirectory() as td:
            fn(td)
        print("PASS", fn.__name__)
    print("REHEARSAL OK")


if __name__ == "__main__":
    main()
