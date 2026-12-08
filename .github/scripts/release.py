#!/usr/bin/env python3
"""Helpers for the release workflow of the CLI (.github/workflows/release.yml).

    python3 .github/scripts/release.py check [--tag vX.Y.Z]
        Prints the version of the package and checks CHANGELOG.md. With
        --tag, it also fails unless the tag is "v" plus that version and the
        version has a dated section in CHANGELOG.md, or if an entry of
        changelog.d/ has not been moved into it.
    python3 .github/scripts/release.py changelog
        Moves the entries of changelog.d/ to the end of the Unreleased
        section of CHANGELOG.md and deletes their files. A step of a
        release: a pull request adds its entry as a file of its own, so two
        pull requests never change the same lines.
    python3 .github/scripts/release.py notes vX.Y.Z
        Prints the body of that version's section of CHANGELOG.md, the
        notes of the GitHub release.
    python3 .github/scripts/release.py readme REF
        Rewrites the relative links and images of README.md as absolute URLs
        of the repository at REF (a tag or a commit). PyPI shows the README
        as the page of the package and does not resolve relative links.
    python3 .github/scripts/release.py relative-links FILE
        Lists the relative links left in FILE (a README, or the METADATA of
        a built wheel) and fails if there is any.

Standard library only, like the CLI.
"""
import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPOSITORY = "abstracta/cobalto"

# "## 0.8.0 - 2027-01-12" or "## 0.8.0 - Unreleased"
SECTION = re.compile(r"^## (\d+\.\d+\.\d+)(?: - (.+?))?\s*$", re.M)
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# Markdown links and images: [text](target) and ![alt](target)
MD_LINK = re.compile(r"(!?)\[((?:[^\[\]]|\[[^\]]*\])*)\]\(([^)\s]+)\)")
# HTML attributes that load an image
HTML_SRC = re.compile(r'\b(src|srcset)="([^"]+)"')
# The folder with one file for each change that is not yet in CHANGELOG.md
FRAGMENTS = "changelog.d"
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


class ReleaseError(Exception):
    pass


def package_version(root=ROOT):
    with open(os.path.join(root, "src", "cobalto", "__init__.py"), encoding="utf-8") as fh:
        m = re.search(r'^__version__ = "([^"]+)"', fh.read(), re.M)
    if not m:
        raise ReleaseError("no __version__ in src/cobalto/__init__.py")
    return m.group(1)


def changelog_sections(text):
    """{version: (label, body)} of the text of a CHANGELOG.md. The label is
    what follows the dash in the heading: a date, "Unreleased" or None."""
    found = list(SECTION.finditer(text))
    sections = {}
    for i, m in enumerate(found):
        end = found[i + 1].start() if i + 1 < len(found) else len(text)
        if m.group(1) in sections:
            raise ReleaseError("CHANGELOG.md has two sections for %s" % m.group(1))
        sections[m.group(1)] = (m.group(2), text[m.end():end].strip("\n"))
    return sections


def fragments(root=ROOT):
    """[(file name, text)] of the entries in changelog.d/, in the order of
    their names: every .md file but the README of the folder."""
    folder = os.path.join(root, FRAGMENTS)
    if not os.path.isdir(folder):
        return []
    names = sorted(n for n in os.listdir(folder) if n.endswith(".md") and n != "README.md")
    return [(n, read(os.path.join(folder, n))) for n in names]


def check_fragments(found):
    """Raises ReleaseError unless each entry is a Markdown list: its first
    line starts with "- ", and so does every line that is not indented."""
    for name, text in found:
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if not lines:
            raise ReleaseError("%s/%s is empty" % (FRAGMENTS, name))
        for ln in lines:
            if not ln.startswith(("- ", " ", "\t")):
                raise ReleaseError('%s/%s: every entry starts with "- ", as in CHANGELOG.md; '
                                   "found: %s" % (FRAGMENTS, name, ln[:60]))


def fold(changelog, found):
    """The text of CHANGELOG.md with the entries of changelog.d/ at the end
    of its Unreleased section."""
    check_fragments(found)
    open_sections = [m for m in SECTION.finditer(changelog) if m.group(2) == "Unreleased"]
    if len(open_sections) != 1:
        raise ReleaseError("CHANGELOG.md needs one section headed Unreleased to take the entries of %s/, "
                           "and it has %d" % (FRAGMENTS, len(open_sections)))
    following = SECTION.search(changelog, open_sections[0].end())
    end = following.start() if following else len(changelog)
    body = changelog[:end].rstrip("\n")
    entries = "\n".join(text.strip("\n") for _, text in found)
    # the first entry of a section comes after a blank line, the others do not
    gap = "\n\n" if body.endswith(open_sections[0].group(0).rstrip()) else "\n"
    rest = changelog[end:]
    return body + gap + entries + "\n" + ("\n" + rest if rest else "")


