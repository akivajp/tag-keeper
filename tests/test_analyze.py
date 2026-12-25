"""書類の構造化抽出・画像の内容推定・確認（承認と却下）・外部 AI の可否のテスト。モデルは差し替える。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from conftest import write
from tag_keeper import analyze, fulltext, organize
from tag_keeper.config import Config, OrganizeConfig, RootConfig, SafetyConfig
from tag_keeper.hashing import hash_root
from tag_keeper.scan import scan_root
from tag_keeper.tags import TagStore
from test_web import HOST, env, run_job  # noqa: F401 - env は fixture

SAFETY = SafetyConfig(mass_missing_ratio=0.2, mass_missing_min=3)


def test_answers_are_normalized() -> None:
    d = analyze.normalize_document({
        "doc_type": "請求書", "date": "2026-10-31", "party": " 株式会社  アティード ", "amount": "12,345円",
        "due": "2026/11/30", "action": "null", "labels": ["経費", "", "税金", "保険", "医療"], "summary": "10 月分の請求",
    })
    assert d["amount"] == 12345 and d["party"] == "株式会社 アティード" and d["date"] == "2026-10-31"
    assert d["due"] is None and d["action"] is None and d["labels"] == ["経費", "税金", "保険"]
    assert analyze.normalize_image({"kind": "PHOTO", "description": "湖と山", "labels": "x"}) == {"kind": "photo", "description": "湖と山", "labels": []}


def test_cloud_models_are_not_used_for_roots_that_keep_content_local() -> None:
    oc = OrganizeConfig(model="gemma4:31b-cloud", vision_model="qwen-vl:cloud", local_model="gemma4:12b")
    local, note = organize.config_for_root(oc, False)
    assert (local.model, local.vision_model) == ("gemma4:12b", "") and "外部へ送らない" in note
    same, note = organize.config_for_root(oc, True)
    assert same.model == "gemma4:31b-cloud" and note == ""


def test_documents_and_images_are_read_and_reviewed(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(root / "inv.txt", "請求書 株式会社アティード 合計 12,345円 支払期限 2026-11-30")
    write(root / "lake.png", b"\x89PNG fake")
    write(root / "notes.bin", b"\0")
    scan_root(conn, root_id, root, SAFETY)
    hash_root(conn, root_id, root)
    rc = RootConfig(name="test", path=root, allow_cloud=False)
    config = Config(roots=[rc])
    config.organize.model = "gemma4:31b-cloud"
    config.tags.dir = tmp_path / "tags"
    fulltext.run_pending(conn, root_id, root, config)
    used: list[str] = []

    def fake_generate(oc: OrganizeConfig, prompt: str, image: bytes | None = None, **kw: object) -> dict:
        used.append(str(kw.get("model") or oc.model))
        if image is not None:
            return {"kind": "photo", "description": "湖と山の写真", "labels": ["風景"]}
        return {"doc_type": "請求書", "date": "2026-10-31", "party": "株式会社アティード", "amount": 12345, "due": "2026-11-30",
                "action": "支払う", "labels": ["経費"], "summary": "請求"}

    monkeypatch.setattr(organize, "ollama_generate", fake_generate)
    monkeypatch.setattr(organize, "image_model", lambda oc: "local-vision")
    assert sorted(t.relpath for t in analyze.pending(conn, root_id)) == ["inv.txt", "lake.png"]
    results = analyze.run_pending(conn, root_id, rc, config)
    assert len(results) == 2 and not any(a.error for a in results)
    assert "gemma4:31b-cloud" not in used and "gemma4:12b" in used  # 外部へ送らないルート
    assert analyze.pending(conn, root_id) == []
    # 画像の説明は全文検索で探せる
    assert [r["relpath"] for r in fulltext.find_entries(conn, root_id, text="湖と山")] == ["lake.png"]

    store = TagStore(tmp_path / "tags", host="t")
    items = {i["path"]: i for i in analyze.review_items(conn, root_id, "test", store.reviewed("test"))}
    assert items["inv.txt"]["proposal"] == {
        "tags": ["種別:請求書", "分類:経費"],
        "attrs": {"日付": "2026-10-31", "相手": "株式会社アティード", "金額": 12345, "期限": "2026-11-30", "必要な対応": "支払う", "要対応": True},
    }
    assert items["lake.png"]["proposal"]["tags"] == ["画像:写真", "分類:風景"]
    # 承認: 選んだものだけを付け、足りない属性は定義する
    inv = items["inv.txt"]
    n = analyze.apply_accept(store, "test", "inv.txt", ["種別:請求書"], {"金額": 12345, "期限": "2026-11-30"})
    assert n == {"tags": 1, "attrs": 2}
    store.record_review("test", "inv.txt", inv["analysis"]["sha256"], "accept")
    store.record_review("test", "lake.png", items["lake.png"]["analysis"]["sha256"], "reject")
    assert store.tags_of("test", "inv.txt")["direct"] == [{"tag": "種別:請求書", "source": "ai"}]
    assert {a["name"]: a["value"] for a in store.attrs_of("test", "inv.txt")["direct"]} == {"期限": "2026-11-30", "金額": 12345}
    assert analyze.review_items(conn, root_id, "test", store.reviewed("test")) == []


def test_review_api(env: dict, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811 - env は test_web の fixture
    app, root = env["app"], env["root"]
    origin = {"Origin": f"http://{HOST}"}
    write(root / "bill.txt", "電気料金のお知らせ 3,210円")
    run_job(env, "/api/roots/data/refresh")
    from tag_keeper.catalog import connect

    c = connect(env["settings"].db_path)
    fulltext.run_pending(c, 1, root, env["settings"].config())
    c.close()
    monkeypatch.setattr(organize, "ollama_generate", lambda oc, prompt, image=None, **kw: {"doc_type": "明細", "amount": 3210, "labels": ["住まい"]})
    review = app.get("/api/review/data").json
    assert review["unread"] >= 1 and review["items"] == []
    job = run_job(env, "/api/analyze/data", {"paths": ["bill.txt"]})
    assert job["result"]["ok"] == 1
    items = app.get("/api/review/data").json["items"]
    assert [i["path"] for i in items] == ["bill.txt"]
    it = items[0]
    res = app.post_json("/api/review/data", {"items": [{"path": "bill.txt", "sha256": it["analysis"]["sha256"], "decision": "accept",
                                                       "tags": it["proposal"]["tags"], "attrs": it["proposal"]["attrs"]}]}, headers=origin).json
    assert res["accept"] == 1 and res["tags"] == 2 and res["attrs"] == 1
    assert app.get("/api/review/data").json["items"] == []
    tags = {t["tag"] for t in app.get("/api/info", {"root": "data", "path": "bill.txt"}).json["tags"]["direct"]}
    assert tags == {"種別:明細", "分類:住まい"}


def test_openai_compatible_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    """「モデル名@送り先」は OpenAI 互換の API に送る（思考の部分は除く）。手元でない送り先はクラウドと同じ扱い。"""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # /v1/models
            body = json.dumps({"data": [{"id": "qwen-local", "architecture": {"input_modalities": ["text"]}}]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # /v1/chat/completions
            seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            answer = '<think>{"draft": 1}</think>\n```json\n{"doc_type": "請求書", "amount": 120}\n```'
            body = json.dumps({"choices": [{"message": {"role": "assistant", "content": answer}}]}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        oc = OrganizeConfig(model="qwen-local@strata", endpoints={"strata": url, "far": "https://llm.example.com/v1"})
        assert organize.model_capabilities(oc) == ["completion"]
        with pytest.raises(organize.OllamaError):
            organize.model_capabilities(oc, "missing@strata")
        assert organize.ollama_generate(oc, "読んで") == {"doc_type": "請求書", "amount": 120}
        assert seen[0]["model"] == "qwen-local" and seen[0]["messages"][0]["content"] == "読んで"
        # 手元の推論サーバーは考えさせない（Maya は reasoning_effort でしか切れないので、両方送る）
        assert seen[0]["chat_template_kwargs"] == {"enable_thinking": False} and seen[0]["reasoning_effort"] == "none"
        assert not organize.sends_outside(oc, "qwen-local@strata")
        assert organize.sends_outside(oc, "big@far") and organize.sends_outside(oc, "gemma4:31b-cloud")
        local, note = organize.config_for_root(dataclasses_replace(oc, model="big@far"), False)
        assert local.model == oc.local_model and note
    finally:
        server.shutdown()


def dataclasses_replace(obj, **kw):
    import dataclasses

    return dataclasses.replace(obj, **kw)


def test_local_models_do_not_think_by_default() -> None:
    oc = OrganizeConfig(model="gemma4:12b", endpoints={"strata": "http://127.0.0.1:18080/v1"})
    assert organize.effective_think(oc, "gemma4:12b") == "false"
    assert organize.effective_think(oc, "qwen@") == "false"
    assert organize.effective_think(oc, "gemma4:31b-cloud") == ""  # クラウドのモデルはモデルに任せる
    assert organize.effective_think(dataclasses_replace(oc, think="true"), "gemma4:12b") == "true"


def test_falls_back_to_local_model_when_main_model_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """主のモデル（クラウド）が 429 を返したら手元のモデルで処理し、しばらくは主のモデルに問い合わせない。"""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    monkeypatch.setattr(organize, "_unavailable_until", {})
    asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/show":
                body = json.dumps({"capabilities": ["completion", "vision"]}).encode()
            else:  # /api/generate
                asked.append(req["model"])
                if req["model"].endswith("-cloud"):
                    self.send_response(429)  # 利用上限
                    self.end_headers()
                    return
                body = json.dumps({"response": json.dumps({"doc_type": "請求書"})}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        oc = OrganizeConfig(model="big-cloud", vision_model="big-cloud", local_model="gemma4:12b", ollama_url=f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(organize.ModelUnavailable):
            organize.ollama_generate(oc, "読んで")
        answer, used, note = organize.with_fallback(oc, lambda c: organize.ollama_generate(c, "読んで"))
        assert answer == {"doc_type": "請求書"} and used.model == "gemma4:12b" and note
        # 外へ送る画像のモデルも外す（手元のモデルが画像を読む）
        assert used.vision_model == "" and organize.image_model(used) == "gemma4:12b"
        assert asked == ["big-cloud", "big-cloud", "gemma4:12b"]
        # しばらくのあいだは、主のモデルに問い合わせずに手元のモデルを使う
        asked.clear()
        _answer, used, note = organize.with_fallback(oc, lambda c: organize.ollama_generate(c, "読んで"))
        assert asked == ["gemma4:12b"] and used.model == "gemma4:12b" and note
        assert organize.fallback_model(oc) == "gemma4:12b"
        # fallback = false なら切り替えない
        monkeypatch.setattr(organize, "_unavailable_until", {})
        with pytest.raises(organize.ModelUnavailable):
            organize.with_fallback(dataclasses_replace(oc, fallback=False), lambda c: organize.ollama_generate(c, "読んで"))
    finally:
        server.shutdown()


def test_check_falls_back_when_endpoint_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    """推論サーバー（Strata など）が止まっていれば、確かめる時点で手元のモデルに切り替える。"""
    monkeypatch.setattr(organize, "_unavailable_until", {})
    oc = OrganizeConfig(model="qwen@strata", endpoints={"strata": "http://127.0.0.1:9/v1"}, local_model="gemma4:12b")
    checked: list[str] = []
    real = organize.model_capabilities

    def fake(config: OrganizeConfig, model: str | None = None) -> list[str]:
        name = model or config.model
        checked.append(name)
        if name == "gemma4:12b":
            return ["completion"]
        return real(config, model)  # 止まっている送り先: 接続できない

    monkeypatch.setattr(organize, "model_capabilities", fake)
    organize.check_ollama(oc)
    assert checked == ["qwen@strata", "gemma4:12b"]
    assert organize.active_config(oc)[0].model == "gemma4:12b"


def test_what_counts_as_sending_content_outside() -> None:
    """手元かどうかは、モデルの名前だけでなく ollama の置き場所でも決まる。代わりのモデルも外へ出るなら、送らずに断る。"""
    oc = OrganizeConfig(model="gemma4:12b")
    assert not organize.sends_outside(oc, "gemma4:12b")
    assert organize.sends_outside(oc, "gemma4:31b-CLOUD") and organize.is_cloud_model("glm:Cloud")
    # 手元でない ollama に置いたモデルは、名前に関係なく外へ出る
    far = dataclasses_replace(oc, ollama_url="https://ollama.example.com")
    assert organize.sends_outside(far, "gemma4:12b")
    with pytest.raises(organize.OllamaError, match="allow_cloud"):
        organize.config_for_root(far, False)
    # LAN・Tailscale の ollama は手元
    assert not organize.sends_outside(dataclasses_replace(oc, ollama_url="http://192.168.1.5:11434"), "gemma4:12b")
    assert not organize.sends_outside(dataclasses_replace(oc, ollama_url="http://zefat.tail70f1a2.ts.net:11434"), "gemma4:12b")
    # local_model にクラウドのモデルを書いてしまったら、外部へ送らないルートでは使わない
    wrong = OrganizeConfig(model="gemma4:31b-cloud", local_model="glm-5.3-flash:cloud")
    with pytest.raises(organize.OllamaError, match="local_model"):
        organize.config_for_root(wrong, False)
    assert organize.config_for_root(wrong, True)[0].model == "gemma4:31b-cloud"


def test_tags_of_local_only_roots_stay_out_of_prompts_sent_outside(tmp_path: Path) -> None:
    store = TagStore(tmp_path / "tags")
    store.add("work", ["a.pdf"], "会社:極秘クライアント")
    store.add("personal", ["b.pdf"], "種別:請求書")
    roots = [RootConfig("work", tmp_path / "w", allow_cloud=False), RootConfig("personal", tmp_path / "p")]
    cloud = OrganizeConfig(model="gemma4:31b-cloud")
    assert set(organize.prompt_tag_counts(store, roots, cloud)) == {"種別:請求書"}
    # 手元のモデルなら、どのルートのタグも使う
    assert set(organize.prompt_tag_counts(store, roots, OrganizeConfig(model="gemma4:12b"))) == {"会社:極秘クライアント", "種別:請求書"}
    # 画像のモデルだけが外へ送るときも除く
    assert set(organize.prompt_tag_counts(store, roots, OrganizeConfig(model="gemma4:12b", vision_model="qwen-vl:cloud"))) == {"種別:請求書"}


def test_a_bad_request_does_not_switch_every_file_to_the_local_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """1つのファイルの入力が悪いだけ（HTTP 400）なら、そのファイルの失敗にする。モデルが応答しない扱いにはしない。"""
    import io
    import urllib.error

    monkeypatch.setattr(organize, "_unavailable_until", {})
    code = 400

    def fake_urlopen(req: object, timeout: float = 0) -> object:
        raise urllib.error.HTTPError("http://x", code, "err", {}, io.BytesIO(b'{"error": "image: unknown format"}'))  # type: ignore[arg-type]

    monkeypatch.setattr(organize.urllib.request, "urlopen", fake_urlopen)
    oc = OrganizeConfig(model="big-cloud", local_model="gemma4:12b", endpoints={"strata": "http://127.0.0.1:18080/v1"})
    for model in ("big-cloud", "qwen@strata"):
        with pytest.raises(organize.OllamaError) as e:
            organize.with_fallback(dataclasses_replace(oc, model=model), lambda c: organize.ollama_generate(c, "読んで"))
        assert not isinstance(e.value, organize.ModelUnavailable) and "unknown format" in str(e.value)
    assert organize._unavailable_until == {}
    code = 429  # 利用上限は、これまでどおり手元のモデルに切り替える合図
    with pytest.raises(organize.ModelUnavailable):
        organize.ollama_generate(oc, "読んで")


def test_names_from_the_model_fit_in_a_file_name() -> None:
    name = organize.clean_name("請求書" * 100, "scan.PDF")
    assert name.endswith(".pdf") and len(name.encode("utf-8")) <= 255 and name.startswith("請求書請求書")
    # 文字の向きを変える制御文字や DEL は名前に入れない
    assert organize.clean_name("invoice‮gnp\x7f", "a.exe") == "invoice_gnp_.exe"
    assert organize.clean_name("...", "元の名前.txt") == "元の名前.txt"


def test_odd_answers_do_not_break_reading(conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """配列でない labels・数でない金額は捨てる。モデルが応答しない失敗は保存せず、動くようになってから読み取る。"""
    d = analyze.normalize_document({"labels": 3, "amount": "NaN"})
    assert d["labels"] == [] and d["amount"] is None
    assert analyze.normalize_image({"labels": "風景"})["labels"] == []
    assert analyze.normalize_document({"amount": "inf"})["amount"] is None

    write(root / "inv.txt", "請求書 合計 12,345円")
    write(root / "repo" / "README.txt", "リポジトリの説明")
    scan_root(conn, root_id, root, SAFETY)
    hash_root(conn, root_id, root)
    rc = RootConfig(name="test", path=root)
    config = Config(roots=[rc])
    config.tags.dir = tmp_path / "tags"
    fulltext.run_pending(conn, root_id, root, config)
    # 本文を索引に入れないフォルダの中は、読み取りの対象にもしない
    TagStore(config.tags.dir).set_extract("test", "repo", False)
    assert [t.relpath for t in analyze.pending(conn, root_id, no_extract=["repo"])] == ["inv.txt"]

    def down(oc: OrganizeConfig, prompt: str, image: bytes | None = None, **kw: object) -> dict:
        raise organize.ModelUnavailable("ollama に問い合わせられません", oc.model)

    monkeypatch.setattr(organize, "_unavailable_until", {})
    monkeypatch.setattr(organize, "ollama_generate", down)
    config.organize.fallback = False
    with pytest.raises(organize.ModelUnavailable):
        analyze.run_pending(conn, root_id, rc, config)
    assert conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0] == 0  # 失敗として保存していない
    monkeypatch.setattr(organize, "ollama_generate", lambda oc, prompt, image=None, **kw: {"doc_type": "請求書", "labels": 3})
    done = analyze.run_pending(conn, root_id, rc, config)
    assert [(a.error, a.data["doc_type"], a.data["labels"]) for a in done] == [("", "請求書", [])]


def test_photos_without_ocr_text_are_read_as_images(
    conn: sqlite3.Connection, root_id: int, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OCR で文字が出なかった写真は、空の書類としてではなく画像として読み、説明で探せる。読み直せば説明も新しくなる。"""
    from tag_keeper import extract

    write(root / "lake.png", b"\x89PNG photo")
    write(root / "receipt.png", b"\x89PNG receipt")
    scan_root(conn, root_id, root, SAFETY)
    hash_root(conn, root_id, root)
    sha = {r["relpath"]: r["sha256"] for r in conn.execute("SELECT relpath, sha256 FROM entries WHERE is_dir = 0")}
    # [extract] ocr_images = true で、画像も OCR にかけた後の状態
    fulltext.store(conn, sha["lake.png"], extract.Extracted("ocr", ""))
    fulltext.store(conn, sha["receipt.png"], extract.Extracted("ocr", "領収書 株式会社サンプル 合計 12,345円 2026年10月31日 上記正に領収いたしました"))
    assert {t.relpath: t.kind for t in analyze.pending(conn, root_id)} == {"lake.png": "image", "receipt.png": "document"}
    rc = RootConfig(name="test", path=root)
    config = Config(roots=[rc])
    config.tags.dir = tmp_path / "tags"
    monkeypatch.setattr(organize, "image_model", lambda oc: "local-vision")
    for words in ("湖と山の写真", "夕焼けの海岸"):
        monkeypatch.setattr(organize, "ollama_generate", lambda *a, words=words, **k: {"kind": "photo", "description": words, "labels": []})
        analyze.run_pending(conn, root_id, rc, config, paths=["lake.png"], force=True)
        assert [r["relpath"] for r in fulltext.find_entries(conn, root_id, text=words)] == ["lake.png"]
    assert fulltext.find_entries(conn, root_id, text="湖と山の写真") == []
