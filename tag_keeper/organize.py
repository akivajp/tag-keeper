"""受け皿のフォルダ（tmp・未整理など）のファイルについて、名前と移動先を提案する（要件 F-OR-3・4、F-AI-1 の一部）。

流れ（1ファイルごと）:

1. 内容を取り出す（extract）。文字が無ければ画像をモデルに見せる
2. モデルに内容を読み取らせる（題名・種類・相手・キーワード）
3. 移動先の候補を絞る。既存のフォルダの「パス + 中のファイル名」と、2 の結果の
   文字の2文字組（bigram）の TF-IDF の近さで、上位の数件を選ぶ（新しい分類体系は作らない。F-OR-4）
4. 候補のフォルダの命名規則（日付の書式・区切り）と実例を添えて、手元の ollama のモデルに
   名前（既定は YYYYMMDD_題名）・要約・移動先（候補の中から）・タグの候補を JSON で答えさせる
5. 結果を内容ハッシュ・モデル・指示文の版をキーに保存する（同じファイルは移動・改名しても作り直さない）

提案は提案のまま保存し、利用者が画面で採用したものだけが整理プランの「移動・改名」になる（P2）。
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import json
import logging
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import asdict, dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any, TypeVar

from tag_keeper import claude, rules
from tag_keeper.catalog import utcnow
from tag_keeper.config import OrganizeConfig, RootConfig
from tag_keeper.extract import Extracted, extract
from tag_keeper.decisions import DecisionLog, ExampleIndex, load_examples
from tag_keeper.hashing import sha256_file
from tag_keeper.tags import TagError, TagStore, normalize_tag
from tag_keeper.textindex import TfIdf, bigrams

log = logging.getLogger(__name__)

T = TypeVar("T")

# 指示文を変えたら上げる（保存した提案を作り直すため）
PROMPT_VERSION = 5
# 移動先の候補にするフォルダの深さの上限
MAX_DEPTH = 8
# 候補のフォルダの特徴に使う、中のファイル名の数
PROFILE_NAMES = 40


class OllamaError(RuntimeError):
    """ollama に問い合わせられないときの例外。"""


class ModelUnavailable(OllamaError):
    """モデルが応答しない（クラウドの利用上限・送り先が止まっている・時間切れなど）。手元のモデルに切り替える合図。"""

    def __init__(self, message: str, model: str) -> None:
        super().__init__(message)
        self.model = model


# 応答しなかったモデルに、この秒数のあいだは問い合わせず、手元のモデルを使う（1件ごとに失敗を待たないため）
UNAVAILABLE_COOLDOWN = 600.0
# 送った内容のほうが悪いことを表す HTTP の状態（読めない画像・大きすぎる入力など）。そのファイルだけの失敗にして、
# モデルが応答しない扱い（しばらく手元のモデルに切り替える）にはしない
REQUEST_ERRORS = frozenset({400, 413, 415, 422})
# 応答しなかったモデル → 再び問い合わせてよくなる時刻（time.monotonic）
_unavailable_until: dict[str, float] = {}


# --- 受け皿のフォルダとファイル ---


def is_inbox_name(name: str, patterns: Iterable[str]) -> bool:
    """フォルダ名が受け皿のパターンのどれかに一致するか（大文字・小文字を区別しない）。"""
    lower = name.lower()
    return any(fnmatchcase(lower, p.lower()) for p in patterns)


def _hidden_or_vcs(relpath: str) -> bool:
    """隠しフォルダ・ファイルか、バージョン管理の管理フォルダの中か。"""
    return any(part.startswith(".") for part in relpath.split("/"))


def _under_any(relpath: str, dirs: Iterable[str]) -> bool:
    return any(relpath == d or relpath.startswith(d + "/") for d in dirs)


@dataclass
class InboxFile:
    """受け皿にあるファイル1件。"""

    relpath: str
    size: int
    mtime_ns: int
    sha256: str | None  # カタログで計算済みで、計算後に変わっていなければその値


def find_inbox(
    conn: sqlite3.Connection,
    root_id: int,
    patterns: Sequence[str],
    excluded: Iterable[str] = (),
    inbox_dirs: Iterable[str] = (),
) -> tuple[list[str], list[InboxFile]]:
    """受け皿のフォルダと、その配下のファイルを返す。

    Args:
        conn: カタログへの接続。
        root_id: ルートの ID。
        patterns: 受け皿とみなすフォルダ名のパターン。
        excluded: 対象から外すフォルダ（アプリのデータ・作り直せる生成物など、レポートの候補のフォルダ）。
        inbox_dirs: 名前に関係なく受け皿とするフォルダ（ディレクトリの型で「受け皿」にしたもの）。
    """
    excluded = list(excluded)
    extra = set(inbox_dirs)
    dirs = [
        r["relpath"]
        for r in conn.execute("SELECT relpath FROM entries WHERE root_id = ? AND gone_at IS NULL AND is_dir = 1", (root_id,))
    ]
    inbox = sorted(
        d
        for d in dirs
        if (is_inbox_name(d.rsplit("/", 1)[-1], patterns) or unicodedata.normalize("NFC", d) in extra) and not _hidden_or_vcs(d) and not _under_any(d, excluded)
    )
    # 受け皿の中の受け皿（99_Inbox/未整理のドキュメント など）は、上のものに含める
    top = [d for d in inbox if not any(d.startswith(o + "/") for o in inbox if o != d)]
    files: list[InboxFile] = []
    for r in conn.execute(
        "SELECT relpath, size, mtime_ns, sha256, hashed_size, hashed_mtime_ns FROM entries"
        " WHERE root_id = ? AND gone_at IS NULL AND is_dir = 0 ORDER BY relpath",
        (root_id,),
    ):
        rel = r["relpath"]
        if not _under_any(rel, top) or _hidden_or_vcs(rel) or _under_any(rel, excluded):
            continue
        match = rules.classify_file(rel, r["size"])
        if match is not None and match.category in (rules.CAT_OS_JUNK, rules.CAT_OFFICE_LOCK):
            continue
        current = r["sha256"] if (r["hashed_size"], r["hashed_mtime_ns"]) == (r["size"], r["mtime_ns"]) else None
        files.append(InboxFile(rel, r["size"], r["mtime_ns"], current))
    return top, files


# --- 移動先の候補（既存のフォルダから選ぶ） ---


@dataclass
class Folder:
    """移動先の候補にできる既存のフォルダ。"""

    relpath: str
    names: list[str]  # 中のファイル名（命名規則の判定と、モデルに見せる実例）
    card: str = ""  # ディレクトリカード（何を置く場所か・命名規則）。モデルに見せる


class FolderIndex:
    """既存のフォルダの「パス + 中のファイル名」の TF-IDF の索引。"""

    def __init__(self, folders: list[Folder], all_dirs: Iterable[str] = ()) -> None:
        self.folders = folders
        # 既存のすべてのフォルダ（日付のフォルダの置き換え先が既にあるかの判定に使う）
        self.all_dirs = set(all_dirs) | {f.relpath for f in folders}
        docs: list[Counter[str]] = []
        for f in folders:
            # パスの語は中のファイル名より重く見る（フォルダの意味はまず名前に表れる）
            c = Counter(bigrams(f.relpath.replace("/", " ")) * 3)
            c.update(bigrams(" ".join(Path(n).stem for n in f.names)))
            # カードに書いた説明も、フォルダの意味として重く見る
            if f.card:
                c.update(bigrams(f.card) * 2)
            docs.append(c)
        self.tfidf = TfIdf(docs)

    def search(self, text: str, k: int, exclude: Iterable[str] = ()) -> list[tuple[Folder, float]]:
        """text に近いフォルダを上位 k 件返す。"""
        skip = set(exclude)
        out = [(self.folders[i], s) for i, s in self.tfidf.search(text) if self.folders[i].relpath not in skip]
        return out[:k]

    def find(self, relpath: str) -> Folder | None:
        """パスでフォルダを探す（過去の例の移動先を候補に足すため）。"""
        return next((f for f in self.folders if f.relpath == relpath), None)


def build_folder_index(
    conn: sqlite3.Connection,
    root_id: int,
    inbox: Iterable[str],
    excluded: Iterable[str] = (),
    cards: dict[str, dict[str, str]] | None = None,
) -> FolderIndex:
    """移動先の候補になる既存のフォルダ（中にファイルがあるもの）の索引を作る。受け皿と除外の配下は含めない。"""
    skip = list(inbox) + list(excluded)
    all_dirs = [
        r["relpath"] for r in conn.execute("SELECT relpath FROM entries WHERE root_id = ? AND gone_at IS NULL AND is_dir = 1", (root_id,))
    ]
    names: dict[str, list[str]] = defaultdict(list)
    for r in conn.execute("SELECT relpath FROM entries WHERE root_id = ? AND gone_at IS NULL AND is_dir = 0", (root_id,)):
        rel = r["relpath"]
        parent, _, name = rel.rpartition("/")
        if parent == "" or _hidden_or_vcs(rel) or _under_any(parent, skip) or parent.count("/") >= MAX_DEPTH:
            continue
        if len(names[parent]) < PROFILE_NAMES:
            names[parent].append(name)
    cards = cards or {}

    def card_text(d: str) -> str:
        c = cards.get(unicodedata.normalize("NFC", d))
        if not c:
            return ""
        return "／".join(x for x in (c.get("description", ""), f"命名: {c['naming']}" if c.get("naming") else "") if x)

    # カードを書いたフォルダは、中にまだファイルが無くても候補にする（これから使い始める置き場所）
    # （カードのパスは NFC で記録しているので、カタログのパスもそろえて引く）
    known = {unicodedata.normalize("NFC", d): d for d in all_dirs}
    for d in (known[c] for c in cards if c in known):
        if d not in names and not _under_any(d, skip) and not _hidden_or_vcs(d):
            names[d] = []
    return FolderIndex([Folder(d, sorted(ns), card_text(d)) for d, ns in sorted(names.items())], all_dirs)


def valid_date(text: str) -> str | None:
    """モデルが答えた日付（YYYYMMDD）を確かめる。暦に無い日付（月日が分からないときの 20250000 など）は None。"""
    if not re.fullmatch(r"(19|20)\d{6}", text):
        return None
    try:
        dt.date(int(text[:4]), int(text[4:6]), int(text[6:]))
    except ValueError:
        return None
    return text


def adjust_dated_folder(dest: str, date: str | None, known: set[str]) -> tuple[str, str]:
    """移動先のパスに年・月があれば、書類の日付の年・月のフォルダに置き換える。

    例: 書類の日付が 20250414 で、候補が「領収書/2022年/2022年08月」なら「領収書/2025年/2025年04月」。
    置き換えたフォルダが既にあればそれを、無くても年か親のフォルダがあれば新しいフォルダとして返す
    （日付で分けたフォルダの型に沿う新設だけを提案する。F-OR-4）。

    Returns:
        （移動先, 注記）。置き換えなければ（元の移動先, ""）。
    """
    if not date:
        return dest, ""
    y, m = date[:4], date[4:6]
    # 名前全体が日付のフォルダ（2022・2022年・2022年08月・202208・2022-08）だけを置き換える。
    # 「202108_報告」のように日付の後に題名が続くフォルダは、案件などの名前なので変えない
    styles = [
        (re.compile(r"^(19|20)\d{2}年\d{1,2}月$"), f"{y}年{m}月"),
        (re.compile(r"^(19|20)\d{2}-\d{2}$"), f"{y}-{m}"),
        (re.compile(r"^(19|20)\d{4}$"), f"{y}{m}"),
        (re.compile(r"^(19|20)\d{2}年$"), f"{y}年"),
        (re.compile(r"^(19|20)\d{2}$"), y),
    ]
    parts = dest.split("/")
    for k, part in enumerate(parts):
        for pat, repl in styles:
            if pat.match(part):
                parts[k] = repl
                break
    cand = "/".join(parts)
    if cand == dest:
        return dest, ""
    if cand in known:
        return cand, "書類の日付の年・月のフォルダに置き換えた"
    parent = cand.rpartition("/")[0]
    if parent in known or parent == "":
        return cand, "書類の日付の年・月のフォルダを新しく作る"
    return dest, ""


# --- 命名規則 ---

_DATE_STYLES = [
    ("YYYYMMDD_", re.compile(r"^(19|20)\d{6}[_\- ]")),
    ("YYYY-MM-DD_", re.compile(r"^(19|20)\d{2}-\d{2}-\d{2}")),
    ("YYYYMM_", re.compile(r"^(19|20)\d{4}[_\- ]")),
    ("YYYY_", re.compile(r"^(19|20)\d{2}[_\- ]")),
]


def naming_style(names: Sequence[str]) -> str:
    """フォルダの中のファイル名から、日付の付け方の多数派を返す（無ければ「日付なし」）。"""
    if not names:
        return "不明"
    counts: Counter[str] = Counter()
    for n in names:
        style = next((label for label, pat in _DATE_STYLES if pat.match(n)), "日付なし")
        counts[style] += 1
    style, count = counts.most_common(1)[0]
    return f"{style}（{count}/{len(names)} 件）"


# --- ollama ---


def parse_json_answer(text: str) -> dict[str, Any]:
    """モデルの答えから JSON のオブジェクトを取り出す。

    format=json を守らず、```json の囲みや前後の文を付けて返すモデル（クラウドのモデルなど）にも対応する。
    """
    text = text.strip()
    candidates = [text]
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        candidates.append(fenced.group(1))
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    for c in candidates:
        try:
            out = json.loads(c)
        except json.JSONDecodeError:
            continue
        if isinstance(out, dict):
            return out
    raise OllamaError(f"モデルの答えを JSON として読めません: {text[:200]}")


def _http_failure(e: urllib.error.HTTPError, where: str, model: str) -> OllamaError:
    """HTTP のエラーを例外にする。入力が悪いだけなら OllamaError、それ以外は ModelUnavailable（手元のモデルに切り替える合図）。"""
    try:
        detail = e.read(500).decode("utf-8", errors="replace").strip()
    except OSError:
        detail = ""
    message = f"{where} が HTTP {e.code} を返しました（{model}）" + (f": {detail[:200]}" if detail else "")
    if e.code in REQUEST_ERRORS:
        return OllamaError(message)
    return ModelUnavailable(message, model)


def effective_think(config: OrganizeConfig, model: str) -> str:
    """そのモデルに使う思考の設定（think があればそれ、無ければ手元のモデルには local_think）。

    OpenAI 互換の送り先は、呼び出し側が「モデル名@」の形で渡し、手元の推論サーバーとして扱う
    （手元でない送り先は、config_for_root が外部へ送らないルートで使わせない）。
    """
    if config.think:
        return config.think
    if model.endswith("@") or not is_cloud_model(model):
        return config.local_think
    return ""


def endpoint_of(config: OrganizeConfig, model: str) -> tuple[str, str] | None:
    """「モデル名@送り先」のモデルなら、（OpenAI 互換の API のベースの URL, モデル名）を返す。ollama のモデルなら None。"""
    name, sep, key = model.rpartition("@")
    if not sep or key not in config.endpoints:
        return None
    return config.endpoints[key], name


def _is_local_url(url: str) -> bool:
    """URL の宛先が手元か（ループバック・LAN・Tailscale のアドレスか、localhost）。"""
    import ipaddress
    from urllib.parse import urlparse

    host = urlparse(url).hostname or ""
    if host in ("localhost",) or host.endswith(".local") or host.endswith(".ts.net"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10")


def _strip_thinking(text: str) -> str:
    """思考の部分（<think>…</think>）を除く（JSON の前に考えた過程を書くモデルがあるため）。"""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def image_mime(image: bytes) -> str:
    """画像の種類を、中身の先頭で見分ける（分からなければ image/png）。"""
    if image[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if image[:4] == b"GIF8":
        return "image/gif"
    if image[:4] == b"RIFF" and image[8:12] == b"WEBP":
        return "image/webp"
    if image[:2] == b"BM":
        return "image/bmp"
    return "image/png"


def openai_generate(base_url: str, model: str, config: OrganizeConfig, prompt: str, image: bytes | None = None) -> dict[str, Any]:
    """OpenAI 互換の chat completions の API に問い合わせ、JSON の答えを返す（Strata・Project Maya・llama.cpp など）。"""
    content: Any = prompt
    if image is not None:
        mime = image_mime(image)
        content = [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(image).decode('ascii')}"}},
        ]
    body: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "temperature": config.temperature,
        "max_tokens": 4096,
        "stream": False,
    }
    think = effective_think(config, f"{model}@")
    if think in ("true", "false"):
        # Qwen 系などの思考の切り替え（対応していない API は無視する）
        body["chat_template_kwargs"] = {"enable_thinking": think == "true"}
    if think == "false":
        # Project Maya（GLM）は enable_thinking では切れず、reasoning_effort だけが効く（2026-11 の試験）
        body["reasoning_effort"] = "none"
    req = urllib.request.Request(base_url + "/chat/completions", json.dumps(body).encode("utf-8"), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=config.timeout) as res:
            data = json.load(res)
    except urllib.error.HTTPError as e:
        raise _http_failure(e, base_url, f"{model}@") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ModelUnavailable(f"{base_url} に問い合わせられません: {e}", f"{model}@") from e
    except ValueError as e:
        raise OllamaError(f"{base_url} の答えを JSON として読めません: {e}") from e
    try:
        text = str(data["choices"][0]["message"].get("content") or "")
    except (KeyError, IndexError, TypeError) as e:
        raise OllamaError(f"{base_url} の答えの形が想定と違います: {str(data)[:200]}") from e
    return parse_json_answer(_strip_thinking(text))


# Claude API の利用の記録に残す、問い合わせの用途（呼び出し側が with purpose("analyze") のように包む）
_purpose = threading.local()


@contextlib.contextmanager
def purpose(name: str) -> Iterator[None]:
    """この中での問い合わせの用途を、利用の記録に残す。"""
    before = getattr(_purpose, "name", "")
    _purpose.name = name
    try:
        yield
    finally:
        _purpose.name = before


def claude_generate(config: OrganizeConfig, model: str, prompt: str, image: bytes | None = None) -> dict[str, Any]:
    """Claude API（「モデル名@anthropic」）に問い合わせ、JSON の答えを返す。"""
    # API は種類の申告が中身と合っていないと断る
    mime = image_mime(image) if image is not None else "image/png"
    try:
        text = claude.generate(config, model, prompt, image, mime=mime, purpose=getattr(_purpose, "name", ""))
    except claude.ClaudeError as e:
        if e.unavailable:
            raise ModelUnavailable(str(e), model) from e
        raise OllamaError(str(e)) from e
    return parse_json_answer(text)


def ollama_generate(
    config: OrganizeConfig,
    prompt: str,
    image: bytes | None = None,
    *,
    fmt: str | dict[str, Any] = "json",
    model: str | None = None,
) -> dict[str, Any]:
    """モデルに問い合わせ、JSON の答えを返す（model を省くと設定のモデル）。

    ふつうは ollama の generate API に送る。「モデル名@送り先」のモデルは、[organize.endpoints] の OpenAI 互換の API に送る。
    """
    if claude.split(model or config.model) is not None:
        return claude_generate(config, model or config.model, prompt, image)
    ep = endpoint_of(config, model or config.model)
    if ep is not None:
        try:
            return openai_generate(ep[0], ep[1], config, prompt, image)
        except ModelUnavailable as e:
            # 「モデル名@送り先」の名前で知らせる（手元のモデルに切り替えるときに、どれが応答しないかを覚えるため）
            raise ModelUnavailable(str(e), model or config.model) from e
    body: dict[str, Any] = {
        "model": model or config.model,
        "prompt": prompt,
        "format": fmt,
        "stream": False,
        "options": {"temperature": config.temperature, "num_predict": 4096},
    }
    # 思考（thinking）の有無は、設定が無ければモデルに任せる
    # （考えさせないと JSON を返さず、考えた過程を文章で書くモデルがあるため）
    think = effective_think(config, model or config.model)
    if think in ("true", "false"):
        body["think"] = think == "true"
    if image is not None:
        body["images"] = [base64.b64encode(image).decode("ascii")]
    req = urllib.request.Request(
        config.ollama_url.rstrip("/") + "/api/generate",
        json.dumps(body).encode("utf-8"),
        {"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=config.timeout) as res:
            data = json.load(res)
    except urllib.error.HTTPError as e:
        # クラウドの利用上限（429）などは手元のモデルに切り替える合図に、入力が悪いだけ（400 など）はそのファイルの失敗にする
        raise _http_failure(e, f"ollama（{config.ollama_url}）", body["model"]) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        # ollama が止まっている・時間切れなど。手元のモデルに切り替える合図にする
        raise ModelUnavailable(f"ollama に問い合わせられません（{config.ollama_url}・{body['model']}）: {e}", body["model"]) from e
    except ValueError as e:
        raise OllamaError(f"ollama の答えを JSON として読めません: {e}") from e
    if not isinstance(data, dict):
        raise OllamaError(f"ollama の答えの形が想定と違います: {str(data)[:200]}")
    return parse_json_answer(str(data.get("response", "")))


def model_capabilities(config: OrganizeConfig, model: str | None = None) -> list[str]:
    """モデルの能力（completion・vision など）を返す。モデルが無ければ OllamaError。

    クラウドのモデル（*-cloud・*:cloud）は手元の一覧（/api/tags）に出ないことがあるので、/api/show で確かめる。
    """
    name = model or config.model
    if claude.split(name) is not None:
        try:
            claude.check(config, name)
        except claude.ClaudeError as e:
            raise OllamaError(str(e)) from e
        return ["completion", "vision"]
    ep = endpoint_of(config, name)
    if ep is not None:
        # OpenAI 互換の API: /models の一覧にあるかと、入力の種類（画像を読めるか）を見る
        try:
            with urllib.request.urlopen(ep[0] + "/models", timeout=15) as res:
                listing = json.load(res)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            raise ModelUnavailable(f"{ep[0]} に接続できません: {e}", name) from e
        for m in listing.get("data") or []:
            if m.get("id") == ep[1]:
                inputs = ((m.get("architecture") or {}).get("input_modalities")) or ["text"]
                return ["completion"] + (["vision"] if "image" in inputs else [])
        raise OllamaError(f"{ep[0]} にモデル {ep[1]} がありません")
    req = urllib.request.Request(
        config.ollama_url.rstrip("/") + "/api/show",
        json.dumps({"model": name}).encode("utf-8"),
        {"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            data = json.load(res)
    except urllib.error.HTTPError as e:
        raise OllamaError(f"ollama にモデル {name} がありません（ollama pull {name}）") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ModelUnavailable(f"ollama に接続できません（{config.ollama_url}）: {e}", name) from e
    return [str(c) for c in data.get("capabilities") or []]


_capabilities: dict[tuple[str, str], list[str]] = {}


def cached_capabilities(config: OrganizeConfig, model: str) -> list[str]:
    """モデルの能力を、一度調べたら使い回す。"""
    key = (config.ollama_url, model)
    if key not in _capabilities:
        _capabilities[key] = model_capabilities(config, model)
    return _capabilities[key]


def image_model(config: OrganizeConfig) -> str | None:
    """画像を読むのに使うモデル。どれも画像を読めなければ None。"""
    for m in (config.vision_model, config.model):
        if m and "vision" in cached_capabilities(config, m):
            return m
    return None


def is_cloud_model(name: str) -> bool:
    """ollama のクラウドのモデルか（内容が外部に送られる）。"""
    name = name.lower()
    return name.endswith(":cloud") or name.endswith("-cloud") or ":cloud" in name


def model_for_root(config: OrganizeConfig, allow_cloud: bool, requested: str | None = None) -> tuple[str, str]:
    """ルートに使うモデルを決める（F-EX-4）。外部へ送らないルートでクラウドのモデルを頼まれたら、手元のモデルにする。

    Returns:
        （使うモデル, 切り替えたときの説明。切り替えていなければ空）
    """
    model = requested or config.model
    if not allow_cloud and sends_outside(config, model):
        if not config.local_model or sends_outside(config, config.local_model):
            # 代わりの local_model もクラウドのモデルか、手元でない送り先（ollama_url を含む）。送ってしまわずに断る
            raise OllamaError(
                "このルートは内容を外部へ送らない設定（allow_cloud = false）ですが、[organize] local_model"
                f"（{config.local_model or '未設定'}）も手元のモデルではありません。手元の ollama のモデルか、手元の送り先のモデルを設定してください"
            )
        return config.local_model, f"このルートは内容を外部へ送らない設定なので、{model} の代わりに {config.local_model} を使います"
    return model, ""


def config_for_root(config: OrganizeConfig, allow_cloud: bool, requested: str | None = None) -> tuple[OrganizeConfig, str]:
    """ルートに使う設定（モデルと画像のモデル）を決める。外部へ送らないルートでは、クラウドのモデルを使わない。"""
    import dataclasses

    model, note = model_for_root(config, allow_cloud, requested)
    vision = config.vision_model
    if not allow_cloud and vision and sends_outside(config, vision):
        vision = ""
    return dataclasses.replace(config, model=model, vision_model=vision), note


def sends_outside(config: OrganizeConfig, model: str) -> bool:
    """そのモデルに問い合わせると、内容が手元の外へ出るか（ollama のクラウドのモデルか、手元でない送り先）。

    ollama のモデルは、ollama_url が手元（ループバック・LAN・Tailscale）でなければ、名前に関係なく外へ出る。
    """
    if claude.split(model) is not None:
        return True
    ep = endpoint_of(config, model)
    if ep is not None:
        return not _is_local_url(ep[0])
    return is_cloud_model(model) or not _is_local_url(config.ollama_url)


def prompt_tag_counts(tags: TagStore, roots: Iterable[RootConfig], config: OrganizeConfig) -> Counter[str]:
    """指示文に「既存のタグ」として載せるタグと件数。

    タグの名前には取引先の名前などが入る。外へ送るモデルを使うときは、外部へ送らないルート（allow_cloud = false）で
    しか使っていないタグを載せない（そのルートの分を数えない）。
    """
    if any(m and sends_outside(config, m) for m in (config.model, config.vision_model)):
        return tags.all_tags(roots=[r.name for r in roots if r.allow_cloud])
    return tags.all_tags()


def fallback_config(config: OrganizeConfig) -> OrganizeConfig | None:
    """主のモデルが応答しないときに代わりに使う設定（手元のモデル）。代わりが無ければ None。

    画像のモデルも、外へ送るものなら外す（手元のモデルが画像を読めれば、それで読む）。
    """
    import dataclasses

    if not config.fallback or not config.local_model or config.model == config.local_model:
        return None
    vision = config.vision_model
    if vision and sends_outside(config, vision):
        vision = ""
    return dataclasses.replace(config, model=config.local_model, vision_model=vision)


def fallback_model(config: OrganizeConfig) -> str:
    """代わりに使う手元のモデルの名前（保存済みの提案を画面に出すときに使う）。代わりが無ければ空。"""
    fb = fallback_config(config)
    return fb.model if fb is not None else ""


def mark_unavailable(model: str, reason: str) -> None:
    """モデルが応答しなかったことを覚える（しばらくのあいだ、手元のモデルを使う）。"""
    if _unavailable_until.get(model, 0.0) <= time.monotonic():
        log.warning("%s が応答しないため、%d 分のあいだ手元のモデルで代わりに処理します: %s", model, UNAVAILABLE_COOLDOWN // 60, reason)
    _unavailable_until[model] = time.monotonic() + UNAVAILABLE_COOLDOWN


def active_config(config: OrganizeConfig) -> tuple[OrganizeConfig, str]:
    """今使う設定。主のモデル（か画像のモデル）が少し前に応答しなかったら、手元のモデルの設定を返す。

    Returns:
        （使う設定, 切り替えたときの説明。切り替えていなければ空）
    """
    fb = fallback_config(config)
    now = time.monotonic()
    down = [m for m in (config.model, config.vision_model) if m and _unavailable_until.get(m, 0.0) > now]
    if fb is None or not down:
        return config, ""
    return fb, f"{down[0]} が応答しないため、{fb.model} で代わりに処理しました"


def with_fallback(config: OrganizeConfig, fn: Callable[[OrganizeConfig], T]) -> tuple[T, OrganizeConfig, str]:
    """fn(設定) を呼ぶ。主のモデルが応答しなければ、手元のモデルの設定で呼び直す（[organize] fallback）。

    Returns:
        （fn の結果, 実際に使った設定, 切り替えたときの説明。切り替えていなければ空）
    """
    cfg, note = active_config(config)
    try:
        return fn(cfg), cfg, note
    except ModelUnavailable as e:
        fb = fallback_config(cfg)
        if fb is None:
            raise
        mark_unavailable(e.model, str(e))
        return fn(fb), fb, f"{e.model} が応答しないため、{fb.model} で代わりに処理しました"


def check_ollama(config: OrganizeConfig) -> None:
    """ollama が動いていて、設定のモデル（と画像用のモデル）があるかを確かめる。無ければ OllamaError。

    主のモデルに接続できなければ、代わりの手元のモデルを確かめる（[organize] fallback。しばらく手元のモデルを使う）。
    """
    cfg, _note = active_config(config)
    try:
        model_capabilities(cfg)
        if cfg.vision_model:
            model_capabilities(cfg, cfg.vision_model)
    except ModelUnavailable as e:
        fb = fallback_config(cfg)
        if fb is None:
            raise
        mark_unavailable(e.model, str(e))
        check_ollama(fb)


# --- 提案 ---

UNDERSTAND_PROMPT = """ファイルの整理のために、次のファイルの内容を読み取ってください。
- 今の名前: {name}
{body}
書類なら、書類の種類・発行元や相手・日付・題名が分かるように。写真やスクリーンショットなら、何が写っているかを。
title・doc_type・summary・keywords は、書類の言語で書く（英語の書類なら英語、日本語の書類なら日本語）。文字の無い画像は、今のファイル名の言語で書く（IMG_1234 のような英数字だけの名前なら英語）。
JSON で答える: {{"title": "短い題名", "doc_type": "書類の種類（請求書・領収書・契約書・明細書・写真・スクリーンショットなど）", "date": "書類の中の日付 YYYYMMDD または null", "parties": ["発行元・相手・関係する人や組織"], "keywords": ["分類の手がかりになる語（5つまで）"], "summary": "一文の要約"}}"""

NAMING_PROMPT = """あなたはファイルの整理を手伝います。次のファイルについて、分かりやすい名前・移動先のフォルダ・タグを提案してください。

# ファイル
- 今の名前: {name}
- 今の場所: {folder}
- ファイルの更新日: {mtime}
- 内容の取り出し方: {method}

# 内容
{content}

# 過去に利用者が決めた例（似ている順。名前の付け方・移動先・タグの手本にする）
{examples}

# 移動先の候補（既存のフォルダ。番号: パス ／ 日付の付け方 ／ 中のファイル名の例）
{candidates}

# 既存のタグ（よく使う順）
{tags}

# 名前の付け方
- 既定の書式は「YYYYMMDD_題名」。日付は書類の発行日・作成日・対象期間など、書類の中の日付を優先する。分からなければファイルの更新日を使う。
- 過去の例や、移動先の候補のフォルダに決まった命名の慣習（日付の書式・区切り・語順）があれば、それに合わせる。
- 今の名前に意味のある題名が既に付いていれば、それを尊重して足りない部分だけを補う。番号やカメラの連番、downloadfile のような意味の無い名前なら付け直す。
- 題名は短く具体的に（誰の・何の書類か）。言語は、書類の言語と、移動先のフォルダの中のファイル名の実例に合わせる。\\ / : * ? " < > | は使わない。拡張子は付けない。
- summary・doc_type・reason も、書類の言語で書く（英語の書類なら英語）。文字の無い画像は、今のファイル名の言語で（英数字だけの名前なら英語）。

# 移動先の選び方
- 候補の番号から、ふさわしい順に最大3つ。似た過去の例の移動先があれば優先する。どれも合わなければ空の配列にする。新しいフォルダは作らない。

# タグの選び方
- 既存のタグに合うものがあれば、それを優先して使う（表記もそのまま）。
- 足りなければ「名前空間:値」の形で新しいタグを提案してよい。名前空間と言語は、既存のタグに合わせる（既存のタグが無ければ書類の言語で。例: type:invoice、種別:請求書）。合わせて5つまで。{avoid}

# 答え方（JSON）
{{"date": "YYYYMMDD または null", "date_source": "content / file_date / none", "title": "題名", "new_name": "拡張子なしの新しい名前", "summary": "一文の要約", "doc_type": "書類の種類（請求書・領収書・契約書・写真・スクリーンショットなど）", "destinations": [{{"index": 候補の番号, "reason": "{reason}"}}], "tags": ["名前空間:値"]}}"""

# かなと漢字。どちらも無ければ、日本語の書類ではないとみなす（漢字だけの短い日本語の書類があるので、漢字も見る）
_JAPANESE = re.compile(r"[\u3041-\u30ff\u3400-\u9fff]")


def _not_japanese(text: str, *others: str) -> bool:
    """日本語でない書類か。本文があれば本文で、無ければ（画像など）名前や読み取った内容で判断する。

    指示文が日本語なので、小さいモデルは英語の書類にも日本語で答えることがある。日本語でない書類のときだけ、指示文で念を押す。
    """
    texts = (text,) if text.strip() else others
    return not any(_JAPANESE.search(t) for t in texts)


# ファイル名に使わない文字: 区切り・Windows で使えない記号・制御文字（DEL を含む）・文字の向きを変える制御文字
_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]')
# 名前（拡張子を除く）の上限。文字数と、UTF-8 でのバイト数（日本語は1文字3バイト。名前の上限は多くの所で 255 バイト）
NAME_MAX_CHARS = 150
NAME_MAX_BYTES = 200


def _truncate_name(stem: str) -> str:
    """名前を上限の文字数・バイト数に切る（文字の途中では切らない）。"""
    stem = stem[:NAME_MAX_CHARS]
    while len(stem.encode("utf-8")) > NAME_MAX_BYTES:
        stem = stem[:-1]
    return stem.rstrip(" .")


def clean_name(new_name: str, original: str) -> str:
    """モデルが出した名前を、ファイル名として使える形に直し、元の拡張子（小文字）を付ける。"""
    ext = Path(original).suffix.lower()
    stem = unicodedata.normalize("NFC", new_name).strip()
    if ext and stem.lower().endswith(ext):
        stem = stem[: -len(ext)]
    stem = _BAD_CHARS.sub("_", stem).strip(" .")
    stem = re.sub(r"\s+", " ", stem)
    if not stem:
        stem = Path(original).stem
    return (_truncate_name(stem) or Path(original).stem) + ext


@dataclass
class Suggestion:
    """1ファイルへの提案。"""

    relpath: str
    sha256: str
    model: str
    method: str = ""
    new_name: str = ""
    title: str = ""
    date: str | None = None
    date_source: str = ""
    summary: str = ""
    doc_type: str = ""
    destinations: list[dict[str, Any]] = field(default_factory=list)  # [{"relpath", "reason", "score", "new", "from_example"}]
    tags: list[str] = field(default_factory=list)
    info: dict[str, Any] = field(default_factory=dict)  # 1回目の読み取りの結果（題名・種類・相手・キーワード・要約）
    examples: list[str] = field(default_factory=list)  # 参考にした過去の例（指示文に添えた行）
    note: str = ""
    error: str = ""
    created_at: str = ""
    cached: bool = False

    def to_dict(self) -> dict[str, Any]:
        """画面用の辞書。"""
        return asdict(self)


@dataclass
class SuggestContext:
    """提案の材料（ルートごとに作り、続けて使い回す）。"""

    index: FolderIndex
    inbox: list[str]
    examples: ExampleIndex | None = None
    # 既存のタグ（よく使う順）と、利用者が繰り返し却下したタグ
    existing_tags: list[str] = field(default_factory=list)
    rejected_tags: Counter[str] = field(default_factory=Counter)


def build_context(
    conn: sqlite3.Connection,
    root_id: int,
    root_name: str,
    config: OrganizeConfig,
    excluded: Iterable[str],
    *,
    decisions: DecisionLog | None = None,
    tag_counts: Counter[str] | None = None,
    inbox_dirs: Iterable[str] = (),
    cards: dict[str, dict[str, str]] | None = None,
) -> SuggestContext:
    """提案の材料（移動先の候補の索引・過去の例・既存のタグ）を作る。"""
    excluded = list(excluded)
    inbox, _files = find_inbox(conn, root_id, config.inbox_patterns, excluded, inbox_dirs)
    index = build_folder_index(conn, root_id, inbox, excluded, cards)
    ctx = SuggestContext(index, inbox)
    if decisions is not None:
        ctx.examples, ctx.rejected_tags = load_examples(decisions, conn, root_name, root_id, inbox)
    if tag_counts:
        ctx.existing_tags = [t for t, _n in tag_counts.most_common(80)]
    log.info(
        "提案の材料: 移動先の候補 %s フォルダ ／ 過去の例 %s 件 ／ 既存のタグ %s 個",
        f"{len(index.folders):,}",
        len(ctx.examples.examples) if ctx.examples else 0,
        len(ctx.existing_tags),
    )
    return ctx


def _format_candidates(cands: Sequence[tuple[Folder, float]]) -> str:
    lines = []
    for i, (f, _score) in enumerate(cands, 1):
        examples = " / ".join(f.names[:4])
        lines.append(f"{i}: {f.relpath} ／ {naming_style(f.names)} ／ {examples}" + (f" ／ 説明: {f.card[:160]}" if f.card else ""))
    return "\n".join(lines) or "（候補なし）"


def suggest_file(
    root_path: Path,
    item: InboxFile,
    sha256: str,
    ctx: SuggestContext,
    config: OrganizeConfig,
) -> Suggestion:
    """1ファイルの名前・移動先・タグを提案する（ollama に2回問い合わせる）。"""
    path = root_path / item.relpath
    sug = Suggestion(item.relpath, sha256, config.model, created_at=utcnow())
    ex: Extracted = extract(path, config.max_chars, config.use_images)
    sug.method, sug.note = ex.method, ex.note
    vision = image_model(config) if ex.image is not None and len(ex.text) < 30 else None
    use_image = vision is not None
    if ex.image is not None and len(ex.text) < 30 and not use_image:
        sug.note = (sug.note + "。" if sug.note else "") + "画像を読めるモデルが無いため、名前と場所から判断した"
    if use_image:
        body = "- 内容: 添付の画像"
    elif ex.text.strip():
        body = "- 内容（抜粋）:\n" + ex.text[: config.max_chars]
        if _not_japanese(ex.text):
            body += "\n\nこの書類は日本語ではない。title・doc_type・summary・keywords も、日本語ではなく書類の言語で書く。"
    else:
        body = "- 内容: 読めない（名前と場所から判断する）"
    # 1回目: 内容を理解させる（題名・種類・相手・キーワード）。本文そのものより、これで移動先や過去の例を
    # 探す方が、数字や定型文に引っ張られない
    info = ollama_generate(
        config, UNDERSTAND_PROMPT.format(name=Path(item.relpath).name, body=body), ex.image if use_image else None, model=vision if use_image else None
    )
    sug.info = {k: info.get(k) for k in ("title", "doc_type", "date", "parties", "keywords", "summary")}
    words = [str(info.get(k) or "") for k in ("title", "doc_type", "summary")]
    for k in ("parties", "keywords"):
        v = info.get(k)
        if isinstance(v, list):
            words.extend(str(x) for x in v)
    query = f"{Path(item.relpath).stem} " + " ".join(words)
    content = "（読み取った内容）\n" + json.dumps(info, ensure_ascii=False)
    if ex.text.strip():
        content += "\n（本文の抜粋）\n" + ex.text[:1500]

    # 似た過去の判断を例にし、その移動先は必ず候補に入れる（先頭に置く）
    found = ctx.examples.search(query) if ctx.examples is not None else []
    sug.examples = [e.line() for e, _s in found]
    cands: list[tuple[Folder, float]] = []
    from_examples: set[str] = set()
    for e, score in found:
        if e.dest_dir and e.dest_dir in ctx.index.all_dirs and e.dest_dir not in from_examples:
            cands.append((ctx.index.find(e.dest_dir) or Folder(e.dest_dir, []), score))
            from_examples.add(e.dest_dir)
    for f, score in ctx.index.search(query, config.candidates, exclude=ctx.inbox):
        if f.relpath not in from_examples and len(cands) < config.candidates + len(from_examples):
            cands.append((f, score))

    avoid = [t for t, n in ctx.rejected_tags.most_common(20) if n >= 2]
    mtime = dt.datetime.fromtimestamp(item.mtime_ns / 1e9).strftime("%Y-%m-%d")
    prompt = NAMING_PROMPT.format(
        name=Path(item.relpath).name,
        folder=item.relpath.rpartition("/")[0],
        mtime=mtime,
        method=ex.method,
        content=content[: config.max_chars],
        examples="\n".join(sug.examples) or "（なし）",
        candidates=_format_candidates(cands),
        tags=", ".join(ctx.existing_tags) or "（まだ無い）",
        reason="理由（日本語ではなく、書類の言語で書く）" if _not_japanese(ex.text, item.relpath, *words) else "理由",
        avoid=f"\n- 利用者が却下したタグは使わない: {', '.join(avoid)}" if avoid else "",
    )
    # 2回目: 名前・移動先・タグ。画像はもう一度見せる（名前の精度が上がる）
    # 主のモデルが画像を読めないときは、1回目の読み取りの結果だけで答えさせる
    second_image = ex.image if use_image and vision == config.model else None
    out = ollama_generate(config, prompt, second_image)
    sug.new_name = clean_name(str(out.get("new_name") or ""), item.relpath)
    sug.title = str(out.get("title") or "")
    sug.date = valid_date(str(out.get("date") or ""))
    sug.date_source = str(out.get("date_source") or "")
    sug.summary = str(out.get("summary") or "")
    sug.doc_type = str(out.get("doc_type") or "")
    tags = out.get("tags") or []
    sug.tags = []
    for t in tags if isinstance(tags, list) else []:
        try:
            tag = normalize_tag(str(t))
        except TagError:
            continue
        if tag not in sug.tags and len(sug.tags) < 5:
            sug.tags.append(tag)
    seen: set[str] = set()
    dests = out.get("destinations")
    for d in dests if isinstance(dests, list) else []:
        try:
            i = int(d.get("index")) if isinstance(d, dict) else int(d)
        except (TypeError, ValueError):
            continue
        if 1 <= i <= len(cands):
            f, score = cands[i - 1]
            dest, note = adjust_dated_folder(f.relpath, sug.date, ctx.index.all_dirs)
            if dest in seen:
                continue
            seen.add(dest)
            reason = str(d.get("reason", "")) if isinstance(d, dict) else ""
            sug.destinations.append(
                {
                    "relpath": dest,
                    "reason": reason + (f"（{note}）" if note else ""),
                    "score": round(score, 3),
                    "new": dest not in ctx.index.all_dirs,
                    "from_example": f.relpath in from_examples,
                }
            )
    return sug


def load_cached(conn: sqlite3.Connection, sha256: str, model: str, also: str = "") -> Suggestion | None:
    """保存した提案を読む。無ければ None。

    Args:
        also: model の提案が無ければ、このモデルの提案を読む（主のモデルが応答せず、手元のモデルで代わりに作ったもの）。
    """
    row = None
    for m in dict.fromkeys(x for x in (model, also) if x):
        row = conn.execute(
            "SELECT data FROM suggestions WHERE sha256 = ? AND model = ? AND prompt_version = ?",
            (sha256, m, PROMPT_VERSION),
        ).fetchone()
        if row is not None:
            break
    if row is None:
        return None
    data = json.loads(row["data"])
    sug = Suggestion(**{k: v for k, v in data.items() if k in Suggestion.__dataclass_fields__})
    sug.cached = True
    return sug


def save(conn: sqlite3.Connection, sug: Suggestion) -> None:
    """提案を保存する（エラーになったものは保存しない。次回にやり直す）。"""
    if sug.error:
        return
    data = sug.to_dict()
    data.pop("cached", None)
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO suggestions(sha256, model, prompt_version, created_at, data) VALUES (?, ?, ?, ?, ?)",
            (sug.sha256, sug.model, PROMPT_VERSION, sug.created_at, json.dumps(data, ensure_ascii=False)),
        )


def _hash_and_record(conn: sqlite3.Connection, root_id: int, root_path: Path, item: InboxFile) -> str:
    """ハッシュが未計算のファイルを計算し、変わっていなければカタログにも保存する。"""
    sha = sha256_file(root_path / item.relpath)
    with conn:
        conn.execute(
            "UPDATE entries SET sha256 = ?, hashed_size = size, hashed_mtime_ns = mtime_ns"
            " WHERE root_id = ? AND relpath = ? AND gone_at IS NULL AND size = ? AND mtime_ns = ?",
            (sha, root_id, item.relpath, item.size, item.mtime_ns),
        )
    item.sha256 = sha
    return sha


def catalog_item(conn: sqlite3.Connection, root_id: int, relpath: str) -> InboxFile | None:
    """カタログからファイル1件を引く（受け皿の外の、既存のファイルにも使う）。"""
    r = conn.execute(
        "SELECT relpath, size, mtime_ns, sha256, hashed_size, hashed_mtime_ns FROM entries"
        " WHERE root_id = ? AND relpath = ? AND gone_at IS NULL AND is_dir = 0",
        (root_id, relpath),
    ).fetchone()
    if r is None:
        return None
    current = r["sha256"] if (r["hashed_size"], r["hashed_mtime_ns"]) == (r["size"], r["mtime_ns"]) else None
    return InboxFile(r["relpath"], r["size"], r["mtime_ns"], current)


def suggest_one(
    conn: sqlite3.Connection,
    root_id: int,
    root_path: Path,
    item: InboxFile,
    config: OrganizeConfig,
    context: Callable[[], SuggestContext],
    *,
    force: bool = False,
) -> Suggestion:
    """1ファイルの提案を返す。保存済みならそれを、無ければ作って保存する（例外にせず error に入れる）。

    Args:
        context: 提案の材料を返す関数。保存済みの提案で済むときは呼ばない（材料づくりを省くため）。
    """
    try:
        sha = item.sha256 or _hash_and_record(conn, root_id, root_path, item)
    except OSError as e:
        return Suggestion(item.relpath, "", config.model, error=f"読めない: {e}")
    # 主のモデルが応答しないあいだは、手元のモデルで代わりに作った提案も使い回す
    active, _note = active_config(config)
    cached = None if force else load_cached(conn, sha, config.model, active.model)
    if cached is not None:
        cached.relpath = item.relpath
        return cached
    try:
        with purpose("suggest"):
            sug, _used, note = with_fallback(config, lambda c: suggest_file(root_path, item, sha, context(), c))
    except OllamaError as e:
        return Suggestion(item.relpath, sha, config.model, error=str(e))
    if note:
        sug.note = (sug.note + "。" if sug.note else "") + note
    save(conn, sug)
    return sug


def run_suggestions(
    conn: sqlite3.Connection,
    root_id: int,
    root_path: Path,
    config: OrganizeConfig,
    excluded: Iterable[str],
    *,
    root_name: str = "",
    decisions: DecisionLog | None = None,
    tag_counts: Counter[str] | None = None,
    only: Iterable[str] | None = None,
    force: bool = False,
    on_start: Callable[[int], None] | None = None,
    on_done: Callable[[Suggestion], None] | None = None,
    inbox_dirs: Iterable[str] = (),
    cards: dict[str, dict[str, str]] | None = None,
) -> list[Suggestion]:
    """受け皿のファイルについて、まとめて提案を作る（保存済みのものは使い回す）。

    Args:
        conn: カタログへの接続。
        root_id: ルートの ID。
        root_path: ルートの絶対パス。
        config: 整理の提案の設定。
        excluded: 対象と移動先から外すフォルダ。
        root_name: ルート名（過去の例を探すのに使う）。
        decisions: 判断のログ（似た過去の例を指示文に添える）。
        tag_counts: 既存のタグと使われている件数。
        only: この相対パスのファイルだけを対象にする（None なら受け皿のすべて）。
        force: 保存済みの提案があっても作り直す。
        on_start: 対象の件数を渡して、始める前に呼ぶ。
        on_done: 1件終わるたびに呼ぶ。
    """
    excluded = list(excluded)
    inbox_dirs = list(inbox_dirs)
    _inbox, files = find_inbox(conn, root_id, config.inbox_patterns, excluded, inbox_dirs)
    if only is not None:
        wanted = set(only)
        files = [f for f in files if f.relpath in wanted]
    if on_start is not None:
        on_start(len(files))
    ctx: SuggestContext | None = None

    def context() -> SuggestContext:
        nonlocal ctx
        if ctx is None:
            check_ollama(config)
            ctx = build_context(
                conn, root_id, root_name, config, excluded, decisions=decisions, tag_counts=tag_counts, inbox_dirs=inbox_dirs, cards=cards
            )
        return ctx

    out: list[Suggestion] = []
    for item in files:
        try:
            sug = suggest_one(conn, root_id, root_path, item, config, context, force=force)
        except OllamaError as e:  # ollama に接続できない・モデルが無い（材料づくりの時点で分かる）
            sug = Suggestion(item.relpath, item.sha256 or "", config.model, error=str(e))
        out.append(sug)
        if on_done is not None:
            on_done(sug)
    return out


def cached_suggestions(conn: sqlite3.Connection, files: Sequence[InboxFile], model: str, also: str = "") -> dict[str, Suggestion]:
    """受け皿のファイルについて、保存済みの提案だけを返す（相対パス → 提案）。画面の表示用。

    Args:
        also: model の提案が無いファイルは、このモデル（代わりに使う手元のモデル）の提案を返す。
    """
    out: dict[str, Suggestion] = {}
    for f in files:
        if f.sha256 is None:
            continue
        sug = load_cached(conn, f.sha256, model, also)
        if sug is not None:
            sug.relpath = f.relpath
            out[f.relpath] = sug
    return out