def check(version, changelog, tag=None, pending=()):
    """Raises ReleaseError if the changelog or an entry of changelog.d/ is
    malformed or, with a tag, if the tag does not match the version, the
    version has no dated section or an entry is still in changelog.d/."""
    check_fragments(pending)
    sections = changelog_sections(changelog)
    if not sections:
        raise ReleaseError('CHANGELOG.md has no section like "## X.Y.Z - YYYY-MM-DD"')
    for v, (label, _) in sections.items():
        if label is None or not (DATE.match(label) or label == "Unreleased"):
            raise ReleaseError('the heading of %s in CHANGELOG.md has to end in " - YYYY-MM-DD" '
                               'or " - Unreleased"' % v)
    if tag is None:
        return
    if pending:
        raise ReleaseError("%d entries of %s/ are not in CHANGELOG.md (%s): run "
                           "python3 .github/scripts/release.py changelog before the release"
                           % (len(pending), FRAGMENTS, ", ".join(n for n, _ in pending)))
    if tag != "v" + version:
        raise ReleaseError("the tag %s does not match the version of the package, %s" % (tag, version))
    if version not in sections:
        raise ReleaseError("CHANGELOG.md has no section for %s" % version)
    if not DATE.match(sections[version][0]):
        raise ReleaseError("the section for %s in CHANGELOG.md has no date: "
                           "replace Unreleased with the date of the release" % version)


def notes(changelog, tag):
    version = tag[1:] if tag.startswith("v") else tag
    sections = changelog_sections(changelog)
    if version not in sections:
        raise ReleaseError("CHANGELOG.md has no section for %s" % version)
    return sections[version][1] + "\n"


def is_relative(target):
    """A path in the repository: not a URL, not an anchor of the same page.
    A path that starts with "/" counts, since GitHub reads it from the root
    of the repository."""
    return not (SCHEME.match(target) or target.startswith(("#", "//")))


def absolute(target, ref, image):
    """The URL of a relative target of the README in the repository at ref:
    raw content for an image, the page on GitHub for a link."""
    path, _, fragment = target.partition("#")
    path = path[2:] if path.startswith("./") else path.lstrip("/")
    if image:
        url = "https://raw.githubusercontent.com/%s/%s/%s" % (REPOSITORY, ref, path)
    else:
        kind = "tree" if path.endswith("/") else "blob"
        url = "https://github.com/%s/%s/%s/%s" % (REPOSITORY, kind, ref, path)
    return url + ("#" + fragment if fragment else "")


def absolute_links(text, ref):
    def md(m):
        bang, label, target = m.groups()
        if not is_relative(target):
            return m.group(0)
        return "%s[%s](%s)" % (bang, label, absolute(target, ref, image=bool(bang)))

    def html(m):
        attr, value = m.groups()
        candidates = []
        for candidate in value.split(","):
            parts = candidate.strip().split()
            if parts and is_relative(parts[0]):
                parts[0] = absolute(parts[0], ref, image=True)
            candidates.append(" ".join(parts))
        return '%s="%s"' % (attr, ", ".join(candidates))

    return HTML_SRC.sub(html, MD_LINK.sub(md, text))


def relative_links(text):
    found = [target for _, _, target in MD_LINK.findall(text) if is_relative(target)]
    for _, value in HTML_SRC.findall(text):
        found += [c.split()[0] for c in value.split(",") if c.split() and is_relative(c.split()[0])]
    return found


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check")
    p.add_argument("--tag")
    sub.add_parser("changelog")
    p = sub.add_parser("notes")
    p.add_argument("tag")
    p = sub.add_parser("readme")
    p.add_argument("ref")
    p = sub.add_parser("relative-links")
    p.add_argument("file")
    args = ap.parse_args(argv)
    changelog = os.path.join(ROOT, "CHANGELOG.md")
    try:
        if args.command == "check":
            version = package_version()
            check(version, read(changelog), args.tag, fragments())
            print(version)
        elif args.command == "changelog":
            found = fragments()
            if not found:
                print("no entries in %s/" % FRAGMENTS)
                return 0
            text = fold(read(changelog), found)
            with open(changelog, "w", encoding="utf-8") as fh:
                fh.write(text)
            for name, _ in found:
                os.remove(os.path.join(ROOT, FRAGMENTS, name))
                print("moved %s/%s" % (FRAGMENTS, name))
        elif args.command == "notes":
            sys.stdout.write(notes(read(changelog), args.tag))
        elif args.command == "readme":
            readme = os.path.join(ROOT, "README.md")
            text = absolute_links(read(readme), args.ref)
            with open(readme, "w", encoding="utf-8") as fh:
                fh.write(text)
        elif args.command == "relative-links":
            found = relative_links(read(args.file))
            for target in found:
                print("relative link: %s" % target)
            if found:
                raise ReleaseError("%d relative links in %s" % (len(found), args.file))
    except ReleaseError as e:
        print("::error::%s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
