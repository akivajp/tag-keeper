"""設定ファイルと CLI のテスト。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import write
from tag_keeper.cli import main
from tag_keeper.config import ConfigError, load_config


def test_missing_config_gives_defaults(tmp_path: Path) -> None:
    config = load_config(tmp_path / "none.toml")
    assert config.roots == []
    assert config.safety.mass_missing_ratio == 0.2


def test_load_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = write(
        tmp_path / "c.toml",
        """
[[roots]]
name = "onedrive"
path = "~/CloudSync/OneDrive"
exclude = ["*.partial"]

[hygiene]
allow = ["archive/**"]
device_names = ["zefat", "hermon"]

[safety]
mass_missing_min = 50

[plan]
quarantine_dir = "~/quarantine"
snapper_config = "home"
""",
    )
    config = load_config(cfg)
    assert config.roots[0].path == (tmp_path / "CloudSync" / "OneDrive").resolve()
    assert config.roots[0].exclude == ["*.partial"]
    assert config.hygiene.device_names == ["zefat", "hermon"]
    assert config.safety.mass_missing_min == 50
    assert config.plan.quarantine_dir == (tmp_path / "quarantine").resolve()
    assert config.plan.snapper_config == "home"


def test_duplicate_root_names_are_rejected(tmp_path: Path) -> None:
    cfg = write(tmp_path / "c.toml", '[[roots]]\nname="a"\npath="/x"\n[[roots]]\nname="a"\npath="/y"\n')
    with pytest.raises(ConfigError):
        load_config(cfg)


def test_cli_end_to_end(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "data"
    write(root / "docs" / "a.pdf", b"same")
    write(root / "docs" / "a (1).pdf", b"same")
    write(root / "Thumbs.db")
    cfg = write(tmp_path / "c.toml", f'[[roots]]\nname = "data"\npath = "{root}"\n[hygiene]\ndevice_names = []\n')
    db = tmp_path / "catalog.db"
    log_file = tmp_path / "logs" / "run.log"
    common = ["--config", str(cfg), "--db", str(db), "--log-file", str(log_file)]

    assert main([*common, "scan"]) == 0
    assert main([*common, "hash", "data"]) == 0
    out_json = tmp_path / "report.json"
    assert main([*common, "report", "--json", str(out_json)]) == 0
    assert main([*common, "roots"]) == 0

    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data[0]["files"] == 3
    assert data[0]["duplicates"][0]["paths"] == ["docs/a (1).pdf", "docs/a.pdf"]
    assert "走査を終えました" in log_file.read_text(encoding="utf-8")


def test_cli_report_before_scan_fails(tmp_path: Path) -> None:
    root = tmp_path / "data"
    write(root / "a.txt")
    db = tmp_path / "catalog.db"
    assert main(["--config", str(tmp_path / "none.toml"), "--db", str(db), "report", str(root)]) == 2


def test_cli_unknown_root_fails(tmp_path: Path) -> None:
    assert main(["--config", str(tmp_path / "none.toml"), "--db", str(tmp_path / "c.db"), "scan", "nope"]) == 2


def test_help_works(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as e:
        main(["--help"])
    assert e.value.code == 0
    assert "scan" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("body", "word"),
    [
        # 綴りの違うキー: 黙って無視すると、外部へ送らない設定が効かないまま動く
        ('[[roots]]\nname = "work"\npath = "/x"\nallow-cloud = false\n', "allow_cloud"),
        # 文字列の "false" は、真偽値に直すと真になる
        ('[[roots]]\nname = "work"\npath = "/x"\nallow_cloud = "false"\n', "allow_cloud"),
        # 文字列を1つだけ書いた exclude は、1文字ずつのパターン（"*" を含む）になり、全部が除外される
        ('[[roots]]\nname = "a"\npath = "/x"\nexclude = "*.partial"\n', "exclude"),
        ('[organise]\nmodel = "x"\n', "organize"),
        ('[organize]\nmodle = "x"\n', "model"),
        ('[scan]\nauto_refresh = "abc"\n', "auto_refresh"),
        ('[extract]\nenabled = 1\n', "enabled"),
        ('[organize]\nthink = "maybe"\n', "think"),
        ('[roots\nname = "a"\n', "TOML"),
    ],
)
def test_unknown_keys_and_wrong_types_are_rejected(tmp_path: Path, body: str, word: str) -> None:
    cfg = write(tmp_path / "c.toml", body)
    with pytest.raises(ConfigError) as e:
        load_config(cfg)
    assert word in str(e.value)
    # CLI では、トレースバックではなくメッセージと終了コード 2 になる
    assert main(["--config", str(cfg), "--db", str(tmp_path / "c.db"), "roots"]) == 2


def test_think_accepts_toml_booleans_and_every_documented_key_loads(tmp_path: Path) -> None:
    """README の設定例に載せているキーは、すべて知っているキーとして読める（真偽値で書いた think も効く）。"""
    import re

    readme = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```toml\n(.*?)```", readme, flags=re.DOTALL)
    assert len(blocks) >= 3
    for i, block in enumerate(blocks):
        load_config(write(tmp_path / f"readme{i}.toml", block))
    cfg = write(tmp_path / "c.toml", "[organize]\nthink = true\nlocal_think = false\ntimeout = 60\n")
    oc = load_config(cfg).organize
    assert (oc.think, oc.local_think, oc.timeout) == ("true", "false", 60.0)


def test_bad_input_gives_a_message_not_a_traceback(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    base = ["--config", str(tmp_path / "none.toml"), "--db", str(tmp_path / "c.db")]
    # 無いファイルの読み込み、snapper の設定が無いときの保護は、終了コード 2
    assert main([*base, "import", str(tmp_path / "missing.jsonl")]) == 2
    assert main([*base, "snapwatch", "--protect", "12"]) == 2
    # 明示した設定ファイルが無いことは、知らせる
    assert "設定ファイルがありません" in capsys.readouterr().err


@pytest.mark.parametrize(
    "body",
    [
        '[[roots]]\nname = "d"\npath = ""',
        '[[roots]]\nname = " "\npath = "/tmp"',
        '[[roots]]\nname = "d"\npath = "$NO_SUCH_VAR_TK/x"',
        '[plan]\nquarantine_dir = ""',
        '[tags]\ndir = "${NO_SUCH_VAR_TK}/tags"',
        '[hygiene]\ndisabled = ["os-junks"]',
    ],
)
def test_config_rejects_values_that_would_point_elsewhere(tmp_path: Path, body: str) -> None:
    """空や綴りの違う値を、黙って別の場所・無効な指定として受け入れない。"""
    p = tmp_path / "c.toml"
    p.write_text(body, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(p)


def test_cli_root_path_maintenance_commands_and_undo(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from tag_keeper.catalog import connect

    root = tmp_path / "r"
    (root / "Thumbs[1]").mkdir(parents=True)
    (root / "Thumbs[1]" / "Thumbs.db").write_text("x")
    (root / "keep.txt").write_text("keep")
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'[[roots]]\nname = "data"\npath = "{root}"\n[plan]\nquarantine_dir = "{tmp_path / "q"}"\n', encoding="utf-8")
    db = tmp_path / "data" / "catalog.db"
    base = ["--config", str(cfg), "--db", str(db)]
    # 設定済みのルートのフォルダを渡しても、別のルートとして登録しない
    assert main([*base, "scan", str(root)]) == 0
    assert [r["name"] for r in connect(db).execute("SELECT name FROM roots")] == ["data"]
    # 角括弧の付いた名前も、そのまま表に出る
    assert main([*base, "plan", "data"]) == 0
    capsys.readouterr()
    assert main([*base, "plans"]) == 0
    assert "未実行" in capsys.readouterr().out
    plan_id_file = str(next((tmp_path / "data" / "plans").glob("*.toml")))
    main([*base, "apply", plan_id_file, "--yes"])
    assert "Thumbs[1]" in capsys.readouterr().out
    # タグの改名（既にある名前へは --yes が要る）と削除（--yes が無ければ示すだけ）
    main([*base, "tag", "data", "keep.txt", "--add", "甲", "--add", "乙"])
    assert main([*base, "tag-rename", "甲", "乙"]) == 1
    assert main([*base, "tag-rename", "甲", "乙", "--yes"]) == 0
    assert main([*base, "tag-delete", "乙"]) == 0
    (root / "keep.txt").unlink()
    assert main([*base, "tag", "data", "keep.txt", "--remove", "乙"]) == 0
    assert main([*base, "tag-delete", "乙", "--yes"]) == 1  # もう無い


def test_serve_reports_a_port_in_use(tmp_path: Path) -> None:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert main(["--db", str(tmp_path / "c.db"), "serve", "--port", str(port)]) == 2


def test_export_with_unicode_line_separators_can_be_imported(tmp_path: Path) -> None:
    """U+2028 などを含むファイル名・理由があっても、書き出したものを読み込み直せる。"""
    from tag_keeper.tags import TagStore

    cfg = write(tmp_path / "c.toml", f'[tags]\ndir = "{tmp_path / "tags"}"\n')
    TagStore(tmp_path / "tags").add("data", ["a\u2028b\u0085c.pdf"], "請求書")
    out = tmp_path / "out.jsonl"
    base = ["--config", str(cfg), "--db", str(tmp_path / "c.db")]
    assert main([*base, "export", "-o", str(out)]) == 0
    new = write(tmp_path / "new.toml", f'[tags]\ndir = "{tmp_path / "tags2"}"\n')
    assert main(["--config", str(new), "--db", str(tmp_path / "c.db"), "import", str(out)]) == 0
    assert TagStore(tmp_path / "tags2").items_with("請求書") == [("data", "a\u2028b\u0085c.pdf")]
    # JSON としては読めるが、イベントでない行
    write(out, "[1]\n")
    assert main(["--config", str(new), "--db", str(tmp_path / "c.db"), "import", str(out)]) == 2


def test_unusable_catalog_is_reported_without_a_traceback(tmp_path: Path) -> None:
    import sqlite3

    root = tmp_path / "root"
    write(root / "a.txt")
    cfg = write(tmp_path / "c.toml", f'[[roots]]\nname = "data"\npath = "{root}"\n')
    # 新しい版の tag-keeper が作ったカタログ
    newer = tmp_path / "newer.db"
    with sqlite3.connect(newer) as c:
        c.execute("PRAGMA user_version = 99")
    assert main(["--config", str(cfg), "--db", str(newer), "roots"]) == 2
    # 壊れたカタログ
    broken = write(tmp_path / "broken.db", b"not a database" * 100)
    assert main(["--config", str(cfg), "--db", str(broken), "roots"]) == 2
