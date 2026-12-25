"""整理プランの作成・実行・取り消し（要件 F-PL-1〜5・F-VS-3）。

- プランは、衛生レポートの候補を「隔離フォルダへ移す」操作として並べた TOML ファイル。
  1行が1操作なので、残したいものは行を消すだけで外せる。
- 実行（apply）は、既定では確認だけを行う。実際に動かすのは明示したときだけ（P2）。
- 完全削除はしない。ツリーの外の隔離フォルダへ改名で移すだけで、取り消し（undo）で元に戻せる（F-PL-3・4）。
- 実行直前に、対象がプラン作成時から変わっていないかを確かめ、変わっていれば飛ばす（F-PL-2）。
- 実行の前後に snapper でスナップショットを撮る（F-VS-3）。撮れなければ何も動かさずに止める。
- 実行した操作は、プランごとの実行記録（JSONL、追記のみ）に残す。取り消しはこの記録だけを頼りに行う。
- ツール自身が動かしたものは、カタログも直接更新する（F-PL-5）。
  走査に任せると、大量のファイルを隔離したときに大量消失の安全弁が働いてしまうため。
"""

from __future__ import annotations

import ctypes
import errno
import json
import logging
import os
import re
import sqlite3
import stat
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

import tomllib

from tag_keeper import rules
from tag_keeper.catalog import append_jsonl, record_move, utcnow
from tag_keeper.report import Report
from tag_keeper.scan import check_root_available, walk_tree
from tag_keeper.syncguard import SyncError, SyncGuard, count_children
from tag_keeper.tags import TagStore

log = logging.getLogger(__name__)

# 操作の種類。隔離フォルダへの移動と、ツリーの中での移動・改名
ACTION_QUARANTINE = "quarantine"
ACTION_MOVE = "move"
ACTIONS = (ACTION_QUARANTINE, ACTION_MOVE)
# 移動・改名の操作のカテゴリ（プランの見出し）
CAT_MOVE = "整理（移動・改名）"


class PlanError(RuntimeError):
    """プランを読めない・実行できないときの例外（何も動かしていない）。"""


class SnapshotError(RuntimeError):
    """スナップショットを撮れなかったときの例外。"""


@dataclass
class PlanOp:
    """プランの1操作。

    inode・files・size・mtime_ns は、実行直前に「プラン作成時から変わっていないか」を確かめるための値。
    フォルダでは、配下のファイル数・合計サイズ・配下（自身を含む）の最新の更新日時を持つ。
    """

    action: str
    path: str  # ルートからの相対パス（区切りは /）
    is_dir: bool
    files: int
    size: int
    inode: int
    mtime_ns: int
    category: str = ""
    reason: str = ""
    # 実行しない（利用者が外した）。行を消すのと同じ意味で、Web の画面からはこちらを使う
    skip: bool = False
    # 移動・改名（action = "move"）の移動先。ルートからの相対パス（新しい名前を含む）
    dest: str = ""
    # この操作の前提のファイル（競合コピーの元・旧版の後継版。ルートからの相対パス）と、プランの作成時の大きさ・更新日時
    # （-1 は存在だけを確かめる）。実行の直前に確かめ、無くなった・変わったなら実行しない
    requires: str = ""
    requires_size: int = -1
    requires_mtime_ns: int = -1


@dataclass
class Plan:
    """整理プラン（1つのルートに対する操作の並び）。"""

    id: str
    root: str  # ルート名（カタログの roots.name）
    root_path: Path
    created_at: str
    ops: list[PlanOp] = field(default_factory=list)


@dataclass(frozen=True)
class Fingerprint:
    """対象の現在の状態（変わっていないかの確認用）。"""

    inode: int
    files: int
    size: int
    mtime_ns: int


def fingerprint(path: Path) -> Fingerprint | None:
    """対象の現在の状態を返す。存在しなければ None。

    ファイルは自身の属性を、フォルダは配下をたどって集計した値を返す（シンボリックリンクはたどらない）。
    """
    try:
        st = path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        # 親のフォルダが同じ名前のファイルに置き換わったとき（NotADirectoryError）も、対象はもう無い
        return None
    if not path.is_dir() or path.is_symlink():
        return Fingerprint(st.st_ino, 1, st.st_size, st.st_mtime_ns)
    walk = walk_tree(path)
    files = [ob for ob in walk.observed.values() if not ob.is_dir]
    newest = max([st.st_mtime_ns] + [ob.mtime_ns for ob in walk.observed.values()])
    return Fingerprint(st.st_ino, len(files), sum(ob.size for ob in files), newest)


def dir_is_empty(path: Path) -> bool:
    """フォルダの中に、空のフォルダ以外のもの（ファイル・シンボリックリンクなど何でも）が無いか。

    カタログには、走査で除外したもの・名前を読めないもの・通常のファイル以外が入らないので、
    「空フォルダ」を隔離する前に、ディスクを直接見て確かめる。
    """
    try:
        stack = [path]
        while stack:
            with os.scandir(stack.pop()) as it:
                for de in it:
                    if de.is_dir(follow_symlinks=False):
                        stack.append(Path(de.path))
                    else:
                        return False
    except OSError:
        # 読めないものがあるなら、空とはみなさない
        return False
    return True


def _slug(name: str) -> str:
    """ルート名を、プラン ID に使える短い文字列にする。"""
    s = re.sub(r"[^\w.-]+", "_", name).strip("_")
    return s[-40:] or "root"


def new_plan_id(root_name: str, kind: str = "", when: datetime | None = None) -> str:
    """新しいプランの ID（日時-ルート名[-種類]）。

    ルート名は ID に使える文字にそろえる（そろえないと、空白などを含むルート名のプランを画面から開けず、取り消せない）。
    """
    stamp = f"{(when or datetime.now()):%Y%m%d-%H%M%S}-{_slug(root_name)}"
    return f"{stamp}-{_slug(kind)}" if kind else stamp


def _path_key(relpath: str) -> list[str]:
    """パスの並べ替え用のキー（親が子より先に来るよう、区切りごとに比べる）。"""
    return relpath.split("/")


def build_plan(
    report: Report,
    root_name: str,
    root_path: Path,
    categories: Sequence[str] | None = None,
    *,
    include_review: bool = False,
) -> Plan:
    """衛生レポートの候補から、隔離のプランを作る。

    対象の状態は、カタログではなくディスクから読み直して記録する（実行時の確認と同じ方法でそろえるため）。

    Args:
        report: report.build_report の結果。
        root_name: ルート名。
        root_path: ルートの絶対パス。
        categories: 含めるカテゴリ（rules の表示名）。None ならすべて。
        include_review: 人の確認が要る候補（元と内容が異なる競合コピーなど）も含めるか。
    """
    created = datetime.now()
    plan = Plan(
        id=f"{created:%Y%m%d-%H%M%S}-{_slug(root_name)}",
        root=root_name,
        root_path=root_path,
        created_at=utcnow(),
    )
    wanted = set(categories) if categories is not None else None
    for f in report.findings:
        if wanted is not None and f.category not in wanted:
            continue
        if f.needs_review and not include_review:
            continue
        try:
            fp = fingerprint(root_path / f.relpath)
        except OSError as e:
            # 権限が無いなどで確かめられないもの。1件のためにプラン全体を止めない
            log.warning("状態を確かめられないため、プランに含めません: %s（%s）", f.relpath, e.strerror)
            continue
        if fp is None:
            log.warning("走査の後に見えなくなったため、プランに含めません: %s", f.relpath)
            continue
        # 候補の判定は走査の時点のカタログによる。その後にファイルが変わっていたら、判定はもう当てにならない
        # （空だったファイルに中身を書いた・内容が同じだった複製を編集した、など）
        if not f.is_dir and f.mtime_ns and (fp.size, fp.mtime_ns) != (f.size, f.mtime_ns):
            log.warning("走査の後に変更されたため、プランに含めません（走査し直してください）: %s", f.relpath)
            continue
        if f.requires:
            problem = _check_required(root_path, f.requires, f.requires_size, f.requires_mtime_ns)
            if problem is not None:
                log.warning("%sため、プランに含めません（走査し直してください）: %s", problem, f.relpath)
                continue
        if f.category == rules.CAT_EMPTY_DIR and not dir_is_empty(root_path / f.relpath):
            log.warning("空ではない（走査の対象外のものがある）ため、プランに含めません: %s", f.relpath)
            continue
        plan.ops.append(
            PlanOp(
                action=ACTION_QUARANTINE,
                path=f.relpath,
                is_dir=f.is_dir,
                files=fp.files,
                size=fp.size,
                inode=fp.inode,
                mtime_ns=fp.mtime_ns,
                category=f.category,
                reason=f.reason,
                requires=f.requires,
                requires_size=f.requires_size,
                requires_mtime_ns=f.requires_mtime_ns,
            )
        )
    return plan


