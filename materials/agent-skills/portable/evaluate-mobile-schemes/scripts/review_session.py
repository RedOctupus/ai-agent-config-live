"""One optional local review session. GET requests never perform writes."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import threading
import time


def launch(root, *, port=0):
    folder = root/"review"
    url = folder/"view.url"
    lock = folder/".session.lock"
    log = folder/"view.log"
    if any(path.is_symlink() for path in (lock, url, log)):
        raise ValueError("视件路径异常")
    # The session inherits this lock. A resumed run can keep its original URL.
    with lock.open("a") as lease:
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return url.read_text().strip()
        url.unlink(missing_ok=True)
        with log.open("a") as out:
            cmd = [sys.executable, str(Path(__file__).resolve()), str(root)]
            if port:
                cmd.append(str(port))
            child = subprocess.Popen(cmd,
                                     start_new_session=True, pass_fds=(lease.fileno(),),
                                     stdin=subprocess.DEVNULL, stdout=out, stderr=out)
        for _ in range(40):
            if url.is_file():
                return url.read_text().strip()
            if child.poll() is not None:
                break
            time.sleep(.05)
    raise RuntimeError("检查 review/view.log。可继续直接查看 review/review.md")


def launch_timer(root):
    """Keep the existing deadline and event loop alive without opening a view or port."""
    folder=root/"review"
    log=folder/"deadline.log"
    if folder.resolve()!=folder or log.is_symlink():
        raise ValueError("计时记录路径异常")
    fd=os.open(folder/".timer.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"r+") as lease:
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            return "原进程"
        with log.open("a") as out:
            read,write=os.pipe()
            try:
                child=subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),str(root),
                                        "--timer",str(write)],start_new_session=True,pass_fds=(fd,write),
                                       stdin=subprocess.DEVNULL,stdout=out,stderr=out)
            except BaseException:
                os.close(read)
                raise
            finally:
                os.close(write)
            try:
                import select
                if not select.select([read],[],[],3)[0] or os.read(read,1)!=b"1":
                    raise RuntimeError("未收到独立计时回执，请查 review/deadline.log")
            finally:
                os.close(read)
    return child.pid


def settle(root):
    from mobile_review import expire, snapshot
    with (root/".review.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state, specs = snapshot(root)
        expire(root, state, specs)


def watch(root, server=None):
    from mobile_review import snapshot
    while root.is_dir():
        try:
            state, specs = snapshot(root)
            if state.get("closed") or state.get("halt"):
                if server is None:
                    return
                # Keep the report and discussion available. A resume replaces the state file.
                path = root/"review/state.json"
                saved = path.stat().st_mtime_ns
                while path.stat().st_mtime_ns == saved:
                    time.sleep(1)
                continue
            remaining = state["deadline"] - time.time()
            if remaining <= 0:
                settle(root)
            else:
                if state.get("flow"):
                    from review_flow_support import Queue
                    try:
                        Queue(root,state,specs).tick()
                    except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
                        print(f"风险观察暂停，交稿线不变。{exc}",flush=True)
                time.sleep(min(remaining,1 if state.get("flow") else 30))
        except (ValueError, OSError, KeyError) as exc:
            if root.is_dir():
                print(f"保留已保存的报告。{exc}", flush=True)
                time.sleep(2)
    if server:
        server.shutdown()


def serve(root, port=0):
    from mobile_review import write
    from progress_view import create_server
    try:
        srv, url = create_server(root, port=port, objections=True)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        watch(root)
        return
    with srv:
        write(root/"review/view.url", url)
        print(f"{url} · pid {os.getpid()}", flush=True)
        threading.Thread(target=watch, args=(root, srv), daemon=True).start()
        srv.serve_forever()


if __name__ == "__main__":
    root=Path(sys.argv[1])
    if sys.argv[2:3]==["--timer"]:
        from mobile_review import snapshot
        snapshot(root)
        with os.fdopen(int(sys.argv[3]),"wb") as ready:
            ready.write(b"1")
        watch(root)
    else:
        serve(root,int(sys.argv[2]) if len(sys.argv)>2 else 0)
