"""Unit tests for .github/scripts/release.py, the helpers of the release
workflow: the checks on the version and the changelog, the entries of
changelog.d/, the release notes and the absolute links of the README that goes to PyPI.
"""
import importlib.util
import os
import unittest

import support

SCRIPT = os.path.join(support.REPO, ".github", "scripts", "release.py")
_spec = importlib.util.spec_from_file_location("release", SCRIPT)
release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release)

CHANGELOG = """# Changelog

Intro text.

## 0.9.0 - Unreleased

- Something new.

## 0.8.0 - 2027-01-12

First release.

- One thing.
- Another thing.
"""


class ChangelogTest(unittest.TestCase):
    def test_sections_with_their_label_and_body(self):
        sections = release.changelog_sections(CHANGELOG)
        self.assertEqual(list(sections), ["0.9.0", "0.8.0"])
        self.assertEqual(sections["0.9.0"], ("Unreleased", "- Something new."))
        self.assertEqual(sections["0.8.0"][0], "2027-01-12")
        self.assertEqual(sections["0.8.0"][1], "First release.\n\n- One thing.\n- Another thing.")

    def test_two_sections_for_one_version_are_an_error(self):
        with self.assertRaises(release.ReleaseError):
            release.changelog_sections("## 0.8.0 - Unreleased\n\n## 0.8.0 - 2027-01-12\n")

    def test_notes_take_the_tag_or_the_version(self):
        self.assertEqual(release.notes(CHANGELOG, "v0.8.0"), release.notes(CHANGELOG, "0.8.0"))
        self.assertTrue(release.notes(CHANGELOG, "v0.8.0").startswith("First release."))
        with self.assertRaises(release.ReleaseError):
            release.notes(CHANGELOG, "v0.7.0")

    def test_the_changelog_of_the_repository_is_well_formed(self):
        with open(os.path.join(support.REPO, "CHANGELOG.md"), encoding="utf-8") as fh:
            release.check(release.package_version(support.REPO), fh.read())


class CheckTest(unittest.TestCase):
    def test_without_a_tag_only_the_format_is_checked(self):
        release.check("0.7.0", CHANGELOG)

    def test_a_tag_that_matches_a_dated_section_passes(self):
        release.check("0.8.0", CHANGELOG, "v0.8.0")

    def test_a_tag_that_does_not_match_the_version_fails(self):
        with self.assertRaisesRegex(release.ReleaseError, "does not match"):
            release.check("0.8.0", CHANGELOG, "v0.8.1")

    def test_a_version_still_unreleased_cannot_be_published(self):
        with self.assertRaisesRegex(release.ReleaseError, "no date"):
            release.check("0.9.0", CHANGELOG, "v0.9.0")

    def test_a_version_missing_from_the_changelog_cannot_be_published(self):
        with self.assertRaisesRegex(release.ReleaseError, "no section"):
            release.check("0.7.0", CHANGELOG, "v0.7.0")

    def test_a_heading_without_a_date_or_unreleased_is_an_error(self):
        for heading in ("## 0.8.0", "## 0.8.0 - soon", "## 0.8.0 - 12/01/2027"):
            with self.subTest(heading=heading), self.assertRaises(release.ReleaseError):
                release.check("0.8.0", heading + "\n\nText.\n")

    def test_a_changelog_without_sections_is_an_error(self):
        with self.assertRaises(release.ReleaseError):
            release.check("0.8.0", "# Changelog\n\nNothing yet.\n")


