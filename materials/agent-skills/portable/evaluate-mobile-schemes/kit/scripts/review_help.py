"""Preserve the v3 queue receipt and enrich only legacy manual reports. No T3 calls."""
# mobile-sop:v3.3.1:report
import contextlib
import io
import json
from pathlib import Path
import sys

from review_desk import SKILL

sys.path.insert(0, str(SKILL))
import mobile_review as mobile
import review_signals as signals
import review_workspace as workspace


def recipient(root):
    path = root.parent/".mobile-contacts"/(root.name+".json")
    if path.resolve() != path or not path.is_file():
        raise ValueError("本单未登记直达助手")
    contact = mobile.read(path)
    target = contact["threadId"]
    if contact["root"] != str(root) or not isinstance(target, str) or not target.strip():
        raise ValueError("助手登记与本单不符")
    return target


def prepare(root, receipt, previous):
    """Only a new, unresolved, in-scope 主动报告 can request a wake."""
    ref = receipt["reported"]
    if previous is None or ref in previous:
        return {"help_status": "原报告已存在或无法核实新增，不重复通知"}
    if receipt.get("user_control") or receipt.get("closed") or receipt.get("halt"):
        return {"help_status": "本单已停手，不通知"}
    state, specs = mobile.snapshot(root)
    workspace.active(root, state)
    row = next((r for r in signals.read(root, state) if r["ref"] == ref), None)
    if not row or row["kind"] != "主动报告" or row.get("resolution") or row["id"] not in specs:
        return {"help_status": "没有本单待处理的主动求助，不通知"}
    target = recipient(root)
    # Do not forward free-form report text, commands, log lines or attachments.
    request = dict(threadId=target, mode="auto", clientRequestId="mobile-help-" + ref,
                   message=f"本单技术求助。R={root}，题号 {row['id']}，编号 {ref}。"
                           "按原委托核对 brief、未处置的主动报告和授权。接管、停手、门槛待核、"
                           "封稿或到点不操作。只在本单 A 通过原支持渠道回技术建议，注明编号。"
                           "不改判，不转派，不唤醒主评。")
    # Two concurrent identical report calls can both have read the same old list.
    # This marker reserves preparation only. T3 is the source of delivery receipts.
    try:
        (root/"review"/(".help-"+ref+".prepared")).touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        return {"help_status": "同号已生成通知参数，不重发"}
    return {"help_status": "主评现在调用一次 t3_thread_send，发送后继续测评，不等待",
            "t3_thread_send": request}


def main(argv):
    if len(argv) < 2 or argv[1] != "report":
        raise SystemExit("仅用于 review_mobile report")
    supplied = Path(argv[0])
    if supplied.is_symlink():
        return mobile.main(["--root", *argv])
    root = supplied.resolve()
    previous = None
    try:
        state, _ = mobile.snapshot(root)
        if not state.get("flow"):
            previous = {r["ref"] for r in signals.read(root, state)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        # Without confirmed prior state the wrapper cannot establish a new legacy report.
        return mobile.main(["--root", *argv])
    if state.get("flow"):
        # The v3 queue owns notification even if its reply is incomplete. Run exactly once.
        return mobile.main(["--root", *argv])
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            rc = mobile.main(["--root", *argv])
    except SystemExit:
        sys.stdout.write(out.getvalue())
        raise
    if rc:
        sys.stdout.write(out.getvalue())
        return rc
    receipt = json.loads(out.getvalue())
    if "event" in receipt or "help_status" in receipt:
        # v3 uses a shared queue for manual and automatic events. Never prepare a second message.
        sys.stdout.write(out.getvalue())
        return rc
    try:
        extra = prepare(root, receipt, previous)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError) as exc:
        extra = {"help_status": f"报告已保存，未通知。交回时说明原因。{exc}"}
    # Keep next_step first while placing the send arguments before bulky guidance.
    first = {"next_step": receipt.pop("next_step")} if "next_step" in receipt else {}
    print(json.dumps({**first, **extra, **receipt}, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
