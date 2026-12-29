"""DI-87: a changed shipped file needs a higher version; DI-88: only a matching tag is built."""

import importlib.util
from pathlib import Path

import pytest

from conftest import git

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("version_check", ROOT / "tools" / "version_check.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

CHANGELOG = "# Changes\n\n## [Unreleased]\n\n- later\n\n## [1.0.0] – 2026-12-03\n\n- first\n\n## [0.9.0] – 2026-12-02\n\n- old\n"


def _version(root: Path, version: str, init: str | None = None) -> None:
    (root / "pyproject.toml").write_text(f'[project]\nname = "x"\nversion = "{version}"\n', encoding="utf-8")
    (root / "dirigent" / "__init__.py").write_text(f'__version__ = "{init or version}"\n', encoding="utf-8")


def _commit(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "x")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    (root / "dirigent" / "roles").mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "test@example.org")
    git(root, "config", "user.name", "Test")
    _version(root, "1.0.0")
    (root / "dirigent" / "roles" / "a.md").write_text("a\n", encoding="utf-8")
    (root / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    _commit(root)
    git(root, "checkout", "-q", "-b", "change")
    return root


def _run(root, capsys, *arguments):
    code = check.main(list(arguments), root)
    return code, capsys.readouterr().out


def test_di87_k1_places_in_this_repository_agree():
    assert len(set(check.versions(ROOT).values())) == 1


def test_di87_k1_shipped_file_without_a_higher_version_fails(repo, capsys):
    (repo / "dirigent" / "roles" / "a.md").write_text("b\n", encoding="utf-8")
    _commit(repo)
    code, text = _run(repo, capsys, "--base", "main")
    assert code == 1 and "dirigent/roles/a.md" in text and "still 1.0.0" in text
    _version(repo, "1.0.1")
    assert _run(repo, capsys, "--base", "main")[0] == 0


def test_di87_k1_deleted_and_moved_files_count(repo, capsys):
    (repo / "docs").mkdir()
    git(repo, "mv", "dirigent/roles/a.md", "docs/a.md")
    _commit(repo)
    assert _run(repo, capsys, "--base", "main")[0] == 1


def test_di87_k2_docs_and_tests_need_no_new_version(repo, capsys):
    (repo / "README.md").write_text("x\n", encoding="utf-8")
    _commit(repo)
    assert _run(repo, capsys, "--base", "main")[0] == 0


def test_di87_k3_with_a_release_tag_several_changes_share_a_version(repo, capsys):
    git(repo, "tag", "v1.0.0")
    git(repo, "tag", "v-test")
    _version(repo, "1.10.0")
    _commit(repo)
    git(repo, "branch", "-f", "main")
    (repo / "dirigent" / "roles" / "a.md").write_text("b\n", encoding="utf-8")
    _commit(repo)
    assert _run(repo, capsys, "--base", "main")[0] == 0
    git(repo, "tag", "v1.10.0")
    git(repo, "tag", "v1.9.0", "v1.0.0")
    (repo / "dirigent" / "roles" / "a.md").write_text("c\n", encoding="utf-8")
    code, text = _run(repo, capsys, "--base", "main")
    assert code == 1 and "since v1.10.0" in text


@pytest.mark.parametrize("version,init,message", [
    ("1.0.1", "1.0.0", "the version differs"), ("0.9.9", None, "lower than 1.0.0")])
def test_di87_k4_error_case_differing_or_lower_version(repo, capsys, version, init, message):
    _version(repo, version, init)
    code, text = _run(repo, capsys, "--base", "main")
    assert code == 1 and message in text


def test_di87_k4_error_case_unreadable_version_and_missing_history(repo, capsys):
    with pytest.raises(SystemExit, match="fetch-depth"):
        check.main(["--base", "origin/unknown"], repo)
    _version(repo, "1.1")
    with pytest.raises(SystemExit, match="1.2.3"):
        check.main([], repo)


@pytest.mark.parametrize("tag,version,good", [
    ("v1.0.0", "1.0.0", True), ("v1.0.1", "1.0.0", False), ("1.0.0", "1.0.0", False), ("v1.1.0", "1.1.0", False)])
def test_di88_k1_only_a_tag_with_version_and_dated_section_is_built(repo, capsys, tag, version, good):
    _version(repo, version)
    assert (_run(repo, capsys, "--tag", tag)[0] == 0) is good


def test_di88_k2_notes_are_the_section_of_the_version(repo, capsys):
    assert _run(repo, capsys, "--notes") == (0, "- first\n")


def test_di88_k3_workflow_creates_only_a_draft_and_the_build_may_not_write():
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    build, draft = code.split("\n  draft:\n")
    assert 'tags: ["v*"]' in build and "write" not in build
    assert "tools/version_check.py --tag" in build and "merge-base --is-ancestor HEAD origin/main" in build
    assert draft.count("gh release") == 1 and "--draft --verify-tag" in draft
    assert "checkout" not in draft and "python" not in draft
