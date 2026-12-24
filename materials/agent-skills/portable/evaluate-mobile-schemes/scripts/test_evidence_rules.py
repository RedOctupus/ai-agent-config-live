#!/usr/bin/env python3
"""Evidence classification rules shared by binder and delivery."""
from evidence_rules import can_use_text_evidence, caption_ok, code_level, preview_mode


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


def main():
    code_rubric = {"action": "源码与工程结构符合冻结约束"}
    ui_rubric = {"action": "探索页面筛选结果正确"}
    expect(code_level(code_rubric) is True, "source rubric not code-level")
    expect(code_level(ui_rubric) is False, "UI rubric became code-level")
    expect(can_use_text_evidence({}, code_rubric), "code-level TXT must be legal")
    expect(can_use_text_evidence({"evidence_mode": "textual"}, ui_rubric),
           "explicit textual alternative must be legal")
    expect(not can_use_text_evidence({}, ui_rubric),
           "plain UI item cannot silently bypass image evidence")

    expect(caption_ok({"kind": "png", "caption": "证行为｜看：计数文本"}), "caption rejected")
    expect(not caption_ok({"kind": "png", "caption": ""}), "empty caption accepted")
    expect(caption_ok({"kind": "txt"}), "TXT should not require image caption")
    expect(not caption_ok({"kind": "mp4", "caption": "   "}), "blank mp4 caption accepted")

    expect(preview_mode({"preview": "native"}) == "native", "native preview not honored")
    expect(preview_mode({}) == "service", "default preview should be service")
    print("EVIDENCE-RULES OK")


if __name__ == "__main__":
    main()
