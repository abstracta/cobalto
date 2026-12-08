# Changelog entries waiting for a release

A pull request that changes the CLI, the suite language, the COBOL core, the built-in profiles or the files the CLI writes adds its changelog entry here, as a file of its own, instead of editing [CHANGELOG.md](../CHANGELOG.md). Two pull requests that both add a line at the end of the same section of one file conflict with each other; two files do not.

- Name the file after the branch, without its type: `52-non-ascii-reports.md` for `fix/52-non-ascii-reports`.
- Write it as it will read in `CHANGELOG.md`: one entry that starts with `- ` and says what a user sees, the behavior before, the behavior now and the issue it closes. A change with several entries puts each on a line of its own.

At a release, a maintainer runs `python3 .github/scripts/release.py changelog`, which moves every entry to the end of the `Unreleased` section of `CHANGELOG.md`, in the order of the file names, and deletes the files. The release workflow refuses a tag while an entry is still here.

Until then, the changes since the last release are the `Unreleased` section of `CHANGELOG.md` plus the files of this folder.
