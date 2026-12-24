"""Separate device ownership from the short judgement writer."""
from contextlib import contextmanager
import fcntl
import json
import os
import mobile_review as m

DEVICES={"script","act","segment","run","shot","record","dismiss","package","ready","launch"}


def path(folder):
    p=folder/".device.lock"
    m.need(p.resolve()==p and not p.is_symlink() and (not p.exists() or p.is_file()),"机位锁路径异常")
    return p


@contextmanager
def reserve(folder,command):
    fd=os.open(path(folder),os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"r+") as lease:
        try:
            fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("已有受管任务在执行。只读 status 或离线整理，禁止并发触机、重放或提前处理未决") from None
        lease.seek(0)
        lease.truncate()
        json.dump(dict(command=command,started=m.now(),pid=os.getpid()),lease)
        lease.flush()
        try:
            yield
        finally:
            lease.truncate(0)
            lease.flush()


def busy(folder):
    p=path(folder)
    if not p.exists():
        return None
    with p.open("r") as f:
        try:
            fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:
            try:
                return json.load(f)
            except ValueError:
                return dict(command="受管任务",status="启动或退出中")
    return None
