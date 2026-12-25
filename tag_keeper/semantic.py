"""意味検索（要件 F-SE-6 のうち、文章の意味）。[semantic] model を指定したときだけ動く。

- 抽出済みの本文（extracts）を短い文章に分け、ollama の埋め込みのモデルでベクトルにして、カタログの中の表に保存する
- 索引は作り直せるキャッシュ。表は最初に索引を作るときに初めて作る（指定が無ければ、カタログの中身は変わらない）。
  モデルや分け方の設定が変わったら、次に索引を作るときに全部を消して作り直す
- 1ファイルごとに保存するので、途中で止めても続きから進む
- 外部へ送らないルート（allow_cloud = false）の本文は、外へ送るモデルに渡さない（organize.sends_outside で判定する）
- 検索は2段階。符号だけのベクトル（1次元1ビット）の違いの数で候補を絞り、8ビットのベクトルの内積で並べ直す。
  追加のライブラリなしで、数万ファイルを1秒ほどで探せるようにするため
"""

from __future__ import annotations

import heapq
import json
import logging
import math
import sqlite3
import threading
import unicodedata
import urllib.error
import urllib.request
from array import array
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tag_keeper import fulltext, organize
from tag_keeper.catalog import connect
from tag_keeper.config import Config, RootConfig, SemanticConfig

log = logging.getLogger(__name__)

# 索引の作り方の版。保存する形や分け方を変えたら上げる（古い索引は作り直しになる）
INDEX_VERSION = 1
# 検索が返す件数の上限。近い順にいくらでも並べられるので、ここで打ち切る
TOP = 50
# 1段階目（1ビットのベクトル）で残すファイルの数と割合（多いほう）。2段階目で正確に並べ直す。
# 割合を減らすと速いが、近いものを取りこぼす（2026-12 の試験では、5% で全件の比較の上位10件の97〜100%、1% 未満では65〜86%が残った）
CANDIDATES = 400
CANDIDATE_RATIO = 0.05
# 1回の問い合わせで埋め込む文章の数
BATCH = 16
# 検索の文の埋め込みを待つ秒数の上限（モデルの読み込みを含む）
QUERY_TIMEOUT = 60.0

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS semantic_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    # text_at は埋め込んだ本文の extracts.created_at（本文を読み直したら、埋め込みもやり直すため）。
    # n は文章の数（埋め込めなかったものは 0）、bits は1次元1ビットのベクトルを文章の順に並べたもの
    "CREATE TABLE IF NOT EXISTS semantic_docs (id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE,"
    " text_at TEXT NOT NULL, n INTEGER NOT NULL, bits BLOB NOT NULL)",
    # vecs は1次元8ビットのベクトル。1段階目で読まずに済むように、表を分ける
    "CREATE TABLE IF NOT EXISTS semantic_vecs (doc_id INTEGER PRIMARY KEY, vecs BLOB NOT NULL)",
    # extracts.created_at は長い本文の後ろにあり、表から読むと本文まで読むことになるので、索引だけで済むようにする
    "CREATE INDEX IF NOT EXISTS semantic_text_at ON extracts(sha256, created_at)",
)

# モデルごとの決まった書き方（名前の先頭 → 検索の文, 書類の文章）。モデルの公式の説明に従う
PROMPTS: tuple[tuple[str, str, str], ...] = (
    ("embeddinggemma", "task: search result | query: {text}", "title: none | text: {text}"),
    ("qwen3-embedding", "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:{text}", "{text}"),
    ("nomic-embed-text", "search_query: {text}", "search_document: {text}"),
    ("snowflake-arctic-embed2", "query: {text}", "{text}"),
)


class SemanticError(RuntimeError):
    """意味検索を使えないとき（モデルの指定が無い・索引が無い・外へ送れないなど）の例外。"""


class IndexChanged(SemanticError):
    """索引を作っている間に、別の処理が違う設定で索引を作り直したときの例外。"""


# ---------- モデル ----------


def enabled(config: Config) -> bool:
    """意味検索を使う設定か。"""
    return bool(config.semantic.model)


