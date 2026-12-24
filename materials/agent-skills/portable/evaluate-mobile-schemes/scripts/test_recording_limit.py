#!/usr/bin/env python3
"""time-limit 独立窗口边界的红绿回归。"""
import json
import tempfile
from pathlib import Path

from recording_coverage import coverage


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


def probe(lines):
    d = Path(tempfile.mkdtemp(prefix="limit-probe-"))
    (d / "act.log").write_text("\n".join(json.dumps({"ts": t, "msg": m}) for t, m in lines))
    (d / "P.mp4").write_bytes(b"mp4")
    return coverage(d, "P.mp4")


def main():
    start = ("00:00:01", "screenrecord P start limit=10s")
    after = ("00:00:30", "shot P-mid-late")
    _, _, no_stop = probe([start, after])
    expect(no_stop is False, f"limit with no stop must not cover late behavior: {no_stop}")

    _, _, with_stop = probe([start, after, ("00:00:40", "screenrecord P stop")])
    expect(with_stop is False, f"limit with stop must not cover late behavior: {with_stop}")

    good = probe([start, ("00:00:05", "shot P-mid-ok"), ("00:00:20", "screenrecord P stop")])
    expect(good[2] is True, f"valid in-window behavior must stay covered: {good}")

    no_start = probe([after])
    expect(no_start[2] == "no-start", f"missing record start must be no-start: {no_start}")

    empty = probe([start])
    expect(empty[2] is None, f"empty behavior window must stay n/a: {empty}")

    # H1: real auto-stop (pulled at limit) then late behavior -> False, not n/a
    auto = probe([start, ("00:00:11", "screenrecord P pulled"), ("00:00:30", "shot P-mid-late")])
    expect(auto[2] is False, f"auto-stop then late behavior must be False: {auto}")
    # H1: single-run start after behavior -> False
    late_start = probe([("00:00:01", "shot P-mid-early"), ("00:00:02", "screenrecord P start"), ("00:00:05", "screenrecord P stop")])
    expect(late_start[2] is False, f"behavior before start must be False: {late_start}")
    # H1: explicit stop before behavior -> False
    early_stop = probe([start, ("00:00:05", "screenrecord P stop"), ("00:00:30", "shot P-mid-late")])
    expect(early_stop[2] is False, f"stop before behavior must be False: {early_stop}")
    # M1: stale stop from earlier run must not pollute latest window (legal latest shot True)
    stale = probe([("00:00:01", "screenrecord P start limit=10s"), ("00:00:11", "screenrecord P stop"),
                   ("00:01:00", "screenrecord P start limit=10s"), ("00:01:05", "shot P-mid-ok")])
    expect(stale[2] is True, f"latest-window legal shot must be True despite stale stop: {stale}")
    print("RECORDING-LIMIT OK")


if __name__ == "__main__":
    main()
