from pathlib import Path

import pytest

from ruledrift.cli import main

PATCH_B = Path(__file__).parent.parent / "examples" / "patch_b"


def _check(project: Path, out: Path, *extra: str) -> int:
    return main(["check", str(project), "--out", str(out), *extra])


@pytest.mark.parametrize("value", ["medium", "CRITICAL"])
def test_unknown_fail_on_is_tool_error(tmp_path, capsys, value):
    config = tmp_path / "ruledrift.toml"
    config.write_text(f'fail_on = "{value}"\n', encoding="utf-8")
    assert _check(PATCH_B, tmp_path / "out", "--config", str(config)) == 2
    assert "fail_on" in capsys.readouterr().err


def test_missing_explicit_config_is_tool_error(tmp_path, capsys):
    assert _check(PATCH_B, tmp_path / "out", "--config", str(tmp_path / "nope.toml")) == 2
    assert "nope.toml" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("line", "key"),
    [
        ('exclude = "tests/"', "exclude"),
        ("include = [1]", "include"),
        ('ignore = "abc"', "ignore"),
        ("min_terms = 0", "min_terms"),
        ('min_terms = "two"', "min_terms"),
        ("min_terms = true", "min_terms"),
        ('excludes = ["tests/"]', "excludes"),
    ],
)
def test_invalid_setting_is_tool_error(tmp_path, capsys, line, key):
    config = tmp_path / "ruledrift.toml"
    config.write_text(line + "\n", encoding="utf-8")
    assert _check(PATCH_B, tmp_path / "out", "--config", str(config)) == 2
    assert key in capsys.readouterr().err


def test_config_next_to_a_single_file_is_used(tmp_path):
    (tmp_path / "ruledrift.toml").write_text('fail_on = "LOW"\n', encoding="utf-8")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    assert _check(tmp_path / "app.py", tmp_path / "out") == 1


def test_project_config_is_used_without_the_flag(tmp_path):
    (tmp_path / "ruledrift.toml").write_text('fail_on = "LOW"\n', encoding="utf-8")
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    assert _check(tmp_path, tmp_path / "out") == 1