def prompts(cfg: SemanticConfig) -> tuple[str, str]:
    """（検索の文, 書類の文章）の書き方。{text} を置き換えて使う。設定が無ければ、モデルの名前から決める。"""
    name = cfg.model.rsplit("/", 1)[-1].lower()
    query, document = next(((q, d) for head, q, d in PROMPTS if name.startswith(head)), ("{text}", "{text}"))
    return cfg.query_prompt or query, cfg.document_prompt or document


def _request(config: Config, path: str, body: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
    """ollama の API を呼ぶ。応答しなければ ModelUnavailable、送った内容が悪ければ OllamaError。"""
    url, model = config.organize.ollama_url.rstrip("/"), config.semantic.model
    req = urllib.request.Request(
        url + path, None if body is None else json.dumps(body).encode("utf-8"), {"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            data = json.load(res)
    except urllib.error.HTTPError as e:
        raise organize._http_failure(e, f"ollama（{url}）", model) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise organize.ModelUnavailable(f"ollama に問い合わせられません（{url}・{model}）: {e}", model) from e
    except ValueError as e:
        raise organize.OllamaError(f"ollama の答えを JSON として読めません: {e}") from e
    if not isinstance(data, dict):
        raise organize.OllamaError(f"ollama の答えの形が想定と違います: {str(data)[:200]}")
    return data


def embed(config: Config, texts: Sequence[str], *, timeout: float | None = None) -> list[list[float]]:
    """文章をベクトルにする（ollama の embed API）。"""
    body = {"model": config.semantic.model, "input": list(texts), "truncate": True}
    data = _request(config, "/api/embed", body, timeout or config.organize.timeout)
    vecs = data.get("embeddings")
    if not isinstance(vecs, list) or len(vecs) != len(texts) or not all(isinstance(v, list) and v and len(v) == len(vecs[0]) for v in vecs):
        raise organize.OllamaError(f"ollama の埋め込みの答えの形が想定と違います（{config.semantic.model}）")
    return vecs


def model_digest(config: Config) -> str:
    """モデルの中身の識別子（同じ名前のまま新しいモデルに入れ替わったのを見分ける）。分からなければ空。"""
    names = {config.semantic.model, config.semantic.model + ":latest"}
    for m in _request(config, "/api/tags", None, 15).get("models") or []:
        if m.get("name") in names:
            return str(m.get("digest", ""))
    return ""


def root_allowed(config: Config, rc: RootConfig) -> bool:
    """このルートの内容を、意味検索のモデルに渡してよいか（F-EX-4）。"""
    return rc.allow_cloud or not organize.sends_outside(config.organize, config.semantic.model)


def not_allowed_message(config: Config, rc: RootConfig) -> str:
    """root_allowed が False のルートを探そうとしたときの説明。"""
    return f"{rc.name}: 内容を外部へ送らない設定（allow_cloud = false）なので、意味検索の対象になりません（{config.semantic.model} は手元のモデルではありません）"


# ---------- ベクトルと文章 ----------


def split_text(text: str, size: int, overlap: int, limit: int) -> list[tuple[int, str]]:
    """本文を size 文字ほどの文章に分け、（始まりの位置, 文章）を limit 個まで返す。前の文章と overlap 文字だけ重ねる。

    なるべく改行か句点で切る。同じ本文と設定なら必ず同じ分け方になる（検索のときに、抜き書きの場所を求め直すため）。
    """
    out: list[tuple[int, str]] = []
    pos = 0
    while pos < len(text) and len(out) < limit:
        end = min(pos + size, len(text))
        if end < len(text):
            # 後ろの半分の中で、いちばん後ろの切れ目
            cut = max(text.rfind(mark, pos + size // 2, end) for mark in ("\n", "。", ". "))
            if cut > pos:
                end = cut + 1
        piece = text[pos:end]
        if piece.strip():
            out.append((pos, piece))
        if end >= len(text):
            break
        pos = max(end - overlap, pos + 1)
    return out


def pack(vec: Sequence[float]) -> tuple[bytes, bytes]:
    """ベクトルを（1次元1ビット, 1次元8ビット）にする。向きだけを使うので、長さは残さない。"""
    if not all(math.isfinite(x) for x in vec):
        raise ValueError("ベクトルに数でない値があります")
    top = max(map(abs, vec)) or 1.0
    bits = int("".join("1" if x > 0 else "0" for x in vec), 2)
    return bits.to_bytes((len(vec) + 7) // 8, "big"), array("b", [round(x / top * 127) for x in vec]).tobytes()


if hasattr(math, "sumprod"):  # Python 3.12 以降
    _dot: Callable[[Any, Any], float] = math.sumprod
else:

    def _dot(a: Any, b: Any) -> float:
        return sum(x * y for x, y in zip(a, b))


def _cosine(query: Sequence[float], vec: array[int]) -> float:
    """長さ1にした検索の文のベクトルと、8ビットのベクトルの余弦類似度。"""
    return _dot(query, vec) / (math.sqrt(_dot(vec, vec)) or 1.0)


# ---------- 索引 ----------


def _signature(cfg: SemanticConfig) -> str:
    """索引の作り方（これが変わったら作り直す）。"""
    return json.dumps(
        [INDEX_VERSION, cfg.model, cfg.chunk_chars, cfg.chunk_overlap, cfg.max_chunks, prompts(cfg)[1]], ensure_ascii=False
    )


def has_index(conn: sqlite3.Connection) -> bool:
    """意味検索の表があるか。"""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'semantic_docs'").fetchone() is not None


def _meta(conn: sqlite3.Connection) -> dict[str, str]:
    return {str(r[0]): str(r[1]) for r in conn.execute("SELECT key, value FROM semantic_meta")}


def clear(conn: sqlite3.Connection) -> None:
    """意味検索の索引を、表ごと消す。"""
    with conn:
        for name in ("semantic_vecs", "semantic_docs", "semantic_meta"):
            conn.execute(f"DROP TABLE IF EXISTS {name}")
        conn.execute("DROP INDEX IF EXISTS semantic_text_at")


def prepare(conn: sqlite3.Connection, config: Config) -> None:
    """索引の表を用意する。モデルや分け方が前と違えば、前の索引を消す。"""
    digest = model_digest(config)
    want = _signature(config.semantic)
    conn.execute("BEGIN IMMEDIATE")
    try:
        for stmt in SCHEMA:
            conn.execute(stmt)
        meta = _meta(conn)
        same_model = not digest or not meta.get("digest") or meta["digest"] == digest
        if meta.get("signature") != want or not same_model:
            if meta:
                log.info("埋め込みのモデルか設定が変わったので、意味検索の索引を作り直します")
            for name in ("semantic_vecs", "semantic_docs", "semantic_meta"):
                conn.execute(f"DELETE FROM {name}")
            conn.execute("INSERT INTO semantic_meta VALUES ('signature', ?)", (want,))
            meta = {}
        if digest and not meta.get("digest"):
            conn.execute("INSERT OR REPLACE INTO semantic_meta VALUES ('digest', ?)", (digest,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


@dataclass(frozen=True)
class Target:
    """埋め込む対象（同じ内容のものは1件にまとめる）。"""

    sha256: str
    relpath: str


def _restricted(conn: sqlite3.Connection, config: Config) -> list[int]:
    """本文をモデルに渡してはいけないルートの ID。設定から外れたルートも、可否が分からないので含める。"""
    out = []
    for r in conn.execute("SELECT id, name FROM roots"):
        rc = config.find_root(str(r["name"]))
        if rc is None:
            if organize.sends_outside(config.organize, config.semantic.model):
                out.append(int(r["id"]))
        elif not root_allowed(config, rc):
            out.append(int(r["id"]))
    return out


def pending(conn: sqlite3.Connection, root_id: int, config: Config, *, limit: int | None = None) -> list[Target]:
    """まだ埋め込んでいない（または本文を読み直した）もの。新しいものから。prepare の後に呼ぶ。

    同じ内容のファイルが、外部へ送らないルートに1つでもあれば（今は無いものも含めて）、外へ送るモデルには渡さない。
    """
    closed = [unicodedata.normalize("NFC", p) for p in fulltext._no_extract(config, root_id, conn)]
    restricted = _restricted(conn, config)
    if root_id in restricted:
        return []
    marks = ",".join("?" * len(restricted))
    rows = conn.execute(
        "SELECT e.sha256, e.relpath FROM entries e JOIN extracts x ON x.sha256 = e.sha256"
        " LEFT JOIN semantic_docs d ON d.sha256 = x.sha256 AND d.text_at = x.created_at"
        " WHERE e.root_id = ? AND e.gone_at IS NULL AND e.is_dir = 0 AND d.id IS NULL AND x.method NOT IN ('none', 'scan', 'error')"
        + (f" AND e.sha256 NOT IN (SELECT sha256 FROM entries WHERE sha256 IS NOT NULL AND root_id IN ({marks}))" if restricted else "")
        + " ORDER BY e.mtime_ns DESC, e.relpath",
        (root_id, *restricted),
    )
    out: dict[str, Target] = {}
    for r in rows:
        sha, rel = str(r["sha256"]), str(r["relpath"])
        if sha in out or (closed and any(unicodedata.normalize("NFC", rel).startswith(c + "/") for c in closed)):
            continue
        out[sha] = Target(sha, rel)
        if limit and len(out) >= limit:
            break
    return list(out.values())


def _store(conn: sqlite3.Connection, cfg: SemanticConfig, sha256: str, text_at: str, vecs: Sequence[Sequence[float]]) -> None:
    """1件のベクトルを保存する。索引の作り方が途中で変わっていたら、混ぜずに IndexChanged。"""
    packed = [pack(v) for v in vecs]
    conn.execute("BEGIN IMMEDIATE")
    try:
        meta = _meta(conn) if has_index(conn) else {}
        if meta.get("signature") != _signature(cfg):
            raise IndexChanged("意味検索の索引が、別の設定で作り直されました")
        if vecs:
            dim = str(len(vecs[0]))
            if meta.setdefault("dim", dim) != dim:
                raise IndexChanged(f"ベクトルの次元が索引と違います（{meta['dim']} → {dim}）。tag-keeper embed --rebuild で作り直してください")
            conn.execute("INSERT OR IGNORE INTO semantic_meta VALUES ('dim', ?)", (dim,))
        conn.execute(
            "INSERT INTO semantic_docs(sha256, text_at, n, bits) VALUES (?, ?, ?, ?) ON CONFLICT(sha256) DO UPDATE SET"
            " text_at = excluded.text_at, n = excluded.n, bits = excluded.bits",
            (sha256, text_at, len(packed), b"".join(b for b, _ in packed)),
        )
        (doc_id,) = conn.execute("SELECT id FROM semantic_docs WHERE sha256 = ?", (sha256,)).fetchone()
        conn.execute("INSERT OR REPLACE INTO semantic_vecs VALUES (?, ?)", (doc_id, b"".join(v for _, v in packed)))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


@dataclass
class EmbedResult:
    """まとめて埋め込んだ結果の件数。"""

    done: int = 0
    errors: int = 0


def run_pending(
    conn: sqlite3.Connection,
    root_id: int,
    config: Config,
    *,
    limit: int | None = None,
    on_start: Callable[[int], None] | None = None,
    on_item: Callable[[Target], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> EmbedResult:
    """まだ埋め込んでいない本文を埋め込む。モデルが応答しなければ ModelUnavailable（済んだ分は残る）。"""
    cfg = config.semantic
    prepare(conn, config)
    targets = pending(conn, root_id, config, limit=limit)
    if on_start is not None:
        on_start(len(targets))
    res = EmbedResult()
    if targets:
        # 埋め込みのできないモデルを指定していたら、文書ごとの失敗として記録してしまう前に、ここで止める
        embed(config, ["test"])
    document = prompts(cfg)[1]
    for t in targets:
        if should_stop is not None and should_stop():
            break
        row = conn.execute("SELECT text, created_at FROM extracts WHERE sha256 = ?", (t.sha256,)).fetchone()
        if row is None:
            continue
        pieces = [document.replace("{text}", p) for _, p in split_text(str(row["text"]), cfg.chunk_chars, cfg.chunk_overlap, cfg.max_chunks)]
        vecs: list[list[float]] = []
        try:
            for i in range(0, len(pieces), BATCH):
                vecs += embed(config, pieces[i : i + BATCH])
            _store(conn, cfg, t.sha256, str(row["created_at"]), vecs)
        except organize.ModelUnavailable:
            raise
        except (organize.OllamaError, ValueError) as e:
            # この文書だけの失敗。同じものを何度も試さないよう、文章の数を 0 として記録する
            log.warning("埋め込めませんでした: %s（%s）", t.relpath, e)
            _store(conn, cfg, t.sha256, str(row["created_at"]), [])
            res.errors += 1
        else:
            res.done += 1
        if on_item is not None:
            on_item(t)
    return res


def prune(conn: sqlite3.Connection) -> int:
    """本文が索引から消えたもののベクトルを消し、消した数を返す（fulltext.prune から呼ぶ）。"""
    if not has_index(conn):
        return 0
    with conn:
        n = conn.execute("DELETE FROM semantic_docs WHERE sha256 NOT IN (SELECT sha256 FROM extracts)").rowcount
        conn.execute("DELETE FROM semantic_vecs WHERE doc_id NOT IN (SELECT id FROM semantic_docs)")
    return n


# ---------- 探す ----------


@dataclass(frozen=True)
class Hit:
    """見つかった内容。order は 0 から始まる順位、score は検索の文との余弦類似度。"""

    order: int
    score: float
    snippet: str


# 検索の文のベクトルを使い回す（続きのページや、条件を変えた探し直しのたびに問い合わせないため）
_queries: dict[tuple[str, str, str], list[float]] = {}
_queries_lock = threading.Lock()


def embed_query(config: Config, text: str) -> list[float]:
    """検索の文を、長さ1のベクトルにする。"""
    prompt = prompts(config.semantic)[0].replace("{text}", unicodedata.normalize("NFKC", text).strip())
    key = (config.organize.ollama_url, config.semantic.model, prompt)
    with _queries_lock:
        if key in _queries:
            return _queries[key]
    (vec,) = embed(config, [prompt], timeout=min(QUERY_TIMEOUT, config.organize.timeout))
    norm = math.sqrt(_dot(vec, vec)) or 1.0
    vec = [x / norm for x in vec]
    with _queries_lock:
        if len(_queries) >= 64:
            _queries.clear()
        _queries[key] = vec
    return vec


def nearest(conn: sqlite3.Connection, query: Sequence[float], shas: set[str], *, top: int = TOP) -> list[tuple[str, float, int]]:
    """shas の中で query（長さ1）に近い内容を、（内容ハッシュ, 類似度, いちばん近い文章の番号）で近い順に返す。"""
    dim, width = len(query), (len(query) + 7) // 8
    q_bits = int.from_bytes(pack(query)[0], "big")
    from_bytes = int.from_bytes

    def distances() -> Iterable[tuple[int, int, str]]:
        # 本文を読み直したのに埋め込み直していないものは、中身が違うので出さない
        for doc_id, sha, n, bits in conn.execute(
            "SELECT d.id, d.sha256, d.n, d.bits FROM semantic_docs d JOIN extracts x ON x.sha256 = d.sha256 AND x.created_at = d.text_at"
            " WHERE d.n > 0"
        ):
            if sha in shas:
                if n == 1:
                    yield (from_bytes(bits, "big") ^ q_bits).bit_count(), doc_id, sha
                else:
                    yield min((from_bytes(bits[i : i + width], "big") ^ q_bits).bit_count() for i in range(0, n * width, width)), doc_id, sha

    out: list[tuple[str, float, int]] = []
    keep = max(CANDIDATES, top, math.ceil(len(shas) * CANDIDATE_RATIO))
    for _, doc_id, sha in heapq.nsmallest(keep, distances()):
        row = conn.execute("SELECT vecs FROM semantic_vecs WHERE doc_id = ?", (doc_id,)).fetchone()
        if row is None:
            continue
        vecs = array("b", row[0])
        score, chunk = max((_cosine(query, vecs[i : i + dim]), -(i // dim)) for i in range(0, len(vecs), dim))
        out.append((sha, score, -chunk))
    out.sort(key=lambda x: (-x[1], x[0]))
    return out[:top]


def check(conn: sqlite3.Connection, config: Config) -> int:
    """今の設定で探せる索引があるかを確かめ、ベクトルの次元を返す。無ければ SemanticError。"""
    if not enabled(config):
        raise SemanticError("意味検索は使えません（設定の [semantic] model に埋め込みのモデルを指定してください）")
    meta = _meta(conn) if has_index(conn) else {}
    if meta.get("signature") != _signature(config.semantic) or "dim" not in meta:
        raise SemanticError("意味検索の索引がまだありません（tag-keeper embed で作れます。Web の画面を動かしている間は裏で進みます）")
    return int(meta["dim"])


def search(conn: sqlite3.Connection, config: Config, text: str, shas: Iterable[str | None], *, top: int = TOP) -> dict[str, Hit]:
    """shas（ほかの条件で絞り込んだファイルの内容ハッシュ）を、text に意味の近い順に並べて、上位 top 件を返す。

    語の検索と併用する: text の語（空白区切り）をすべて本文に含むものを先に置き、その中と残りを、それぞれ意味の近い順にする。
    番号や固有名は、意味のベクトルでは見分けられないことがあるため。
    """
    dim = check(conn, config)
    wanted = {s for s in shas if s}
    query = embed_query(config, text)
    if len(query) != dim:
        raise SemanticError("埋め込みのモデルが索引を作ったときと違います（tag-keeper embed --rebuild で作り直してください）")
    exact: set[str] = set()
    terms = fulltext.query_terms(text)
    if terms:
        sql, args = fulltext.text_match_sql(conn, terms)
        exact = {str(r[0]) for r in conn.execute(sql, args)} & wanted
    found = nearest(conn, query, exact, top=top) if exact else []
    if len(found) < top:
        found += nearest(conn, query, wanted - exact, top=top - len(found))
    return {sha: Hit(i, score, _snippet(conn, config.semantic, sha, chunk)) for i, (sha, score, chunk) in enumerate(found)}


def _snippet(conn: sqlite3.Connection, cfg: SemanticConfig, sha256: str, chunk: int, width: int = 120) -> str:
    """いちばん近い文章の始まりを切り出す（なぜ見つかったかを見せるため）。"""
    row = conn.execute("SELECT text FROM extracts WHERE sha256 = ?", (sha256,)).fetchone()
    pieces = split_text(str(row["text"]), cfg.chunk_chars, cfg.chunk_overlap, chunk + 1) if row is not None else []
    if chunk >= len(pieces):
        return ""
    start, piece = pieces[chunk]
    words = " ".join(piece.split())
    return ("…" if start else "") + words[:width] + ("…" if len(words) > width or start + len(piece) < len(row["text"]) else "")


# ---------- 裏で埋め込み続ける ----------


class EmbedWorker:
    """Web の画面を動かしている間、抽出済みの本文を裏で埋め込む（[semantic] model を指定したときだけ）。"""

    def __init__(self, db_path: Path, config: Callable[[], Config], *, idle: float = 300.0, first: float = 60.0, batch: int = 50) -> None:
        self.db_path = db_path
        self.config = config
        self.idle = idle
        self.first = first
        self.batch = batch
        self._stop = threading.Event()

    def start(self) -> None:
        """裏のスレッドを始める。"""
        threading.Thread(target=self._loop, name="embed", daemon=True).start()

    def stop(self) -> None:
        """裏のスレッドを止める（今の1件を終えたところで止まる）。"""
        self._stop.set()

    def _loop(self) -> None:
        if self._stop.wait(self.first):
            return
        while not self._stop.is_set():
            worked = False
            try:
                worked = self.run_once()
            except Exception as e:  # noqa: BLE001 - 一時的な失敗（ollama の停止など）で止めない
                log.warning("意味検索の索引を作れませんでした: %s", e)
            if not worked:
                self._stop.wait(self.idle)

    def run_once(self) -> bool:
        """埋め込んでいないものを1まとまり埋め込む。何か埋め込んだら True。指定が無ければ、カタログにも触れない。"""
        config = self.config()
        if not enabled(config):
            return False
        conn = connect(self.db_path)
        try:
            for rc in config.roots:
                row = conn.execute("SELECT id FROM roots WHERE name = ?", (rc.name,)).fetchone()
                if row is None or not root_allowed(config, rc):
                    continue
                res = run_pending(conn, int(row["id"]), config, limit=self.batch, should_stop=self._stop.is_set)
                if res.done or res.errors:
                    return True
            return False
        finally:
            conn.close()