def _check_required(root_path: Path, relpath: str, size: int, mtime_ns: int) -> str | None:
    """操作の前提のファイル（競合コピーの元・旧版の後継版）が、今もそのままあるかを確かめる。崩れていれば理由を返す。"""
    try:
        st = os.lstat(root_path / relpath)
    except OSError:
        return f"前提のファイル（{relpath}）が無くなった"
    if size >= 0 and (st.st_size, st.st_mtime_ns) != (size, mtime_ns):
        return f"前提のファイル（{relpath}）が変更された"
    return None


def _toml_str(s: str) -> str:
    """文字列を TOML の基本文字列（"..."）として書く。"""
    out = []
    for ch in s:
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _human_size(n: float) -> str:
    """バイト数を読みやすい単位の文字列にする（プランのコメント用）。"""
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024:
            return f"{n:.1f}{unit}" if unit != "B" else f"{int(n)}B"
        n /= 1024
    return f"{n:.1f}TB"


def write_plan(plan: Plan, path: Path, *, exclusive: bool = False) -> None:
    """プランを TOML で書き出す。1操作を1行にし、カテゴリごとに見出しのコメントを付ける。

    exclusive なら、path に既に何かあるときは上書きせずに FileExistsError を投げる。
    """
    lines = [
        "# tag-keeper の整理プラン。",
        "# 残したいものは、その行を消すか、先頭に skip = true を足してください。",
        "# 各行の inode 以降は、変わっていないかの確認用です。",
        f"# 確認: tag-keeper apply {path}",
        f"# 実行: tag-keeper apply {path} --yes",
        f"id = {_toml_str(plan.id)}",
        f"root = {_toml_str(plan.root)}",
        f"root_path = {_toml_str(str(plan.root_path))}",
        f"created_at = {_toml_str(plan.created_at)}",
        "",
        "ops = [",
    ]
    by_cat: dict[str, list[PlanOp]] = {}
    for op in plan.ops:
        by_cat.setdefault(op.category, []).append(op)
    order = [c for c in rules.CATEGORY_ORDER if c in by_cat] + [
        c for c in by_cat if c not in rules.CATEGORY_ORDER
    ]
    for cat in order:
        ops = sorted(by_cat[cat], key=lambda o: o.size, reverse=True)
        lines.append(f"  # {cat}（{len(ops):,} 件、{_human_size(sum(o.size for o in ops))}）")
        for op in ops:
            lines.append(
                f"  {{ {'skip = true, ' if op.skip else ''}action = {_toml_str(op.action)}, path = {_toml_str(op.path)},"
                f"{' dest = ' + _toml_str(op.dest) + ',' if op.action == ACTION_MOVE else ''}"
                f" category = {_toml_str(op.category)}, reason = {_toml_str(op.reason)},"
                f" is_dir = {'true' if op.is_dir else 'false'}, files = {op.files}, size = {op.size},"
                f" inode = {op.inode}, mtime_ns = {op.mtime_ns}"
                + (
                    f", requires = {_toml_str(op.requires)}, requires_size = {op.requires_size}, requires_mtime_ns = {op.requires_mtime_ns}"
                    if op.requires
                    else ""
                )
                + " },"
            )
    lines.append("]")
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(lines) + "\n"
    if not exclusive and path.exists() and not path.is_file():
        # /dev/stdout など。置き換えられないので、そのまま書く
        path.write_text(text, encoding="utf-8")
        return
    # 別名で書いてから置き換える（書き直しの途中で失敗しても、前のプランを失わないように）。リンクは、その先を書き直す
    target = path if exclusive else Path(os.path.realpath(path))
    tmp = target.with_name(f".{target.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        if exclusive:
            rename_noreplace(tmp, target)
        else:
            os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def save_new_plan(plan: Plan, plans_dir: Path, journal_dir: Path) -> Path:
    """新しいプランを plans_dir に書き出し、そのパスを返す。

    同じ ID のプランか実行記録が既にあれば、ID に連番を足す。同じ秒に別のプロセス（MCP サーバーと Web の画面など）が
    同じルートのプランを作っても、相手のプランを上書きしない（ID を共有すると、実行記録と隔離先も混ざる）。
    """
    base, n = plan.id, 1
    while True:
        path = plans_dir / f"{plan.id}.toml"
        if not path.exists() and not journal_path(journal_dir, plan.id).exists():
            try:
                write_plan(plan, path, exclusive=True)
                return path
            except FileExistsError:
                pass  # 確かめた直後に、別のプロセスが同じ ID で書いた
        n += 1
        plan.id = f"{base}-{n}"


def load_plan(path: Path) -> Plan:
    """TOML のプランを読み込む。不正なら PlanError。"""
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise PlanError(f"プランを読めません: {path} ({e})") from e
    try:
        plan = Plan(
            id=str(data["id"]),
            root=str(data["root"]),
            root_path=Path(str(data["root_path"])),
            created_at=str(data["created_at"]),
        )
        for i, item in enumerate(data.get("ops", [])):
            if item["action"] not in ACTIONS:
                raise PlanError(f"{path}: ops[{i}] の action が不明です: {item['action']}")
            plan.ops.append(
                PlanOp(
                    action=str(item["action"]),
                    path=str(item["path"]),
                    is_dir=bool(item["is_dir"]),
                    files=int(item["files"]),
                    size=int(item["size"]),
                    inode=int(item["inode"]),
                    mtime_ns=int(item["mtime_ns"]),
                    category=str(item.get("category", "")),
                    reason=str(item.get("reason", "")),
                    skip=bool(item.get("skip", False)),
                    dest=str(item.get("dest", "")),
                    requires=str(item.get("requires", "")),
                    requires_size=int(item.get("requires_size", -1)),
                    requires_mtime_ns=int(item.get("requires_mtime_ns", -1)),
                )
            )
    except KeyError as e:
        raise PlanError(f"{path}: 必要な項目がありません: {e}") from e
    if not re.fullmatch(r"[\w.-]+", plan.id):
        raise PlanError(f"{path}: プラン ID に使えない文字があります: {plan.id}")
    for op in plan.ops:
        for target in [op.path] + ([op.dest] if op.action == ACTION_MOVE else []) + ([op.requires] if op.requires else []):
            parts = target.split("/")
            if target.startswith("/") or any(p in ("", ".", "..") for p in parts):
                raise PlanError(f"{path}: ルートの外を指すパスは扱えません: {target!r}")
        if op.action == ACTION_MOVE:
            problem = rules.cloud_name_problem(op.dest)
            if problem:
                raise PlanError(f"{path}: 移動先 {op.dest} は使えません（{problem}）")
            if op.dest == op.path or op.dest.startswith(op.path + "/"):
                raise PlanError(f"{path}: 移動先が自身か配下です: {op.path} → {op.dest}")
    # 親を子より先に処理する（子を先に動かすと、親の隔離先にフォルダができて親を動かせなくなる）
    plan.ops.sort(key=lambda o: _path_key(o.path))
    return plan


def _parent_inside(path: Path, base: Path) -> bool:
    """path の置き場所の実体が base の中にあるか（最後の要素がシンボリックリンクでも、それ自体はたどらない）。"""
    parent = Path(os.path.realpath(path.parent))
    base_real = Path(os.path.realpath(base))
    return parent == base_real or base_real in parent.parents


def check_op(plan: Plan, op: PlanOp) -> str | None:
    """操作を今実行できるかを確かめる。できなければ理由を返す（F-PL-2）。"""
    try:
        fp = fingerprint(plan.root_path / op.path)
    except OSError as e:
        return f"状態を確かめられない（{e.strerror}）"
    if fp is None:
        return "見つからない"
    if fp.inode != op.inode:
        return "別のものに置き換わった"
    if (fp.files, fp.size, fp.mtime_ns) != (op.files, op.size, op.mtime_ns):
        return "プランの作成後に変更された"
    if not _parent_inside(plan.root_path / op.path, plan.root_path):
        # 途中のフォルダがルートの外へ移され、シンボリックリンクに置き換わっていると、外のファイルを動かしてしまう
        return "ルートの外を指している"
    if op.category == rules.CAT_EMPTY_DIR and op.is_dir and not dir_is_empty(plan.root_path / op.path):
        return "空ではない（走査の対象外のものがある）"
    if op.requires:
        # 「元のファイルが隣にある」などの前提が、プランを作った後に崩れていないか
        problem = _check_required(plan.root_path, op.requires, op.requires_size, op.requires_mtime_ns)
        if problem is not None:
            return problem
    if op.action == ACTION_MOVE:
        # 移動先の途中にルートの外を指すシンボリックリンクがあると、ルートの外へ移ってしまう
        real = Path(os.path.realpath(plan.root_path / op.dest))
        base = Path(os.path.realpath(plan.root_path))
        if base not in real.parents:
            return "移動先がルートの外を指している"
        if os.path.lexists(plan.root_path / op.dest):
            return "移動先に同じ名前のものがある"
        try:
            conflict = rules.case_conflict(plan.root_path, op.dest, op.path)
        except OSError as e:
            return f"移動先を確かめられない（{e.strerror}）"
        if conflict:
            return "移動先に大文字・小文字だけが違う名前のものがある"
    return None


# --- スナップショット ---


class SnapshotTaker(Protocol):
    """実行の前後にスナップショットを撮るもの。"""

    def pre(self, description: str) -> int:
        """実行前のスナップショットを撮り、その番号を返す。"""
        ...

    def post(self, pre_number: int, description: str) -> int:
        """実行後のスナップショットを撮り、その番号を返す。"""
        ...


@dataclass
class Snapper:
    """snapper の pre / post スナップショット。

    撮影には、snapper の設定の ALLOW_USERS に実行ユーザーが入っている必要がある。
    自動削除は number アルゴリズム（設定の NUMBER_LIMIT）に任せる。
    """

    config: str
    command: str = "snapper"

    def _create(self, args: list[str]) -> int:
        cmd = [self.command, "-c", self.config, "create", "--print-number"]
        cmd += ["--cleanup-algorithm", "number", *args]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        except OSError as e:
            raise SnapshotError(f"snapper を実行できません: {e}") from e
        if res.returncode != 0:
            raise SnapshotError(f"snapper が失敗しました: {res.stderr.strip() or res.stdout.strip()}")
        try:
            return int(res.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError) as e:
            raise SnapshotError(f"snapper の出力から番号を読めません: {res.stdout!r}") from e

    def pre(self, description: str) -> int:
        """実行前のスナップショットを撮る。"""
        return self._create(["--type", "pre", "--description", description])

    def post(self, pre_number: int, description: str) -> int:
        """実行後のスナップショットを撮る（pre と対にする）。"""
        return self._create(
            ["--type", "post", "--pre-number", str(pre_number), "--description", description]
        )


# --- 改名 ---

_AT_FDCWD = -100
_RENAME_NOREPLACE = 1


def _load_renameat2() -> Callable[..., int] | None:
    """改名先に何かあれば失敗する改名（Linux の renameat2）を用意する。使えない環境では None。"""
    if not sys.platform.startswith("linux"):
        return None
    try:
        fn = ctypes.CDLL(None, use_errno=True).renameat2
    except (OSError, AttributeError):
        return None
    fn.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    fn.restype = ctypes.c_int
    return fn


_renameat2 = _load_renameat2()


def rename_noreplace(src: Path, dst: Path) -> None:
    """src を dst へ改名する。dst に何かあれば、上書きせずに FileExistsError を投げる。

    os.rename は、同じ名前のファイル（空のフォルダも）を黙って置き換える。移動先が空いているのを確かめた直後に
    別のプロセスがファイルを作ると失われるので、確認と改名をカーネルに一度に行わせる。
    対応していないファイルシステム（一部の FUSE など）では、直前にもう一度確かめてから改名する。
    """
    if _renameat2 is not None:
        if _renameat2(_AT_FDCWD, os.fsencode(src), _AT_FDCWD, os.fsencode(dst), _RENAME_NOREPLACE) == 0:
            return
        err = ctypes.get_errno()
        if err not in (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP):
            raise OSError(err, os.strerror(err), str(src), None, str(dst))
    if os.path.lexists(dst):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(src), None, str(dst))
    os.rename(src, dst)


