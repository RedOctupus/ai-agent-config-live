"""Content-addressed copies of mutable originals. Only invoked while accepting a put."""
import hashlib
import os
from pathlib import Path
import re
import tempfile


def mutable(name, label):
    if not name.startswith("evidence/") or name.startswith("evidence/snapshots/"):
        return False
    p = Path(name)
    if label.startswith("固化"):
        return True
    ext = p.suffix.lower()
    if ext in {".log", ".jsonl", ".ndjson", ".csv", ".tsv", ".trace", ".har"}:
        return True
    if ext in {".jpg", ".jpeg", ".png", ".webp"}:
        return p.stem.lower() in {"latest", "current", "last", "live", "rolling"}
    if ext not in {"", ".txt", ".xml", ".json", ".out", ".md", ".yml", ".yaml", ".html"}:
        return False
    # Prefer explicit rolling names to sequence heuristics. A numbered screen
    # and its tree (e.g. S012-search-status.*) are independent originals.
    if re.search(r"(^|[-_.])(latest|current|live|rolling|shared)([-_.]|$)", p.stem, re.I):
        return True
    if re.search(r"(^|[-_.])([a-z]{0,4}\d+|(?:frame|screen|step|page|dump|tree)\d+)([-_.]|$)", p.stem, re.I):
        return False
    if ext in {".xml", ".json", ".txt"} and p.stem.lower() in {"dump", "tree", "layout", "ui", "hierarchy"}:
        return True
    if re.search(r"(^|[-_.])(last|output|results?|status|"
                 r"state|progress|requests?|responses?|logs?)([-_.]|$)", p.stem, re.I):
        return True
    return ext == ".json" and not re.search(r"dump|tree|layout|hierarchy|snapshot|identity|final|oracle", p.stem, re.I)


def pin(root, path, info):
    """Bound reads to the original length even when the producer keeps appending."""
    store = root / "evidence/snapshots"
    if store.is_symlink():
        raise OSError("快照目录异常")
    store.mkdir(exist_ok=True)
    h = hashlib.sha256()
    left = info.st_size
    with tempfile.NamedTemporaryFile(dir=store) as copy:
        with path.open("rb") as src:
            if not os.path.samestat(info, os.fstat(src.fileno())):
                raise OSError("读取期间原件已替换")
            while left:
                chunk = src.read(min(1024 * 1024, left))
                if not chunk:
                    raise OSError("读取期间原件被截断")
                h.update(chunk)
                copy.write(chunk)
                left -= len(chunk)
            end = os.fstat(src.fileno())
            if end.st_size == info.st_size and end.st_mtime_ns != info.st_mtime_ns:
                raise OSError("读取期间原件被改写")
        copy.flush()
        digest = h.hexdigest()
        folder = store / digest
        if folder.is_symlink():
            raise OSError("快照位置异常")
        folder.mkdir(exist_ok=True)
        # The writer holds the review lock. Reuse content across paths and regrades.
        saved = next(folder.iterdir(), None)
        if saved is None:
            saved = folder / path.name
            os.link(copy.name, saved)
        if saved.is_symlink() or not saved.is_file():
            raise OSError("快照文件异常")
        return str(saved.relative_to(root)), digest
