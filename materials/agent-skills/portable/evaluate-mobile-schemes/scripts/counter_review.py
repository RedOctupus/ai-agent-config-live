"""A counterexample is a candidate until the lead checks its fit in a later submission."""
import secrets

from review_objections import digest
from tier3_review import attempted, require


def enabled(state):
    return state.get("flow")=="enforce" and state.get("workflow_release")=="3.1.2"


def provisional(trial):
    # Older resident views and timers understand 进行中. Keep the exact validated
    # counterexample separately, including order (only valid on a final claim).
    checks=[{k:v for k,v in check.items() if k!="order"} for check in trial["checks"]]
    return dict(trial,outcome="进行中",checks=checks)


def stage(state):
    """Run under the existing writer. Include accepted claims predating this hotfix."""
    if not enabled(state) or state.get("closed") or state.get("halt"):
        return
    reviews=state.setdefault("counter_reviews",{})
    for rid,row in state["items"].items():
        trial=row.get("tier3") or {}
        prev=reviews.get(rid)
        if prev and prev["revision"]==digest(row):
            continue
        if trial.get("outcome")=="反例":
            row=dict(row,tier3=provisional(trial))
            state["items"][rid]=row
        elif prev and row.get("tier")==2 and trial==provisional(prev["trial"]):
            # The observation, attached evidence or visual review changed.
            trial=prev["trial"]
        else:
            reviews.pop(rid,None)
            continue
        reviews[rid]=dict(token=secrets.token_hex(10),revision=digest(row),trial=trial)


def pending(state):
    return [rid for rid,r in state.get("counter_reviews",{}).items() if "decision" not in r]


def detail(state,specs,rid):
    r=state["counter_reviews"][rid]
    return dict(anchor=specs[rid]["anchors"]["3"],token=r["token"],**r["trial"],
                instruction="核原件。成立单独 put 本题 recheck，填 token、quote 原文关键句、check 序号从 1 起、verified 已核前提或交付范围、conflict 实际结果如何否定该句。缺证先补测，工具失败不算反例。")


def check(state,spec,rid,reply):
    r=state.get("counter_reviews",{}).get(rid)
    require(enabled(state) and r and "decision" not in r and isinstance(reply,dict)
            and r["revision"]==digest(state["items"].get(rid)) and reply.get("token")==r["token"],
            "复判须对应本题当前候选，先 flow detail --id "+rid)
    quote=reply.get("quote")
    anchor=spec["anchors"]["3"].strip()
    require(isinstance(quote,str) and len(quote.strip())>=min(4,len(anchor)) and quote.strip() in anchor,
            "quote 须摘录本题三档原文的相关条件")
    index=reply.get("check")
    require(type(index) is int and 1<=index<=len(r["trial"]["checks"]),"check 须指向候选原件序号，从 1 开始")
    verified,conflict=reply.get("verified"),reply.get("conflict")
    require(all(attempted(v) for v in (verified,conflict)) and verified.strip()!=conflict.strip(),
            "分别写 verified 已核前提或交付范围、conflict 实际结果与原文的冲突。未证实先补测")
    return r["trial"],dict(quote=quote.strip(),check=index,verified=verified.strip(),conflict=conflict.strip())