# --- 実行記録 ---


def journal_path(journal_dir: Path, plan_id: str) -> Path:
    """プランの実行記録（JSONL）のパスを返す。"""
    return journal_dir / f"{plan_id}.jsonl"


def _append(journal: Path, record: dict[str, Any]) -> None:
    """実行記録に1件追記し、すぐにディスクへ書き出す。"""
    append_jsonl(journal, [{"at": utcnow(), **record}])


def read_journal(journal: Path) -> Iterator[dict[str, Any]]:
    """実行記録を先頭から読む。

    書き込みの途中の電源断などで欠けた行は、警告して飛ばす（残りの記録から、取り消しなどを続けられるように）。
    """
    with journal.open(encoding="utf-8", errors="replace") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                log.warning("実行記録の %d 行目を読めないので飛ばします: %s", n, journal)
                continue
            if isinstance(rec, dict):
                yield rec


def journal_root(journal: Path) -> str:
    """実行記録のプランのルート名。記録が無ければ空。"""
    if not journal.exists():
        return ""
    return next((str(rec["root"]) for rec in read_journal(journal) if rec.get("event") == "apply"), "")


def _append_moved(journal: Path, record: dict[str, Any], src: Path, dst: Path) -> None:
    """src を dst へ動かしたことを実行記録に残す。書けなければ（ディスクが一杯など）、元の場所へ戻して PlanError を投げる。

    取り消しは実行記録だけを頼りに行うので、記録の無いまま動かしておくと、戻せなくなる。
    """
    try:
        _append(journal, record)
    except OSError as e:
        state = "動かしたものは元の場所に戻しました"
        try:
            rename_noreplace(dst, src)
        except OSError as e2:
            state = f"元の場所にも戻せませんでした（{e2.strerror}）。今の場所: {dst}"
        raise PlanError(f"実行記録を書けないので止めました（{e.strerror}）: {record['path']}。{state}") from e


# --- 進捗の通知 ---


class Reporter:
    """長い処理の進み具合を受け取るもの。既定の実装は何もしない（CLI と Web がそれぞれ上書きする）。"""

    def phase(self, name: str, total: int | None = None, unit: str = "件") -> None:
        """新しい段階に入ったことを知らせる。total は段階内の作業量（分からなければ None）。"""

    def advance(self, n: int = 1) -> None:
        """段階内の作業が n だけ進んだことを知らせる。"""

    def note(self, line: str) -> None:
        """表示用のログを1行知らせる（同期クライアントの出力など）。"""


# --- 実行と取り消し ---


@dataclass
class OpOutcome:
    """1操作の結果。"""

    path: str
    is_dir: bool
    files: int
    size: int
    done: bool
    detail: str = ""


@dataclass
class RunResult:
    """実行（または取り消し）の結果。"""

    plan_id: str
    outcomes: list[OpOutcome] = field(default_factory=list)
    pre_snapshot: int | None = None
    post_snapshot: int | None = None
    # 同期クライアントと連携したか、連携に失敗したときの理由
    synced: bool = False
    sync_error: str | None = None

    @property
    def done(self) -> list[OpOutcome]:
        """実行できた操作。"""
        return [o for o in self.outcomes if o.done]

    @property
    def skipped(self) -> list[OpOutcome]:
        """飛ばした操作。"""
        return [o for o in self.outcomes if not o.done]


def _subtree_sql(relpath: str) -> tuple[str, tuple[Any, ...]]:
    """relpath 自身とその配下に一致する WHERE 句の断片と引数を返す。

    LIKE は % や _ を含む名前で誤るので、範囲で比べる（"/" の次の文字は "0"。「relpath/」で始まるものは
    ちょうど relpath + "/" 以上・relpath + "0" 未満になる）。範囲の比較は索引を使えるので、行数が多くても速い。
    """
    return "(relpath = ? OR (relpath >= ? AND relpath < ?))", (relpath, relpath + "/", relpath + "0")


