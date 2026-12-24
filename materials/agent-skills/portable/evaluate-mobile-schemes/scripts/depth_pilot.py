"""Opt-in review suggestions. No device control, scoring or new delivery checks."""
import re

from classify_deductive import top_three
from review_report import human_scores
from rubric_ids import hard


# Read actual actions and grade conditions. A generic requirement to record video,
# an isolated landscape screenshot, or a repetition count is not a timing constraint.
TIMED = re.compile(
    r"连点|连击|双击|多指|同时按|并发|并行|竞态|乱序|迟到|先发后到|交错|逐帧|短暂|短窗口|"
    r"精确时序|同一帧|先后顺序|多点触控|(?:短时间?内|限时).{0,10}(?:操作|点击|触发|切换)|"
    r"快速(?:连续|反复|操作|切换|点击|点按|滑动)|连续(?:点按|点击|操作|朝向|切换|滑动)|"
    r"\d+\s*(?:ms|毫秒)|\d+\s*秒\s*内.{0,10}(?:点击|连|切换|操作|触发)|"
    r"rapid(?:ly)? (?:tap|switch)|double[- ]tap|concurrent|out.of.order", re.I)
DYNAMIC = re.compile(
    r"(?:导航|行驶|行进|移动|播放|运行|下载|加载|倒计时|动画|请求)(?:进行)?(?:期间|过程中|中|时)|"
    r"尚?未(?:到达|结束|完成|返回)|(?:反复|来回|连续).{0,14}(?:横竖屏|旋转|朝向)")
ACTION = re.compile(r"横竖屏|转屏|旋转|朝向|点击|点按|切换|暂停|滑动|触发|取消|改动字号|再次|移除")


def needs_script(spec):
    anchors = spec.get("anchors")
    fields = [spec.get(k) for k in ("rubric", "title", "requirement", "action")]
    if isinstance(anchors, dict):
        fields.extend(anchors.values())
    words = " ".join(v for v in fields if isinstance(v, str))
    return bool(TIMED.search(words) or (DYNAMIC.search(words) and ACTION.search(words)))


def start(specs):
    return {"script_first": [rid for rid, spec in specs.items() if needs_script(spec)]}


def suggest(state, specs):
    """Rank fresh opportunities. Revisiting an item only retires its reminder."""
    pilot = state["depth_pilot"]
    timed = pilot["script_first"]
    first_pass = pilot.get("after_initial")
    reviewed = set()
    if first_pass is not None:
        reviewed = {rid for rid, old, _ in state["changes"][first_pass:]
                    if old.get("tier") in (2, 3)}
    fixed = human_scores(state)
    rows = state["items"]
    candidates = []
    for rid, spec in specs.items():
        if rid in fixed or rid in reviewed or not top_three(spec):
            continue
        row = rows.get(rid, {})
        tier = row.get("tier")
        if tier != 2 and not (tier == 3 and row.get("inferred")):
            continue
        if row.get("cause") and not row.get("inferred"):
            continue
        candidates.append(rid)

    def priority(rid):
        spec, row = specs[rid], rows[rid]
        return (bool(hard(spec) or spec.get("hard_gate")), rid not in timed,
                row["tier"] != 3, not row.get("inferred"), not row.get("review"))

    candidates.sort(key=priority)
    return dict(script_first=timed, candidates=candidates, revisiting=first_pass is not None)
