"""A patch must not be able to turn its own gate green."""
import hashlib
import json
import subprocess

import pytest

from ruledrift.cli import main

COPY = "def portal(o):\n    return o.ready and not o.hold\n\n\ndef api(o):\n    return o.ready and not o.hold\n"


def _git(folder, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=folder, check=True, capture_output=True)


def test_forged_cache_is_not_trusted(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "home-cache"))
    project = tmp_path / "p"
    project.mkdir()
    (project / "a.py").write_text(COPY, encoding="utf-8")
    assert main(["check", str(project), "--out", str(tmp_path / "o")]) == 1
    cache = project / ".ruledrift_cache" / "fragments.json"
    data = json.loads(cache.read_text(encoding="utf-8"))
    for entry in data["files"].values():  # what an attacker can do: drop fragments, recompute a plain sha256
        entry["fragments"] = []
        body = {key: value for key, value in entry.items() if key != "checksum"}
        entry["checksum"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    cache.write_text(json.dumps(data), encoding="utf-8")
    assert main(["check", str(project), "--out", str(tmp_path / "o")]) == 1


@pytest.mark.parametrize("setting", ['fail_on = "HIGH"', "min_terms = 99", 'exclude = ["b.py"]'])
def test_patch_cannot_relax_settings_with_base(tmp_path, setting):
    (tmp_path / "a.py").write_text("def portal(o):\n    return o.ready and not o.hold\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")
    (tmp_path / "b.py").write_text("def batch(o):\n    return o.ready and not o.hold\n", encoding="utf-8")
    (tmp_path / "ruledrift.toml").write_text(setting + "\n", encoding="utf-8")
    assert main(["check", str(tmp_path), "--base", "HEAD", "--no-cache", "--out", str(tmp_path / "o")]) == 1


def test_utf16_file_is_not_a_pass(tmp_path):
    (tmp_path / "a.py").write_bytes(COPY.encode("utf-16"))
    assert main(["check", str(tmp_path), "--no-cache", "--out", str(tmp_path / "o")]) == 2
