"""全文検索（要件 F-SE-1・F-SE-2・F-EX-5・F-EX-6）。

- 本文は内容ハッシュをキーに、カタログの extracts 表へ保存する（移動・改名・重複のときに抽出し直さない）
- 索引は SQLite の FTS5（trigram）。日本語を単語に区切らず、3文字組で探す。2文字以下の語は、索引を使わずに本文を探す
- 抽出するのは、ハッシュを計算済みのファイル。書類（PDF・Office）を優先し、新しいものから順に行う。
  Web の画面を動かしている間は、裏のスレッド（ExtractWorker）が少しずつ進める。ジョブの枠は使わない
  （書き込むのは extracts 表だけで、ツリーにもカタログの一覧にも触れないため）
- 作り直せる生成物（node_modules など）・バージョン管理の中身・アプリのデータの中は、索引に入れない
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tag_keeper import extract, media, rules
from tag_keeper.catalog import connect, fts_enabled, utcnow
from tag_keeper.config import Config, ExtractConfig

log = logging.getLogger(__name__)

# 索引に入れないフォルダ（中のテキストは検索の邪魔になり、索引を大きくするだけなので）
_SKIP_DIRS = rules.REGENERABLE_DIRS | rules.VCS_DIRS

# 検索の「種類」で絞り込むときの拡張子
KINDS: dict[str, frozenset[str]] = {
    "pdf": frozenset({".pdf"}),
    "office": frozenset(
        {".docx", ".docm", ".doc", ".xlsx", ".xlsm", ".xls", ".pptx", ".pptm", ".ppt", ".odt", ".ods", ".odp", ".rtf"}
    ),
    "text": extract.TEXT_EXTS,
    "image": frozenset({".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".svg"}),
    "video": media.NATIVE_VIDEO | media.CONVERT_VIDEO,
    "audio": frozenset({".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}),
    "archive": frozenset({".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".lzh"}),
}
# 書類 = PDF・Office・テキスト
KINDS["document"] = KINDS["pdf"] | KINDS["office"] | KINDS["text"]

# trigram の索引で探せる語の長さの下限（これより短い語は、索引を使わずに本文を探す）
TRIGRAM = 3


def ext_of(relpath: str) -> str:
    """パスの拡張子（小文字）。隠しファイルの先頭の . は拡張子とみなさない。"""
    return rules.split_ext(relpath.rsplit("/", 1)[-1])[1].lower()


def _skipped(relpath: str, app_data: frozenset[str]) -> bool:
    """索引に入れないフォルダの中にあるか。"""
    return any(p in _SKIP_DIRS or p in app_data for p in relpath.split("/")[:-1])


def _priority(ext: str) -> int:
    """抽出の順番（小さいほど先）: 書類 → テキスト → 画像。"""
    if ext == ".pdf" or ext in extract.INDEX_OFFICE_PARTS:
        return 0
    if ext in extract.TEXT_EXTS:
        return 1
    return 2


def _like_escape(s: str) -> str:
    """LIKE の特殊文字（% と _）を、ESCAPE '\\' で文字どおりに扱えるようにする。"""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass(frozen=True)
class Pending:
    """本文をまだ抽出していないファイル（同じ内容のものは1件にまとめる）。"""

    sha256: str
    relpath: str
    size: int
    mtime_ns: int


def pending(
    conn: sqlite3.Connection,
    root_id: int,
    cfg: ExtractConfig,
    *,
    ocr_ready: bool,
    app_data: Iterable[str] = (),
    limit: int | None = None,
    skip: Iterable[str] = (),
    no_extract: Iterable[str] = (),
) -> list[Pending]:
    """本文をまだ抽出していないファイル。書類を優先し、新しいものから順に返す。

    ハッシュが今の中身のもの（計算した後に変わっていないもの）だけを対象にする。
    OCR を使えるなら、以前に OCR を使えずに後回しにしたもの（method = "scan"）も含める。

    Args:
        conn: カタログへの接続。
        root_id: ルートの ID。
        cfg: 抽出の設定。
        ocr_ready: OCR を使えるか。
        app_data: アプリのデータとみなすフォルダ名（中は索引に入れない）。
        limit: 返す件数の上限。
        skip: 飛ばす内容ハッシュ（この実行では読めなかったものなど）。
        no_extract: 本文を索引に入れないフォルダ（配下も含む。F-EX-7）。
    """
    import unicodedata as _ud

    closed = [_ud.normalize("NFC", p) for p in no_extract]
    exts = sorted(extract.index_exts(cfg.ocr and cfg.ocr_images))
    # 拡張子での絞り込みは SQL で行う（索引に入れない種類のファイルが多くても、毎回 Python で全件を見ないように）
    like = " OR ".join("e.relpath LIKE ?" for _ in exts)
    rows = conn.execute(
        "SELECT e.sha256, e.relpath, e.size, e.mtime_ns FROM entries e"
        " LEFT JOIN extracts x ON x.sha256 = e.sha256"
        " WHERE e.root_id = ? AND e.gone_at IS NULL AND e.is_dir = 0 AND e.sha256 IS NOT NULL"
        " AND e.hashed_size IS e.size AND e.hashed_mtime_ns IS e.mtime_ns"
        f" AND (x.id IS NULL OR (x.method = 'scan' AND ?)) AND ({like})",
        (root_id, int(ocr_ready), *(f"%{x}" for x in exts)),
    )
    app = frozenset(app_data)
    skipped = set(skip)
    want = set(exts)
    best: dict[str, Pending] = {}
    for r in rows:
        sha, rel = str(r["sha256"]), str(r["relpath"])
        if sha in skipped or ext_of(rel) not in want or _skipped(rel, app):
            continue
        if closed and any(_ud.normalize("NFC", rel).startswith(c + "/") for c in closed):
            continue
        cur = best.get(sha)
        if cur is None or r["mtime_ns"] > cur.mtime_ns:
            best[sha] = Pending(sha, rel, int(r["size"]), int(r["mtime_ns"]))
    items = sorted(best.values(), key=lambda p: (_priority(ext_of(p.relpath)), -p.mtime_ns, p.relpath))
    return items[:limit] if limit else items


def store(conn: sqlite3.Connection, sha256: str, ex: extract.Extracted) -> None:
    """抽出の結果を保存する（同じ内容ハッシュのものは置き換える。索引はトリガーで更新される）。"""
    with conn:
        conn.execute(
            "INSERT INTO extracts(sha256, method, text, note, created_at) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(sha256) DO UPDATE SET method = excluded.method, text = excluded.text,"
            " note = excluded.note, created_at = excluded.created_at",
            (sha256, ex.method, ex.text, ex.note, utcnow()),
        )


# どの存在中のファイルの内容でもなくなった本文を、消えてからこの日数だけ残す
# （この間に同じ内容のファイルが戻ってくれば、読み直さずに済む。内容ハッシュで移動を結び付ける期間の既定と同じ）
ORPHAN_DAYS = 30


def prune(conn: sqlite3.Connection, config: Config, *, keep_days: int = ORPHAN_DAYS) -> int:
    """要らなくなった本文（と読み取りの結果）を消し、消した本文の数を返す。

    - 書き換えた・削除したファイルの古い本文: その内容ハッシュを持つファイルが今は無く、消えてから keep_days 日を過ぎたもの
      （消したはずの内容が検索に出続けないように。索引の肥大も防ぐ）
    - 「本文を索引に入れない」にしたフォルダ（F-EX-7）の中にしか無い内容の本文（切り替える前に読み取った分）

    読めなかった記録（method = error・none など）も同じ基準で消える（対応するファイルが無くなれば不要）。
    """
    import datetime as dt

    cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=keep_days)).isoformat(timespec="seconds")
    # 索引に入れないフォルダの中にしか無い内容（どのルートでも、外に同じ内容のファイルが1つも無いもの）
    inside: set[str] = set()
    outside: set[str] = set()
    for row in conn.execute("SELECT id FROM roots").fetchall():
        closed = [unicodedata.normalize("NFC", p) for p in _no_extract(config, int(row["id"]), conn)]
        for r in conn.execute(
            "SELECT e.sha256, e.relpath FROM entries e JOIN extracts x ON x.sha256 = e.sha256"
            " WHERE e.root_id = ? AND e.gone_at IS NULL AND e.is_dir = 0",
            (int(row["id"]),),
        ):
            rel = unicodedata.normalize("NFC", str(r["relpath"]))
            (inside if any(rel.startswith(c + "/") for c in closed) else outside).add(str(r["sha256"]))
    closed_only = sorted(inside - outside)
    removed = 0
    with conn:
        for i in range(0, len(closed_only), 500):
            chunk = closed_only[i : i + 500]
            removed += conn.execute(f"DELETE FROM extracts WHERE sha256 IN ({','.join('?' * len(chunk))})", chunk).rowcount
        live = "SELECT sha256 FROM entries WHERE sha256 IS NOT NULL AND (gone_at IS NULL OR gone_at >= ?)"
        removed += conn.execute(f"DELETE FROM extracts WHERE sha256 NOT IN ({live})", (cutoff,)).rowcount
        conn.execute(f"DELETE FROM analyses WHERE sha256 NOT IN ({live})", (cutoff,))
    # 意味検索の索引があれば、本文の消えたものを除く（消したはずの内容のベクトルを残さない）
    from tag_keeper import semantic

    semantic.prune(conn)
    if removed:
        log.info("要らなくなった本文を索引から消しました: %s 件", f"{removed:,}")
    return removed


def retry_errors(conn: sqlite3.Connection) -> int:
    """読めなかった記録（時間切れ・壊れたファイルなど。書き起こしの失敗も含む）を消し、次の抽出で読み直させる。消した数を返す。

    UTF-16 のファイルを文字化けしたまま入れていた古い記録（先頭の BOM が2つの置き換え文字になっている）も消す。
    """
    with conn:
        return conn.execute(
            "DELETE FROM extracts WHERE method = 'error' OR (method = 'text' AND substr(text, 1, 2) = ?)", ("\ufffd\ufffd",)
        ).rowcount


def extract_item(root: Path, item: Pending, cfg: ExtractConfig, ocr_lang: str | None) -> extract.Extracted | None:
    """1件の本文を取り出す。読む前後でファイルが変わっていれば None（ハッシュを計算し直してから読む）。"""
    path = root / item.relpath
    try:
        before = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    if (before.st_size, before.st_mtime_ns) != (item.size, item.mtime_ns):
        return None
    ex = extract.extract_text(
        path,
        max_chars=cfg.max_chars,
        max_mb=cfg.max_mb,
        ocr_lang=ocr_lang,
        ocr_pages=cfg.ocr_pages,
        ocr_images=cfg.ocr_images,
    )
    try:
        after = os.stat(path, follow_symlinks=False)
    except OSError:
        return None
    if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        return None
    return ex


def app_data_names(config: Config) -> frozenset[str]:
    """アプリのデータとみなすフォルダ名（既定と、設定で足したもの）。"""
    return rules.DEFAULT_APP_DATA_NAMES | frozenset(config.hygiene.app_data_names)


@dataclass
class ExtractResult:
    """まとめて抽出した結果の件数。"""

    done: int = 0
    ocr: int = 0
    errors: int = 0
    skipped: int = 0  # 読んでいる間に変わった・道具が無いなど、今回は保存しなかったもの


def run_pending(
    conn: sqlite3.Connection,
    root_id: int,
    root: Path,
    config: Config,
    *,
    limit: int | None = None,
    on_start: Callable[[int], None] | None = None,
    on_item: Callable[[Pending, extract.Extracted | None], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> ExtractResult:
    """抽出していないファイルの本文を、まとめて抽出して保存する（CLI の extract）。"""
    cfg = config.extract
    ocr_lang = extract.ocr_languages(cfg.ocr_lang) if cfg.ocr else None
    items = pending(conn, root_id, cfg, ocr_ready=ocr_lang is not None, app_data=app_data_names(config), limit=limit,
                    no_extract=_no_extract(config, root_id, conn))
    if on_start is not None:
        on_start(len(items))
    res = ExtractResult()
    for it in items:
        if should_stop is not None and should_stop():
            break
        ex = extract_item(root, it, cfg, ocr_lang)
        if ex is None or ex.method == "unavailable":
            res.skipped += 1
        else:
            store(conn, it.sha256, ex)
            res.done += 1
            res.ocr += ex.method == "ocr"
            res.errors += ex.method == "error"
        if on_item is not None:
            on_item(it, ex)
    return res


# タグのログの読み込みは、件数が増えると秒の単位になる。抽出は数十件ごとに繰り返すので、読んだものを使い回す
# （ログが変わっていれば TagStore が自分で読み直す）
_STORES: dict[Path, Any] = {}


def _no_extract(config: Config, root_id: int, conn: sqlite3.Connection) -> list[str]:
    """ルートの「本文を索引に入れない」フォルダ（タグのログから）。"""
    from tag_keeper.tags import TagStore

    row = conn.execute("SELECT name FROM roots WHERE id = ?", (root_id,)).fetchone()
    if row is None:
        return []
    store = _STORES.setdefault(config.tags.dir, TagStore(config.tags.dir))
    return store.no_extract_of(str(row["name"]))


def index_status(conn: sqlite3.Connection, root_id: int, config: Config) -> dict[str, Any]:
    """索引の状況（画面の表示用）: 抽出済みの数・待っている数・OCR を使えるか・索引があるか。"""
    cfg = config.extract
    ocr_lang = extract.ocr_languages(cfg.ocr_lang) if cfg.ocr else None
    waiting = len(pending(conn, root_id, cfg, ocr_ready=ocr_lang is not None, app_data=app_data_names(config),
                          no_extract=_no_extract(config, root_id, conn)))
    (indexed,) = conn.execute(
        "SELECT COUNT(DISTINCT x.sha256) FROM extracts x JOIN entries e ON e.sha256 = x.sha256"
        " WHERE e.root_id = ? AND e.gone_at IS NULL AND x.method IN ('pdftotext', 'office', 'text', 'ocr', 'transcript', 'describe')",
        (root_id,),
    ).fetchone()
    (scans,) = conn.execute(
        "SELECT COUNT(DISTINCT x.sha256) FROM extracts x JOIN entries e ON e.sha256 = x.sha256"
        " WHERE e.root_id = ? AND e.gone_at IS NULL AND x.method = 'scan'",
        (root_id,),
    ).fetchone()
    return {
        "enabled": cfg.enabled,
        "indexed": indexed,
        "pending": waiting,
        "waiting_ocr": 0 if ocr_lang else scans,
        "ocr": ocr_lang,
        "ocr_enabled": cfg.ocr,
        "fts": fts_enabled(conn),
    }


# ---------- 探す ----------


def query_terms(text: str) -> list[str]:
    """検索語を、索引の本文と同じ表記（NFKC）にそろえて、空白で区切る。"""
    return [w for w in unicodedata.normalize("NFKC", text).split() if w]


def text_match_sql(conn: sqlite3.Connection, terms: list[str]) -> tuple[str, list[Any]]:
    """本文に terms をすべて含む内容ハッシュを返す副問い合わせ（SQL と引数）。

    3文字以上の語は FTS5 の索引（trigram）で、それより短い語（「税金」など）は本文の LIKE で探す。
    索引が無いときは、すべて LIKE で探す（遅いが、結果は同じ）。大文字・小文字は区別しない。
    """
    conds: list[str] = []
    args: list[Any] = []
    long_terms = [w for w in terms if len(w) >= TRIGRAM]
    short_terms = [w for w in terms if len(w) < TRIGRAM]
    if long_terms and fts_enabled(conn):
        conds.append("x.id IN (SELECT rowid FROM extracts_fts WHERE extracts_fts MATCH ?)")
        args.append(" ".join('"' + w.replace('"', '""') + '"' for w in long_terms))
    else:
        short_terms = terms
    for w in short_terms:
        conds.append("x.text LIKE ? ESCAPE '\\'")
        args.append(f"%{_like_escape(w)}%")
    return "SELECT x.sha256 FROM extracts x WHERE " + " AND ".join(conds or ["0"]), args


def _day_start_ns(day: str) -> int:
    """YYYY-MM-DD の日の始まり（この端末の時刻の 0 時）を、ナノ秒の UNIX 時刻にする。不正なら ValueError。"""
    import datetime as dt

    date = dt.date.fromisoformat(day.strip())
    if not 1900 <= date.year < 2200:
        raise ValueError(f"年が範囲の外です: {day}")  # ナノ秒にすると SQLite の整数に収まらない
    return int(dt.datetime.combine(date, dt.time()).timestamp()) * 1_000_000_000


# find_entries の並び順（キー → ORDER BY 句）。日時が同じものはパスの順にして、結果の順を毎回そろえる
ORDERS: dict[str, str] = {
    "": " ORDER BY relpath, gone_at",
    "mtime": " ORDER BY mtime_ns DESC, relpath, gone_at",
    # first_seen は UTC の ISO 8601 文字列なので、文字の順がそのまま時刻の順になる
    "added": " ORDER BY first_seen DESC, relpath, gone_at",
}


def find_entries(
    conn: sqlite3.Connection,
    root_id: int,
    *,
    words: Iterable[str] = (),
    text: str = "",
    kind: str = "",
    files_only: bool = True,
    under: str = "",
    after: str = "",
    before: str = "",
    min_size: int | None = None,
    max_size: int | None = None,
    gone: bool = False,
    order: str = "",
) -> list[sqlite3.Row]:
    """名前・パス・本文・種類・場所・日付・大きさで、アイテムを探す（タグと属性での絞り込みは呼び出し側で行う）。

    Args:
        conn: カタログへの接続。
        root_id: ルートの ID。
        words: パス（名前とフォルダ）に含む語。すべて含むものを返す。大文字・小文字は区別しない。
        text: 本文に含む語（空白区切りで、すべて含むもの）。
        kind: 種類（KINDS のキー）。指定するとファイルだけを返す。
        files_only: フォルダを除くか。
        under: このフォルダの配下だけ（ルートからの相対パス。"" はすべて）。
        after: この日（YYYY-MM-DD、この端末の時刻）以降に更新されたものだけ。
        before: この日（を含む）までに更新されたものだけ。
        min_size: これ以上の大きさ（バイト）のファイルだけ。
        max_size: これ以下の大きさのファイルだけ。
        gone: 今は無いもの（消えた・動いた前のパス）も含める（F-VS-4）。今あるパスと同じものは除き、同じパスは最後の記録だけ。
        order: 並び順。""（パスの順）、"mtime"（更新日時の新しい順）、"added"（カタログに初めて現れた日時の新しい順）。
            同じ日時のものはパスの順。

    Returns:
        relpath・is_dir・size・mtime_ns・first_seen・sha256・gone_at を持つ行（order の順）。
    """
    if order not in ORDERS:
        raise ValueError(f"並び順が不正です: {order}")
    sql = "SELECT relpath, is_dir, size, mtime_ns, first_seen, sha256, gone_at FROM entries WHERE root_id = ?"
    args: list[Any] = [root_id]
    if not gone:
        sql += " AND gone_at IS NULL"
    if files_only or kind or text.strip() or min_size is not None or max_size is not None:
        sql += " AND is_dir = 0"
    for w in words:
        # カタログの名前は元の表記のまま。Mac で作った名前（濁点が分かれた NFD）も見つかるように、両方の表記で探す
        # （NFKC にすると元の名前と食い違うので使わない）
        forms = list(dict.fromkeys(unicodedata.normalize(form, w) for form in ("NFC", "NFD")))
        sql += " AND (" + " OR ".join(["relpath LIKE ? ESCAPE '\\'"] * len(forms)) + ")"
        args.extend(f"%{_like_escape(f)}%" for f in forms)
    if under:
        # LIKE は % や _ を含むフォルダ名で誤るので、先頭の部分文字列で比べる
        # 名前と同じく、NFC と NFD の両方の表記で比べる
        forms = list(dict.fromkeys([under, *(unicodedata.normalize(form, under) for form in ("NFC", "NFD"))]))
        sql += " AND (" + " OR ".join(["relpath = ? OR substr(relpath, 1, ?) = ?"] * len(forms)) + ")"
        for f in forms:
            args.extend([f, len(f) + 1, f + "/"])
    if after:
        sql += " AND mtime_ns >= ?"
        args.append(_day_start_ns(after))
    if before:
        import datetime as dt

        _day_start_ns(before)  # 年の範囲を先に確かめる（9999-12-31 の翌日は作れない）
        next_day = (dt.date.fromisoformat(before.strip()) + dt.timedelta(days=1)).isoformat()
        sql += " AND mtime_ns < ?"
        args.append(_day_start_ns(next_day))
    if min_size is not None:
        sql += " AND size >= ?"
        args.append(min_size)
    if max_size is not None:
        sql += " AND size <= ?"
        args.append(max_size)
    terms = query_terms(text)
    if terms:
        sub, sub_args = text_match_sql(conn, terms)
        sql += f" AND sha256 IN ({sub})"
        args.extend(sub_args)
    rows = conn.execute(sql + ORDERS[order], args).fetchall()
    if kind:
        exts = KINDS.get(kind, frozenset())
        rows = [r for r in rows if ext_of(r["relpath"]) in exts]
    if gone:
        # 今あるパスはその行だけ。今は無いパスは、最後に消えた記録だけを残す
        live = {r["relpath"] for r in rows if r["gone_at"] is None}
        latest: dict[str, sqlite3.Row] = {}
        for r in rows:
            if r["gone_at"] is None or r["relpath"] in live:
                continue
            cur = latest.get(r["relpath"])
            if cur is None or str(r["gone_at"]) > str(cur["gone_at"]):
                latest[r["relpath"]] = r
        keep = {id(r) for r in rows if r["gone_at"] is None} | {id(r) for r in latest.values()}
        # 元の並び（order の順）を保ったまま、残すものだけにする
        rows = [r for r in rows if id(r) in keep]
    return rows


def snippets(conn: sqlite3.Connection, shas: Iterable[str], terms: list[str], width: int = 120) -> dict[str, str]:
    """本文の中で、最初の検索語の前後を切り出す（結果の一覧に、どこで一致したかを見せるため）。"""
    shas = list(dict.fromkeys(shas))
    if not shas or not terms:
        return {}
    term = terms[0].lower()
    out: dict[str, str] = {}
    for i in range(0, len(shas), 500):
        chunk = shas[i : i + 500]
        marks = ",".join("?" * len(chunk))
        # 本文の全体を Python に持ってこないよう、切り出しは SQL で行う（lower は ASCII だけを小文字にする）
        for r in conn.execute(
            "SELECT sha256, instr(lower(text), ?) AS pos, substr(text, max(1, instr(lower(text), ?) - 40), ?) AS snip,"
            f" length(text) AS n FROM extracts WHERE sha256 IN ({marks})",
            (term, term, width, *chunk),
        ):
            if not r["pos"]:
                continue
            s = " ".join(str(r["snip"]).split())
            start = max(1, int(r["pos"]) - 40)
            out[str(r["sha256"])] = ("…" if start > 1 else "") + s + ("…" if start + width <= int(r["n"]) else "")
    return out


# ---------- 裏で抽出し続ける ----------


# 裏の処理が、要らなくなった本文を掃除する間隔（秒）
PRUNE_INTERVAL = 24 * 3600.0


class ExtractWorker:
    """Web の画面を動かしている間、裏で本文を抽出し続ける（[extract] enabled）。

    抽出するものが無くなったら idle 秒待つ。ルートを最新にした後などは poke() で起こす。
    この実行の中で読めなかったもの（道具が無い・読んでいる間に変わった）は、同じ内容ハッシュでは試し直さない。
    """

    def __init__(
        self,
        db_path: Path,
        config: Callable[[], Config],
        *,
        idle: float = 300.0,
        batch: int = 20,
        first: float = 30.0,
    ) -> None:
        """
        Args:
            db_path: カタログのパス。
            config: 今の設定を返す関数（設定の変更を再起動なしで反映するため、毎回読む）。
            idle: 抽出するものが無いときに待つ秒数。
            batch: 1回にまとめて選ぶ件数。
            first: 起動してから最初に始めるまでの秒数。
        """
        self.db_path = db_path
        self.config = config
        self.idle = idle
        self.batch = batch
        self.first = first
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._skip: set[str] = set()
        self._thread: threading.Thread | None = None
        self.current: str | None = None
        self.done = 0
        # 要らなくなった本文を最後に掃除した時刻（time.monotonic）
        self._pruned_at: float | None = None

    def start(self) -> None:
        """裏のスレッドを始める。"""
        self._thread = threading.Thread(target=self._loop, name="extract", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """裏のスレッドを止める（今の1件を読み終えたところで止まる）。"""
        self._stop.set()
        self._wake.set()

    def poke(self) -> None:
        """待っている間でも、すぐに抽出するものを探し直させる。"""
        self._wake.set()

    def _loop(self) -> None:
        if self._stop.wait(self.first):
            return
        while not self._stop.is_set():
            worked = False
            try:
                worked = self.run_once()
            except Exception as e:  # noqa: BLE001 - 一時的な失敗（カタログのロックなど）で止めない
                log.warning("本文の抽出に失敗しました: %s", e)
            if not worked:
                self._wake.wait(self.idle)
                self._wake.clear()

    def run_once(self) -> bool:
        """抽出していないものを1まとまり抽出する。何か抽出したら True。"""
        config = self.config()
        cfg = config.extract
        if not cfg.enabled:
            return False
        ocr_lang = extract.ocr_languages(cfg.ocr_lang) if cfg.ocr else None
        conn = connect(self.db_path)
        try:
            for rc in config.roots:
                row = conn.execute("SELECT id FROM roots WHERE name = ?", (rc.name,)).fetchone()
                if row is None:
                    continue
                items = pending(
                    conn, int(row["id"]), cfg, ocr_ready=ocr_lang is not None,
                    app_data=app_data_names(config), limit=self.batch, skip=self._skip,
                    no_extract=_no_extract(config, int(row["id"]), conn),
                )
                for it in items:
                    if self._stop.is_set():
                        return True
                    self.current = f"{rc.name}/{it.relpath}"
                    ex = extract_item(rc.path, it, cfg, ocr_lang)
                    if ex is None or ex.method == "unavailable":
                        self._skip.add(it.sha256)
                        continue
                    store(conn, it.sha256, ex)
                    self.done += 1
                if items:
                    return True
            # 抽出するものが無い。要らなくなった本文を、1日に1回だけ掃除する
            if self._pruned_at is None or time.monotonic() - self._pruned_at >= PRUNE_INTERVAL:
                self._pruned_at = time.monotonic()
                prune(conn, config)
            return False
        finally:
            self.current = None
            conn.close()