def _root_id(conn: sqlite3.Connection, name: str) -> int:
    """ルート名からカタログの ID を引く。無ければ PlanError。"""
    row = conn.execute("SELECT id FROM roots WHERE name = ?", (name,)).fetchone()
    if row is None:
        raise PlanError(f"カタログにルートがありません: {name}")
    return int(row["id"])


def _check_same_filesystem(root_path: Path, quarantine: Path) -> None:
    """隔離先がルートと同じファイルシステムにあるかを確かめる（改名で移せるか）。"""
    quarantine.mkdir(parents=True, exist_ok=True)
    if root_path.stat().st_dev != quarantine.stat().st_dev:
        raise PlanError(
            f"隔離先がルートと別のファイルシステムにあります: {quarantine}"
            "（コピーを伴う移動にはまだ対応していません。設定の [plan] quarantine_dir を変えてください）"
        )


def _take_pre(snapshot: SnapshotTaker | None, description: str) -> int | None:
    """実行前のスナップショットを撮る。撮れなければ SnapshotError を投げて実行を止める。"""
    if snapshot is None:
        log.warning("スナップショットを撮らずに実行します")
        return None
    number = snapshot.pre(description)
    log.info("実行前のスナップショットを撮りました: %d", number)
    return number


def _take_post(snapshot: SnapshotTaker | None, pre: int | None, description: str) -> int | None:
    """実行後のスナップショットを撮る。失敗しても実行済みの操作はそのままなので、警告に留める。"""
    if snapshot is None or pre is None:
        return None
    try:
        number = snapshot.post(pre, description)
    except SnapshotError as e:
        log.warning("実行後のスナップショットを撮れませんでした: %s", e)
        return None
    log.info("実行後のスナップショットを撮りました: %d", number)
    return number


def _append_or_warn(journal: Path, record: dict[str, Any]) -> None:
    """同期の経過を実行記録に残す。書けなくても（ディスクが一杯など）警告に留め、止めた同期の再開まで進める。"""
    try:
        _append(journal, record)
    except OSError as e:
        log.error("実行記録を書けませんでした（%s）: %s", e.strerror, record["event"])


def _flush_and_resume(
    sync: SyncGuard,
    journal: Path,
    paths: Sequence[str],
    max_children: int,
    rep: Reporter,
    restart: bool = True,
    flush: bool = True,
) -> str | None:
    """止めておいた同期で削除をクラウドに反映し、常駐の同期を再開する。

    反映に失敗したら再開せず（再開しても大量削除で終了を繰り返すため）、理由を実行記録に残して返す。

    Args:
        sync: 同期クライアントとの連携の窓口。
        journal: 実行記録。
        paths: クラウドから消えるはずのパス（同期フォルダからの相対パス）。進捗の表示に使う。
        max_children: 消したパスの子の数の最大値。
        rep: 進捗の通知先。
        restart: 反映の後に常駐の同期を再開するか。止める前から止まっていた（利用者が止めていた）なら False。
        flush: その場で同期して反映するか。少数の変更で、次の定期の同期に任せられるなら False（再開だけする）。
    """
    expected = set(paths)
    seen: set[str] = set()

    def on_deleted(path: str) -> None:
        if path in expected and path not in seen:
            seen.add(path)
            rep.advance()

    if flush:
        rep.phase("削除をクラウドに反映", total=len(expected))
        try:
            sync.flush(max_children, on_deleted=on_deleted, on_line=rep.note)
        except SyncError as e:
            log.error("削除をクラウドに反映できませんでした。常駐の同期は止めたままです: %s", e)
            _append_or_warn(journal, {"event": "sync-error", "detail": str(e)})
            return str(e)
        _append_or_warn(journal, {"event": "sync-flush", "deleted": len(seen), "expected": len(expected)})
    else:
        log.info("変更が少ないので、クラウドへの反映は次の定期の同期に任せます")
        _append_or_warn(journal, {"event": "sync-flush-skipped", "expected": len(expected)})
    if not restart:
        # 利用者が止めていた同期は、止めたままにしておく（勝手に動かし始めない）
        log.info("同期は実行の前から止まっていたので、再開しません")
        _append_or_warn(journal, {"event": "sync-resume", "restarted": False})
        return None
    rep.phase("常駐の同期を再開")
    try:
        sync.resume()
    except SyncError as e:
        log.error("常駐の同期を再開できませんでした: %s", e)
        _append_or_warn(journal, {"event": "sync-error", "detail": str(e)})
        return str(e)
    _append_or_warn(journal, {"event": "sync-resume"})
    return None


def apply_plan(
    conn: sqlite3.Connection,
    plan: Plan,
    *,
    quarantine_dir: Path,
    journal_dir: Path,
    snapshot: SnapshotTaker | None,
    sync: SyncGuard | None = None,
    reporter: Reporter | None = None,
    tags: TagStore | None = None,
) -> RunResult:
    """プランを実行する（隔離フォルダへ移す・ツリーの中で移動・改名する）。skip の付いた操作は行わない。

    同期クライアントとの連携（sync）があり、大量削除とみなされる操作を含むなら、
    常駐の同期を止めてから移し、削除をクラウドに反映してから再開する（syncguard を参照）。

    Args:
        conn: カタログへの接続。
        plan: 実行するプラン。
        quarantine_dir: 隔離先の親フォルダ。<quarantine_dir>/<プラン ID>/<相対パス> へ移す。
        journal_dir: 実行記録を置くフォルダ。
        snapshot: 前後のスナップショットを撮るもの。None なら撮らない。
        sync: 同期クライアントとの連携の窓口。None なら連携しない。
        reporter: 進捗の通知先。
        tags: タグ。移動・改名したアイテムのタグを追従させる。

    Raises:
        PlanError: ルートが見えない・隔離先が別のファイルシステム、など。何も動かしていない。
        SnapshotError: 実行前のスナップショットを撮れなかった。何も動かしていない。
        SyncError: 常駐の同期を止められなかった。何も動かしていない。
    """
    rep = reporter or Reporter()
    try:
        check_root_available(plan.root_path)
    except RuntimeError as e:
        raise PlanError(str(e)) from e
    root_id = _root_id(conn, plan.root)
    dest_root = quarantine_dir / plan.id
    _check_same_filesystem(plan.root_path, quarantine_dir)
    journal = journal_path(journal_dir, plan.id)
    ops = [op for op in plan.ops if not op.skip]

    # 同期クライアントと連携するか（大量削除とみなされるフォルダがあるか）を先に決める
    use_sync = False
    max_children = 0
    if sync is not None and ops:
        dirs = [op for op in ops if op.is_dir and op.action == ACTION_QUARANTINE]
        rep.phase("大量削除の確認", total=len(dirs))
        children: list[int] = []
        for op in dirs:
            children.append(count_children(plan.root_path / op.path))
            rep.advance()
        max_children = max(children, default=0)
        use_sync = sync.needs_pause(children)

    # 実行の前にルートにあったファイルの数（その場で同期して反映するかの判断に使う）
    total_files = 0
    if use_sync:
        total_files = int(
            conn.execute("SELECT count(*) FROM entries WHERE root_id = ? AND gone_at IS NULL AND is_dir = 0", (root_id,)).fetchone()[0]
        )

    result = RunResult(plan.id, synced=use_sync)
    rep.phase("実行前のスナップショット")
    result.pre_snapshot = _take_pre(snapshot, f"tag-keeper apply {plan.id}")
    # この実行で消えたことにした行には同じ日時を記録し、取り消しのときの目印にする
    gone_at = utcnow()
    _append(
        journal,
        {
            "event": "apply",
            "root": plan.root,
            "root_path": str(plan.root_path),
            "quarantine": str(dest_root),
            "pre_snapshot": result.pre_snapshot,
        },
    )
    was_active = True
    if use_sync:
        assert sync is not None
        rep.phase("常駐の同期を一時停止")
        try:
            # 止める前に動いていたか（利用者が止めていたなら、終わった後も再開しない）。
            # 返り値の無い古い実装（None）は、これまでどおり再開する
            was_active = sync.pause() is not False
        except SyncError as e:
            _append_or_warn(journal, {"event": "abort", "detail": str(e)})
            raise

    try:
        if use_sync:
            assert sync is not None
            _append(
                journal,
                {"event": "sync-pause", "client": sync.name, "max_children": max_children, "was_active": was_active},
            )
        rep.phase("実行（隔離・移動）", total=len(ops))
        _append_intents(journal, plan, ops, dest_root, gone_at)
        for op in ops:
            if op.action == ACTION_MOVE:
                outcome = _move_one(conn, plan, op, root_id, journal, tags)
            else:
                outcome = _quarantine_one(conn, plan, op, root_id, dest_root, journal, gone_at, tags)
            result.outcomes.append(outcome)
            rep.advance()
    finally:
        # 途中で例外が起きても、止めた同期は必ず反映・再開を試みる
        if use_sync:
            assert sync is not None
            quarantined = {op.path for op in ops if op.action == ACTION_QUARANTINE}
            paths = [sync.relpath(plan.root_path / o.path) for o in result.done if o.path in quarantined]
            # 少数の変更なら、その場の同期（数分かかる）を省いて次の定期の同期に任せる（判断できない連携は常に反映する）
            needed = getattr(sync, "flush_needed", None)
            flush = True if needed is None else bool(needed(sum(o.files for o in result.done), total_files))
            result.sync_error = _flush_and_resume(sync, journal, paths, max_children, rep, restart=was_active, flush=flush)

    rep.phase("実行後のスナップショット")
    result.post_snapshot = _take_post(snapshot, result.pre_snapshot, f"tag-keeper apply {plan.id}")
    _append(
        journal,
        {
            "event": "finish",
            "done": len(result.done),
            "skipped": len(result.skipped),
            "post_snapshot": result.post_snapshot,
        },
    )
    return result


