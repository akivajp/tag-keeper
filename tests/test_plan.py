"""整理プラン（作成・実行・取り消し）のテスト。"""

from __future__ import annotations

import errno
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from conftest import live_paths, write
from tag_keeper import plan as plan_module
from tag_keeper import rules
from tag_keeper import scan as scan_module
from tag_keeper.cli import main
from tag_keeper.config import HygieneConfig, SafetyConfig
from tag_keeper.plan import (
    Plan,
    PlanError,
    PlanOp,
    SnapshotError,
    apply_plan,
    build_plan,
    fingerprint,
    journal_path,
    load_plan,
    set_skips,
    undo_plan,
    write_plan,
)
from tag_keeper.hashing import hash_root
from tag_keeper.report import build_report
from tag_keeper.scan import scan_root
from tag_keeper.tags import TagStore

SAFETY = SafetyConfig(mass_missing_ratio=0.2, mass_missing_min=3)
HYGIENE = HygieneConfig(device_names=[], app_data_min_files=10_000)


class FakeSnapshots:
    """snapper の代わりに、撮影の呼び出しを記録する。"""

    def __init__(self, fail_pre: bool = False) -> None:
        self.calls: list[tuple[str, int | None, str]] = []
        self.fail_pre = fail_pre
        self.number = 100

    def pre(self, description: str) -> int:
        if self.fail_pre:
            raise SnapshotError("許可がありません")
        self.number += 1
        self.calls.append(("pre", None, description))
        return self.number

    def post(self, pre_number: int, description: str) -> int:
        self.number += 1
        self.calls.append(("post", pre_number, description))
        return self.number


@pytest.fixture
def tree(root: Path) -> Path:
    """整理候補と、残すべき書類が混ざったツリー。"""
    write(root / "docs" / "report.pdf", "keep me")
    write(root / "docs" / "~$report.docx", "lock")
    write(root / "docs" / "Thumbs.db", "junk")
    write(root / "Documents" / "DMMGames" / "a.dat", "game data")
    write(root / "Documents" / "DMMGames" / "sub" / "b.dat", "more game data")
    write(root / "Documents" / "letter.docx", "keep me too")
    (root / "empty").mkdir()
    return root


