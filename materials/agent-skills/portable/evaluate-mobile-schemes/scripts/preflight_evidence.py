"""Offline admission of existing preflight observations. Never runs device commands."""
import argparse
import math
from pathlib import Path

from assessment_modes import inside, nonempty, require, sha
from attempt_guard import fields, read, supervise, unresolved
from calibration_rules import COMPONENT_CATEGORIES, validate_components

EFFECT = {
    "observation-effect-inconclusive": "dump",
    "channel-unresolved: observation_effect inconclusive（idle 无推进）": "save",
    "channel-unresolved: observation_effect 无法自动测量且无 HUMAN_CONFIRMED": "save",
}


def paired(pair, tool, raw):
    fields(pair, "subject initial action metric")
    require(pair["tool"] == tool, "wrong observation tool")
    samples = []
    for label in ("control", "observed"):
        sample = pair[label]
        numbers = [sample[k] for k in ("start", "end", "before", "after")]
        require(all(type(x) in (int, float) and math.isfinite(x) for x in numbers), "invalid sample")
        start, end, before, after = numbers
        require(0 < start < end and after >= before, "invalid window or progress")
        require(sample["action_verified"] is True and sample["tool"] == ("none" if not samples else tool),
                "unverified action or wrong arm")
        samples.append((start, end, before, after, raw(sample["raw"])))
    a, b = samples
    require(a[4] != b[4] and (a[1] <= b[0] or b[1] <= a[0]), "need two independent traces")
    require(a[2] == b[2] and math.isclose(a[1]-a[0], b[1]-b[0], abs_tol=0.1),
            "different baseline or duration")
    require(a[3] > a[2], "control did not advance")
    # Progress alone cannot prove timing equivalence. Restrict a slower channel.
    return b[3] >= a[3]


def resolve_channel(contract, proof, raw):
    issues = contract["issues"]
    require(contract["passed"] is False and isinstance(issues, list) and issues, "no failed check")
    measured = contract["measurements"]
    channels = contract["channels"]
    for issue in issues:
        if issue.startswith("missing-control: "):
            name = issue.split(": ", 1)[1]
            layout, control = name.split("/", 1)
            result = proof["controls"][name]
            require(measured["reachability"][layout][control] == "missing"
                    and result["state"] in ("visible", "scroll"), "control mismatch")
            raw(result["raw"])
            measured["reachability"][layout][control] = result["state"]
        else:
            require(issue in EFFECT, "unresolved issue: "+issue)
            tool = EFFECT[issue]
            usable = paired(proof["pair"], tool, raw)
            if tool == "dump":
                usable = usable and channels["dump_ticking"] in ("ok", "allowed")
                if not usable:
                    channels.update(dump_ticking="forbidden", ticking_policy="screencap_burst_only")
            else:
                channels["continuous_save"] = "allowed" if usable else "forbidden"
            effect = dict(resolved="measured", pair=proof["pair"], usable=usable)
            if tool == "save":
                effect["continuous_save_forbidden"] = not usable
            measured["observation_effect"] = effect
    contract.update(passed=True, issues=[], reviewed_issues=issues)
    return contract


def prepare(folder, rows, key, ref, *, audit=False):
    root = folder.parent
    files = {}

    def raw(name):
        require(nonempty(name) and name.startswith("preflight/"), "expected preflight file")
        path = inside(root, name)
        require(path.is_file() and path.stat().st_size > 0, "empty or missing evidence")
        files[name] = sha(path)
        return files[name]

    raw(ref)
    proof = read(root/ref)
    fields(proof, "serial eval_sha initial action observed raw")
    require(proof["raw"] != ref, "need raw observation")
    raw(proof["raw"])
    stage = key.split("/", 1)[0]
    previous = folder/"channel-contract.json"
    if stage == "channel":
        require(key in unresolved(rows), "need supervised channel contract")
        original = inside(root, f"preflight/contract-before-{len(rows)}.json")
        if not audit:
            require(sha(previous) == rows[-1]["contract"], "original contract changed")
            if not original.exists():
                original.write_bytes(previous.read_bytes())
        previous = original
    require(rows and raw(previous.relative_to(root).as_posix()) == rows[-1]["contract"],
            "untracked channel contract")
    contract = read(previous)
    ident = contract["identity"]
    require(ident["match"] is True and ident["eval_sha"] == proof["eval_sha"]
            and contract["serial"] == proof["serial"], "wrong build or device")
    if stage == "channel":
        result = resolve_channel(contract, proof, raw)
        output = folder/"channel-contract.json"
    elif stage == "components":
        result = dict(schema_version=1, categories=proof["categories"])
        errors = validate_components(result)
        require(not errors, str(errors))
        for category in COMPONENT_CATEGORIES:
            raw(result["categories"][category]["raw"])
        output = folder/"components.json"
    else:
        require(key in unresolved(rows), "retire failed probes only")
        items = proof["items"]
        require(isinstance(items, list) and items and all(nonempty(x) for x in items), "missing items")
        return dict(ref=ref, files=files, retired=items), None, None
    require(output.relative_to(root).as_posix() not in files, "evidence collides with output")
    result["preflight_evidence"] = ref
    if audit:
        require(read(output) == result, "reviewed result changed")
    return dict(ref=ref, files=files), output, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--eval-root", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--proof", required=True, help="preflight/... relative to eval root")
    parser.add_argument("stage", choices=("channel", "components", "retire"))
    parser.add_argument("--script", help="failed smoke path for retire")
    a = parser.parse_args()
    if bool(a.script) != (a.stage == "retire"):
        parser.error("only retire requires --script")
    stage = "smoke" if a.script else a.stage
    return supervise(a.eval_root.resolve(), stage, a.script or stage, None,
                     review=a.proof, manifest=a.manifest)


if __name__ == "__main__":
    raise SystemExit(main())