def _append_intents(journal: Path, plan: Plan, ops: Sequence[PlanOp], dest_root: Path, gone_at: str) -> None:
    """これから動かすものの一覧を、動かす前に実行記録へ書く。書けなければ、何も動かさずに PlanError を投げる。

    改名してから1件ずつの記録を書くまでの間に電源が落ちると、動いたのに記録の無いものが残る。
    この一覧があれば、取り消しのときに実体の場所を見て、動いたものを見分けられる（pending_restores）。
    """
    if not ops:
        return
    items = []
    for op in ops:
        moving = op.action == ACTION_MOVE
        dst = plan.root_path / op.dest if moving else dest_root / op.path
        item: dict[str, Any] = {
            "event": "move" if moving else "quarantine",
            "path": op.path,
            "is_dir": op.is_dir,
            "files": op.files,
            "size": op.size,
            "src": str(plan.root_path / op.path),
            "dst": str(dst),
            "inode": op.inode,
        }
        item |= {"dest": op.dest} if moving else {"gone_at": gone_at}
        items.append(item)
    try:
        _append(journal, {"event": "intent", "ops": items})
    except OSError as e:
        raise PlanError(f"実行記録を書けないので止めました（{e.strerror}）。何も動かしていません") from e


def _move_one(
    conn: sqlite3.Connection,
    plan: Plan,
    op: PlanOp,
    root_id: int,
    journal: Path,
    tags: TagStore | None,
) -> OpOutcome:
    """1操作を確かめてからツリーの中で移動・改名し、実行記録・カタログ・タグを更新する。"""
    src = plan.root_path / op.path
    dst = plan.root_path / op.dest
    problem = check_op(plan, op)
    outcome = OpOutcome(op.path, op.is_dir, op.files, op.size, problem is None, problem or "")
    if problem is None:
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            rename_noreplace(src, dst)
        except OSError as e:
            outcome.done, outcome.detail = False, f"移動できなかった（{e.strerror}）"
    if not outcome.done:
        log.warning("飛ばしました: %s（%s）", op.path, outcome.detail)
        _append(journal, {"event": "skip", "path": op.path, "detail": outcome.detail})
        return outcome
    _append_moved(
        journal,
        {
            "event": "move",
            "path": op.path,
            "dest": op.dest,
            "is_dir": op.is_dir,
            "files": op.files,
            "size": op.size,
            "src": str(src),
            "dst": str(dst),
            "inode": op.inode,
        },
        src,
        dst,
    )
    _relocate_in_catalog(conn, root_id, op.path, op.dest, op.is_dir, "plan", op.inode)
    if tags is not None:
        tags.follow_moves(plan.root, [(op.path, op.dest)])
    return outcome


def _relocate_in_catalog(conn: sqlite3.Connection, root_id: int, old: str, new: str, is_dir: bool, source: str, inode: int) -> None:
    """ツール自身が動かしたものの行を、新しいパスへ確実に移す（F-PL-5）。移動の履歴も残す。"""
    now = utcnow()
    with conn:
        where_new, args_new = _subtree_sql(new)
        where, args = _subtree_sql(old)
        find = "SELECT inode FROM entries WHERE root_id = ? AND gone_at IS NULL AND relpath = ?"
        there = conn.execute(find, (root_id, new)).fetchone()
        if there is not None and there["inode"] == inode and conn.execute(find, (root_id, old)).fetchone() is None:
            # 動かした直後に別のプロセスの走査が終わっていて、行はもう新しいパスにある
            # （下の処理に進むと、今あるものを消えたことにしてしまう）
            return
        # 移動先に残っている「存在中」の行は古い記録（移動先が空いていたことを確かめてから動かしている）
        conn.execute(
            f"UPDATE entries SET gone_at = ?, gone_by = 'plan' WHERE root_id = ? AND gone_at IS NULL AND {where_new}",
            (now, root_id, *args_new),
        )
        row = conn.execute(
            "SELECT id FROM entries WHERE root_id = ? AND gone_at IS NULL AND relpath = ?", (root_id, old)
        ).fetchone()
        conn.execute(
            f"UPDATE entries SET relpath = ? || substr(relpath, ?) WHERE root_id = ? AND gone_at IS NULL AND {where}",
            (new, len(old) + 1, root_id, *args),
        )
        if row is not None:
            record_move(conn, root_id, int(row["id"]), old, new, is_dir, source, now)


def _catch_up_rename(conn: sqlite3.Connection, plan: Plan, op: PlanOp, root_id: int, tags: TagStore | None) -> None:
    """ツールの外で改名・移動した後、まだ走査していないものを隔離するとき、先にカタログとタグを今のパスへ追従させる。

    追従させないと、タグが前のパスに残る（取り消しても戻らず、後で同じパスに来た別のファイルに付いてしまう）。
    隔離した後の走査では、もう今のパスに実体が無いので、移動と見分けられない。
    """
    find = "SELECT relpath, size, mtime_ns FROM entries WHERE root_id = ? AND gone_at IS NULL AND"
    if conn.execute(f"{find} relpath = ?", (root_id, op.path)).fetchone() is not None:
        return
    rows = conn.execute(f"{find} inode = ? AND is_dir = ?", (root_id, op.inode, int(op.is_dir))).fetchall()
    if len(rows) != 1:
        return
    old = str(rows[0]["relpath"])
    # inode は使い回されるので、ファイルは大きさと更新日時も同じものだけ。前のパスに何かあるなら、改名とは言えない
    if not op.is_dir and (rows[0]["size"], rows[0]["mtime_ns"]) != (op.size, op.mtime_ns):
        return
    if os.path.lexists(plan.root_path / old):
        return
    _relocate_in_catalog(conn, root_id, old, op.path, op.is_dir, "scan", op.inode)
    if tags is not None:
        tags.follow_moves(plan.root, [(old, op.path)])


