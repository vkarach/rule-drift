from pathlib import Path

import pytest

from ruledrift.config import load
from ruledrift.source import discover


def make(root: Path, *files: str) -> None:
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 1\n", encoding="utf-8")


def found(root: Path, config: str = "") -> list[str]:
    if config:
        (root / "ruledrift.toml").write_text(config, encoding="utf-8")
    cfg = load(root)
    return [rel for rel, _ in discover(root, cfg.include, cfg.exclude)]


def test_order_is_the_same_on_every_platform(tmp_path):
    make(tmp_path, "b.py", "B2.py", "a/z.py", "a.py")
    assert found(tmp_path) == ["B2.py", "a.py", "a/z.py", "b.py"]


def test_only_supported_languages_are_scanned(tmp_path):
    make(tmp_path, "app.py", "web.js", "notes.md", "data.json")
    assert found(tmp_path) == ["app.py", "web.js"]


def test_dependency_and_build_folders_are_skipped(tmp_path):
    make(tmp_path, "app.py", "node_modules/x.js", "build/y.py", "pkg/dist/z.py", ".ruledrift_cache/c.py")
    assert found(tmp_path) == ["app.py"]


def test_virtual_environment_with_any_name_is_skipped(tmp_path):
    make(tmp_path, "app.py", "env311/pyvenv.cfg", "env311/lib/site.py")
    assert found(tmp_path) == ["app.py"]


def test_exclude_patterns_follow_gitignore_rules(tmp_path):
    make(tmp_path, "app.py", "web.min.js", "tests/test_app.py", "src/a/b/gen_api.py", "src/a/real.py")
    config = 'exclude = ["tests/", "*.min.js", "src/**/gen_*.py"]\n'
    assert found(tmp_path, config) == ["app.py", "src/a/real.py"]


def test_user_exclude_keeps_the_defaults(tmp_path):
    make(tmp_path, "app.py", "tests/test_app.py", "node_modules/x.js")
    assert found(tmp_path, 'exclude = ["tests/"]\n') == ["app.py"]


def test_include_limits_the_scan(tmp_path):
    make(tmp_path, "app.py", "src/rules.py", "src/web.js")
    assert found(tmp_path, 'include = ["src/"]\n') == ["src/rules.py", "src/web.js"]


def test_single_file_is_scanned_under_its_name(tmp_path):
    make(tmp_path, "pkg/app.py")
    assert [rel for rel, _ in discover(tmp_path / "pkg" / "app.py", (), ())] == ["app.py"]


def test_unsupported_single_file_is_rejected(tmp_path):
    make(tmp_path, "notes.md")
    with pytest.raises(ValueError, match="notes.md"):
        discover(tmp_path / "notes.md", (), ())
