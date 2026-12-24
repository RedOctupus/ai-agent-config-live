#!/usr/bin/env python3
"""Single-defect binder contract tests (no multi-error fixtures)."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

S = Path(__file__).resolve().parent


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


def fixture(root, *, code=False, native=False, tier=1, model="m", kind=None):
    root = Path(root)
    kind = kind or ("txt" if code else "png")
    recdir = root / "records" / model
    recdir.mkdir(parents=True)
    (root / "frozen").mkdir()
    rub = {"rubric-id": "R2", "type": "prompt", "action": "源码与工程结构约束" if code else "页面展示与交互", "anchors": {"2": "达标"}}
    (root / "rub.json").write_text(json.dumps([rub]))
    (root / "env").mkdir(exist_ok=True)
    if kind == "txt":
        artifact = root / "env" / "evidence.txt"
        artifact.write_text("dump/日志原文")
    else:
        artifact = root / "env" / "x.png"
        artifact.write_bytes(b"\x89PNG\r\n\x1a\n")
    art = {"kind": kind, "path": str(artifact), "step": 1, "caption": "证展示｜看：计数文本"}
    if native:
        art["preview"] = "native"
    rec = {"claim_id": "R2", "model": model, "steps": [{"op": "o", "rounds": 1}],
           "artifacts": [art], "report_evidence": "dump/日志原文",
           "verdict": {"tier": tier, "reason_human": "控件已显示。数值正确。证据已保存。所以 1 档。复核见 R2"}}
    if code:
        rec["evidence_mode"] = "textual"
    (recdir / "R2.json").write_text(json.dumps(rec))
    url = f"http://127.0.0.1:8799/eval-runs/env/{artifact.name}"
    preview = f"[预览]({url})" if not native else f"[预览](workspace:{artifact.name})"
    caption = "为什么贴证计数展示，看计数文本显示2项，结论计数可见。"
    embed = f"![R2 缺陷现场]({url})" if not native else f"![R2 缺陷现场](workspace:{artifact.name})"
    (root / "report.md").write_text(
        "## 逐项分数与证据\n| 编号 | 维度 | 权重 | m | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- |\n"
        f"| R2 | d | 等权 | {tier} | {caption} | 控件已显示。数值正确。证据已保存。所以 1 档。复核见 R2 | {preview} |\n"
        "## 证据\n### m（≤2）\n| 项 | 档 | 图/指针 | 说明 |\n| --- | --- | --- | --- |\n"
        f"| R2 | {tier} | {preview} `{artifact}` | {caption} |\n"
        "## 0/1 档原图\n" + embed + "\n")
    return artifact, url


def run(root, *extra):
    p = subprocess.run([sys.executable, str(S / "bind_report.py"), "--records", str(Path(root) / "records"),
                        "--model", "m", "--report", str(Path(root) / "report.md"), "--eval-root", str(root),
                        "--rubric", str(Path(root) / "rub.json"), *extra], capture_output=True, text=True)
    if not p.stdout.strip():
        raise AssertionError("binder no JSON: " + p.stderr)
    return json.loads(p.stdout)


def main():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "eval-runs"
        root.mkdir()
        art, _ = fixture(root)
        rec = json.loads((root / "records/m/R2.json").read_text())
        rec["artifacts"][0].pop("caption")
        (root / "records/m/R2.json").write_text(json.dumps(rec))
        out = run(root)
        expect(any("caption" in e for e in out["errors"]), f"missing caption not caught: {out}")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "eval-runs"; root.mkdir()
        fixture(root, code=True, kind="txt")
        out = run(root)
        expect(out["passed"], f"code-level TXT wrongly rejected: {out['errors']}")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "eval-runs"; root.mkdir()
        fixture(root, native=True)
        out = run(root)
        expect(out["passed"], f"native preview wrongly rejected: {out['errors']}")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "eval-runs"; root.mkdir()
        fixture(root)
        rec = json.loads((root / "records/m/R2.json").read_text())
        rec["artifacts"] = [{"kind": "txt", "path": str(root / "evidence.txt"), "step": 1}]
        rec.pop("evidence_mode", None)
        (root / "evidence.txt").write_text("dump")
        (root / "records/m/R2.json").write_text(json.dumps(rec))
        out = run(root)
        expect(not out["passed"], "undeclared textual alternative passed")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "eval-runs"; root.mkdir()
        fixture(root)
        rec = json.loads((root / "records/m/R2.json").read_text())
        rec["artifacts"][0]["path"] = str(root / "other.png")
        (root / "records/m/R2.json").write_text(json.dumps(rec))
        out = run(root)
        expect(any("对账" in e for e in out["errors"]), f"artifact/report mismatch not caught: {out['errors']}")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "eval-runs"; root.mkdir()
        fixture(root)
        for model in ("a", "b"):
            recdir = root / "records" / model
            recdir.mkdir()
            video = recdir / f"{model}.mp4"
            video.write_bytes(b"mp4")
            (recdir / "act.log").write_text("\n".join([
                json.dumps({"ts": "00:00:01", "msg": f"screenrecord {model} start"}),
                json.dumps({"ts": "00:00:02", "msg": f"shot {model}-mid-1"}),
                json.dumps({"ts": "00:00:03", "msg": f"screenrecord {model} stop"})]))
            rec = json.loads((root / "records/m/R2.json").read_text())
            rec["model"] = model
            rec["artifacts"] = [{"kind": "mp4", "path": str(video), "step": 1, "caption": "证行为｜看：过程"}]
            (recdir / "R2.json").write_text(json.dumps(rec))
            text = (root / "report.md").read_text()
            text = text.replace(str(root / "env" / "x.png"), str(video))
            (root / f"report-{model}.md").write_text(text)
        p = subprocess.run([sys.executable, str(S / "bind_report.py"), "--records", str(root / "records"),
                            "--models", "a,b", "--report", str(root / "report-a.md"),
                            "--eval-root", str(root), "--rubric", str(root / "rub.json")],
                           capture_output=True, text=True)
        out = json.loads(p.stdout)
        expect({c.get("model") for c in out["coverage"]} == {"a", "b"}, f"multi-model coverage missing: {out}")

    # M2: same-basename cross-model must not reconcile via basename
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "eval-runs"; root.mkdir(); (root / "frozen").mkdir()
        (root / "rub.json").write_text(json.dumps([{"rubric-id": "R2", "type": "prompt"}]))
        urls = {}
        for model in ("a", "b"):
            d = root / model; d.mkdir()
            art = d / "x.png"; art.write_bytes(b"\x89PNG\r\n\x1a\n")
            (root / "records" / model).mkdir(parents=True)
            rec = {"claim_id": "R2", "model": model, "steps": [{"op": "o", "rounds": 1}],
                   "artifacts": [{"kind": "png", "path": str(art), "step": 1, "caption": "证｜看"}],
                   "verdict": {"tier": 1, "reason_human": "一。二。三。所以 1 档。复核见 R2"}}
            (root / "records" / model / "R2.json").write_text(json.dumps(rec))
            urls[model] = f"http://127.0.0.1:8799/eval-runs/{model}/x.png"
        (root / "report.md").write_text(
            "## 逐项分数与证据\n| 编号 | 维度 | 权重 | a | b | 证据 | 理由 | 预览 |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n"
            f"| R2 | d | 等权 | 1 | 1 | e | 一。二。三。所以 1 档。复核见 R2 | [预览]({urls['a']}) |\n")
        p = subprocess.run([sys.executable, str(S / "bind_report.py"), "--records", str(root / "records"),
                            "--models", "a,b", "--report", str(root / "report.md"), "--eval-root", str(root),
                            "--rubric", str(root / "rub.json")], capture_output=True, text=True)
        out = json.loads(p.stdout)
        expect(any("b" in e and "对账" in e for e in out["errors"]), f"same-basename cross-model not caught: {out['errors']}")

    # M3: native + base64 embed must be rejected
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "eval-runs"; root.mkdir()
        art, _ = fixture(root, native=True)
        text = (root / "report.md").read_text()
        text = text.replace(f"![R2 缺陷现场](workspace:x.png)", "![R2 缺陷现场](data:image/png;base64,AAAA)")
        (root / "report.md").write_text(text)
        out = run(root)
        expect(any("base64" in e for e in out["errors"]), f"native base64 not rejected: {out['errors']}")

    # H2: --http-check must actually fetch (live server pass, dead server fail)
    import http.server, threading, functools
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "eval-runs"; root.mkdir()
        art, _ = fixture(root)  # service png under root/env/x.png
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(Path(td)))
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
        url = f"http://127.0.0.1:{port}/eval-runs/env/x.png"
        text = (root / "report.md").read_text().replace("http://127.0.0.1:8799/eval-runs/env/x.png", url)
        (root / "report.md").write_text(text)
        recp = root / "records/m/R2.json"
        live = subprocess.run([sys.executable, str(S / "bind_report.py"), "--records", str(root / "records"),
                               "--model", "m", "--report", str(root / "report.md"), "--eval-root", str(root),
                               "--rubric", str(root / "rub.json"), "--http-check"], capture_output=True, text=True)
        expect(json.loads(live.stdout)["passed"], f"live http server should pass: {live.stdout}")
        srv.shutdown(); srv.server_close()
        dead = subprocess.run([sys.executable, str(S / "bind_report.py"), "--records", str(root / "records"),
                               "--model", "m", "--report", str(root / "report.md"), "--eval-root", str(root),
                               "--rubric", str(root / "rub.json"), "--http-check"], capture_output=True, text=True)
        expect(any("不可取" in e for e in json.loads(dead.stdout)["errors"]), f"dead http server must fail: {dead.stdout}")

    print("BIND-CONTRACT OK")


if __name__ == "__main__":
    main()