def _quarantine_one(
    conn: sqlite3.Connection,
    plan: Plan,
    op: PlanOp,
    root_id: int,
    dest_root: Path,
    journal: Path,
    gone_at: str,
    tags: TagStore | None = None,
) -> OpOutcome:
    """1操作を確かめてから隔離フォルダへ移し、実行記録・カタログ・タグを更新する。

    隔離したアイテムのタグは外し、実行記録に残す（パスに残すと、後で同じパスに来た別のファイルに付いてしまう）。
    取り消しで元に戻したら付け直す。
    """
    src = plan.root_path / op.path
    dst = dest_root / op.path
    problem = check_op(plan, op)
    if problem is None and os.path.lexists(dst):
        problem = "隔離先に同じ名前のものがある"
    outcome = OpOutcome(op.path, op.is_dir, op.files, op.size, problem is None, problem or "")
    if problem is None:
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            rename_noreplace(src, dst)
        except OSError as e:
            outcome.done = False
            outcome.detail = f"移動できなかった（{e.strerror}）"
    if not outcome.done:
        log.warning("飛ばしました: %s（%s）", op.path, outcome.detail)
        _append(journal, {"event": "skip", "path": op.path, "detail": outcome.detail})
        return outcome
    # 動かした直後に実行記録を書く。この後のタグの切り離しやカタログの更新が失敗しても、取り消しで元に戻せる
    _append_moved(
        journal,
        {
            "event": "quarantine",
            "path": op.path,
            "is_dir": op.is_dir,
            "files": op.files,
            "size": op.size,
            "src": str(src),
            "dst": str(dst),
            "inode": op.inode,
            "gone_at": gone_at,
        },
        src,
        dst,
    )
    detached: dict[str, Any] = {}
    try:
        _catch_up_rename(conn, plan, op, root_id, tags)
        if tags is not None:
            for key, detach in (
                ("tags", tags.detach_under),
                ("attrs", tags.detach_attrs_under),
                ("relations", tags.detach_relations_under),
                ("dirmeta", tags.detach_dirmeta_under),
            ):
                got = detach(plan.root, op.path)
                if got:
                    detached[key] = got
    finally:
        # 外した分は、途中で失敗しても控えを残す（取り消しで付け直すため）。カタログも、動かした事実に合わせる
        if detached:
            _append(journal, {"event": "detached", "path": op.path, **detached})
        where, args = _subtree_sql(op.path)
        with conn:
            # 隔離したもの（gone_by = 'plan'）は、内容ハッシュによる移動の推定の相手にしない（取り消しで元に戻すため）
            conn.execute(
                f"UPDATE entries SET gone_at = ?, gone_by = 'plan' WHERE root_id = ? AND gone_at IS NULL AND {where}",
                (gone_at, root_id, *args),
            )
    return outcome


@dataclass
class Restorable:
    """取り消しで元に戻す1件（実行記録から復元したもの）。"""

    root: str
    path: str
    is_dir: bool
    files: int
    size: int
    src: Path
    dst: Path
    gone_at: str
    quarantine: Path  # このプランの隔離先（<quarantine_dir>/<プラン ID>）
    kind: str = ACTION_QUARANTINE  # quarantine（隔離から戻す） / move（移動・改名を戻す）
    dest: str = ""  # 移動・改名の移動先（ルートからの相対パス）
    inode: int = 0  # 動かしたものの inode（古い記録には無い）
    root_path: Path | None = None  # 実行したときのルートの絶対パス
    # 隔離のときに外したタグ（相対パス → [タグ, 出所] の一覧）と属性（相対パス → [名前, 値, 出所] の一覧）。戻したら付け直す
    tags: dict[str, list[list[str]]] = field(default_factory=dict)
    attrs: dict[str, list[list[Any]]] = field(default_factory=dict)
    # 隔離のときに外した関係（[元, 先, 種類] の一覧）と、ディレクトリの型・カード
    relations: list[list[str]] = field(default_factory=list)
    dirmeta: dict[str, dict[str, Any]] = field(default_factory=dict)


def _restorable(rec: dict[str, Any], root: str, root_path: Path | None, quarantine: Path) -> Restorable:
    """実行記録の1件（quarantine か move）から、元に戻すための情報を作る。"""
    moving = rec["event"] == "move"
    return Restorable(
        root=root,
        path=rec["path"],
        is_dir=rec["is_dir"],
        files=rec["files"],
        size=rec["size"],
        src=Path(rec["src"]),
        dst=Path(rec["dst"]),
        gone_at="" if moving else rec["gone_at"],
        quarantine=quarantine,
        root_path=root_path,
        kind=ACTION_MOVE if moving else ACTION_QUARANTINE,
        dest=rec["dest"] if moving else "",
        inode=int(rec.get("inode") or 0),
        tags=rec.get("tags") or {},
        attrs=rec.get("attrs") or {},
        relations=rec.get("relations") or [],
        dirmeta=rec.get("dirmeta") or {},
    )


def _was_moved(it: Restorable) -> bool:
    """結果の記録が無い操作について、実体の場所（inode）から、もう動かした後かを判断する。"""
    try:
        st = it.dst.lstat()
    except OSError:
        return False
    if st.st_ino != it.inode or stat.S_ISDIR(st.st_mode) != it.is_dir:
        return False
    try:
        # 元の場所にも同じもの（ハードリンク）があるなら、動かしたものとは言えない
        return it.src.lstat().st_ino != it.inode
    except OSError:
        return True


def pending_restores(journal: Path) -> list[Restorable]:
    """実行記録から、まだ元に戻していない隔離の操作を、実行と逆の順で返す。

    動かした直後の電源断などで結果を記録できなかった操作は、実体が移動先にあれば動かしたものとして含める。
    """
    if not journal.exists():
        raise PlanError(f"実行記録がありません: {journal}")
    root = ""
    quarantine = Path()
    root_path: Path | None = None
    moved: dict[str, Restorable] = {}
    # 動かす前に書いた一覧のうち、結果の記録がまだ無いもの（実行した順）
    unresolved: dict[str, Restorable] = {}

    def settle() -> None:
        """途中で止まった実行の、結果の記録が無い操作を、実体の場所で判断する。"""
        for path, it in unresolved.items():
            # 親のフォルダごと動いたものは、その中身の操作としては動いていない
            parts = path.split("/")
            under_moved = any("/".join(parts[:i]) in moved for i in range(1, len(parts)))
            if not under_moved and _was_moved(it):
                moved[path] = it
        unresolved.clear()

    for rec in read_journal(journal):
        event = rec.get("event")
        if event == "apply":
            settle()
            root = rec["root"]
            quarantine = Path(rec["quarantine"])
            root_path = Path(rec["root_path"]) if rec.get("root_path") else None
        elif event == "intent":
            unresolved = {r["path"]: _restorable(r, root, root_path, quarantine) for r in rec["ops"]}
        elif event in ("quarantine", "move"):
            unresolved.pop(rec["path"], None)
            moved[rec["path"]] = _restorable(rec, root, root_path, quarantine)
        elif event == "skip":
            unresolved.pop(rec["path"], None)
        elif event == "finish":
            unresolved.clear()
        elif event == "detached":
            # 隔離のときに外したタグ・属性・関係・型の控え（隔離の記録とは別に書く。古い記録では隔離の記録の中にある）
            it = moved.get(rec["path"])
            if it is not None:
                it.tags = rec.get("tags") or it.tags
                it.attrs = rec.get("attrs") or it.attrs
                it.relations = rec.get("relations") or it.relations
                it.dirmeta = rec.get("dirmeta") or it.dirmeta
        elif event in ("restore", "purge"):
            # 戻したもの・隔離を空にして消したものは、もう取り消しの対象ではない
            unresolved.pop(rec["path"], None)
            moved.pop(rec["path"], None)
    settle()
    return list(reversed(moved.values()))


def _remove_empty_parents(start: Path, top: Path) -> None:
    """隔離先に残った空のフォルダを、start から top（自身を含む）まで上へ順に消す。"""
    d = start
    while d == top or top in d.parents:
        try:
            d.rmdir()
        except OSError:
            return  # 空でない（他にも隔離したものがある）か、既に無い
        d = d.parent


def _replaced_at_dest(conn: sqlite3.Connection, root_id: int, it: Restorable) -> str | None:
    """移動・改名の行き先にあるものが、このプランで動かしたものではなくなっていれば、その理由を返す。

    動かした後に、利用者がそれを別の場所へ移したり消したりし、同じ名前の別のものを置いていることがある。
    inode は別名保存でも変わるので、違うだけでは断らず、動かした実体が別の場所にあると分かるときに断る。
    """
    if it.inode and it.dst.lstat().st_ino != it.inode:
        elsewhere = conn.execute(
            "SELECT relpath FROM entries WHERE root_id = ? AND inode = ? AND is_dir = ? AND gone_at IS NULL AND relpath <> ?",
            (root_id, it.inode, int(it.is_dir), it.dest),
        ).fetchone()
        if elsewhere is not None:
            return f"動かしたものは、その後 {elsewhere['relpath']} へ移されている"
    move = conn.execute(
        "SELECT entry_id FROM moves WHERE root_id = ? AND old_relpath = ? AND new_relpath = ? AND source = 'plan'"
        " ORDER BY id DESC LIMIT 1",
        (root_id, it.path, it.dest),
    ).fetchone()
    if move is None:
        return None
    row = conn.execute("SELECT relpath, gone_at, sha256 FROM entries WHERE id = ?", (move["entry_id"],)).fetchone()
    if row is None:
        return None
    if row["gone_at"] is None:
        return None if row["relpath"] == it.dest else f"動かしたものは、その後 {row['relpath']} へ移されている"
    now_there = conn.execute(
        "SELECT sha256 FROM entries WHERE root_id = ? AND relpath = ? AND gone_at IS NULL", (root_id, it.dest)
    ).fetchone()
    # いったん見えなくなって戻ってきたもの（同じ内容）は、同じものとして戻す
    if now_there is None or (now_there["sha256"] and now_there["sha256"] == row["sha256"]):
        return None
    return "移動先にあるのは、後から置かれた別のもの"


