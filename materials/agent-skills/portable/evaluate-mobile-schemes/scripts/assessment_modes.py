"""v2.18: declare measurement methods, capture manual runs, verify evidence."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    return json.loads(path.read_text())


def require(value, why):
    if not value:
        raise ValueError(why)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def methods(items, smoke, files, dirs):
    if not any("mode" in item for item in items.values()):
        return {}
    manual, scripts = {}, set()
    for rid, spec in items.items():
        mode = spec.get("mode")
        require(mode in ("manual", "script", "hybrid"), f"{rid}: missing mode")
        require(nonempty(spec.get("why")) and spec.get("evidence"), f"{rid}: why/evidence")
        selected = spec.get("scripts", [])
        require(isinstance(selected, list) and all(nonempty(x) for x in selected)
                and bool(selected) == (mode != "manual"), f"{rid}: scripts inconsistent")
        scripts.update(selected)
        if mode != "script":
            require(Path(rid).name == rid and rid not in (".", ".."), "unsafe item")
            require(all(nonempty(spec.get(k)) for k in ("initial", "action", "observable")),
                    f"{rid}: manual plan incomplete")
            manual[rid] = "manual/"+rid
    require(scripts == set(smoke) and scripts.issubset(files), "scripts must match calibrated paths")
    require(not manual or "manual" in dirs, "register manual in full_chain_dirs")
    require(not manual or "." not in dirs, "manual plans need scoped evidence directories")
    require(all(not Path(p).is_absolute() and ".." not in Path(p).parts for p in files),
            "script outside root")
    return {"manual": manual, "scripts": sorted(scripts)}


def manual_calibration(folder, smoke=(), replacements=None):
    from attempt_guard import history, PROGRESS, check_freeze
    from calibration_rules import validate_calibrate
    rows = history(folder)
    previous = {r["key"][6:] for r in rows if r["stage"] == "smoke"}
    require(rows and previous == set(smoke) | set(replacements or {}),
            "cannot discard script attempts or introduce untested scripts")
    progress = load(folder/PROGRESS)
    probes = {}
    if smoke:
        existing = load(folder/"calibrate-paths.json")["probes"]
        probes = {name: existing[name] for name in smoke}
    data = dict(schema_version=1, passed=True, attempt_guard=2, method="mixed" if smoke else "manual",
                elapsed_sec=progress["elapsed_sec"], started_at=progress["started_at"],
                ended_at=progress["ended_at"], probes=probes)
    if replacements:
        data["manual_replacements"] = replacements
    check_freeze(folder, data, replacements)
    errors = validate_calibrate(data, required_probes=list(smoke))
    require(not errors, str(errors))
    return data


def inside(root, rel):
    p = root/rel
    require(p.resolve() == p and root in p.parents and ".." not in p.parts, "unsafe path")
    return p


def trace(folder, names, start, end):
    require(isinstance(names, list) and names and all(nonempty(n) and Path(n).name == n
            and n not in ("act.log", "session.json", "done.json") for n in names), "missing raw evidence")
    files = {}
    for name in ["act.log", *names]:
        p = inside(folder, name)
        require(p.is_file() and p.stat().st_size and start <= int(p.stat().st_mtime) <= end,
                f"empty or stale: {name}")
        files[name] = sha(p)
    events = [json.loads(line) for line in (folder/"act.log").read_text().splitlines() if line.strip()]
    require(events and all(nonempty(e.get("msg")) and nonempty(e.get("ts")) for e in events),
            "act.log needs timestamped actions")
    return files


def manual(root, manifest, rid, event, observed=None, evidence=None):
    man = load(manifest)
    require(man.get("full_chain_started_at") and not (root/"CHAIN-ABORT.json").exists(),
            "start-gate required or chain aborted")
    rel = man["methods"]["manual"][rid]
    require(rel == "manual/"+rid, "wrong item directory")
    folder = inside(root, rel)
    session = folder/"session.json"
    now = datetime.now().isoformat(timespec="seconds")
    if event == "begin":
        require(now >= man["full_chain_started_at"], "clock error")
        folder.mkdir(parents=True, exist_ok=False)
        session.write_text(json.dumps(dict(start=now, manifest=sha(manifest))))
        return
    state = load(inside(folder, "session.json"))
    require(state["manifest"] == sha(manifest) and nonempty(observed), "manifest changed or observation missing")
    hashes = trace(folder, evidence, datetime.fromisoformat(state["start"]).timestamp(), int(time.time()))
    row = dict(stage="full", purpose="full", script="manual:"+rid, dir=rel, start=state["start"],
               end=now, ts=now, observed=observed, evidence=evidence, hashes=hashes, exit=0)
    with (folder/"done.json").open("x") as f:
        json.dump(row, f)
    with inside(root, man["runs_log"]).open("a") as f:
        f.write(json.dumps(row, ensure_ascii=False)+"\n")


def verify(root, man, runs, records, manifest):
    methods_spec = man["methods"]
    require(all(r.get("exit") == 0 for r in runs), "failed full run")
    if not methods_spec["scripts"]:
        require(all(r.get("script") in {"manual:"+rid for rid in methods_spec["manual"]}
                    for r in runs), "unplanned script in manual plan")
    for script in methods_spec["scripts"]:
        require(any(r.get("script_path", (Path(r["dir"])/r["script"]).as_posix()) == script for r in runs),
                "missing full script: "+script)
    for rid, rel in methods_spec["manual"].items():
        require(records and rel == "manual/"+rid, "missing records or wrong directory")
        folder = inside(root, rel)
        matches = [r for r in runs if r["script"] == "manual:"+rid]
        require(len(matches) == 1 and matches[0]["dir"] == rel, "missing or duplicate manual run: "+rid)
        row = matches[0]
        session = load(inside(folder, "session.json"))
        require(session == dict(start=row["start"], manifest=sha(manifest)) and
                load(inside(folder, "done.json")) == row and nonempty(row["observed"]), "manual log mismatch")
        require(row["hashes"] == trace(folder, row["evidence"], datetime.fromisoformat(row["start"]).timestamp(),
                datetime.fromisoformat(row["end"]).timestamp()), "manual evidence changed")
        record = load(Path(records)/man["model"]/(rid+".json"))
        refs = {(root/art["path"]).resolve() for art in record["artifacts"]}
        require(all((folder/name).resolve() in refs for name in row["evidence"]), "manual evidence not bound: "+rid)
        require(all(p.name in row["evidence"] and p.parent == folder for p in refs
                    if root/"manual" in p.parents), "unregistered manual evidence: "+rid)
        result = subprocess.run([sys.executable, str(Path(__file__).with_name("guard_channel.py")),
                                 "--probe-dir", str(folder)], capture_output=True, text=True)
        require(result.returncode == 0, "manual channel failed: "+result.stdout[:400])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("event", choices=("begin","finish"))
    parser.add_argument("--eval-root", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--rid", required=True)
    parser.add_argument("--observed")
    parser.add_argument("--evidence", action="append")
    a = parser.parse_args()
    try:
        manual(a.eval_root.resolve(), a.manifest, a.rid, a.event, a.observed, a.evidence)
    except (ValueError, TypeError, OSError, KeyError) as exc:
        parser.error(str(exc))
