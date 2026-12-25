"""ルートごとのロック（走査と、プランの実行・取り消し・隔離を空にする処理を、同時に動かさない）。

CLI・Web の画面・MCP サーバーは別々のプロセスで動く。同じルートで重なると、互いの途中の状態を見て、
タグが前の場所に取り残されたり、消している途中のフォルダが元の場所に戻ったりする。

- カタログの隣の locks/ に、ルートごとに1つファイルを置き、OS のファイルロック（flock）を取る。
  プロセスが異常終了すれば OS が外すので、残ったファイルが次の処理を止めることは無い（ファイルは消さずに使い回す）。
- 待つ時間は呼び出し側で決める。時間内に取れなければ RootBusyError を投げ、何も変えない。
- ロックのファイルを作れない・ロックに対応していない場所では、警告してロックなしで続ける
  （ロックのためだけに、取り消しなどをできなくしない）。flock の無い OS でもロックなしで動く。
"""

from __future__ import annotations

import errno
import hashlib
import logging
import os
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

log = logging.getLogger(__name__)

# 取れるまで試し直す間隔（秒）
POLL_SECONDS = 0.1


class RootBusyError(RuntimeError):
    """同じルートで、ほかの処理が動いているときの例外（何も変えていない）。"""


def lock_path(db_path: Path, root_name: str) -> Path:
    """ルートのロックのファイル。名前はファイル名に使える形にし、重ならないようにハッシュを添える。"""
    slug = re.sub(r"[^\w.-]+", "_", root_name).strip("_")[-40:]
    digest = hashlib.sha256(root_name.encode("utf-8", "surrogateescape")).hexdigest()[:12]
    return Path(db_path).parent / "locks" / f"{slug}-{digest}.lock"


def _try_lock(fd: int) -> bool:
    """ロックを試みる。ほかが持っていれば False。対応していない場所では OSError。"""
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as e:
        if e.errno in (errno.EWOULDBLOCK, errno.EAGAIN):
            return False
        raise
    return True


def _holder(fd: int) -> str:
    """ロックを持っている処理の名前と PID（持ち主が書いたもの。読めなければ空）。"""
    try:
        return os.pread(fd, 200, 0).decode("utf-8", "replace").strip()
    except OSError:
        return ""


def _open(path: Path) -> tuple[int | None, bool]:
    """ロックのファイルを開き、1回だけロックを試みる。（開いたファイル, 取れたか）。ロックを使えなければ（None, False）。"""
    if fcntl is None:
        return None, False
    fd: int | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o666)
        return fd, _try_lock(fd)
    except OSError as e:
        log.warning("ルートのロックを使えません。ロックなしで続けます: %s（%s）", path, e.strerror)
        if fd is not None:
            os.close(fd)
        return None, False


@contextmanager
def root_lock(
    db_path: Path,
    root_name: str,
    what: str,
    *,
    wait: float | None = None,
    on_wait: Callable[[str], None] | None = None,
) -> Iterator[None]:
    """ルートのロックを持っている間だけ、中の処理を行う。

    同じプロセスの中でも、ロックは取るたびに別のものとして扱う（重ねて取ると自分を待つので、入れ子にしない）。

    Args:
        db_path: カタログのデータベース（ロックのファイルをこの隣に置く）。
        root_name: ルート名。
        what: 処理の名前（待っているほかの処理に見せる）。
        wait: 取れるまで待つ秒数。None なら取れるまで待つ。
        on_wait: 待ち始めるときに1回だけ、持ち主の説明を渡して呼ぶ。

    Raises:
        RootBusyError: wait 秒のうちに取れなかった。
    """
    fd, locked = _open(lock_path(db_path, root_name))
    if fd is None:
        yield
        return
    try:
        if not locked:
            who = _holder(fd) or "不明"
            if on_wait is not None and wait != 0:
                on_wait(who)
            deadline = None if wait is None else time.monotonic() + wait
            while not (locked := _try_lock(fd)):
                if deadline is not None and time.monotonic() >= deadline:
                    raise RootBusyError(
                        f"ルート {root_name} でほかの処理（{_holder(fd) or who}）が動いています。終わってから、もう一度試してください"
                    )
                time.sleep(POLL_SECONDS)
        try:
            os.ftruncate(fd, 0)
            os.pwrite(fd, f"{what}、PID {os.getpid()}".encode(), 0)
        except OSError:
            pass  # 持ち主の表示のためだけのもの。ディスクが一杯でも処理は続ける
        yield
    finally:
        if locked:
            # 子プロセスが同じファイルを引き継いでいても外れるように、閉じるだけでなく外す
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
