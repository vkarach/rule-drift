from ruledrift.cli import main


def test_folder_without_sources_is_not_a_pass(tmp_path, capsys):
    (tmp_path / "notes.txt").write_text("hi", encoding="utf-8")
    assert main(["check", str(tmp_path), "--out", str(tmp_path / "out")]) == 2
    assert "no Python or JavaScript files found" in capsys.readouterr().err