class FragmentsTest(support.TempDirTestCase):
    """The entries of changelog.d/, one file for each change."""

    def entry(self, name, text):
        os.makedirs(os.path.join(self.tmp, "changelog.d"), exist_ok=True)
        with open(os.path.join(self.tmp, "changelog.d", name), "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_the_entries_come_in_the_order_of_their_names_without_the_readme(self):
        self.entry("52-reports.md", "- Reports.\n")
        self.entry("README.md", "# About this folder\n")
        self.entry("41-counters.md", "- Counters.\n")
        self.entry("notes.txt", "not an entry\n")
        self.assertEqual(release.fragments(self.tmp), [("41-counters.md", "- Counters.\n"),
                                                       ("52-reports.md", "- Reports.\n")])

    def test_a_repository_without_the_folder_has_no_entries(self):
        self.assertEqual(release.fragments(self.tmp), [])

    def test_the_entries_go_to_the_end_of_the_unreleased_section(self):
        text = release.fold(CHANGELOG, [("a.md", "- First.\n"), ("b.md", "- Second.\n  More of it.\n\n")])
        sections = release.changelog_sections(text)
        self.assertEqual(sections["0.9.0"], ("Unreleased", "- Something new.\n- First.\n- Second.\n  More of it."))
        self.assertEqual(sections["0.8.0"], release.changelog_sections(CHANGELOG)["0.8.0"])
        self.assertIn("  More of it.\n\n## 0.8.0 - 2027-01-12\n", text)
        self.assertTrue(text.startswith("# Changelog\n\nIntro text.\n\n## 0.9.0 - Unreleased\n\n- Something new.\n"))

    def test_the_first_entry_of_an_empty_section_comes_after_a_blank_line(self):
        text = release.fold("# Changelog\n\n## 0.9.0 - Unreleased\n\n## 0.8.0 - 2027-01-12\n\n- One.\n",
                            [("a.md", "- First.\n")])
        self.assertEqual(text, "# Changelog\n\n## 0.9.0 - Unreleased\n\n- First.\n\n"
                               "## 0.8.0 - 2027-01-12\n\n- One.\n")

    def test_an_unreleased_section_at_the_end_of_the_file(self):
        text = release.fold("# Changelog\n\n## 0.9.0 - Unreleased\n\n- One.\n", [("a.md", "- First.\n")])
        self.assertEqual(text, "# Changelog\n\n## 0.9.0 - Unreleased\n\n- One.\n- First.\n")

    def test_without_an_unreleased_section_the_entries_have_nowhere_to_go(self):
        with self.assertRaises(release.ReleaseError):
            release.fold("# Changelog\n\n## 0.8.0 - 2027-01-12\n\n- One.\n", [("a.md", "- First.\n")])

    def test_an_entry_that_is_not_a_list_is_an_error_that_names_its_file(self):
        for text in ("", "\n\n", "Something changed.\n", "- First.\nSecond, not indented.\n", "## 0.9.0\n"):
            with self.assertRaises(release.ReleaseError) as cm:
                release.check_fragments([("bad.md", text)])
            self.assertIn("changelog.d/bad.md", str(cm.exception))

    def test_an_entry_can_have_several_items_and_indented_lines(self):
        release.check_fragments([("ok.md", "- First.\n  More.\n\n- Second.\n")])

    def test_a_pull_request_can_have_entries_but_a_release_cannot(self):
        pending = [("a.md", "- First.\n")]
        release.check("0.8.0", CHANGELOG, pending=pending)
        with self.assertRaises(release.ReleaseError) as cm:
            release.check("0.8.0", CHANGELOG, "v0.8.0", pending)
        self.assertIn("a.md", str(cm.exception))
        release.check("0.8.0", CHANGELOG, "v0.8.0")

    def test_a_malformed_entry_fails_the_check_of_a_pull_request(self):
        with self.assertRaises(release.ReleaseError):
            release.check("0.8.0", CHANGELOG, pending=[("bad.md", "No list here.\n")])

    def test_the_entries_of_the_repository_are_well_formed(self):
        release.check_fragments(release.fragments(support.REPO))


class ReadmeLinksTest(unittest.TestCase):
    REF = "v0.8.0"
    BLOB = "https://github.com/abstracta/cobalto/blob/v0.8.0/"
    TREE = "https://github.com/abstracta/cobalto/tree/v0.8.0/"
    RAW = "https://raw.githubusercontent.com/abstracta/cobalto/v0.8.0/"

    def rewrite(self, text):
        return release.absolute_links(text, self.REF)

    def test_a_link_to_a_file_keeps_its_anchor(self):
        self.assertEqual(self.rewrite("[First suite](docs/reference.md#first-suite)"),
                         "[First suite](%sdocs/reference.md#first-suite)" % self.BLOB)

    def test_a_link_to_a_folder_goes_to_its_tree(self):
        self.assertEqual(self.rewrite("[examples/](examples/)"), "[examples/](%sexamples/)" % self.TREE)

    def test_an_image_gets_the_raw_file(self):
        self.assertEqual(self.rewrite("![demo](vscode-cobalto/images/demo.gif)"),
                         "![demo](%svscode-cobalto/images/demo.gif)" % self.RAW)

    def test_html_src_and_srcset_get_the_raw_file(self):
        html = '<source srcset="docs/logo/white.svg"><img src="./docs/logo/logo.svg" alt="Cobalto">'
        self.assertEqual(self.rewrite(html),
                         '<source srcset="%sdocs/logo/white.svg"><img src="%sdocs/logo/logo.svg" alt="Cobalto">'
                         % (self.RAW, self.RAW))

    def test_a_path_from_the_root_of_the_repository(self):
        self.assertEqual(self.rewrite("[license](/LICENSE)"), "[license](%sLICENSE)" % self.BLOB)

    def test_urls_and_anchors_are_left_alone(self):
        text = "[Abstracta](https://abstracta.us), [up](#roadmap), [mail](mailto:a@example.com)"
        self.assertEqual(self.rewrite(text), text)

    def test_a_link_text_with_code_and_brackets(self):
        self.assertEqual(self.rewrite("[`a [b]`](docs/design.md)"), "[`a [b]`](%sdocs/design.md)" % self.BLOB)

    def test_nothing_relative_is_left_in_the_readme_of_the_repository(self):
        with open(os.path.join(support.REPO, "README.md"), encoding="utf-8") as fh:
            rewritten = self.rewrite(fh.read())
        self.assertEqual(release.relative_links(rewritten), [])

    def test_relative_links_are_listed(self):
        self.assertEqual(release.relative_links('[a](docs/a.md) [b](https://x.org) <img src="c.png">'),
                         ["docs/a.md", "c.png"])


if __name__ == "__main__":
    unittest.main()
