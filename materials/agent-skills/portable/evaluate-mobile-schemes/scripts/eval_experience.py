"""Append-only operational notes. Never used as scoring evidence."""
import argparse
from collections import Counter
from datetime import datetime
import fcntl
import json
from pathlib import Path
import sys
import time

EXPERIENCE = "EVAL-EXPERIENCE.md"
IMPROVEMENTS = "EVAL-IMPROVEMENTS.md"
INTRO = """# 测评经验

按事件追加事实与成功方法，注明阶段、耗时和证据位置。机器记录仅覆盖受监管命令，退出码不代表产物质量。
收尾补充总耗时、各阶段、重试原因、无效耗时、主线程与用户介入、工具问题及返工次数。缺数写未统计。
"""
IDEAS = """# 测评迭代建议

按影响列出最多五项问题及可复用做法。每项关联事件和证据，写适用范围、优先级、修改位置、收益、风险和验收方法。
说明应保留、修改、新增、简化和待更多案例验证的机制。无新增建议时记录核对范围和原因。
"""


def append(path, content):
    if path.is_symlink():
        raise ValueError("经验文件不能为符号链接")
    with path.open("a", encoding="utf-8") as f:
        f.write(content)


def snapshot(root):
    path = root / "preflight/attempts.jsonl"
    if not path.exists():
        return "未发现预检台账，重试未统计。"
    try:
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        reviews = sum(1 for r in rows if r.get("review"))
        rows = [r for r in rows if not r.get("review") and r.get("reason") not in ("observed", "retired")]
        started = Counter(r["key"] for r in rows if r["event"] == "start")
        ended = [r for r in rows if r["event"] == "end"]
        failed = Counter(r["key"] for r in ended if r["ok"] is False)
        counts = Counter()
        pending = set()
        for r in rows:
            if r["event"] == "start" and r["key"] in pending:
                counts[r["key"]] += 1
            elif r["event"] == "end":
                if r["ok"]:
                    pending.discard(r["key"])
                else:
                    pending.add(r["key"])
        detail = "、".join(f"{k} 失败 {n} 次，重试 {counts[k]} 次" for k,n in failed.items())
        return (f"据 preflight/attempts.jsonl 启动 {sum(started.values())} 次，结束 {len(ended)} 次，"
                f"另有离线复核 {reviews} 次。已结束执行合计 {sum(r['seconds'] for r in ended):.1f} 秒。{detail or '未记录失败。'}")
    except (ValueError, TypeError, KeyError, OSError):
        return "预检台账不可读，重试未统计，须核原始记录。"


def record(root, stage, status, seconds=None):
    folder = Path(root) / "experience"
    if folder.is_symlink():
        raise ValueError("经验目录不能为符号链接")
    folder.mkdir(exist_ok=True)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    log, ideas = folder / EXPERIENCE, folder / IMPROVEMENTS
    review = (Path(root)/"review/rubric.json").is_file()
    with (folder / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not log.exists() or not log.stat().st_size:
            append(log, "# 限时复核时间线\n\n命令退出码仅记录执行结果。\n" if review else INTRO)
        if not ideas.exists() or not ideas.stat().st_size:
            append(ideas, "# 跨产物方法候选\n\n仅在有可复用方法时补一句适用条件、收益和不适用情形。个案见本轮时间线及报告。无需凑条数。\n" if review else IDEAS)
        duration = "" if seconds is None else f" · {seconds:.2f} 秒"
        header = f"\n- {stamp} · {stage} · {status}{duration}\n"
        append(log, header)
        if review:
            return
        if status not in ("开始", "完成") or (stage in ("暂停", "收尾", "统一交付") and status == "完成"):
            append(log, "  " + snapshot(Path(root)) + "\n")
            append(ideas, header + "  按同时间经验记录核实是否有可复用做法或改进项。\n")


def safe_record(*args):
    try:
        record(*args)
    except Exception as exc:
        print(f"经验采集失败，评测照常。{exc}", file=sys.stderr)


def track(root, stage, action):
    safe_record(root, stage, "开始")
    start = time.monotonic()
    status = "中断"
    try:
        rc = action()
        status = "完成" if rc == 0 else f"停止，退出码 {rc}"
        return rc
    finally:
        safe_record(root, stage, status, time.monotonic()-start)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--eval-root", type=Path, required=True)
    parser.add_argument("event", choices=["init", "pause", "finish"])
    args = parser.parse_args()
    record(args.eval_root, {"init":"开工", "pause":"暂停", "finish":"收尾"}[args.event], "完成")
