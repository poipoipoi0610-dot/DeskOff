"""User-local state. A crashed process releases its OS lock automatically."""
import contextlib
import json
import os
from pathlib import Path
import tempfile
import time


def user_directory():
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "DeskOff"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "deskoff"


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.journal = self.root / "session.json"
        self.config = self.root / "pairs.json"

    @staticmethod
    def read(path):
        try:
            with path.open(encoding="utf-8") as stream:
                return json.load(stream)
        except FileNotFoundError:
            return None

    def write(self, path, data):
        fd, tmp = tempfile.mkstemp(prefix=".pending-", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    @contextlib.contextmanager
    def locked(self):
        with (self.root / "operation.lock").open("a+b") as lock:
            if os.name == "nt":
                import msvcrt
                until = time.monotonic() + 60
                while True:
                    lock.seek(0)
                    try:
                        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() >= until:
                            raise RuntimeError("另一次显示操作仍在进行，请稍后重试。")
                        time.sleep(0.1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            yield
            # Closing the handle releases the region lock/flock on both platforms.
