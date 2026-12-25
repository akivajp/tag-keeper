"""意味検索（埋め込みの索引と検索）のテスト。ollama は差し替える。"""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import write
from webtest import TestApp

from tag_keeper import fulltext, organize, semantic
from tag_keeper.catalog import connect, ensure_root
from tag_keeper.cli import main
from tag_keeper.config import Config, ConfigError, RootConfig, SafetyConfig, load_config
from tag_keeper.hashing import hash_root
from tag_keeper.mcp_server import AgentTools
from tag_keeper.scan import scan_root
from tag_keeper.web.server import Settings, create_app

SAFETY = SafetyConfig(mass_missing_ratio=0.2, mass_missing_min=3)
# 意味の代わり: 同じ組の語が入っていれば、同じ向きのベクトルになる
TOPICS = (("電気", "電力", "光熱費"), ("賃貸", "アパート", "解約"), ("カレー", "料理"), ("invoice", "bill"))


class FakeOllama:
    """embed と tags だけに答える ollama の代わり。受け取った文章を覚えておく。"""

    def __init__(self) -> None:
        self.inputs: list[str] = []
        self.digest = "d1"
        self.fail: Callable[[str], Exception | None] = lambda text: None

    def __call__(self, config: Config, path: str, body: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
        if path == "/api/tags":
            return {"models": [{"name": config.semantic.model, "digest": self.digest}]}
        assert path == "/api/embed" and body is not None
        for text in body["input"]:
            if (e := self.fail(text)) is not None:
                raise e
        self.inputs += body["input"]
        return {"embeddings": [self.vector(t) for t in body["input"]]}

    @staticmethod
    def vector(text: str) -> list[float]:
        out = [0.1 if i % 2 else -0.1 for i in range(16)]
        for i, words in enumerate(TOPICS):
            if any(w in text for w in words):
                out[i * 2], out[i * 2 + 1] = 1.0, -1.0
        return out


@pytest.fixture
def ollama(monkeypatch: pytest.MonkeyPatch) -> FakeOllama:
    fake = FakeOllama()
    monkeypatch.setattr(semantic, "_request", fake)
    semantic._queries.clear()
    return fake


FILES = {
    "power.txt": "電気ご使用量のお知らせ 13,874円",
    "lease.txt": "賃貸借契約書 解約は1か月前までに通知する",
    "curry.txt": "ひよこ豆のカレー",
    "inv.txt": "invoice BX-88213 paper",
}


def make(conn: sqlite3.Connection, root: Path, name: str = "test", files: dict[str, str] | None = None) -> int:
    """ファイルを書き、走査・ハッシュ・抽出まで済ませる。"""
    for rel, text in (FILES if files is None else files).items():
        write(root / rel, text)
    rid = ensure_root(conn, name, root)
    scan_root(conn, rid, root, SAFETY)
    hash_root(conn, rid, root)
    fulltext.run_pending(conn, rid, root, Config(roots=[RootConfig(name, root)]))
    return rid


def make_config(root: Path, **kw: Any) -> Config:
    config = Config(roots=[RootConfig("test", root)])
    config.semantic.model = "fake-embed"
    for k, v in kw.items():
        setattr(config.semantic, k, v)
    return config


def names(conn: sqlite3.Connection, rid: int, config: Config, text: str) -> list[str]:
    rows = {r["sha256"]: r["relpath"] for r in fulltext.find_entries(conn, rid)}
    return [rows[s] for s in semantic.search(conn, config, text, rows)]


def dump(db: Path) -> list[str]:
    c = sqlite3.connect(db)
    try:
        return list(c.iterdump())
    finally:
        c.close()


def test_nothing_changes_without_a_model(conn: sqlite3.Connection, root: Path, tmp_path: Path, ollama: FakeOllama) -> None:
    make(conn, root)
    before = dump(tmp_path / "catalog.db")
    config = Config(roots=[RootConfig("test", root)])
    assert semantic.EmbedWorker(tmp_path / "catalog.db", lambda: config).run_once() is False
    fulltext.prune(conn, config)
    with pytest.raises(semantic.SemanticError, match="model"):
        semantic.search(conn, config, "電気", ["x"])
    assert dump(tmp_path / "catalog.db") == before and "semantic" not in "\n".join(before) and ollama.inputs == []


def test_finds_paraphrases_and_puts_exact_words_first(conn: sqlite3.Connection, root: Path, ollama: FakeOllama) -> None:
    rid = make(conn, root)
    config = make_config(root)
    assert semantic.run_pending(conn, rid, config).done == 4
    assert names(conn, rid, config, "光熱費はいくら")[0] == "power.txt"
    assert names(conn, rid, config, "アパートを出る")[0] == "lease.txt"
    # 番号は意味では見分けられないが、語をすべて含むものが先に来る
    assert names(conn, rid, config, "BX-88213")[0] == "inv.txt"
    # 絞り込んだものの中からだけ返す
    sha = conn.execute("SELECT sha256 FROM entries WHERE relpath = 'curry.txt'").fetchone()[0]
    hits = semantic.search(conn, config, "光熱費", [sha, None])
    assert list(hits) == [sha] and hits[sha].snippet == "ひよこ豆のカレー"


def test_resumes_after_an_interruption_and_follows_changed_text(conn: sqlite3.Connection, root: Path, ollama: FakeOllama) -> None:
    rid = make(conn, root)
    config = make_config(root)
    assert semantic.run_pending(conn, rid, config, limit=2).done == 2
    ollama.fail = lambda text: organize.ModelUnavailable("止まっている", "fake-embed")
    with pytest.raises(organize.ModelUnavailable):
        semantic.run_pending(conn, rid, config)
    ollama.fail = lambda text: None
    assert semantic.run_pending(conn, rid, config).done == 2
    assert semantic.run_pending(conn, rid, config).done == 0
    # 本文を読み直したら、埋め込み直すまでは古いベクトルで出さない
    with conn:
        conn.execute("UPDATE extracts SET text = 'アパートの話', created_at = 'later' WHERE text LIKE '%カレー%'")
    assert "curry.txt" not in names(conn, rid, config, "料理")
    assert semantic.run_pending(conn, rid, config).done == 1
    assert set(names(conn, rid, config, "アパート")[:2]) == {"curry.txt", "lease.txt"}


def test_index_is_rebuilt_when_settings_or_model_change(conn: sqlite3.Connection, root: Path, ollama: FakeOllama) -> None:
    rid = make(conn, root)
    semantic.run_pending(conn, rid, make_config(root))
    changed = make_config(root, chunk_chars=400)
    with pytest.raises(semantic.SemanticError, match="索引がまだ"):
        semantic.search(conn, changed, "電気", ["x"])
    assert semantic.run_pending(conn, rid, changed).done == 4
    # 同じ名前のままモデルが入れ替わった
    ollama.digest = "d2"
    assert semantic.run_pending(conn, rid, changed).done == 4
    assert semantic.run_pending(conn, rid, changed).done == 0
    # 古い設定のまま動いている処理は、混ぜて書き込まずに止まる
    with pytest.raises(semantic.IndexChanged):
        semantic._store(conn, make_config(root).semantic, "x", "t", [[1.0] * 16])


def test_one_bad_document_does_not_stop_the_rest(conn: sqlite3.Connection, root: Path, ollama: FakeOllama) -> None:
    rid = make(conn, root)
    config = make_config(root)
    ollama.fail = lambda text: organize.OllamaError("400") if "カレー" in text else None
    res = semantic.run_pending(conn, rid, config)
    assert (res.done, res.errors) == (3, 1)
    assert semantic.run_pending(conn, rid, config).errors == 0  # 同じものを試し続けない
    assert "curry.txt" not in names(conn, rid, config, "料理")
    # 埋め込みのできないモデルなら、文書ごとの失敗として記録せずに止める
    semantic.clear(conn)
    ollama.fail = lambda text: organize.OllamaError("このモデルは埋め込みに対応していない")
    with pytest.raises(organize.OllamaError):
        semantic.run_pending(conn, rid, config)
    assert conn.execute("SELECT count(*) FROM semantic_docs").fetchone()[0] == 0


@pytest.mark.parametrize("outside", ["cloud-model", "remote-url"])
def test_private_roots_are_never_sent_outside(conn: sqlite3.Connection, tmp_path: Path, ollama: FakeOllama, outside: str) -> None:
    a = make(conn, tmp_path / "work", "work", {"secret.txt": "賃貸の秘密", "same.txt": "両方にある電気"})
    b = make(conn, tmp_path / "home", "home", {"curry.txt": "カレー", "copy.txt": "両方にある電気"})
    c = make(conn, tmp_path / "old", "removed-from-config", {"x.txt": "設定から外した"})
    config = Config(roots=[RootConfig("work", tmp_path / "work", allow_cloud=False), RootConfig("home", tmp_path / "home")])
    config.semantic.model = "embed:cloud" if outside == "cloud-model" else "fake-embed"
    if outside == "remote-url":
        config.organize.ollama_url = "https://ollama.example.com"
    for rid in (a, b, c):
        semantic.run_pending(conn, rid, config)
    # 外へ送らないルートのもの・それと同じ内容のもの・可否の分からないルートのものは渡さない
    assert [t for t in ollama.inputs if t != "test"] == ["カレー"]
    # 手元のモデルなら、どのルートも対象になる
    config.semantic.model, config.organize.ollama_url = "fake-embed", "http://127.0.0.1:11434"
    assert semantic.run_pending(conn, a, config).done == 2


def test_vectors_of_deleted_text_are_removed(conn: sqlite3.Connection, root: Path, ollama: FakeOllama) -> None:
    rid = make(conn, root)
    config = make_config(root)
    semantic.run_pending(conn, rid, config)
    (root / "curry.txt").unlink()
    scan_root(conn, rid, root, SAFETY)
    scan_root(conn, rid, root, SAFETY)
    fulltext.prune(conn, config, keep_days=-1)
    assert conn.execute("SELECT (SELECT count(*) FROM semantic_docs), (SELECT count(*) FROM semantic_vecs)").fetchone()[:] == (3, 3)
    semantic.clear(conn)
    assert not semantic.has_index(conn)
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'semantic%'").fetchone() is None


def test_long_text_is_split_and_the_snippet_shows_the_matching_part(conn: sqlite3.Connection, root: Path, ollama: FakeOllama) -> None:
    text = "天気の話。" * 100 + "アパートの話。" + "散歩の話。" * 100
    pieces = semantic.split_text(text, 200, 20, 99)
    assert all(text[pos : pos + len(p)] == p and len(p) <= 200 for pos, p in pieces)
    assert pieces[0][0] == 0 and pieces[-1][0] + len(pieces[-1][1]) == len(text)
    assert all(b[0] <= a[0] + len(a[1]) for a, b in zip(pieces, pieces[1:]))  # 抜けが無い
    assert len(semantic.split_text(text, 200, 20, 3)) == 3 and semantic.split_text("", 200, 20, 3) == []
    assert semantic.split_text("あ" * 450, 200, 20, 99)[-1][0] == 360  # 切れ目が無くても進む
    rid = make(conn, root, files={"long.txt": text})
    config = make_config(root, chunk_chars=200, chunk_overlap=20)
    semantic.run_pending(conn, rid, config)
    (hit,) = semantic.search(conn, config, "賃貸", [r["sha256"] for r in fulltext.find_entries(conn, rid)]).values()
    assert "アパートの話" in hit.snippet or hit.snippet.startswith("…天気")
    assert hit.score > 0.9


def test_two_stage_search_agrees_with_a_full_comparison(conn: sqlite3.Connection, root: Path, ollama: FakeOllama) -> None:
    import random

    rnd = random.Random(1)
    config = make_config(root)
    semantic.prepare(conn, config)
    docs: dict[str, list[list[float]]] = {}
    for i in range(300):
        docs[f"s{i}"] = [[rnd.gauss(0, 1) for _ in range(20)] for _ in range(1 + i % 3)]  # 8 で割り切れない次元
        conn.execute("INSERT INTO extracts(sha256, method, text, created_at) VALUES (?, 'text', 'x', 't')", (f"s{i}",))
        conn.commit()
        semantic._store(conn, config.semantic, f"s{i}", "t", docs[f"s{i}"])
    q = [rnd.gauss(0, 1) for _ in range(20)]
    norm = math.sqrt(sum(x * x for x in q))
    q = [x / norm for x in q]

    def cos(v: list[float]) -> float:
        return sum(a * b for a, b in zip(q, v)) / math.sqrt(sum(x * x for x in v))

    want = sorted(((max(map(cos, vs)), s) for s, vs in docs.items()), reverse=True)[:10]
    got = semantic.nearest(conn, q, set(docs), top=10)
    # 8ビットに丸めるので、差がわずかなものの順は入れ替わりうる。1位と、各順位の類似度が合うことを見る
    assert got[0][0] == want[0][1] and len(got) == 10
    assert all(abs(g[1] - w[0]) < 0.02 and cos(docs[g[0]][g[2]]) == max(map(cos, docs[g[0]])) for g, w in zip(got, want))


def test_prompts_follow_the_model() -> None:
    config = Config()
    config.semantic.model = "embeddinggemma-2:270m"
    assert semantic.prompts(config.semantic) == ("task: search result | query: {text}", "title: none | text: {text}")
    config.semantic.model = "bge-m3"
    assert semantic.prompts(config.semantic) == ("{text}", "{text}")
    config.semantic.query_prompt = "Q: {text}"
    assert semantic.prompts(config.semantic)[0] == "Q: {text}"


@pytest.mark.parametrize("line", ['modle = "x"', "chunk_chars = 50", "chunk_overlap = 400", "max_chunks = 0", 'query_prompt = "x"', 'model = "x@strata"'])
def test_bad_settings_are_reported(tmp_path: Path, line: str) -> None:
    with pytest.raises(ConfigError, match="semantic"):
        load_config(write(tmp_path / "c.toml", f"[semantic]\n{line}\n"))


def test_cli_web_and_mcp(root: Path, tmp_path: Path, ollama: FakeOllama, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "data" / "catalog.db"
    conn = connect(db)
    make(conn, root)
    head = f'[[roots]]\nname = "test"\npath = "{root}"\n'
    cfg = write(tmp_path / "config.toml", head)
    cli = ["--config", str(cfg), "--db", str(db)]
    app = TestApp(create_app(Settings(cfg, db)), extra_environ={"HTTP_HOST": "127.0.0.1:8090"})
    tools = AgentTools(cfg, db)
    # 指定が無ければ使えない。画面にも欄を出さない
    assert main([*cli, "embed"]) == 2 and main([*cli, "search", "--meaning", "光熱費"]) == 2
    assert "semantic" not in app.get("/api/tags").json
    app.get("/api/search?root=test&meaning=x", status=400)
    with pytest.raises(ValueError, match="semantic"):
        tools.search(meaning="光熱費")

    write(cfg, head + '[semantic]\nmodel = "fake-embed"\n')
    assert main([*cli, "embed"]) == 0
    capsys.readouterr()
    assert main([*cli, "search", "--meaning", "光熱費", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["items"][0]["path"] == "power.txt" and out["items"][0]["score"] > 0.9 and "電気" in out["items"][0]["snippet"]
    assert main([*cli, "search", "--meaning", "光熱費", "--order", "mtime"]) == 2
    assert app.get("/api/tags").json["semantic"] is True
    res = app.get("/api/search", {"root": "test", "meaning": "光熱費", "collapse": "1"}).json
    assert res["items"][0]["path"] == "power.txt" and res["total"] == 4
    # ほかの条件は絞り込みとして効く
    res = app.get("/api/search", {"root": "test", "meaning": "光熱費", "q": "curry"}).json
    assert [x["path"] for x in res["items"]] == ["curry.txt"]
    app.get("/api/search?root=test&meaning=x&order=mtime", status=400)
    assert tools.search(meaning="光熱費", limit=1)["items"][0]["path"] == "power.txt"
    # 意味検索を使わない検索の結果には、score を足さない
    assert "score" not in tools.search(text="invoice")["items"][0]
    # ollama が止まっている
    ollama.fail = lambda text: organize.ModelUnavailable("応答しない", "fake-embed")
    app.get("/api/search?root=test&meaning=other", status=502)
    assert main([*cli, "search", "--meaning", "another"]) == 2
    assert main([*cli, "embed", "--clear"]) == 0 and not semantic.has_index(conn)
