import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from ruledrift.cli import main

PATCH_B = Path(__file__).parent / "fixtures" / "patch_b_js" / "dispatch.js"
RULE = "const canDispatch = order => order.ready && !order.hold;\n"


def check(source: Path, output: Path, *options: str) -> tuple[int, bytes]:
    code = main(["check", str(source), "--out", str(output), *options])
    return code, (output / "report.json").read_bytes()


def test_shared_definition_and_three_copies_have_different_risks(tmp_path):
    shared = tmp_path / "dispatch.js"
    shared.write_text(
        RULE + "const checks = {portal: canDispatch, api: canDispatch, batch: canDispatch};\n",
        encoding="utf-8",
    )

    shared_code, shared_json = check(shared, tmp_path / "shared", "--no-cache")
    copied_code, copied_json = check(PATCH_B, tmp_path / "copied", "--no-cache")
    shared_report = json.loads(shared_json)
    copied_report = json.loads(copied_json)

    assert (shared_code, shared_report["risk"], shared_report["findings"]) == (0, "LOW", [])
    [finding] = copied_report["findings"]
    assert (copied_code, copied_report["risk"], finding["edits_required"]) == (1, "MEDIUM", 3)


def test_drift_reports_missing_label_in_one_of_three_copies(tmp_path):
    source = tmp_path / "dispatch.js"
    source.write_text("""const checks = {
    portal: o => o.ready && !o.hold && o.label,
    api: o => o.ready && !o.hold && o.label,
    batch: o => o.ready && !o.hold,
};
""", encoding="utf-8")

    code, result = check(source, tmp_path / "out", "--no-cache")
    [finding] = json.loads(result)["findings"]

    assert (code, finding["rule"], finding["risk"]) == (1, "RD002", "HIGH")
    assert any("missing term" in line and "label" in line and "2 of 3" in line for line in finding["difference"])
    assert [fragment["symbol"] for fragment in finding["locations"]] == ["portal", "api", "batch"]


@pytest.mark.parametrize(("first", "second", "risk"), [
    ("a.ready && !a.hold", "!b.hold && b.ready", "MEDIUM"),
    ("a.ready && !a.hold", "b.ready && b.hold", "LOW"),
    ("a && a.active", "b && b.active", "LOW"),
    ("a != null && a.active", "null != b && b.active", "LOW"),
    ("a !== null && a.active", "null !== b && b.active", "MEDIUM"),
])
def test_renaming_order_negation_and_existence_checks(tmp_path, first, second, risk):
    source = tmp_path / "rules.js"
    source.write_text(f"const first = a => {first};\nconst second = b => {second};\n", encoding="utf-8")

    code, result = check(source, tmp_path / "out", "--no-cache")
    report = json.loads(result)

    assert report["risk"] == risk
    if risk == "MEDIUM":
        [finding] = report["findings"]
        assert (code, finding["rule"]) == (1, "RD001")
    else:
        assert (code, report["findings"]) == (0, [])


@pytest.mark.parametrize("existing_files", [1, 2])
def test_base_reports_an_untracked_javascript_copy_and_names_the_existing_rule(tmp_path, capsys, existing_files):
    for index in range(existing_files):
        (tmp_path / f"old_{index}.js").write_text(RULE, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "--", "*.js"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "-c", "user.name=RuleDrift tests", "-c", "user.email=ruledrift@example.test",
         "commit", "-qm", "Add existing JavaScript rules"],
        cwd=tmp_path,
        check=True,
    )
    (tmp_path / "new.js").write_text(RULE, encoding="utf-8")

    code, result = check(tmp_path, tmp_path / "out", "--base", "HEAD", "--format", "agent", "--no-cache")
    [finding] = json.loads(result)["findings"]

    assert (code, finding["rule"], finding["introduced_by_patch"]) == (1, "RD003", True)
    assert "old_0.js:1" in finding["hint"] and "new.js:1" in finding["hint"]
    output = capsys.readouterr().out
    assert output.startswith("RULEDRIFT BLOCKED")
    assert f"  fix: {finding['hint']}" in output


def test_javascript_report_is_reproducible(tmp_path, capsys):
    code, result = check(PATCH_B, tmp_path / "out", "--verify-repro")

    assert code == 1
    assert f"reproducible: report.json sha256 {hashlib.sha256(result).hexdigest()}" in capsys.readouterr().out


def test_javascript_cache_reuses_unchanged_files_and_matches_fresh_report(tmp_path, capsys):
    (tmp_path / "a.js").write_text(RULE, encoding="utf-8")
    changed = tmp_path / "b.js"
    changed.write_text(RULE, encoding="utf-8")
    out = tmp_path / "out"

    first = check(tmp_path, out)
    capsys.readouterr()
    assert check(tmp_path, out, "-v") == first
    assert "cache: 2 files reused, 0 parsed" in capsys.readouterr().err

    changed.write_text(RULE.replace("!order.hold", "!order.hold && order.label"), encoding="utf-8")
    cached = check(tmp_path, out, "-v")
    assert "cache: 1 files reused, 1 parsed" in capsys.readouterr().err
    assert check(tmp_path, out, "--no-cache") == cached


def test_javascript_finding_can_be_ignored_by_id(tmp_path):
    source = tmp_path / "dispatch.js"
    source.write_bytes(PATCH_B.read_bytes())
    _, result = check(source, tmp_path / "out", "--no-cache")
    [finding] = json.loads(result)["findings"]
    config = tmp_path / "ruledrift.toml"
    config.write_text(f'ignore = ["{finding["id"]}"]\n', encoding="utf-8")

    code, result = check(source, tmp_path / "out", "--config", str(config), "--no-cache")
    [ignored] = json.loads(result)["findings"]

    assert (code, ignored["id"], ignored["ignored"]) == (0, finding["id"], True)
