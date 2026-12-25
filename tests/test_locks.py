"""ルートごとのロック（別々のプロセスの走査・プランの実行・取り消しなどを重ねない）のテスト。"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from webtest import TestApp

from conftest import write
from tag_keeper import cli, locks, mcp_server, scan
from tag_keeper.jobs import JobManager
from tag_keeper.locks import RootBusyError, lock_path, root_lock
from tag_keeper.mcp_server import AgentTools
from tag_keeper.tags import TagStore
from tag_keeper.web import server

pytestmark = pytest.mark.skipif(locks.fcntl is None, reason="flock の無い OS")

HOLDER = """
import sys, time
from pathlib import Path
from tag_keeper.locks import root_lock
with root_lock(Path(sys.argv[1]), "data", "走査"):
    print("ready", flush=True)
    time.sleep(60)
"""


@contextmanager
def held_by_another_process(db: Path) -> Iterator[subprocess.Popen[str]]:
    """別のプロセスに、ルート data のロックを持たせておく。"""
    proc = subprocess.Popen([sys.executable, "-c", HOLDER, str(db)], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout is not None and proc.stdout.readline().strip() == "ready"
        yield proc
    finally:
        proc.kill()
        proc.wait()
        proc.stdout.close()


@pytest.fixture
def setup(tmp_path: Path, root: Path) -> tuple[Path, Path, list[str]]:
    """走査まで済ませたカタログと設定。（設定ファイル, カタログ, CLI の共通の引数）を返す。"""
    for i in range(3):
        write(root / "docs" / f"{i}.txt", str(i))
    cfg = write(
        tmp_path / "config.toml",
        f'[[roots]]\nname = "data"\npath = "{root}"\n[plan]\nquarantine_dir = "{tmp_path / "q"}"\n[tags]\ndir = "{tmp_path / "tags"}"\n',
    )
    db = tmp_path / "data" / "catalog.db"
    base = ["--config", str(cfg), "--db", str(db)]
    assert cli.main([*base, "scan"]) == 0
    return cfg, db, base


def test_busy_root_is_refused_and_a_killed_holder_does_not_block(tmp_path: Path) -> None:
    db = tmp_path / "catalog.db"
    waited: list[str] = []
    with held_by_another_process(db) as proc:
        with pytest.raises(RootBusyError, match=f"走査、PID {proc.pid}"):
            with root_lock(db, "data", "取り消し", wait=0.3, on_wait=waited.append):
                raise AssertionError("ロックを取れてはいけない")
        assert waited == [f"走査、PID {proc.pid}"]
        # 別のルートは待たせない
        with root_lock(db, "別/ルート", "走査", wait=0):
            pass
        # 異常終了したプロセスのロックは残らない（ファイルは残る）
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait()
        with root_lock(db, "data", "取り消し", wait=5):
            assert lock_path(db, "data").exists()
    # 持ち主が例外で抜けても外れる
    with pytest.raises(KeyError):
        with root_lock(db, "data", "走査", wait=0):
            raise KeyError
    with root_lock(db, "data", "走査", wait=0):
        pass


def test_work_goes_on_without_a_lock_where_locks_are_not_available(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # ロックのファイルを置けない
    write(tmp_path / "locks", "ファイル")
    with root_lock(tmp_path / "catalog.db", "data", "走査", wait=0):
        pass
    # ロックに対応していないファイルシステム
    (tmp_path / "locks").unlink()

    def unsupported(*_a: object) -> None:
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(locks.fcntl, "flock", unsupported)
    with root_lock(tmp_path / "catalog.db", "data", "走査", wait=0):
        pass


def test_move_waits_for_a_scan_and_tags_follow_both_moves(
    setup: tuple[Path, Path, list[str]], root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """利用者が動かしたものを走査が拾っている間に、エージェントがもう一度動かしても、タグが取り残されない。"""
    cfg, db, base = setup
    tools = AgentTools(cfg, db)
    tools.add_tags("data", ["docs/0.txt"], ["大事"])
    (root / "docs" / "0.txt").rename(root / "docs" / "renamed.txt")
    walked, go = threading.Event(), threading.Event()
    walk = scan.walk_tree

    def slow_walk(top: Path, *args: object, **kwargs: object) -> scan.WalkResult:
        result = walk(top, *args, **kwargs)  # type: ignore[arg-type]
        if top == root and not walked.is_set():
            walked.set()
            go.wait(20)
        return result

    monkeypatch.setattr(scan, "walk_tree", slow_walk)
    scanning = threading.Thread(target=cli.main, args=([*base, "scan"],))
    scanning.start()
    assert walked.wait(20)
    moved: list[dict] = []
    moving = threading.Thread(target=lambda: moved.append(tools.move_items("data", [{"path": "docs/renamed.txt", "dest": "new/0.txt"}])))
    moving.start()
    time.sleep(0.5)
    assert (root / "docs" / "renamed.txt").exists()  # 走査が終わるまで動かさない
    go.set()
    scanning.join(20)
    moving.join(20)
    assert moved and moved[0]["done"] == ["docs/renamed.txt"]
    assert cli.main([*base, "scan"]) == 0
    assert TagStore(tmp_path / "tags").items_with("大事") == [("data", "new/0.txt")]


def test_undo_waits_until_the_quarantine_is_emptied(
    setup: tuple[Path, Path, list[str]], root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """消している途中のフォルダを、取り消しが元の場所へ戻さない。"""
    cfg, db, base = setup
    plan_id = AgentTools(cfg, db).delete_items("data", ["docs"])["plan_id"]
    from tag_keeper import plan

    deleting, go = threading.Event(), threading.Event()
    delete_tree = plan._delete_tree

    def slow_delete(path: Path, on_bytes: object) -> tuple[int, int]:
        (path / "0.txt").unlink()
        deleting.set()
        go.wait(20)
        return delete_tree(path, on_bytes)  # type: ignore[arg-type]

    monkeypatch.setattr(plan, "_delete_tree", slow_delete)
    codes: dict[str, int] = {}
    purging = threading.Thread(target=lambda: codes.update(purge=cli.main([*base, "purge", plan_id, "--yes"])))
    purging.start()
    assert deleting.wait(20)
    undoing = threading.Thread(target=lambda: codes.update(undo=cli.main([*base, "undo", plan_id, "--yes"])))
    undoing.start()
    time.sleep(0.5)
    go.set()
    purging.join(20)
    undoing.join(20)
    # 空にし終えた後なので、取り消しは「元に戻すものがない」と断る
    assert codes == {"purge": 0, "undo": 2}
    assert not (root / "docs").exists()


def test_agent_is_refused_without_side_effects_while_the_root_is_busy(
    setup: tuple[Path, Path, list[str]], root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, db, _base = setup
    tools = AgentTools(cfg, db)
    plan_id = tools.move_items("data", [{"path": "docs/0.txt", "dest": "docs/a.txt"}])["plan_id"]
    monkeypatch.setattr(mcp_server, "LOCK_WAIT", 0.2)
    with held_by_another_process(db):
        with pytest.raises(RootBusyError):
            tools.delete_items("data", ["docs/1.txt"])
        with pytest.raises(RootBusyError):
            tools.undo_plan(plan_id)
        # タグ付けと検索は待たせない
        assert tools.add_tags("data", ["docs/1.txt"], ["x"])["added"] == {"x": 1}
    assert (root / "docs" / "1.txt").exists() and (root / "docs" / "a.txt").exists()
    assert [p.stem for p in (db.parent / "plans").glob("*.toml")] == [plan_id]  # 実行しなかったプランを残さない


def test_web_job_waits_in_the_background_and_reports_it(
    setup: tuple[Path, Path, list[str]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, db, _base = setup
    settings, jobs = server.Settings(cfg, db), JobManager(tmp_path / "logs")
    app = TestApp(server.create_app(settings, jobs=jobs), extra_environ={"HTTP_HOST": "127.0.0.1:8090"})
    headers = {"Origin": "http://127.0.0.1:8090"}
    with held_by_another_process(db) as proc:
        app.post_json("/api/roots/data/refresh", {}, headers=headers)
        deadline = time.monotonic() + 10
        while not (job := app.get("/api/jobs/current").json["job"])["phases"] and time.monotonic() < deadline:
            time.sleep(0.02)
        assert job["status"] == "running" and [p["name"] for p in job["phases"]] == [server.WAIT_PHASE]
        assert app.get("/api/state").status_int == 200  # 待っている間も画面は応答する
        proc.kill()
        proc.wait()
        done = jobs.wait()
        assert done is not None and done.status == "done", done
    # 自動で始めたものは長く待たず、次の機会に回す
    monkeypatch.setattr(server, "LOCK_WAIT_AUTO", 0.2)
    with held_by_another_process(db):
        assert server.start_auto_refresh(settings, jobs, "data")
        done = jobs.wait()
        assert done is not None and done.status == "failed" and "ほかの処理" in str(done.error)