def _already_back(it: Restorable) -> bool:
    """動かしたものが、もう元の場所に戻っているか（移動先には無く、元の場所に同じ inode のものがある）。"""
    if not it.inode or os.path.lexists(it.dst):
        return False
    try:
        st = it.src.lstat()
    except OSError:
        return False
    return st.st_ino == it.inode and stat.S_ISDIR(st.st_mode) == it.is_dir


def undo_plan(
    conn: sqlite3.Connection,
    plan_id: str,
    *,
    journal_dir: Path,
    snapshot: SnapshotTaker | None,
    reporter: Reporter | None = None,
    tags: TagStore | None = None,
) -> RunResult:
    """実行記録をもとに、隔離・移動したものを元の場所へ戻す（F-PL-4）。

    元の場所に既に別のものがあれば、上書きせずに飛ばす。
    戻したものは常駐の同期がそのままアップロードするので、同期クライアントとの連携は要らない。

    Raises:
        PlanError: 実行記録が無い・戻すものが無い・ルートが見えない。
        SnapshotError: 実行前のスナップショットを撮れなかった。何も動かしていない。
    """
    rep = reporter or Reporter()
    journal = journal_path(journal_dir, plan_id)
    items = pending_restores(journal)
    if not items:
        raise PlanError(f"元に戻すものがありません: {plan_id}")
    root_id = _root_id(conn, items[0].root)
    # ルートが見えない（マウントが外れた・別の場所へ移した）まま戻すと、元のパスにフォルダを作り直して、
    # そこへ置いてしまう。すべて隔離して空になったルートへは戻せるように、空かどうかは見ない
    for base in dict.fromkeys(it.root_path for it in items if it.root_path is not None):
        if not base.is_dir():
            raise PlanError(f"ルートが見つかりません: {base}（移したのなら、元の場所に戻してから取り消してください）")

    result = RunResult(plan_id)
    rep.phase("実行前のスナップショット")
    result.pre_snapshot = _take_pre(snapshot, f"tag-keeper undo {plan_id}")
    _append(journal, {"event": "undo", "pre_snapshot": result.pre_snapshot})
    rep.phase("元に戻す", total=len(items))
    for it in items:
        outcome = OpOutcome(it.path, it.is_dir, it.files, it.size, True)
        # 前の取り消しが、戻した直後の電源断などで記録を残せずに止まった（または手作業で戻した）もの。
        # 動かさずに、タグの付け直しなどの残りだけを行う
        already = _already_back(it)
        if already:
            pass
        elif not os.path.lexists(it.dst):
            outcome.done, outcome.detail = False, "移動先に見つからない" if it.kind == ACTION_MOVE else "隔離先に見つからない"
        elif os.path.lexists(it.src):
            outcome.done, outcome.detail = False, "元の場所に別のものがある"
        elif it.root_path is not None and not _parent_inside(it.src, it.root_path):
            outcome.done, outcome.detail = False, "元の場所がルートの外を指している"
        elif it.kind == ACTION_MOVE and (replaced := _replaced_at_dest(conn, root_id, it)) is not None:
            outcome.done, outcome.detail = False, replaced
        else:
            try:
                it.src.parent.mkdir(parents=True, exist_ok=True)
                rename_noreplace(it.dst, it.src)
            except OSError as e:
                outcome.done, outcome.detail = False, f"移動できなかった（{e.strerror}）"
        if outcome.done:
            # 書けなければ動かす前の場所へ戻して止める（戻した記録が無いと、外したタグを付け直す機会も失う）
            record = {"event": "restore", "path": it.path}
            if already:
                _append(journal, record)
            else:
                _append_moved(journal, record, it.dst, it.src)
        if outcome.done and it.kind == ACTION_MOVE:
            _relocate_in_catalog(conn, root_id, it.dest, it.path, it.is_dir, "plan-undo", it.inode)
            if tags is not None:
                tags.follow_moves(it.root, [(it.dest, it.path)])
        elif outcome.done:
            _remove_empty_parents(it.dst.parent, it.quarantine)
            if tags is not None and it.tags:
                tags.attach(it.root, it.tags)
            if tags is not None and it.attrs:
                tags.attach_attrs(it.root, it.attrs)
            if tags is not None and it.relations:
                tags.attach_relations(it.root, it.relations)
            if tags is not None and it.dirmeta:
                tags.attach_dirmeta(it.root, it.dirmeta)
            where, args = _subtree_sql(it.path)
            now = utcnow()
            with conn:
                # 元の場所が空いていたので、そこに残っている「存在中」の行は古い記録。先に消えたことにする
                conn.execute(
                    f"UPDATE entries SET gone_at = ?, gone_by = 'plan' WHERE root_id = ? AND gone_at IS NULL AND {where}",
                    (now, root_id, *args),
                )
                # 隔離のときに消えたことにした行を生き返らせる（ハッシュなどの記録を引き継ぐ）
                conn.execute(
                    "UPDATE entries SET gone_at = NULL, gone_by = NULL, missing_count = 0, last_seen = ?"
                    f" WHERE root_id = ? AND gone_at = ? AND {where}",
                    (now, root_id, it.gone_at, *args),
                )
        else:
            log.warning("戻せませんでした: %s（%s）", it.path, outcome.detail)
            _append(journal, {"event": "restore-skip", "path": it.path, "detail": outcome.detail})
        result.outcomes.append(outcome)
        rep.advance()

    rep.phase("実行後のスナップショット")
    result.post_snapshot = _take_post(snapshot, result.pre_snapshot, f"tag-keeper undo {plan_id}")
    _append(
        journal,
        {
            "event": "undo-finish",
            "done": len(result.done),
            "skipped": len(result.skipped),
            "post_snapshot": result.post_snapshot,
        },
    )
    return result


# --- 同期が止まったままのときの復旧 ---


def sync_paused(journal: Path) -> str | None:
    """実行記録から、常駐の同期を止めたまま再開できていないかを調べる。

    Returns:
        止めたままなら最後のエラーの内容（無ければ空文字列）、再開済みか連携していなければ None。
    """
    if not journal.exists():
        return None
    paused: str | None = None
    for rec in read_journal(journal):
        event = rec.get("event")
        if event == "sync-pause":
            paused = ""
        elif event == "sync-error" and paused is not None:
            paused = str(rec.get("detail", ""))
        elif event == "sync-resume":
            paused = None
    return paused


def retry_sync(
    plan_id: str,
    *,
    journal_dir: Path,
    sync: SyncGuard,
    reporter: Reporter | None = None,
) -> str | None:
    """反映に失敗して止まったままの同期を、もう一度反映してから再開する。

    Returns:
        失敗したら理由、成功したら None。
    """
    journal = journal_path(journal_dir, plan_id)
    if sync_paused(journal) is None:
        raise PlanError(f"同期を止めたままのプランではありません: {plan_id}")
    max_children = 0
    was_active = True
    paths: list[str] = []
    for rec in read_journal(journal):
        if rec.get("event") == "sync-pause":
            max_children = int(rec.get("max_children", 0))
            # 古い記録には無い（これまでどおり再開する）
            was_active = rec.get("was_active", True) is not False
        elif rec.get("event") == "quarantine":
            paths.append(sync.relpath(Path(rec["src"])))
    return _flush_and_resume(sync, journal, paths, max_children, reporter or Reporter(), restart=was_active)


def force_resume_sync(plan_id: str, *, journal_dir: Path, sync: SyncGuard) -> None:
    """反映をあきらめて、常駐の同期だけを再開する（利用者が状況を確かめた上で選ぶ）。"""
    journal = journal_path(journal_dir, plan_id)
    sync.resume()
    _append(journal, {"event": "sync-resume", "forced": True})


