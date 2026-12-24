"""v2.16 preflight supervisor. One writer per eval root, no device-specific logic."""
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

LEDGER = "attempts.jsonl"
PROGRESS = "calibration-progress.json"
PROFILE = "exploration.json"


def read(path):
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError(f"invalid object: {path}")
    return data


def fields(data, names):
    for key in names.split():
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError("missing: " + key)


def profile(folder):
    data = read(folder / PROFILE)
    fields(data, "artifact entry navigation recovery seed observation limitations evidence")
    if type(data.get("download")) is not bool:
        raise ValueError("download must be boolean")
    if data["download"]:
        fields(data, "delay_control intermediate_state cleanup")
    return hashlib.sha256((folder / PROFILE).read_bytes()).hexdigest()


def history(folder):
    path = folder / LEDGER
    if not path.exists():
        if (folder / PROGRESS).exists() or (folder / "calibrate-paths.json").exists():
            raise ValueError("missing ledger; do not reset an existing workspace")
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if not rows or len(rows) % 2:
        raise ValueError("empty or interrupted ledger; reconcile before retry")
    for i, row in enumerate(rows):
        if row["seq"] != i+1 or row["event"] != ("end" if i % 2 else "start"):
            raise ValueError("broken ledger sequence")
        if i and row["at"] < rows[i-1]["at"]:
            raise ValueError("clock moved backwards")
        if i % 2 and (row["key"] != rows[i-1]["key"] or type(row["ok"]) is not bool):
            raise ValueError("unpaired attempt")
    expected = rows[-1]["elapsed"]
    if (folder / PROGRESS).exists():
        actual = read(folder / PROGRESS)["elapsed_sec"]
        if type(actual) not in (int, float) or not math.isfinite(actual) or actual != expected:
            raise ValueError("progress diverges from ledger")
    elif any(r["stage"] != "channel" for r in rows):
        raise ValueError("missing progress")
    return rows


def unresolved(rows):
    failures = {}
    for row in rows[1::2]:
        if row["ok"]:
            failures.pop(row["key"], None)
        else:
            failures.setdefault(row["key"], []).append(row)
    return failures


