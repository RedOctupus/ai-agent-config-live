"""Load only this workspace's evaluation and consent code."""
from pathlib import Path
import sys

PROJECT=Path(__file__).resolve().parents[2]
SKILL=PROJECT/"skills/evaluate-mobile-schemes"
sys.path.insert(0,str(SKILL/"scripts"))
import mobile_review as m
from review_objections import scope