# --- 隔離を空にする（F-PL-3） ---


@dataclass
class PurgeResult:
    """隔離を空にした結果。"""

    plan_id: str
    removed: int = 0  # 消したもの（隔離した単位。フォルダは1件）
    files: int = 0
    size: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)  # 消せなかったもの（パス, 理由）。取り消しの対象に残る
    pre_snapshot: int | None = None
    post_snapshot: int | None = None


def purgeable(journal: Path) -> list[Restorable]:
    """隔離フォルダに残っていて、空にできるもの（まだ取り消していない隔離）。実行記録が無ければ空。"""
    if not journal.exists():
        return []
    return [r for r in pending_restores(journal) if r.kind == ACTION_QUARANTINE]


def _delete_tree(path: Path, on_bytes: Callable[[int], None]) -> tuple[int, int]:
    """ファイルかフォルダを消す。シンボリックリンクはたどらず、リンクそのものを消す。消したファイルの数と容量を返す。"""
    if path.is_symlink() or not path.is_dir():
        st = path.lstat()
        path.unlink()
        on_bytes(st.st_size)
        return 1, st.st_size
    files = size = 0
    for dirpath, dirnames, filenames in os.walk(path, topdown=False):
        for name in filenames:
            p = os.path.join(dirpath, name)
            st = os.lstat(p)
            os.unlink(p)
            files += 1
            size += st.st_size
            on_bytes(st.st_size)
        for name in dirnames:
            p = os.path.join(dirpath, name)
            # フォルダを指すシンボリックリンクは dirnames に入る（たどらない）。リンクだけを消す
            if os.path.islink(p):
                os.unlink(p)
            else:
                os.rmdir(p)
    os.rmdir(path)
    return files, size


def purge_quarantine(
    plan_id: str,
    *,
    journal_dir: Path,
    snapshot: SnapshotTaker | None,
    reporter: Reporter | None = None,
) -> PurgeResult:
    """プランで隔離したものを完全に消す（隔離を空にする。F-PL-3）。消したものは取り消せなくなる。

    消すのは、実行記録にある隔離先（<quarantine_dir>/<プラン ID>/）の中の、まだ取り消していないものだけ。
    シンボリックリンクはたどらない。前後にスナップショットを撮り（撮れなければ何も消さない）、
    1件消すたびに実行記録に残す（途中で止まっても、消したものと残っているものが分かるように）。

    Raises:
        PlanError: 空にするものが無い・隔離先が不正。何も消していない。
        SnapshotError: 実行前のスナップショットを撮れなかった。何も消していない。
    """
    rep = reporter or Reporter()
    journal = journal_path(journal_dir, plan_id)
    items = purgeable(journal)
    if not items:
        raise PlanError(f"隔離フォルダに残っているものがありません: {plan_id}")
    quarantine = items[0].quarantine
    if quarantine.name != plan_id:
        raise PlanError(f"実行記録の隔離先がプランと合いません: {quarantine}")
    for it in items:
        if not _parent_inside(it.dst, quarantine):
            raise PlanError(f"隔離先の外を指しているので消しません: {it.dst}")

    result = PurgeResult(plan_id)
    rep.phase("実行前のスナップショット")
    result.pre_snapshot = _take_pre(snapshot, f"tag-keeper purge {plan_id}")
    _append(journal, {"event": "purge-start", "items": len(items), "pre_snapshot": result.pre_snapshot})
    rep.phase("隔離を空にする", total=sum(it.size for it in items), unit="B")
    for it in items:
        if not os.path.lexists(it.dst):
            # 手作業で消したものなど。もう無いので、空にしたものとして記録する
            _append(journal, {"event": "purge", "path": it.path, "files": 0, "size": 0, "detail": "隔離先に見つからない"})
            result.removed += 1
            rep.advance(it.size)
            continue
        try:
            files, size = _delete_tree(it.dst, rep.advance)
        except OSError as e:
            detail = f"消せなかった（{e.strerror or e}）"
            log.warning("隔離から消せませんでした: %s（%s）", it.path, detail)
            _append(journal, {"event": "purge-skip", "path": it.path, "detail": detail})
            result.failed.append((it.path, detail))
            continue
        _append(journal, {"event": "purge", "path": it.path, "files": files, "size": size})
        _remove_empty_parents(it.dst.parent, quarantine)
        result.removed += 1
        result.files += files
        result.size += size
    rep.phase("実行後のスナップショット")
    result.post_snapshot = _take_post(snapshot, result.pre_snapshot, f"tag-keeper purge {plan_id}")
    _append(
        journal,
        {
            "event": "purge-finish",
            "removed": result.removed,
            "files": result.files,
            "size": result.size,
            "failed": len(result.failed),
            "post_snapshot": result.post_snapshot,
        },
    )
    log.info("隔離を空にしました: %s  %d 件（ファイル %d、%d バイト）", plan_id, result.removed, result.files, result.size)
    return result


# --- プランの一覧と状態 ---


@dataclass
class PlanInfo:
    """プランの概要（一覧の表示用）。"""

    id: str
    file: Path
    root: str
    created_at: str
    ops: int
    files: int
    size: int
    skipped: int
    # draft: 未実行 / applied: 実行済み / partially-undone: 一部を取り消し済み / undone: 取り消し済み
    # interrupted: 実行が途中で止まった / purged: 隔離を空にした（もう取り消せない）
    state: str
    sync_paused: str | None = None
    quarantined: int = 0
    quarantined_size: int = 0


def plan_state(journal: Path) -> tuple[str, int, int]:
    """実行記録から、プランの状態と、隔離中の件数・容量を求める。"""
    if not journal.exists():
        return "draft", 0, 0
    applied = finished = restored = purged = False
    ops_since_apply = 0
    for rec in read_journal(journal):
        event = rec.get("event")
        if event == "apply":
            applied, finished, ops_since_apply = True, False, 0
        elif event in ("quarantine", "move"):
            ops_since_apply += 1
        elif event == "abort" and ops_since_apply == 0:
            # 何も動かす前に止めた（動いている同期を待ち切れなかったなど）。未実行に戻し、画面から実行し直せるようにする
            applied = False
        elif event == "finish":
            finished = True
        elif event == "restore":
            restored = True
        elif event == "purge":
            purged = True
    pending = pending_restores(journal)
    n, size = len(pending), sum(r.size for r in pending)
    if not applied:
        return "draft", n, size
    if not finished:
        return "interrupted", n, size
    if purged and not pending:
        return "purged", n, size
    if restored:
        return ("partially-undone" if pending else "undone"), n, size
    return "applied", n, size


def plan_info(plan_file: Path, journal_dir: Path) -> PlanInfo:
    """プランのファイルと実行記録から概要を作る。"""
    plan = load_plan(plan_file)
    journal = journal_path(journal_dir, plan.id)
    state, n, size = plan_state(journal)
    active = [op for op in plan.ops if not op.skip]
    return PlanInfo(
        id=plan.id,
        file=plan_file,
        root=plan.root,
        created_at=plan.created_at,
        ops=len(active),
        files=sum(op.files for op in active),
        size=sum(op.size for op in active),
        skipped=len(plan.ops) - len(active),
        state=state,
        sync_paused=sync_paused(journal),
        quarantined=n,
        quarantined_size=size,
    )


def list_plans(plans_dir: Path, journal_dir: Path) -> list[PlanInfo]:
    """プランの一覧を新しい順に返す。読めないファイルは警告して飛ばす。"""
    out: list[PlanInfo] = []
    for f in sorted(plans_dir.glob("*.toml"), reverse=True):
        try:
            out.append(plan_info(f, journal_dir))
        except (PlanError, OSError, ValueError, KeyError, TypeError) as e:
            # 1つのプランが読めなくても、一覧（と、それを使う全画面）は出す
            log.warning("プランを読めないので一覧から外します: %s (%s)", f, e)
    return out


def set_skips(plan_file: Path, skip_paths: set[str]) -> Plan:
    """プランの各操作の skip を、skip_paths に含まれるかどうかに合わせて書き直す。"""
    plan = load_plan(plan_file)
    for op in plan.ops:
        op.skip = op.path in skip_paths
    write_plan(plan, plan_file)
    return plan
