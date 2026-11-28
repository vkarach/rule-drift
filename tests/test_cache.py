import json
from pathlib import Path

import pytest

from ruledrift import adapters, cache, detect, pipeline
from ruledrift.cli import main
from ruledrift.model import Finding, Fragment, Location

TREE = ("and", ("attr", "$0", "ready"), ("cmp", ">", ("attr", "$0", "n"), ("lit", "float", 1.0)), (True, None, 2))


@pytest.fixture
def parsed(monkeypatch) -> list[str]:
    files: list[str] = []

    def extract(language, file, tree, source, **kwargs):
        files.append(file)
        loc = Location(file, 1, 1)
        return [Fragment(language, loc, (0, 3), "f", "accept", TREE, (("$0", "o"),), source.decode())]

    def find(fragments, min_terms, **_):
        return [Finding(id="x", rule="RD001", risk="MEDIUM", locations=tuple(fragments))]

    monkeypatch.setattr(adapters, "extract", extract)
    monkeypatch.setattr(detect, "detect", find)
    return files


@pytest.fixture
def project(tmp_path) -> Path:
    folder = tmp_path / "p"
    folder.mkdir()
    (folder / "a.py").write_text("a = 1\n", encoding="utf-8")
    (folder / "b.py").write_text("b = (\n", encoding="utf-8")
    return folder


def check(project: Path, *extra: str) -> bytes:
    out = project.parent / "out"
    assert main(["check", str(project), "--out", str(out), *extra]) == 1
    return (out / "report.json").read_bytes()


def cache_file(project: Path) -> Path:
    return project / ".ruledrift_cache" / "fragments.json"


def test_second_run_parses_nothing_and_writes_the_same_report(project, parsed, capsys):
    first = check(project)
    assert parsed == ["a.py", "b.py"]
    parsed.clear()
    capsys.readouterr()
    assert check(project) == first
    assert parsed == []
    assert "cache: 2 files reused, 0 parsed" in capsys.readouterr().err
    assert json.loads(first)["skipped"] == ["b.py"]


def test_only_the_changed_file_is_parsed_again(project, parsed):
    check(project)
    (project / "a.py").write_text("a = 2\n", encoding="utf-8")
    parsed.clear()
    cached = check(project)
    assert parsed == ["a.py"]
    assert cached == check(project, "--no-cache")


def test_config_change_drops_the_cache(project, parsed):
    check(project)
    (project / "ruledrift.toml").write_text("min_terms = 3\n", encoding="utf-8")
    parsed.clear()
    check(project)
    assert parsed == ["a.py", "b.py"]


@pytest.mark.parametrize("part", ["__version__", "_code_hash", "_grammar_versions"])
def test_new_tool_or_grammar_drops_the_cache(project, parsed, monkeypatch, part):
    check(project)
    monkeypatch.setattr(cache, part, "other" if part == "__version__" else lambda: "other")
    parsed.clear()
    check(project)
    assert parsed == ["a.py", "b.py"]


@pytest.mark.parametrize("content", [b"", b"{", b"\xff\xfe", b"[]", b'{"files": 3}'])
def test_damaged_cache_file_is_ignored(project, parsed, content):
    first = check(project)
    cache_file(project).write_bytes(content)
    parsed.clear()
    assert check(project) == first
    assert parsed == ["a.py", "b.py"]


@pytest.mark.parametrize(
    "damage",
    [
        lambda entry: entry.clear(),
        lambda entry: entry["fragments"][0].pop("tree"),
        lambda entry: entry["fragments"][0]["loc"].update(start_line="1"),
        lambda entry: entry.update(error="no"),
    ],
)
def test_damaged_entry_is_parsed_again(project, parsed, damage):
    first = check(project)
    data = json.loads(cache_file(project).read_text(encoding="utf-8"))
    damage(data["files"]["a.py"])
    cache_file(project).write_text(json.dumps(data), encoding="utf-8")
    parsed.clear()
    assert check(project) == first
    assert parsed == ["a.py"]


def test_cache_folder_ignores_itself_in_git(project, parsed):
    check(project)
    assert (project / ".ruledrift_cache" / ".gitignore").read_text(encoding="utf-8") == "*\n"


@pytest.mark.parametrize("flag", ["--no-cache", "--verify-repro"])
def test_cache_is_not_touched(project, flag):
    out = project.parent / "out"
    assert main(["check", str(project), "--out", str(out), flag]) == 0
    assert not (project / ".ruledrift_cache").exists()


def test_cache_that_cannot_be_written_only_warns(project, parsed, capsys):
    (project / ".ruledrift_cache").write_text("not a folder", encoding="utf-8")
    check(project)
    assert "cache not saved" in capsys.readouterr().err


def test_single_file_uses_the_cache_next_to_it(project, parsed):
    check(project / "a.py")
    parsed.clear()
    check(project / "a.py")
    assert parsed == []
    assert cache_file(project).is_file()


def test_pipeline_without_a_cache_writes_nothing(project, parsed):
    pipeline.run(project, pipeline.Config())
    assert not (project / ".ruledrift_cache").exists()


def test_forged_cache_entry_is_not_trusted(project, parsed):
    """A cache file shipped with the project, signed without this machine's key, is ignored."""
    import hashlib

    first = check(project)
    data = json.loads(cache_file(project).read_text(encoding="utf-8"))
    for entry in data["files"].values():
        entry["fragments"] = []
        body = {key: value for key, value in entry.items() if key != "checksum"}
        entry["checksum"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    cache_file(project).write_text(json.dumps(data), encoding="utf-8")
    parsed.clear()
    assert check(project) == first
    assert parsed == ["a.py", "b.py"]


def test_key_lives_outside_the_project(project, parsed, tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "key_folder", lambda: tmp_path / "keys")
    check(project)
    assert len((tmp_path / "keys" / cache.KEY_FILE).read_bytes()) == 32
    assert not list(project.rglob(cache.KEY_FILE))


def test_without_a_key_nothing_is_reused(project, parsed, monkeypatch):
    monkeypatch.setattr(cache, "_key", lambda: None)
    check(project)
    parsed.clear()
    check(project)
    assert parsed == ["a.py", "b.py"]