def make_plan(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> tuple[Plan, Path]:
    """走査してからプランを作り、ファイルに書いて読み直す（実際の使い方と同じ経路）。"""
    scan_root(conn, root_id, root, SAFETY)
    report = build_report(conn, root_id, "test", HYGIENE)
    plan_file = tmp_path / "plans" / "p.toml"
    write_plan(build_plan(report, "test", root), plan_file)
    return load_plan(plan_file), plan_file


def run_apply(conn: sqlite3.Connection, plan: Plan, tmp_path: Path, snapshot: FakeSnapshots | None = None):
    """隔離先と実行記録の置き場所をテスト用にして実行する。"""
    return apply_plan(
        conn,
        plan,
        quarantine_dir=tmp_path / "quarantine",
        journal_dir=tmp_path / "journal",
        snapshot=snapshot,
    )


def test_plan_lists_findings_and_round_trips(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    plan, plan_file = make_plan(conn, root_id, tree, tmp_path)
    paths = {op.path for op in plan.ops}
    assert paths == {"docs/~$report.docx", "docs/Thumbs.db", "Documents/DMMGames", "empty"}
    game = next(op for op in plan.ops if op.path == "Documents/DMMGames")
    assert (game.is_dir, game.files, game.size) == (True, 2, len("game data") + len("more game data"))
    # 1操作が1行なので、行を消せばプランから外せる
    lines = plan_file.read_text(encoding="utf-8").splitlines()
    plan_file.write_text("\n".join(l for l in lines if "Thumbs.db" not in l) + "\n", encoding="utf-8")
    assert "docs/Thumbs.db" not in {op.path for op in load_plan(plan_file).ops}


def test_plan_can_filter_categories(conn: sqlite3.Connection, root_id: int, tree: Path) -> None:
    scan_root(conn, root_id, tree, SAFETY)
    report = build_report(conn, root_id, "test", HYGIENE)
    plan = build_plan(report, "test", tree, [rules.CAT_OS_JUNK])
    assert [op.path for op in plan.ops] == ["docs/Thumbs.db"]


def test_plan_leaves_out_items_that_need_review(conn: sqlite3.Connection, root_id: int, root: Path) -> None:
    write(root / "plan.xlsx", "mine")
    write(root / "plan (1).xlsx", "theirs")
    scan_root(conn, root_id, root, SAFETY)
    hash_root(conn, root_id, root)
    report = build_report(conn, root_id, "test", HYGIENE)
    assert build_plan(report, "test", root).ops == []
    assert [op.path for op in build_plan(report, "test", root, include_review=True).ops] == ["plan (1).xlsx"]


def test_plan_file_survives_awkward_names(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    name = 'odd "name" \\ with\ttab.tmp'
    write(root / "dir" / name)
    plan, _ = make_plan(conn, root_id, root, tmp_path)
    assert [op.path for op in plan.ops] == [f"dir/{name}"]


def test_load_plan_rejects_paths_outside_the_root(tmp_path: Path) -> None:
    bad = write(
        tmp_path / "bad.toml",
        'id = "x"\nroot = "r"\nroot_path = "/tmp/r"\ncreated_at = "t"\n'
        'ops = [{ action = "quarantine", path = "../etc", is_dir = true, files = 0, size = 0, inode = 1, mtime_ns = 1 }]\n',
    )
    with pytest.raises(PlanError):
        load_plan(bad)


def test_apply_moves_to_quarantine_and_keeps_the_rest(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    plan, _ = make_plan(conn, root_id, tree, tmp_path)
    snaps = FakeSnapshots()
    result = run_apply(conn, plan, tmp_path, snaps)

    assert len(result.done) == 4 and not result.skipped
    q = tmp_path / "quarantine" / plan.id
    assert (q / "Documents" / "DMMGames" / "sub" / "b.dat").read_text() == "more game data"
    assert (q / "docs" / "Thumbs.db").exists()
    assert (tree / "docs" / "report.pdf").exists() and (tree / "Documents" / "letter.docx").exists()
    assert not (tree / "Documents" / "DMMGames").exists()
    # 前後のスナップショットが対になっている
    assert [c[0] for c in snaps.calls] == ["pre", "post"]
    assert snaps.calls[1][1] == result.pre_snapshot
    # カタログも更新済みなので、次の走査で「消えた」ものは出ない
    assert live_paths(conn, root_id) == {"docs/report.pdf", "Documents/letter.docx"}
    res = scan_root(conn, root_id, tree, SAFETY)
    assert (res.added, res.gone, res.held) == (0, 0, 0)


def test_quarantining_most_files_does_not_trip_the_safety_valve(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path
) -> None:
    for i in range(20):
        write(root / "Documents" / "DMMGames" / f"{i}.dat", str(i))
    write(root / "keep.pdf")
    plan, _ = make_plan(conn, root_id, root, tmp_path)
    run_apply(conn, plan, tmp_path)
    res = scan_root(conn, root_id, root, SAFETY)
    assert (res.gone, res.held) == (0, 0)


def test_apply_skips_items_changed_since_the_plan(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    plan, _ = make_plan(conn, root_id, tree, tmp_path)
    # フォルダの中にファイルが増えた / ファイルが別のものに置き換わった
    write(tree / "Documents" / "DMMGames" / "new.sav", "saved game")
    # 消してから作り直すと、ファイルシステムによっては同じ inode 番号が再利用される（ext4 など）。
    # 古いファイルがあるうちに別名で作ってから置き換え、必ず別の inode にする
    write(tree / "docs" / "Thumbs.db.new", "junk")
    os.replace(tree / "docs" / "Thumbs.db.new", tree / "docs" / "Thumbs.db")
    result = run_apply(conn, plan, tmp_path)

    skipped = {o.path: o.detail for o in result.skipped}
    assert skipped == {
        "Documents/DMMGames": "プランの作成後に変更された",
        "docs/Thumbs.db": "別のものに置き換わった",
    }
    assert (tree / "Documents" / "DMMGames" / "new.sav").exists()


def test_snapshot_failure_moves_nothing(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    plan, _ = make_plan(conn, root_id, tree, tmp_path)
    with pytest.raises(SnapshotError):
        run_apply(conn, plan, tmp_path, FakeSnapshots(fail_pre=True))
    assert (tree / "Documents" / "DMMGames" / "a.dat").exists()
    assert not journal_path(tmp_path / "journal", plan.id).exists()


def test_undo_restores_files_and_catalog_records(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    plan, _ = make_plan(conn, root_id, tree, tmp_path)
    conn.execute("UPDATE entries SET sha256 = 'abc' WHERE relpath = 'Documents/DMMGames/a.dat'")
    conn.commit()
    before = live_paths(conn, root_id, files_only=False)
    run_apply(conn, plan, tmp_path)

    snaps = FakeSnapshots()
    result = undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=snaps)
    assert len(result.done) == 4 and not result.skipped
    assert (tree / "Documents" / "DMMGames" / "sub" / "b.dat").read_text() == "more game data"
    assert [c[0] for c in snaps.calls] == ["pre", "post"]
    assert not (tmp_path / "quarantine" / plan.id).exists()  # 空になった隔離先は片付ける
    # 隔離前の行が生き返り、ハッシュなどの記録を引き継いでいる
    assert live_paths(conn, root_id, files_only=False) == before
    row = conn.execute("SELECT sha256 FROM entries WHERE relpath = 'Documents/DMMGames/a.dat' AND gone_at IS NULL").fetchone()
    assert row["sha256"] == "abc"
    res = scan_root(conn, root_id, tree, SAFETY)
    assert (res.added, res.moved, res.gone) == (0, 0, 0)
    # 2回目の取り消しでは、戻すものが無い
    with pytest.raises(PlanError):
        undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=None)


def test_undo_does_not_overwrite_new_files(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    plan, _ = make_plan(conn, root_id, tree, tmp_path)
    run_apply(conn, plan, tmp_path)
    write(tree / "docs" / "Thumbs.db", "regenerated by Windows")
    result = undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=None)
    assert {o.path: o.detail for o in result.skipped} == {"docs/Thumbs.db": "元の場所に別のものがある"}
    assert (tree / "docs" / "Thumbs.db").read_text() == "regenerated by Windows"
    assert (tmp_path / "quarantine" / plan.id / "docs" / "Thumbs.db").read_text() == "junk"


def test_cli_apply_reports_moves_and_quarantine_separately(
    tmp_path: Path, tree: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """移動・改名は「隔離」と言わず、隔離したものと分けて数える。"""
    from tag_keeper.plan import ACTION_MOVE, ACTION_QUARANTINE, CAT_MOVE, Plan, PlanOp, fingerprint, write_plan

    cfg = write(
        tmp_path / "c.toml",
        f'[[roots]]\nname = "data"\npath = "{tree}"\n'
        f'[hygiene]\ndevice_names = []\n[plan]\nquarantine_dir = "{tmp_path / "quarantine"}"\nsnapper_config = ""\n',
    )
    common = ["--config", str(cfg), "--db", str(tmp_path / "catalog.db")]
    assert main([*common, "scan"]) == 0
    plan = Plan(id="mixed", root="data", root_path=tree, created_at="t")
    for action, rel, dest in ((ACTION_MOVE, "docs/report.pdf", "archive/report.pdf"), (ACTION_QUARANTINE, "docs/Thumbs.db", "")):
        fp = fingerprint(tree / rel)
        assert fp is not None
        plan.ops.append(PlanOp(action, rel, False, fp.files, fp.size, fp.inode, fp.mtime_ns, CAT_MOVE if dest else "一時", "t", dest=dest))
    plan_file = tmp_path / "mixed.toml"
    write_plan(plan, plan_file)

    assert main([*common, "apply", str(plan_file)]) == 0
    out = capsys.readouterr().out
    assert "隔離（" in out and "移動・改名（" in out and "実行できる 2 件" in out
    assert main([*common, "apply", str(plan_file), "--yes"]) == 0
    # ログは rich が標準エラーに出す（幅で折り返すので、空白を詰めて比べる）
    err = "".join(capsys.readouterr().err.split())
    assert "隔離した1件" in err and "移動・改名した1件" in err
    assert (tree / "archive" / "report.pdf").exists()


def test_cli_plan_apply_undo(tmp_path: Path, tree: Path) -> None:
    quarantine = tmp_path / "quarantine"
    cfg = write(
        tmp_path / "c.toml",
        f'[[roots]]\nname = "data"\npath = "{tree}"\n'
        f'[hygiene]\ndevice_names = []\n[plan]\nquarantine_dir = "{quarantine}"\nsnapper_config = ""\n',
    )
    db = tmp_path / "catalog.db"
    common = ["--config", str(cfg), "--db", str(db)]
    plan_file = tmp_path / "plan.toml"

    assert main([*common, "scan"]) == 0
    assert main([*common, "plan", "data", "--category", "os-junk", "-o", str(plan_file)]) == 0
    # --yes が無ければ確認だけで、何も動かさない
    assert main([*common, "apply", str(plan_file)]) == 0
    assert (tree / "docs" / "Thumbs.db").exists()

    assert main([*common, "apply", str(plan_file), "--yes"]) == 0
    assert not (tree / "docs" / "Thumbs.db").exists()
    assert (tree / "Documents" / "DMMGames" / "a.dat").exists()  # 指定しなかったカテゴリは残る

    assert main([*common, "undo", str(plan_file)]) == 0
    assert not (tree / "docs" / "Thumbs.db").exists()
    assert main([*common, "undo", str(plan_file), "--yes"]) == 0
    assert (tree / "docs" / "Thumbs.db").read_text() == "junk"


def test_cli_unknown_category_fails(tmp_path: Path, tree: Path) -> None:
    common = ["--config", str(tmp_path / "none.toml"), "--db", str(tmp_path / "c.db")]
    assert main([*common, "scan", str(tree)]) == 0
    assert main([*common, "plan", str(tree), "--category", "nope"]) == 2



# --- 移動・改名（整理の提案から作るプラン） ---


def make_move_plan(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, moves: list[tuple[str, str]]) -> Plan:
    """移動・改名のプランを作り、書いて読み直す。"""
    from tag_keeper.plan import ACTION_MOVE, CAT_MOVE, PlanOp, fingerprint

    scan_root(conn, root_id, root, SAFETY)
    plan = Plan("20260101-000000-test-organize", "test", root, "t")
    for src, dest in moves:
        fp = fingerprint(root / src)
        plan.ops.append(PlanOp(ACTION_MOVE, src, False, fp.files, fp.size, fp.inode, fp.mtime_ns, CAT_MOVE, "", dest=dest))
    write_plan(plan, tmp_path / "plans" / "m.toml")
    return load_plan(tmp_path / "plans" / "m.toml")


def test_move_plan_renames_and_follows_catalog_and_tags(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path
) -> None:
    from tag_keeper.tags import TagStore

    write(root / "inbox" / "downloadfile.pdf", "statement")
    write(root / "bank" / "old.pdf", "old")
    conn.execute("UPDATE entries SET sha256 = 'abc'")  # 走査前なので何も起きない
    plan = make_move_plan(conn, root_id, root, tmp_path, [("inbox/downloadfile.pdf", "bank/2025/20250414_明細書.pdf")])
    conn.execute("UPDATE entries SET sha256 = 'abc' WHERE relpath = 'inbox/downloadfile.pdf'")
    conn.commit()
    tags = TagStore(tmp_path / "tags", host="t")
    tags.add("test", ["inbox/downloadfile.pdf"], "相手:Revolut")

    result = apply_plan(conn, plan, quarantine_dir=tmp_path / "q", journal_dir=tmp_path / "journal", snapshot=None, tags=tags)
    assert len(result.done) == 1
    assert (root / "bank" / "2025" / "20250414_明細書.pdf").read_text() == "statement"  # 無いフォルダは作る
    # カタログの行（ハッシュ）とタグが新しいパスへ移り、移動の履歴も残る
    row = conn.execute("SELECT sha256 FROM entries WHERE relpath = 'bank/2025/20250414_明細書.pdf' AND gone_at IS NULL").fetchone()
    assert row["sha256"] == "abc"
    assert conn.execute("SELECT old_relpath, source FROM moves").fetchone()[:] == ("inbox/downloadfile.pdf", "plan")
    assert tags.tags_of("test", "bank/2025/20250414_明細書.pdf")["direct"][0]["tag"] == "相手:Revolut"
    res = scan_root(conn, root_id, root, SAFETY)
    assert (res.added, res.moved, res.gone) == (0, 0, 0)  # カタログは更新済みなので、走査で何も起きない

    undone = undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=None, tags=tags)
    assert len(undone.done) == 1
    assert (root / "inbox" / "downloadfile.pdf").exists()
    assert (root / "bank" / "old.pdf").exists()  # 移動先のフォルダは片付けない（利用者のフォルダ）
    assert tags.tags_of("test", "inbox/downloadfile.pdf")["direct"][0]["tag"] == "相手:Revolut"
    assert conn.execute("SELECT sha256 FROM entries WHERE relpath = 'inbox/downloadfile.pdf' AND gone_at IS NULL").fetchone()["sha256"] == "abc"


def test_move_never_overwrites(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    write(root / "inbox" / "a.pdf", "new")
    plan = make_move_plan(conn, root_id, root, tmp_path, [("inbox/a.pdf", "done/a.pdf")])
    write(root / "done" / "a.pdf", "existing")
    result = apply_plan(conn, plan, quarantine_dir=tmp_path / "q", journal_dir=tmp_path / "journal", snapshot=None)
    assert [o.detail for o in result.skipped] == ["移動先に同じ名前のものがある"]
    assert (root / "done" / "a.pdf").read_text() == "existing"


def test_move_plan_rejects_names_the_cloud_cannot_store(tmp_path: Path) -> None:
    bad = write(
        tmp_path / "bad.toml",
        'id = "x"\nroot = "r"\nroot_path = "/tmp/r"\ncreated_at = "t"\n'
        'ops = [{ action = "move", path = "a.pdf", dest = "b?.pdf", is_dir = false, files = 1, size = 1, inode = 1, mtime_ns = 1 }]\n',
    )
    with pytest.raises(PlanError, match="使えない文字"):
        load_plan(bad)


# ---------- バグ調査（v0.9.1）で見つかったものの回帰テスト ----------


def test_empty_folder_with_files_the_scan_skips_is_not_quarantined(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path
) -> None:
    """走査で除外したファイルだけを持つフォルダは、カタログでは空に見えても、隔離しない（中のファイルごと消えるため）。"""
    write(root / "keep.txt", "keep")
    write(root / "work" / "thesis.partial", "100 pages of draft")
    (root / "really-empty" / "sub").mkdir(parents=True)
    scan_root(conn, root_id, root, SAFETY, exclude=["*.partial"])
    report = build_report(conn, root_id, "test", HYGIENE)
    plan = build_plan(report, "test", root, [rules.CAT_EMPTY_DIR])
    assert [op.path for op in plan.ops] == ["really-empty/sub"]  # 本当に空のもの（最も深いもの）だけ
    # 前の版で作ったプラン（空フォルダとして work を含む）でも、実行の直前にディスクで確かめて飛ばす
    from tag_keeper.plan import ACTION_QUARANTINE, PlanOp, fingerprint

    fp = fingerprint(root / "work")
    assert fp is not None
    plan.ops = [PlanOp(ACTION_QUARANTINE, "work", True, fp.files, fp.size, fp.inode, fp.mtime_ns, rules.CAT_EMPTY_DIR, "中身が無い")]
    result = run_apply(conn, plan, tmp_path)
    assert result.done == [] and result.skipped[0].detail == "空ではない（走査の対象外のものがある）"
    assert (root / "work" / "thesis.partial").exists()


def test_quarantined_items_take_their_tags_along_and_undo_brings_them_back(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path
) -> None:
    """隔離したアイテムのタグはパスに残さない（後で同じパスに来た別のファイルに付かない）。取り消せば戻る。"""
    from tag_keeper.tags import TagStore

    write(root / "docs" / "invoice.pdf", "invoice")
    write(root / "scan001.pdf", "photo of a cat")
    write(root / "keep.txt", "keep")
    store = TagStore(tmp_path / "tags", host="t")
    store.add("test", ["docs/invoice.pdf"], "種別:請求書", source="suggested")
    plan, _ = make_plan(conn, root_id, root, tmp_path)
    plan.ops = [op for op in plan.ops if op.path == "docs/invoice.pdf"] or plan.ops
    from tag_keeper.plan import ACTION_QUARANTINE, PlanOp, fingerprint

    fp = fingerprint(root / "docs" / "invoice.pdf")
    assert fp is not None
    plan.ops = [PlanOp(ACTION_QUARANTINE, "docs/invoice.pdf", False, fp.files, fp.size, fp.inode, fp.mtime_ns, "削除", "test")]
    apply_plan(conn, plan, quarantine_dir=tmp_path / "quarantine", journal_dir=tmp_path / "journal", snapshot=None, tags=store)
    assert store.tags_of("test", "docs/invoice.pdf")["direct"] == []
    # 別のファイルが同じパスに来ても、古いタグは付かない
    os.rename(root / "scan001.pdf", root / "docs" / "invoice.pdf")
    assert store.tags_of("test", "docs/invoice.pdf")["direct"] == []
    os.rename(root / "docs" / "invoice.pdf", root / "scan001.pdf")
    # 取り消すと、タグも元の出所のまま戻る
    undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=None, tags=store)
    assert store.tags_of("test", "docs/invoice.pdf")["direct"] == [{"tag": "種別:請求書", "source": "suggested"}]


def test_broken_journal_line_does_not_block_listing_or_undo(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    """実行記録の最後の行が欠けても（書き込み中の電源断など）、一覧は出せて、読める記録の分は取り消せる。"""
    from tag_keeper.plan import list_plans, plan_info

    plan, plan_file = make_plan(conn, root_id, tree, tmp_path)
    run_apply(conn, plan, tmp_path)
    journal = journal_path(tmp_path / "journal", plan.id)
    with journal.open("a", encoding="utf-8") as f:
        f.write('{"at": "2026-11-08T00:00:00+00:00", "event": "fin')
    assert plan_info(plan_file, tmp_path / "journal").state == "applied"
    assert [p.id for p in list_plans(plan_file.parent, tmp_path / "journal")] == [plan.id]
    result = undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=None)
    assert len(result.done) == len(plan.ops)
    assert (tree / "Documents" / "DMMGames" / "a.dat").exists()


def test_plan_aborted_before_moving_anything_can_be_run_again(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    """同期を止められずに中止した（何も動かしていない）プランは未実行に戻り、実行し直せる。"""
    from tag_keeper.plan import plan_info
    from tag_keeper.syncguard import SyncError

    class Stubborn:
        name = "test"

        def needs_pause(self, children: object) -> bool:
            return True

        def pause(self) -> bool:
            raise SyncError("止まりません")

    plan, plan_file = make_plan(conn, root_id, tree, tmp_path)
    with pytest.raises(SyncError):
        apply_plan(conn, plan, quarantine_dir=tmp_path / "quarantine", journal_dir=tmp_path / "journal", snapshot=None, sync=Stubborn())  # type: ignore[arg-type]
    assert plan_info(plan_file, tmp_path / "journal").state == "draft"
    run_apply(conn, plan, tmp_path)
    assert plan_info(plan_file, tmp_path / "journal").state == "applied"


def test_move_into_a_symlink_that_leaves_the_root_is_refused(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path
) -> None:
    """移動先の途中に、ルートの外を指すシンボリックリンクがあれば移さない（プランを手で書き換えた場合も）。"""
    from tag_keeper.plan import ACTION_MOVE, PlanOp, fingerprint

    outside = tmp_path / "outside"
    outside.mkdir()
    write(root / "a.pdf", "a")
    (root / "link").symlink_to(outside)
    scan_root(conn, root_id, root, SAFETY)
    fp = fingerprint(root / "a.pdf")
    assert fp is not None
    plan = Plan(id="m1", root="test", root_path=root, created_at="t")
    plan.ops = [PlanOp(ACTION_MOVE, "a.pdf", False, fp.files, fp.size, fp.inode, fp.mtime_ns, "整理", "test", dest="link/a.pdf")]
    result = run_apply(conn, plan, tmp_path)
    assert result.skipped[0].detail == "移動先がルートの外を指している"
    assert (root / "a.pdf").exists() and not (outside / "a.pdf").exists()


def test_move_onto_a_name_that_differs_only_in_case_is_refused(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path
) -> None:
    """OneDrive は大文字・小文字を区別しないので、それだけが違う名前のある場所へは移さない。"""
    from tag_keeper.plan import ACTION_MOVE, PlanOp, fingerprint

    write(root / "A" / "Report.pdf", "mine")
    write(root / "B" / "report.pdf", "theirs")
    scan_root(conn, root_id, root, SAFETY)
    fp = fingerprint(root / "A" / "Report.pdf")
    assert fp is not None
    plan = Plan(id="m2", root="test", root_path=root, created_at="t")
    plan.ops = [PlanOp(ACTION_MOVE, "A/Report.pdf", False, fp.files, fp.size, fp.inode, fp.mtime_ns, "整理", "test", dest="B/Report.pdf")]
    # 大文字・小文字を区別しないファイルシステム（macOS など）では、同じ名前のものとして断る
    same_name = (root / "B" / "Report.pdf").exists()
    expected = "移動先に同じ名前のものがある" if same_name else "移動先に大文字・小文字だけが違う名前のものがある"
    assert run_apply(conn, plan, tmp_path).skipped[0].detail == expected
    assert (root / "B" / "report.pdf").read_text(encoding="utf-8") == "theirs"
    # 大文字・小文字だけの改名（自分自身）は許す
    assert rules.case_conflict(root, "A/report.pdf", "A/Report.pdf") is None
    assert rules.case_conflict(root, "b/new.pdf") == "B"


# ---------- 隔離を空にする（F-PL-3） ----------


def test_purge_deletes_quarantined_items_for_good(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    """隔離したものを完全に消す。前後のスナップショットを撮り、消したものは取り消しの対象から外れる。"""
    from tag_keeper.plan import plan_state, purge_quarantine, purgeable

    plan, _ = make_plan(conn, root_id, tree, tmp_path)
    run_apply(conn, plan, tmp_path)
    journal = journal_path(tmp_path / "journal", plan.id)
    quarantine = tmp_path / "quarantine" / plan.id
    assert quarantine.exists() and len(purgeable(journal)) == len(plan.ops)
    # 隔離先の中のリンクは、たどらずにリンクだけを消す
    outside = write(tmp_path / "outside" / "keep.txt", "must survive")
    (quarantine / "Documents" / "DMMGames" / "link").symlink_to(outside.parent)

    snaps = FakeSnapshots()
    result = purge_quarantine(plan.id, journal_dir=tmp_path / "journal", snapshot=snaps)

    assert result.removed == len(plan.ops) and not result.failed
    assert not quarantine.exists() and outside.exists()
    assert [c[0] for c in snaps.calls] == ["pre", "post"]
    assert purgeable(journal) == [] and plan_state(journal)[0] == "purged"
    with pytest.raises(PlanError):
        undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=None)
    with pytest.raises(PlanError):  # 2回目は空にするものが無い
        purge_quarantine(plan.id, journal_dir=tmp_path / "journal", snapshot=None)


def test_purge_after_a_partial_undo_keeps_the_restored_items(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    """一部を元に戻した後に空にしても、戻したものには触れない。手で消した隔離も、空にしたものとして記録する。"""
    from tag_keeper.plan import purge_quarantine, purgeable

    plan, _ = make_plan(conn, root_id, tree, tmp_path)
    run_apply(conn, plan, tmp_path)
    quarantine = tmp_path / "quarantine" / plan.id
    (quarantine / "docs" / "Thumbs.db").unlink()  # 利用者が手で消した
    write(tree / "docs" / "~$report.docx", "new lock")  # 元の場所に新しいものができて、戻せないもの
    undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=None)
    assert (tree / "Documents" / "DMMGames" / "a.dat").exists()  # これは戻った
    left = purgeable(journal_path(tmp_path / "journal", plan.id))
    assert {i.path for i in left} == {"docs/~$report.docx", "docs/Thumbs.db"}
    result = purge_quarantine(plan.id, journal_dir=tmp_path / "journal", snapshot=None)
    assert result.removed == 2
    assert (tree / "Documents" / "DMMGames" / "a.dat").exists() and (tree / "docs" / "~$report.docx").read_text() == "new lock"


def test_cli_purge_needs_yes(tmp_path: Path, tree: Path) -> None:
    cfg = write(
        tmp_path / "config.toml",
        f'[[roots]]\nname = "t"\npath = "{tree}"\n[hygiene]\ndevice_names = []\n'
        f'[plan]\nquarantine_dir = "{tmp_path / "q"}"\nsnapper_config = ""\n[tags]\ndir = "{tmp_path / "tags"}"\n',
    )
    db = tmp_path / "data" / "catalog.db"
    base = ["--config", str(cfg), "--db", str(db)]
    assert main([*base, "scan"]) == 0
    assert main([*base, "plan", "t", "--category", "os-junk", "-o", str(tmp_path / "p.toml")]) == 0
    assert main([*base, "apply", str(tmp_path / "p.toml"), "--yes"]) == 0
    plan_id = load_plan(tmp_path / "p.toml").id
    assert main([*base, "purge", plan_id]) == 0
    assert (tmp_path / "q" / plan_id / "docs" / "Thumbs.db").exists()  # 確認だけ
    assert main([*base, "purge", plan_id, "--yes"]) == 0
    assert not (tmp_path / "q" / plan_id).exists()


def test_plan_leaves_out_files_changed_since_the_scan(conn: sqlite3.Connection, root_id: int, root: Path) -> None:
    """候補の判定は走査の時点のもの。その後に変わったファイル（空だったファイルに中身を書いた、など）はプランに入れない。"""
    write(root / "docs" / "draft.txt", "")  # 走査の時点では空
    write(root / "docs" / "empty.txt", "")
    write(root / "docs" / "other.txt", "keep")
    scan_root(conn, root_id, root, SAFETY)
    write(root / "docs" / "draft.txt", "走査の後に書いた大事な下書き")
    plan = build_plan(build_report(conn, root_id, "test", HYGIENE), "test", root)  # 走査し直さずに作る
    assert [(op.path, op.category) for op in plan.ops] == [("docs/empty.txt", rules.CAT_EMPTY_FILE)]


def test_copy_is_kept_when_its_original_is_gone_or_changed(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    """「元と内容が同じ複製」は、元が今もそのままあるときだけ隔離する（元が消えれば、複製が唯一の版になる）。"""
    for name in ("a", "b", "c"):
        write(root / "docs" / f"{name}.pdf", f"same {name}")
        write(root / "docs" / f"{name} (1).pdf", f"same {name}")
    scan_root(conn, root_id, root, SAFETY)
    hash_root(conn, root_id, root)
    plan_file = tmp_path / "plans" / "p.toml"
    write_plan(build_plan(build_report(conn, root_id, "test", HYGIENE), "test", root), plan_file)
    plan = load_plan(plan_file)  # 前提は、プランのファイルに書いて読み直しても残る
    assert sorted((op.path, op.requires) for op in plan.ops) == [(f"docs/{n} (1).pdf", f"docs/{n}.pdf") for n in ("a", "b", "c")]
    # プランを作った後に、a の元を消し、b の元を書き換えた
    (root / "docs" / "a.pdf").unlink()
    write(root / "docs" / "b.pdf", "edited after the plan")
    result = run_apply(conn, plan, tmp_path)
    assert [o.path for o in result.done] == ["docs/c (1).pdf"]
    assert {o.path: o.detail for o in result.skipped} == {
        "docs/a (1).pdf": "前提のファイル（docs/a.pdf）が無くなった",
        "docs/b (1).pdf": "前提のファイル（docs/b.pdf）が変更された",
    }
    assert (root / "docs" / "a (1).pdf").exists() and (root / "docs" / "b (1).pdf").exists()
    # 元が無くなった後に作るプランにも入らない
    assert build_plan(build_report(conn, root_id, "test", HYGIENE), "test", root).ops == []


def test_quarantine_is_journaled_before_tags_are_detached(conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path) -> None:
    """動かした直後に実行記録を書く。タグの切り離しの途中で失敗しても、取り消しで元に戻り、外したタグも付け直せる。"""
    from tag_keeper.tags import TagStore

    class Flaky(TagStore):
        fail = True

        def detach_attrs_under(self, root: str, base: str):  # タグを外した後で失敗する（ディスクの空きが無い、など）
            if self.fail:
                raise OSError(28, "No space left on device")
            return super().detach_attrs_under(root, base)

    plan, _ = make_plan(conn, root_id, tree, tmp_path)
    store = Flaky(tmp_path / "tags", host="t")
    first = plan.ops[0].path
    store.add("test", [first], "重要")
    with pytest.raises(OSError):
        apply_plan(conn, plan, quarantine_dir=tmp_path / "quarantine", journal_dir=tmp_path / "journal", snapshot=None, tags=store)
    assert not (tree / first).exists()
    # カタログは「消えた」になっていて、取り消すとファイルもタグも戻る
    assert first not in live_paths(conn, root_id, files_only=False)
    store.fail = False
    result = undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=None, tags=store)
    assert [o.path for o in result.done] == [first] and (tree / first).exists()
    assert [t["tag"] for t in store.tags_of("test", first)["direct"]] == ["重要"]
    assert first in live_paths(conn, root_id, files_only=False)


def test_subtree_matches_only_the_folder_and_what_is_inside(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    """フォルダを隔離したとき、名前が同じ文字で始まる隣のもの（a.b・a0・a_b）や、% や _ を含む名前を巻き込まない。"""
    from tag_keeper.plan import _subtree_sql

    for rel in ("a/x.txt", "a/sub/y.txt", "a.b/x.txt", "a0/x.txt", "a_b/x.txt", "a%/x.txt", "ab.txt"):
        write(root / rel)
    scan_root(conn, root_id, root, SAFETY)
    for base, expected in (("a", {"a", "a/x.txt", "a/sub", "a/sub/y.txt"}), ("a%", {"a%", "a%/x.txt"}), ("a_b", {"a_b", "a_b/x.txt"})):
        where, args = _subtree_sql(base)
        got = {r["relpath"] for r in conn.execute(f"SELECT relpath FROM entries WHERE root_id = ? AND {where}", (root_id, *args))}
        assert got == expected


def test_undo_leaves_a_different_file_at_the_destination(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    """動かした後に利用者が別の場所へ移し、同じ名前の別のファイルを置いていたら、取り消しでそれを動かさない。"""
    write(root / "a.txt", "original")
    plan = make_move_plan(conn, root_id, root, tmp_path, [("a.txt", "b.txt")])
    run_apply(conn, plan, tmp_path)
    (root / "b.txt").rename(root / "c.txt")
    write(root / "b.txt", "unrelated")
    scan_root(conn, root_id, root, SAFETY)

    result = undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=None)

    assert [o.done for o in result.outcomes] == [False] and "c.txt" in result.outcomes[0].detail
    assert (root / "b.txt").read_text() == "unrelated" and not (root / "a.txt").exists()


def test_undo_still_works_after_the_moved_file_was_edited(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    """動かした後に別名保存で書き換えられた（inode が変わった）だけなら、元へ戻せる。"""
    write(root / "a.txt", "original")
    plan = make_move_plan(conn, root_id, root, tmp_path, [("a.txt", "b.txt")])
    run_apply(conn, plan, tmp_path)
    os.replace(write(root / "b.tmp", "edited"), root / "b.txt")
    scan_root(conn, root_id, root, SAFETY)
    result = undo_plan(conn, plan.id, journal_dir=tmp_path / "journal", snapshot=None)
    assert result.outcomes[0].done and (root / "a.txt").read_text() == "edited"


def _move_op(root: Path, src: str, dest: str) -> PlanOp:
    """src を dest へ移す操作（今の状態を控えたもの）。"""
    fp = fingerprint(root / src)
    assert fp is not None
    return PlanOp("move", src, (root / src).is_dir(), fp.files, fp.size, fp.inode, fp.mtime_ns, dest=dest)


def _delete_op(root: Path, src: str) -> PlanOp:
    """src を隔離する操作（今の状態を控えたもの）。"""
    fp = fingerprint(root / src)
    assert fp is not None
    return PlanOp("quarantine", src, (root / src).is_dir(), fp.files, fp.size, fp.inode, fp.mtime_ns)


def test_apply_goes_on_when_a_parent_folder_became_a_file(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    write(root / "a" / "x.tmp")
    write(root / "b" / "y.tmp")
    scan_root(conn, root_id, root, SAFETY)
    plan = Plan("p1", "test", root, "", [_delete_op(root, "a/x.tmp"), _delete_op(root, "b/y.tmp")])
    # プランを作った後に、フォルダ a が同じ名前のファイルに置き換わった
    shutil.rmtree(root / "a")
    write(root / "a", "now a file")
    result = run_apply(conn, plan, tmp_path)
    assert [o.path for o in result.skipped] == ["a/x.tmp"]
    assert [o.path for o in result.done] == ["b/y.tmp"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root は権限の無いフォルダも読める")
def test_plan_and_apply_go_on_past_an_unreadable_folder(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    write(root / "a" / "x.tmp")
    write(root / "b" / "y.tmp")
    scan_root(conn, root_id, root, SAFETY)
    report = build_report(conn, root_id, "test", HYGIENE)
    full = build_plan(report, "test", root)
    (root / "a").chmod(0)
    try:
        assert [op.path for op in build_plan(report, "test", root).ops] == ["b/y.tmp"]
        result = run_apply(conn, full, tmp_path)
    finally:
        (root / "a").chmod(0o755)
    assert [o.path for o in result.done] == ["b/y.tmp"]
    assert [o.path for o in result.skipped] == ["a/x.tmp"]


@pytest.mark.parametrize("kind", ["move", "quarantine"])
def test_nothing_is_moved_when_the_journal_cannot_be_written(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    write(root / "a.txt", "precious")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    op = _move_op(root, "a.txt", "sub/b.txt") if kind == "move" else _delete_op(root, "a.txt")
    real = plan_module.append_jsonl

    def full_disk(path: Path, records) -> None:
        records = list(records)
        if records[0]["event"] == kind:
            raise OSError(errno.ENOSPC, "No space left on device")
        real(path, records)

    monkeypatch.setattr(plan_module, "append_jsonl", full_disk)
    with pytest.raises(PlanError, match="No space left"):
        run_apply(conn, Plan("p1", "test", root, "", [op]), tmp_path)
    # 記録の無い移動は取り消せないので、元の場所に戻っている
    assert (root / "a.txt").read_text(encoding="utf-8") == "precious"
    assert "a.txt" in live_paths(conn, root_id)


def test_undo_refuses_when_the_root_is_no_longer_there(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    write(root / "a.txt", "precious")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    run_apply(conn, Plan("p1", "test", root, "", [_delete_op(root, "a.txt")]), tmp_path)
    # ルートごと別の場所へ移した（または、マウントが外れた）
    root.rename(tmp_path / "moved-root")
    with pytest.raises(PlanError, match="ルートが見つかりません"):
        undo_plan(conn, "p1", journal_dir=tmp_path / "journal", snapshot=None)
    assert not root.exists()
    assert (tmp_path / "quarantine" / "p1" / "a.txt").exists()
    # 戻せば取り消せる
    (tmp_path / "moved-root").rename(root)
    assert len(undo_plan(conn, "p1", journal_dir=tmp_path / "journal", snapshot=None).done) == 1


def test_undo_restores_even_when_everything_was_quarantined(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    write(root / "a.txt")
    scan_root(conn, root_id, root, SAFETY)
    run_apply(conn, Plan("p1", "test", root, "", [_delete_op(root, "a.txt")]), tmp_path)
    assert not any(root.iterdir())
    undo_plan(conn, "p1", journal_dir=tmp_path / "journal", snapshot=None)
    assert (root / "a.txt").exists()


def test_apply_does_not_reach_outside_the_root_through_a_symlink(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    write(root / "a" / "x.tmp")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    plan = Plan("p1", "test", root, "", [_delete_op(root, "a/x.tmp")])
    # フォルダをルートの外へ移し、元の場所にシンボリックリンクを置いた（中のファイルの inode は変わらない）
    (root / "a").rename(tmp_path / "outside")
    (root / "a").symlink_to(tmp_path / "outside")
    result = run_apply(conn, plan, tmp_path)
    assert [o.detail for o in result.skipped] == ["ルートの外を指している"]
    assert (tmp_path / "outside" / "x.tmp").exists()


def test_undo_does_not_restore_outside_the_root_through_a_symlink(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path) -> None:
    write(root / "a" / "x.tmp")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    run_apply(conn, Plan("p1", "test", root, "", [_delete_op(root, "a/x.tmp")]), tmp_path)
    (tmp_path / "outside").mkdir()
    (root / "a").rmdir()
    (root / "a").symlink_to(tmp_path / "outside")
    result = undo_plan(conn, "p1", journal_dir=tmp_path / "journal", snapshot=None)
    assert [o.detail for o in result.skipped] == ["元の場所がルートの外を指している"]
    assert not any((tmp_path / "outside").iterdir())
    assert (tmp_path / "quarantine" / "p1" / "a" / "x.tmp").exists()


def test_failed_plan_rewrite_keeps_the_old_plan(root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(root / "a.tmp")
    path = tmp_path / "plans" / "p1.toml"
    write_plan(Plan("p1", "test", root, "", [_delete_op(root, "a.tmp")]), path)
    before = path.read_text(encoding="utf-8")
    real = Path.write_text

    def full_disk(self: Path, data: str, *args, **kwargs) -> int:
        real(self, data[:10], *args, **kwargs)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "write_text", full_disk)
    with pytest.raises(OSError):
        set_skips(path, {"a.tmp"})
    monkeypatch.undo()
    assert path.read_text(encoding="utf-8") == before
    assert [p.name for p in path.parent.iterdir()] == ["p1.toml"]


@pytest.mark.parametrize("native", [True, False])
def test_rename_never_replaces_an_existing_file(root: Path, monkeypatch: pytest.MonkeyPatch, native: bool) -> None:
    if not native:
        monkeypatch.setattr(plan_module, "_renameat2", None)
    src, dst = write(root / "a.txt", "mine"), write(root / "b.txt", "theirs")
    with pytest.raises(FileExistsError):
        plan_module.rename_noreplace(src, dst)
    assert (src.read_text(encoding="utf-8"), dst.read_text(encoding="utf-8")) == ("mine", "theirs")
    # 空のフォルダも置き換えない
    (root / "d1").mkdir()
    (root / "d2").mkdir()
    with pytest.raises(FileExistsError):
        plan_module.rename_noreplace(root / "d1", root / "d2")
    plan_module.rename_noreplace(src, root / "c.txt")
    assert (root / "c.txt").read_text(encoding="utf-8") == "mine" and not src.exists()
    with pytest.raises(FileNotFoundError):
        plan_module.rename_noreplace(src, root / "e.txt")


@pytest.mark.skipif(plan_module._renameat2 is None, reason="renameat2 が無い環境では、確認と改名の間を無くせない")
@pytest.mark.parametrize("kind", ["move", "quarantine", "undo"])
def test_a_file_created_after_the_check_is_not_overwritten(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    write(root / "a.txt", "mine")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    op = _delete_op(root, "a.txt") if kind == "quarantine" else _move_op(root, "a.txt", "b.txt")
    plan = Plan("p1", "test", root, "", [op])
    target = {"move": root / "b.txt", "quarantine": tmp_path / "quarantine" / "p1" / "a.txt", "undo": root / "a.txt"}[kind]
    if kind == "undo":
        run_apply(conn, plan, tmp_path)
    # 移動先のフォルダを用意するところ（確認の後、改名の前）で、別のプロセスが同じ名前のファイルを作る
    real = Path.mkdir

    def racing_mkdir(self: Path, *args, **kwargs) -> None:
        real(self, *args, **kwargs)
        if self == target.parent:
            target.write_text("theirs", encoding="utf-8")

    monkeypatch.setattr(Path, "mkdir", racing_mkdir)
    if kind == "undo":
        result = undo_plan(conn, "p1", journal_dir=tmp_path / "journal", snapshot=None)
    else:
        result = run_apply(conn, plan, tmp_path)
    assert not result.done
    assert target.read_text(encoding="utf-8") == "theirs"
    source = root / ("b.txt" if kind == "undo" else "a.txt")
    assert source.read_text(encoding="utf-8") == "mine"


class PowerCut(BaseException):
    """電源断の代わり（後始末の処理にも捕まらない）。"""


def _cut_power_before(monkeypatch: pytest.MonkeyPatch, event: str) -> None:
    """実行記録に event を書こうとしたところで、何も書けずに止まるようにする。"""
    real = plan_module.append_jsonl

    def append(path: Path, records) -> None:
        records = list(records)
        if records[0].get("event") == event:
            raise PowerCut
        real(path, records)

    monkeypatch.setattr(plan_module, "append_jsonl", append)


@pytest.mark.parametrize("rescan", [False, True])
@pytest.mark.parametrize("kind", ["move", "quarantine"])
def test_undo_finds_what_moved_just_before_a_power_cut(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, rescan: bool
) -> None:
    write(root / "a.txt", "precious")
    write(root / "b.txt", "not yet")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    tags = TagStore(tmp_path / "tags")
    tags.add("test", ["a.txt"], "大事")
    op = (lambda p: _move_op(root, p, f"sub/{p}")) if kind == "move" else (lambda p: _delete_op(root, p))
    plan = Plan("p1", "test", root, "", [op("a.txt"), op("b.txt")])
    dirs = {"quarantine_dir": tmp_path / "quarantine", "journal_dir": tmp_path / "journal", "snapshot": None, "tags": tags}
    _cut_power_before(monkeypatch, kind)
    with pytest.raises(PowerCut):
        apply_plan(conn, plan, **dirs)
    monkeypatch.undo()
    assert not (root / "a.txt").exists() and (root / "b.txt").exists()
    if rescan:
        res = scan_root(conn, root_id, root, SAFETY)
        tags.follow_moves("test", res.moves)
    # 動いたものだけが、取り消しの対象になる
    journal = journal_path(tmp_path / "journal", "p1")
    assert plan_module.plan_state(journal)[:2] == ("interrupted", 1)
    result = undo_plan(conn, "p1", journal_dir=tmp_path / "journal", snapshot=None, tags=tags)
    assert [(o.path, o.done) for o in result.outcomes] == [("a.txt", True)]
    assert (root / "a.txt").read_text(encoding="utf-8") == "precious"
    assert [t["tag"] for t in tags.tags_of("test", "a.txt")["direct"]] == ["大事"]
    scan_root(conn, root_id, root, SAFETY)
    assert live_paths(conn, root_id) == {"a.txt", "b.txt", "keep.txt"}
    assert plan_module.pending_restores(journal) == []


def test_interrupted_run_does_not_claim_items_inside_a_moved_folder(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(root / "d" / "x.txt")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    plan = Plan("p1", "test", root, "", [_delete_op(root, "d"), _delete_op(root, "d/x.txt")])
    _cut_power_before(monkeypatch, "skip")
    with pytest.raises(PowerCut):
        run_apply(conn, plan, tmp_path)
    monkeypatch.undo()
    # d/x.txt は d ごと移ったので、隔離先の同じ場所に見える。別々に戻そうとすると d を戻せなくなる
    result = undo_plan(conn, "p1", journal_dir=tmp_path / "journal", snapshot=None)
    assert [(o.path, o.done) for o in result.outcomes] == [("d", True)]
    assert (root / "d" / "x.txt").exists()


def test_nothing_moves_when_the_list_of_operations_cannot_be_written(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(root / "a.txt")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    real = plan_module.append_jsonl

    def full_disk(path: Path, records) -> None:
        records = list(records)
        if records[0]["event"] == "intent":
            raise OSError(errno.ENOSPC, "No space left on device")
        real(path, records)

    monkeypatch.setattr(plan_module, "append_jsonl", full_disk)
    with pytest.raises(PlanError, match="何も動かしていません"):
        run_apply(conn, Plan("p1", "test", root, "", [_delete_op(root, "a.txt")]), tmp_path)
    assert (root / "a.txt").exists()


@pytest.mark.parametrize("failure", ["power", "disk"])
@pytest.mark.parametrize("kind", ["move", "quarantine"])
def test_undo_that_stopped_before_its_record_can_be_finished(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, failure: str
) -> None:
    write(root / "a.txt", "precious")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    tags = TagStore(tmp_path / "tags")
    tags.add("test", ["a.txt"], "大事")
    op = _move_op(root, "a.txt", "sub/b.txt") if kind == "move" else _delete_op(root, "a.txt")
    apply_plan(
        conn, Plan("p1", "test", root, "", [op]),
        quarantine_dir=tmp_path / "quarantine", journal_dir=tmp_path / "journal", snapshot=None, tags=tags,
    )
    real = plan_module.append_jsonl

    def append(path: Path, records) -> None:
        records = list(records)
        if records[0].get("event") == "restore":
            raise PowerCut if failure == "power" else OSError(errno.ENOSPC, "No space left on device")
        real(path, records)

    monkeypatch.setattr(plan_module, "append_jsonl", append)
    with pytest.raises(PowerCut if failure == "power" else PlanError):
        undo_plan(conn, "p1", journal_dir=tmp_path / "journal", snapshot=None, tags=tags)
    monkeypatch.undo()
    # もう一度取り消すと、残り（タグの付け直しなど）まで終わる
    result = undo_plan(conn, "p1", journal_dir=tmp_path / "journal", snapshot=None, tags=tags)
    assert len(result.done) == 1
    assert (root / "a.txt").read_text(encoding="utf-8") == "precious"
    assert [t["tag"] for t in tags.tags_of("test", "a.txt")["direct"]] == ["大事"]
    assert live_paths(conn, root_id) == {"a.txt", "keep.txt"}


def _during_walk(monkeypatch: pytest.MonkeyPatch, action) -> None:
    """ツリーをたどり終えてからカタログに書くまでの間に、別のプロセスの操作（action）を1回だけ挟む。"""
    real = scan_module.walk_tree
    pending = [action]

    def walk(root: Path, *args, **kwargs):
        result = real(root, *args, **kwargs)
        if pending:
            pending.pop()(result)
        return result

    monkeypatch.setattr(scan_module, "walk_tree", walk)


@pytest.mark.parametrize("unseen", [False, True])
@pytest.mark.parametrize("path", ["d/a.txt", "d"])
def test_scan_overtaken_by_a_move_does_not_record_it_backwards(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str, unseen: bool
) -> None:
    write(root / "d" / "a.txt", "precious")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    write(root / "d" / "new.txt", "まだカタログに無い")
    row_id = conn.execute("SELECT id FROM entries WHERE relpath = 'd/a.txt'").fetchone()["id"]
    dest = "sub/" + path
    plan = Plan("p1", "test", root, "", [_move_op(root, path, dest)])

    def move(walk) -> None:
        run_apply(conn, plan, tmp_path)
        if unseen:
            # 移動先を先に、移動元を後に読んだときは、どちらの場所でも見えていない
            for rel in [r for r in walk.observed if r == path or r.startswith(path + "/")]:
                del walk.observed[rel]

    _during_walk(monkeypatch, move)
    res = scan_root(conn, root_id, root, SAFETY)
    assert (res.moves, res.moved, res.gone, res.held) == ([], 0, 0, 0)
    now_at = "sub/d/a.txt"
    assert conn.execute("SELECT id FROM entries WHERE relpath = ? AND gone_at IS NULL", (now_at,)).fetchone()["id"] == row_id
    # 無くなった場所の行を足さない（次の走査で、消えたものが出ない）
    res = scan_root(conn, root_id, root, SAFETY)
    assert (res.moves, res.gone) == ([], 0)
    assert live_paths(conn, root_id) == {now_at, "sub/d/new.txt" if path == "d" else "d/new.txt", "keep.txt"}
    assert len(undo_plan(conn, "p1", journal_dir=tmp_path / "journal", snapshot=None).done) == 1


def test_scan_overtaken_by_a_quarantine_does_not_bring_the_rows_back(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(root / "d" / "a.txt")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    plan = Plan("p1", "test", root, "", [_delete_op(root, "d")])
    _during_walk(monkeypatch, lambda _walk: run_apply(conn, plan, tmp_path))
    scan_root(conn, root_id, root, SAFETY)
    assert live_paths(conn, root_id, files_only=False) == {"keep.txt"}


def test_scan_between_a_move_and_its_catalog_update(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(root / "d" / "a.txt")
    write(root / "keep.txt")
    scan_root(conn, root_id, root, SAFETY)
    real = plan_module._append_moved

    def append_then_scan(*args) -> None:
        real(*args)
        scan_root(conn, root_id, root, SAFETY)

    monkeypatch.setattr(plan_module, "_append_moved", append_then_scan)
    run_apply(conn, Plan("p1", "test", root, "", [_move_op(root, "d", "e")]), tmp_path)
    # 走査が先に新しい場所を記録していても、今あるものを消えたことにしない
    assert live_paths(conn, root_id, files_only=False) == {"e", "e/a.txt", "keep.txt"}


def test_plans_made_at_the_same_moment_get_different_ids(root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(root / "a.tmp")
    write(root / "b.tmp")
    plans, journal = tmp_path / "plans", tmp_path / "journal"
    write(journal / "p1-2.jsonl", "")  # 実行記録だけが残っている ID も使わない
    real = plan_module.write_plan
    rivals = [Plan("p1", "test", root, "", [_delete_op(root, "b.tmp")])]

    def raced_write(plan: Plan, path: Path, **kwargs) -> None:
        # 空いているのを確かめた直後に、別のプロセスが同じ ID のプランを書く
        if rivals:
            real(rivals.pop(), path, exclusive=True)
        real(plan, path, **kwargs)

    monkeypatch.setattr(plan_module, "write_plan", raced_write)
    mine = Plan("p1", "test", root, "", [_delete_op(root, "a.tmp")])
    path = plan_module.save_new_plan(mine, plans, journal)
    assert (mine.id, path) == ("p1-3", plans / "p1-3.toml")
    assert [op.path for op in load_plan(plans / "p1.toml").ops] == ["b.tmp"]
    assert [op.path for op in load_plan(path).ops] == ["a.tmp"]
    assert sorted(p.name for p in plans.iterdir()) == ["p1-3.toml", "p1.toml"]


def test_quarantining_something_renamed_before_a_scan_keeps_its_tags(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    """ツールの外で改名し、走査しないうちに隔離しても、タグは前のパスに残らず、取り消しで今のパスに戻る。"""
    scan_root(conn, root_id, tree, SAFETY)
    tags = TagStore(tmp_path / "tags")
    tags.add("test", ["docs/report.pdf"], "大事")
    tags.add("test", ["Documents/DMMGames/a.dat"], "遊び")
    (tree / "docs" / "report.pdf").rename(tree / "docs" / "renamed.pdf")
    (tree / "Documents" / "DMMGames").rename(tree / "games")
    plan = Plan("p", "test", tree, "", [_delete_op(tree, "docs/renamed.pdf"), _delete_op(tree, "games")])
    dirs = {"quarantine_dir": tmp_path / "q", "journal_dir": tmp_path / "j"}
    assert len(apply_plan(conn, plan, **dirs, snapshot=None, tags=tags).done) == 2
    # 前のパスに来た別のファイルに、タグが付かない
    write(tree / "docs" / "report.pdf", "another file")
    assert tags.items_with("大事") == [] and tags.items_with("遊び") == []
    scan_root(conn, root_id, tree, SAFETY)
    undo_plan(conn, "p", journal_dir=tmp_path / "j", snapshot=None, tags=tags)
    tags.follow_moves("test", scan_root(conn, root_id, tree, SAFETY).moves)
    assert tags.items_with("大事") == [("test", "docs/renamed.pdf")]
    assert tags.items_with("遊び") == [("test", "games/a.dat")]
    assert {"docs/renamed.pdf", "docs/report.pdf", "games/a.dat", "games/sub/b.dat"} <= live_paths(conn, root_id)


def test_quarantining_a_copy_does_not_take_the_tags_of_the_original(
    conn: sqlite3.Connection, root_id: int, tree: Path, tmp_path: Path
) -> None:
    """走査していないハードリンクや写しを隔離しても、元のファイルのタグは動かさない。"""
    scan_root(conn, root_id, tree, SAFETY)
    tags = TagStore(tmp_path / "tags")
    tags.add("test", ["docs/report.pdf"], "大事")
    os.link(tree / "docs" / "report.pdf", tree / "docs" / "link.pdf")
    plan = Plan("p", "test", tree, "", [_delete_op(tree, "docs/link.pdf")])
    assert apply_plan(conn, plan, quarantine_dir=tmp_path / "q", journal_dir=tmp_path / "j", snapshot=None, tags=tags).done
    assert tags.items_with("大事") == [("test", "docs/report.pdf")]
    assert "docs/report.pdf" in live_paths(conn, root_id)