def operation_bundle(folder, rows, key, retry):
    """Attach a bounded manual trace and an independent replay to this retry."""
    if len(unresolved(rows).get(key, [])) < 2:
        return {}
    mode = retry.get("route")
    if mode in ("environment", "timing", "non_ui", "different_node", "unavailable"):
        fields(retry, "node route_reason route_evidence")
        return {}
    if mode != "manual":
        raise ValueError("two failures: manual replay or documented non-applicable route required")
    fields(retry, "node")
    root = folder.parent.resolve()
    base = root / "experience" / "operations" / str(len(rows))
    names = ("manual.json", "operation.py", "replay.json", "manual.log", "replay.log")
    hashes = {}
    for name in names:
        path = base / name
        if path.resolve() != path or not path.is_file() or not path.read_bytes().strip():
            raise ValueError(f"missing or unsafe manual artifact: {path}")
        hashes[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    manual, replay = read(base/"manual.json"), read(base/"replay.json")
    fields(manual, "node platform artifact initial expected observed cleanup")
    fields(replay, "initial observed reset script_sha256")
    if manual["node"] != retry["node"] or manual["artifact"] != read(folder/PROFILE)["artifact"]:
        raise ValueError("manual node or artifact mismatch")
    if manual["platform"] not in ("android", "harmonyos"):
        raise ValueError("invalid manual platform")
    steps = manual.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError("manual steps missing")
    for step in steps:
        if not isinstance(step, dict):
            raise ValueError("invalid manual step")
        fields(step, "before action after")
    if type(manual.get("seconds")) not in (int, float) or not 0 < manual["seconds"] <= 180:
        raise ValueError("manual budget exceeded")
    if type(manual.get("attempts")) is not int or not 1 <= manual["attempts"] <= 2:
        raise ValueError("manual attempts exceeded")
    if (manual["expected"] != manual["observed"] or replay["initial"] != manual["initial"]
            or replay["observed"] != manual["expected"] or replay.get("passed") is not True):
        raise ValueError("independent replay not demonstrated")
    if replay["script_sha256"] != hashes[(base/"operation.py").relative_to(root).as_posix()]:
        raise ValueError("replay script changed")
    if (base/"manual.log").read_bytes() == (base/"replay.log").read_bytes():
        raise ValueError("manual and replay logs must be independent")
    compile((base/"operation.py").read_bytes(), str(base/"operation.py"), "exec")
    return hashes


def retired_probes(rows):
    return {r["key"][6:]: r["review"]["retired"] for r in rows[::2]
            if r.get("review") and r["stage"] == "smoke"}


def check_freeze(folder, data, replacements=None):
    rows = history(folder)
    if not rows or unresolved(rows) or rows[-1]["elapsed"] != data["elapsed_sec"]:
        raise ValueError("unresolved attempt or inconsistent budget")
    retired = retired_probes(rows)
    if retired != (replacements or {}) or set(retired).intersection(data["probes"]):
        raise ValueError("retired probe must be replaced by planned manual evidence")
    bundles = {}
    for i in range(0, len(rows), 2):
        start, end = rows[i:i+2]
        allowed, escalation = decide(rows[:i], start["stage"], start["key"], start["at"], start["retry"],
                                     review=bool(start.get("review")))
        if start.get("review"):
            from preflight_evidence import prepare
            evidence, _, _ = prepare(folder, rows[:i], start["key"], start["review"]["ref"], audit=True)
            if evidence != start["review"] or not end["ok"]:
                raise ValueError("preflight evidence changed or review incomplete")
            bundles.update(evidence["files"])
        elif data.get("attempt_guard") == 2 or start.get("manual_policy"):
            files = operation_bundle(folder, rows[:i], start["key"], start["retry"])
            if files != start.get("operation_files", {}):
                raise ValueError("manual bundle changed since calibration")
            bundles.update(files)
        actual = end["at"] - start["at"]
        if (start["escalated"] != escalation or end["stage"] != start["stage"]
                or not 0 <= end["seconds"] < allowed or not 0 <= actual <= allowed + 0.1
                or abs(actual-end["seconds"]) > 1 or end["started"] != start["at"]):
            raise ValueError("invalid attempt timing or escalation")
    if any(not math.isfinite(r["at"]) for r in rows):
        raise ValueError("invalid wall time")
    if rows[-1]["elapsed"] <= 0:
        raise ValueError("empty calibration budget")
    if any(row["profile"] != rows[-1]["profile"] for row in rows[1::2]):
        raise ValueError("inconsistent exploration")
    if rows[-1]["profile"] != profile(folder):
        raise ValueError("exploration changed")
    if not any(r["stage"] == "channel" and r["ok"] for r in rows[1::2]):
        raise ValueError("channel not measured")
    if not any(r["stage"] == "components" and r["ok"] for r in rows[1::2]):
        raise ValueError("components not measured")
    if rows[-1]["contract"] != hashlib.sha256((folder/"channel-contract.json").read_bytes()).hexdigest():
        raise ValueError("channel contract changed after measurement")
    for key in data["probes"]:
        if not any(r["key"] == "smoke/"+key and r["ok"] for r in rows[1::2]):
            raise ValueError("untracked calibration: "+key)
    return bundles


def limit(name, ceiling):
    value = float(os.getenv(name, ceiling))
    if not 0 < value <= ceiling:
        raise ValueError(name+" out of range")
    return value


def decide(rows, stage, key, now, retry, *, review=False):
    if rows and now < rows[-1]["at"]:
        raise ValueError("clock moved backwards")
    if stage == "channel" and any(r["stage"] != "channel" for r in rows):
        raise ValueError("channel already closed; review dependencies")
    if stage == "components" and any(r["stage"] == "smoke" for r in rows):
        raise ValueError("components already closed; review dependencies")
    if any(r.get("review") and r["key"] == key for r in rows[::2]):
        raise ValueError("already resolved by evidence")
    failed = unresolved(rows)
    prior = failed.get(key, [])
    same = [r for r in rows if r["stage"] == stage]
    total = sum(not r["ok"] for r in same[1::2])
    if any(r.get("escalated") for r in same):
        idx = next(i for i, r in enumerate(same) if r.get("escalated"))
        if not same[idx+1]["ok"]:
            raise ValueError("single approved retry exhausted; return to user")
        total = sum(not r["ok"] for r in same[idx+3::2])
    if prior or total >= 4:
        fields(retry, "evidence" if review else "cause evidence change minimal_result")
        if retry.get("after") != len(rows) or type(retry["after"]) is not int:
            raise ValueError("retry must cite latest end sequence")
        if len(prior) >= 3 or total >= 4:
            fields(retry, "approval")
            if any(r.get("escalated") for r in same):
                raise ValueError("single approved retry exhausted; return to user")
    if stage != "channel" and ("channel/channel" in failed or not any(
            r["stage"] == "channel" and r["ok"] for r in rows[1::2])):
        raise ValueError("channel preflight required")
    if stage == "smoke" and ("components/components" in failed or not any(
            r["stage"] == "components" and r["ok"] for r in rows[1::2])):
        raise ValueError("component checks required")
    window = [r for r in rows if (r["stage"] == "channel") == (stage == "channel")]
    start = window[0]["at"] if window else now
    used = sum(r["seconds"] for r in window[1::2])
    remaining = min(limit("EVAL_WALL_SEC", 2100)-(now-start),
                    limit("EVAL_CALIBRATE_LIMIT_SEC", 1500)-used)
    if stage == "smoke":
        first = next((r["at"] for r in rows if r["key"] == key), now)
        remaining = min(remaining, limit("EVAL_PROBE_WALL_SEC", 600)-(now-first))
    if remaining <= 0:
        raise ValueError("calibrate-budget-exceeded; user decision required")
    return remaining, len(prior) >= 3 or total >= 4


def append(folder, rows, **event):
    with (folder / LEDGER).open("a") as out:
        event.update(seq=len(rows)+1)
        event.setdefault("at", time.time())
        out.write(json.dumps(event, ensure_ascii=False, allow_nan=False)+"\n")
        out.flush()
        os.fsync(out.fileno())
    rows.append(event)


def supervise(root, stage, name, cmd, *, manual_policy=False, review=None, manifest=None):
    folder = root / "preflight"
    folder.mkdir(exist_ok=True, parents=True)
    key = stage+"/"+name
    try:
        with (folder / ".attempt.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            rows = history(folder)
            digest = profile(folder)
            if rows and rows[-1]["profile"] != digest:
                raise ValueError("exploration changed; review before reopening")
            note = folder / "retry.json"
            retry = read(note) if note.exists() else {}
            manual_policy = manual_policy or any(r.get("manual_policy") for r in rows)
            if review is not None and (manifest.exists() or (root/"preflight-manifest.json").exists()):
                raise ValueError("already frozen")
            if review is not None:
                # The proof is the diagnosis. Never inherit an approval for an older decision.
                approval = retry.get("approval") if retry.get("after") == len(rows) else None
                retry = dict(after=len(rows), evidence=review)
                if approval:
                    retry["approval"] = approval
            start_at = time.time()
            remaining, escalated = decide(rows, stage, key, start_at, retry, review=review is not None)
            files = operation_bundle(folder, rows, key, retry) if manual_policy and review is None else {}
            contract = folder / "channel-contract.json"
            if stage != "channel" and (read(contract).get("passed") is not True or
                    hashlib.sha256(contract.read_bytes()).hexdigest() != rows[-1]["contract"]):
                raise ValueError("channel contract failed")
            evidence = None
            if review is not None:
                from preflight_evidence import prepare
                evidence, output, result = prepare(folder, rows, key, review)
                start_at = time.time()
                remaining, escalated = decide(rows, stage, key, start_at, retry, review=True)
            append(folder, rows, event="start", key=key, stage=stage, review=evidence,
                   at=start_at, retry=retry, escalated=escalated, remaining=remaining,
                   manual_policy=manual_policy, operation_files=files)
            previous = contract.stat().st_mtime_ns if contract.exists() else None
            started = time.monotonic()
            rc = 1
            reason = ""
            try:
                if evidence:
                    if output:
                        tmp = output.with_suffix(".review.tmp")
                        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1, allow_nan=False))
                        os.replace(tmp, output)
                    rc = 0
                    reason = "retired" if stage == "smoke" else "observed"
                else:
                    proc = subprocess.Popen(cmd, start_new_session=True)
                    try:
                        rc = proc.wait(timeout=remaining)
                    except BaseException:
                        if proc.poll() is None:
                            os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                        raise
                    if stage == "channel" and not rc and (read(contract).get("passed") is not True
                            or contract.stat().st_mtime_ns == previous):
                        raise ValueError("channel contract failed")
            except subprocess.TimeoutExpired:
                reason = "calibrate-budget-exceeded"
            except (OSError, ValueError) as exc:
                reason = str(exc)
                rc = 1
            seconds = time.monotonic()-started
            if seconds >= remaining:
                reason, rc = "calibrate-budget-exceeded", 1
            progress = folder / PROGRESS
            if evidence and stage == "components" and not rc:
                state = read(progress) if progress.exists() else {"elapsed_sec": 0}
                state.update(elapsed_sec=state["elapsed_sec"]+seconds,
                             started_at=state.get("started_at") or time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(start_at)),
                             ended_at=time.strftime("%Y-%m-%dT%H:%M:%S"))
                progress.write_text(json.dumps(state))
            if stage != "channel" and not progress.exists():
                progress.write_text(json.dumps({"elapsed_sec": 0, "started_at": None}))
            elapsed = read(progress)["elapsed_sec"] if progress.exists() else 0
            channel_sha = (hashlib.sha256(contract.read_bytes()).hexdigest()
                           if stage == "channel" and contract.exists() else
                           rows[-2]["contract"] if stage != "channel" else None)
            append(folder, rows, event="end", stage=stage, key=key, ok=rc == 0, contract=channel_sha,
                   seconds=seconds, started=rows[-1]["at"], elapsed=elapsed,
                   profile=digest, reason=reason or f"exit={rc}")
            if rc:
                count = len(unresolved(rows)[key])
                if count <= 2:
                    print("先核已有证据，用 preflight_evidence.py 采纳或转手操。仅补缺口，继续自动化才需回放。", file=sys.stderr)
                print(f"{reason} {key} failures={count}, retry.after={len(rows)}",
                      "STOP: escalate" if count >= 3 or sum(not r["ok"] for r in rows[1::2]
                      if r["stage"] == stage) >= 4 else "diagnose first", file=sys.stderr)
            return rc
    except (ValueError, OSError, KeyError, TypeError, SyntaxError, AttributeError, OverflowError) as exc:
        print("preflight blocked:", exc, file=sys.stderr)
        return 1
