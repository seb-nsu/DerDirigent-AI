# Releasing a version

The tag starts the build. Tagging and publishing are done by the maintainer; the workflow only
creates a draft (`.github/workflows/release.yml`, DI-88).

1. In a pull request, rename `## [Unreleased]` in `CHANGELOG.md` to `## [1.2.0] – YYYY-MM-DD` and put an
   empty `## [Unreleased]` above it. The version in `pyproject.toml` and `dirigent/__init__.py` has
   already risen with the first changed shipped file (`python tools/version_check.py` compares them).
2. Merge it to `main` when the CI is green, then check and tag that commit:

   ```bash
   git switch main && git pull --ff-only
   python tools/version_check.py --tag v1.2.0
   git tag -a v1.2.0 -m "v1.2.0" && git push origin v1.2.0
   ```

3. The workflow checks that the tag matches the version, that the changelog has a dated section and that the
   commit is on `main`. It runs the tests, builds the wheel, starts it from an empty environment and
   creates a draft with the wheel, `SHA256SUMS` and the changelog section as notes.
4. Read the draft under Releases on GitHub and publish it there. Until then only people with write access see it.

If the build fails, nothing was published. Correct the cause on `main`; when no draft was published
yet, the tag may be deleted and set again. A published version is never changed; it gets a successor.

The package is not uploaded to PyPI. A tag set on a commit from before this workflow starts no build.
Every tag `v1.2.3` also becomes the reference of the version check in the CI: from then on several
pull requests can share the next version.
