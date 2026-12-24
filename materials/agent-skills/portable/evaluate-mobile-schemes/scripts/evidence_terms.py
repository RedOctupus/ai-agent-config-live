#!/usr/bin/env python3
"""统一禁词/过程词常量（I5：两门共用单一实现，禁词区分大小写）。"""
import re

# 内部标识：resource-id 式 / camelCase（区分大小写）/ 全大写日志 tag / ≥16位hex / bounds / 代码术语
JARGON = re.compile(r"[a-z_]+:[a-z0-9_<>*-]+|\b[a-z]+[A-Z][a-zA-Z]*\b|\b[A-Z][A-Z_]{3,}\b|[0-9a-f]{16,}|\[\d+,\d+\]|selector|DOM|aria-|data-")
# 过程词（评测内部叙述，不该进交付证据/理由）
PROCESS_WORDS = re.compile(r"历史\s*\d|本轮|未齐|补造|原档")
