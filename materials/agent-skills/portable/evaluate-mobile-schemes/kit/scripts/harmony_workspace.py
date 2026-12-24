#!/usr/bin/env python3
"""Prepare a fresh local Hvigor workspace from an authorized, unpacked source tree. No build or device access."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import tempfile

# Host Hvigor error 00306003 lists the allowed characters in the project path.
ALLOWED = re.compile(r"[-a-zA-Z0-9_.() @/]+")


def project_path(workspace, project):
    rel = Path(project)
    if not project or rel.is_absolute() or '..' in rel.parts:
        raise ValueError("工程应为工作区内的相对目录")
    path = (workspace / rel).resolve(strict=True)
    if not path.is_dir() or not path.is_relative_to(workspace.resolve(strict=True)):
        raise ValueError("工程不在本次工作区内")
    if not ALLOWED.fullmatch(str(path)):
        raise ValueError("Hvigor 工程实际路径含不支持的字符，先核工作区和工程目录名")
    return path


def inventory(source):
    files = {}
    for p in source.rglob("*"):
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise ValueError("源码含链接或特殊文件，先单独核对交付范围")
        if p.is_file():
            h = hashlib.sha256()
            with p.open("rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    h.update(chunk)
            files[p.relative_to(source)] = h.digest()
    if not files:
        raise ValueError("源码目录为空")
    return files


def prepare(source, project, parent=Path("/private/tmp")):
    if source.is_symlink() or not source.is_dir():
        raise ValueError("请指定已核对的真实源码目录")
    source = source.resolve(strict=True)
    parent = parent.resolve(strict=True)
    if parent.is_relative_to(source):
        raise ValueError("工作区不能位于输入目录内")
    expected = inventory(source)
    dest = Path(tempfile.mkdtemp(prefix="mobile-hvigor-", dir=parent))
    try:
        workspace = dest / "workspace"
        shutil.copytree(source, workspace, symlinks=True)
        project_path(workspace, project)
        if inventory(workspace) != expected:
            raise ValueError("复制后源码文件或内容不一致")
        return workspace
    except BaseException:
        shutil.rmtree(dest)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source", type=Path, help="创建一个本单专用、逐文件核对的临时副本")
    mode.add_argument("--check", type=Path, help="只核已有工作区中工程的实际路径")
    parser.add_argument("--project", required=True, help="官方检查器下的相对工程目录，根目录填 .")
    args = parser.parse_args()
    try:
        if args.check:
            print(project_path(args.check, args.project))
        else:
            print(prepare(args.source, args.project))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
