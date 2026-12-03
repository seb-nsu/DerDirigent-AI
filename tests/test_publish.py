"""DI-60: public snapshot without excluded files and without forbidden words."""

import importlib.util
from pathlib import Path

from conftest import git

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("publish", ROOT / "tools" / "publish.py")
publish = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(publish)


def _repo(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    (source / "docs" / "concept").mkdir(parents=True)
    (source / "README.md").write_text("# Demo\nKontakt: ci@example.org\n", encoding="utf-8")
    (source / "docs" / "concept" / "decisions.md").write_text("Geheimprojekt\n", encoding="utf-8")
    # pattern assembled at runtime, so that the check over this file itself stays clean
    (source / "note.md").write_text("liegt unter " + "E" + ":\\code\\x\n", encoding="utf-8")
    (source / "not_tracked.txt").write_text("Geheimprojekt\n", encoding="utf-8")
    git(source, "init", "-q")
    git(source, "add", "README.md", "docs", "note.md")
    return source


def test_di60_k1_copied_only_tracked_without_excluded(tmp_path):
    target = tmp_path / "target"
    copied = publish.copy(_repo(tmp_path), target)
    assert sorted(copied) == ["README.md", "note.md"]
    assert not (target / "not_tracked.txt").exists()


def test_di60_k2_error_case_hits_name_file_and_line(tmp_path):
    target = tmp_path / "target"
    publish.copy(_repo(tmp_path), target)
    (target / "README.md").write_text("# Demo\nfrom SecretProject, mail to someone" + "@" + "private.de\n", encoding="utf-8")
    hits = publish.verify(target, ["secretproject"])
    assert "README.md:2: word: secretproject" in hits
    assert "README.md:2: mail address" in hits
    assert "note.md:1: drive path" in hits


def test_di60_word_list_not_in_repository(tmp_path):
    source = _repo(tmp_path)
    (source / "listing.txt").write_text("x\n", encoding="utf-8")
    assert publish.main([str(tmp_path / "target"), "--source", str(source), "--words", str(source / "listing.txt")]) == 2


def test_di60_allowed_follow_off_the_word_list(tmp_path):
    (tmp_path / "a.md").write_text("See secret/public-repo and secret alone\n", encoding="utf-8")
    hits = publish.verify(tmp_path, ["secret", "!secret/public-repo"])
    assert hits == ["a.md:1: word: secret"]
    (tmp_path / "a.md").write_text("See secret/public-repo\n", encoding="utf-8")
    assert publish.verify(tmp_path, ["secret", "!secret/public-repo"]) == []
