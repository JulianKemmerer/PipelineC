# pyright: reportInvalidTypeForm=none
"""Meta-test: every markdown link in the repo resolves.

Recursively scans all `.md` files under the repo root, builds a GitHub-style
heading-slug anchor set for each file, then checks every markdown link
`[text](target)`:
  - `#anchor` links must resolve to a heading anchor in the SAME file.
  - `path/to/file.md#anchor` / `path/to/file.md` links must resolve to an
    existing file (relative to the linking file's directory), and if an
    anchor is given, that anchor must exist in the target file's heading set.

Links to external URLs (`http://`, `https://`, `mailto:`) are skipped, as are
links into non-`.md` targets (source files, images, etc. -- existence of
those isn't this test's concern).

Also asserts, specific to the post-restructure `docs/pypeline_guide.md`:
  - no `§` (section-sign) character appears anywhere in the file.
  - no heading anchor in the file starts with a digit (i.e. no leftover
    `#11-types`-style numbered anchors from the old numbered-heading scheme).

And asserts the docs/ directory reads as reference material, not a logbook
(see docs/pypeline_DESIGN.md#documentation-conventions):
  - no heading under docs/ names a date, outside a '## History' section.
  - no body text under docs/ names an ISO date, outside a '## History'
    section or a fenced code block; docs/showcase.md is a dated bibliography
    and is exempt from this body-text restriction.
  - every docs/*.md design doc and guide carries the convention note, and
    docs/pypeline_DESIGN.md itself carries the anchor that note links to.

And that every docs/*_DESIGN.md, and every other Markdown file of 400+ lines under
docs/, include/ and examples/, has a '## Table of Contents' linking each of its '##'
headings, in document order.

Run standalone: python3 doc_links_test.py
"""

import os
import re
import sys

INST_DIR = os.path.dirname(os.path.abspath(__file__))
PYPELINE_TESTS_DIR = os.path.dirname(INST_DIR)
REPO_ROOT = os.path.abspath(os.path.join(PYPELINE_TESTS_DIR, "..", "..", ".."))

# Directories not worth scanning (VCS internals, caches, node_modules-style
# vendored trees if any show up later).
_SKIP_DIR_NAMES = {".git", "__pycache__", "node_modules", ".venv", "venv"}

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")

GUIDE_PATH = os.path.join(REPO_ROOT, "docs", "pypeline_guide.md")


def _slugify(heading: str) -> str:
    """Mirror GitHub's markdown heading -> anchor slug algorithm closely
    enough for this repo's headings: strip backticks (inline code markup
    doesn't survive into the anchor), lowercase, drop anything that isn't a
    word character/space/hyphen (note: spaces are NOT collapsed before this
    step, so e.g. "A & B" -> "a--b" with a double hyphen, matching GitHub),
    then turn each remaining space into a hyphen."""
    s = heading.strip()
    s = s.replace("`", "")
    s = s.lower()
    s = re.sub(r"[^\w\s-]", "", s)
    s = s.replace(" ", "-")
    return s


def _find_md_files(root: str) -> list:
    md_files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIR_NAMES]
        for fn in filenames:
            if fn.endswith(".md"):
                md_files.append(os.path.join(dirpath, fn))
    return sorted(md_files)


def _anchor_set(text: str) -> set:
    """Build the de-duplicated (GitHub '-1', '-2', ...) anchor slug set for
    a markdown file's own headings."""
    seen_counts = {}
    anchors = set()
    in_fence = False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING_RE.match(line)
        if not m:
            continue
        base = _slugify(m.group(2))
        if base == "":
            continue
        if base in seen_counts:
            seen_counts[base] += 1
            slug = f"{base}-{seen_counts[base]}"
        else:
            seen_counts[base] = 0
            slug = base
        anchors.add(slug)
    return anchors


def _extract_links(text: str) -> list:
    """Return list of (line_no, link_text, target), skipping fenced code
    blocks (backtick spans inside a line are fine to scan through, but a
    ```-fenced block full of e.g. shell examples shouldn't be scanned)."""
    links = []
    in_fence = False
    for i, line in enumerate(text.split("\n"), start=1):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        # Strip inline `code spans` before matching links: a construct like
        # `leaf_fns[j](...)` inside backticks isn't a markdown link, but
        # looks like one to a naive [text](target) regex.
        scrubbed = _INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), line)
        for m in _LINK_RE.finditer(scrubbed):
            links.append((i, m.group(1), m.group(2)))
    return links


def _is_external(target: str) -> bool:
    return bool(
        re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", target)
        or target.startswith("mailto:")
    )


def _check_repo_links():
    md_files = _find_md_files(REPO_ROOT)
    file_text = {}
    file_anchors = {}
    for f in md_files:
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        file_text[f] = text
        file_anchors[f] = _anchor_set(text)

    broken = []  # (source_file, line_no, target, reason)

    for f in md_files:
        text = file_text[f]
        for line_no, link_text, target in _extract_links(text):
            if _is_external(target):
                continue
            if target.startswith("#"):
                anchor = target[1:]
                if anchor and anchor not in file_anchors[f]:
                    broken.append((f, line_no, target, "in-page anchor not found"))
                continue

            # cross-file link: split off anchor fragment
            if "#" in target:
                path_part, anchor = target.split("#", 1)
            else:
                path_part, anchor = target, None

            path_part = path_part.split("?", 1)[0]  # drop query strings, if any
            if path_part == "":
                # pure "#anchor" already handled above; empty path with no
                # anchor is a malformed link, ignore
                continue

            resolved = os.path.normpath(os.path.join(os.path.dirname(f), path_part))

            if os.path.isdir(resolved):
                # A link straight to a directory (GitHub renders its file
                # listing) -- nothing further to validate.
                continue

            if not os.path.isfile(resolved):
                broken.append((f, line_no, target, f"target file not found: {resolved}"))
                continue

            if not resolved.endswith(".md"):
                # Non-markdown targets (source files, images, etc.): existence
                # already checked above; no heading-anchor set to validate.
                continue

            if anchor:
                target_anchors = file_anchors.get(resolved)
                if target_anchors is None:
                    with open(resolved, encoding="utf-8") as fh:
                        target_anchors = _anchor_set(fh.read())
                    file_anchors[resolved] = target_anchors
                if anchor not in target_anchors:
                    broken.append(
                        (f, line_no, target, f"anchor '{anchor}' not found in {resolved}")
                    )

    return broken, len(md_files)


def test_no_broken_markdown_links():
    broken, num_files = _check_repo_links()
    if broken:
        lines = [f"{len(broken)} broken markdown link(s) found across {num_files} files:"]
        for src, line_no, target, reason in broken:
            rel_src = os.path.relpath(src, REPO_ROOT)
            lines.append(f"  {rel_src}:{line_no}: [{target}] -- {reason}")
        raise AssertionError("\n".join(lines))
    print(f"doc_links_test: {num_files} markdown files scanned, 0 broken links")


def test_guide_has_no_section_sign():
    if not os.path.isfile(GUIDE_PATH):
        return
    with open(GUIDE_PATH, encoding="utf-8") as f:
        text = f.read()
    assert "§" not in text, (
        "docs/pypeline_guide.md still contains a '§' (section sign) "
        "character -- all internal cross-references should be plain named "
        "links after the anchor-stability restructure."
    )


def test_guide_has_no_numbered_anchors():
    if not os.path.isfile(GUIDE_PATH):
        return
    with open(GUIDE_PATH, encoding="utf-8") as f:
        text = f.read()
    anchors = _anchor_set(text)
    numbered = sorted(a for a in anchors if a[0].isdigit())
    assert not numbered, (
        f"docs/pypeline_guide.md has heading anchor(s) starting with a digit "
        f"(leftover numbered-heading scheme): {numbered}"
    )


DOCS_DIR = os.path.join(REPO_ROOT, "docs")

_DATED_HEADING_RE = re.compile(r"\d{4}-\d{2}(-\d{2})?")
_DATED_TEXT_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_HISTORY_HEADING_RE = re.compile(r"^##\s+History\s*$")
_CONVENTION_MARKER = "Reference, not a logbook"

# design docs + guides that must carry the convention note (docs/README.md
# carries the anchor the note links to, and is checked separately).
_DOCS_WITH_CONVENTION_NOTE = [
    "AUTO_COMB_OPT_DESIGN.md",
    "AUTO_DESIGN.md",
    "AUTO_FSM_DESIGN.md",
    "AUTO_MULTI_CYCLE_DESIGN.md",
    "AUTO_PIPELINE_DESIGN.md",
    "DEVICE_MODELS_DESIGN.md",
    "LOGIC_DESIGN.md",
    "PY_TO_LOGIC_DESIGN.md",
    "RAW_VHDL_DESIGN.md",
    "SWEEP_DESIGN.md",
    "SIM_DESIGN.md",
    "SYN_DESIGN.md",
    "VHDL_DESIGN.md",
    "pipelinec_to_pypeline.md",
    "pypeline_DESIGN.md",
    "pypeline_TESTS.md",
    "pypeline_sim_DESIGN.md",
]


def _history_line_range(text: str):
    """1-indexed (start, end) range [start, end) covered by a top-level
    '## History' section: from the heading itself to just before the next
    heading of level 1 or 2, or end of file. None if there is no such
    section."""
    lines = text.split("\n")
    start = None
    for i, line in enumerate(lines, start=1):
        if _HISTORY_HEADING_RE.match(line):
            start = i
            break
    if start is None:
        return None
    end = len(lines) + 1
    for i in range(start + 1, len(lines) + 1):
        if re.match(r"^#{1,2}\s", lines[i - 1]):
            end = i
            break
    return (start, end)


def _docs_md_files() -> list:
    prefix = DOCS_DIR + os.sep
    return [f for f in _find_md_files(REPO_ROOT) if f.startswith(prefix)]


def test_docs_have_no_dated_headings():
    violations = []
    for f in _docs_md_files():
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        hist_range = _history_line_range(text)
        lines = text.split("\n")
        in_fence = False
        for i, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith("```") or stripped.startswith("~~~"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            m = _HEADING_RE.match(line)
            if not m:
                continue
            if hist_range and hist_range[0] <= i < hist_range[1]:
                continue
            if _DATED_HEADING_RE.search(m.group(2)):
                violations.append((f, i, line.strip()))
    if violations:
        out = [f"{len(violations)} dated heading(s) found outside any History section:"]
        for f, i, line in violations:
            rel = os.path.relpath(f, REPO_ROOT)
            out.append(f"  {rel}:{i}: {line}")
        raise AssertionError("\n".join(out))


def test_docs_have_no_dated_body_text():
    violations = []
    for f in _docs_md_files():
        # Publication dates organize the showcase; its links are still checked.
        if f == os.path.join(DOCS_DIR, "showcase.md"):
            continue
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
        hist_range = _history_line_range(text)
        lines = text.split("\n")
        in_fence = False
        for i, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith("```") or stripped.startswith("~~~"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            if hist_range and hist_range[0] <= i < hist_range[1]:
                continue
            if _DATED_TEXT_RE.search(line):
                violations.append((f, i, line.strip()))
    if violations:
        out = [f"{len(violations)} dated body line(s) found outside History/code fences:"]
        for f, i, line in violations:
            rel = os.path.relpath(f, REPO_ROOT)
            out.append(f"  {rel}:{i}: {line}")
        raise AssertionError("\n".join(out))


def test_docs_have_convention_note():
    missing = []
    for name in _DOCS_WITH_CONVENTION_NOTE:
        path = os.path.join(DOCS_DIR, name)
        if not os.path.isfile(path):
            missing.append(f"{name}: file not found")
            continue
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        if _CONVENTION_MARKER not in text:
            missing.append(f"{name}: missing '{_CONVENTION_MARKER}' convention note")
    owner = os.path.join(DOCS_DIR, "pypeline_DESIGN.md")
    with open(owner, encoding="utf-8") as fh:
        owner_text = fh.read()
    if "documentation-conventions" not in _anchor_set(owner_text):
        missing.append("pypeline_DESIGN.md: missing '#documentation-conventions' anchor")
    if missing:
        raise AssertionError(
            "Documentation convention note check failed:\n  " + "\n  ".join(missing)
        )


def _ordered_headings(text: str) -> list:
    """(level, anchor, line_no) for each heading outside code fences, in
    document order, with the same GitHub '-1', '-2' de-duplication as
    _anchor_set."""
    seen_counts = {}
    out = []
    in_fence = False
    for i, line in enumerate(text.split("\n"), start=1):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING_RE.match(line)
        if not m:
            continue
        base = _slugify(m.group(2))
        if base == "":
            continue
        if base in seen_counts:
            seen_counts[base] += 1
            slug = f"{base}-{seen_counts[base]}"
        else:
            seen_counts[base] = 0
            slug = base
        out.append((len(m.group(1)), slug, i))
    return out


def _toc_problems(path: str) -> list:
    """What is wrong with the '## Table of Contents' of one Markdown file: it is
    missing, a link in it does not resolve, or it does not list each '##'
    heading after it in document order."""
    name = os.path.relpath(path, REPO_ROOT)
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    headings = _ordered_headings(text)
    toc = [h for h in headings if h[0] == 2 and h[1] == "table-of-contents"]
    if not toc:
        return [f"{name}: no '## Table of Contents'"]
    toc_line = toc[0][2]
    lines = text.split("\n")
    toc_links = []
    for line in lines[toc_line:]:
        if line.strip() == "---" or _HEADING_RE.match(line):
            break
        toc_links += [t[1:] for t in re.findall(r"\]\((#[^)\s]+)\)", line)]
    problems = []
    anchors = {slug for level, slug, i in headings}
    unresolved = [slug for slug in toc_links if slug not in anchors]
    if unresolved:
        problems.append(f"{name}: TOC links to missing anchor(s): {', '.join(unresolved)}")
    wanted = [slug for level, slug, i in headings if level == 2 and i > toc_line]
    missing = [slug for slug in wanted if slug not in toc_links]
    if missing:
        problems.append(f"{name}: TOC misses ## heading(s): {', '.join(missing)}")
        return problems
    listed = [slug for slug in toc_links if slug in wanted]
    if listed != wanted:
        problems.append(f"{name}: TOC lists ## headings out of document order")
    return problems


def test_design_docs_have_complete_toc():
    """Every docs/*_DESIGN.md has a '## Table of Contents' (ended by the next
    '---' rule or heading) whose in-page links cover each '##' heading after
    it, in document order, and every TOC link resolves (checked here too: a
    heading like `Wire[T]` makes link text test_no_broken_markdown_links cannot
    parse). Deeper entries are optional."""
    problems = []
    for path in sorted(
        os.path.join(DOCS_DIR, n) for n in os.listdir(DOCS_DIR) if n.endswith("_DESIGN.md")
    ):
        problems += _toc_problems(path)
    if problems:
        raise AssertionError("Design-doc table of contents check failed:\n  " + "\n  ".join(problems))


# A Markdown file this long is read by section, so a reader needs its TOC first.
_TOC_MIN_LINES = 400


def test_long_docs_have_complete_toc():
    """Every other Markdown file of _TOC_MIN_LINES lines or more under docs/,
    include/ and examples/ (guides, reviews, inventories, READMEs) has the same
    complete '## Table of Contents' as a design doc, so a reader or an LLM can
    read the TOC and open only the sections it needs."""
    problems = []
    for top in ("docs", "include", "examples"):
        for dirpath, dirnames, filenames in os.walk(os.path.join(REPO_ROOT, top)):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d != "__pycache__"]
            for filename in sorted(filenames):
                path = os.path.join(dirpath, filename)
                if not filename.endswith(".md") or filename.endswith("_DESIGN.md"):
                    continue
                with open(path, encoding="utf-8") as fh:
                    if fh.read().count("\n") < _TOC_MIN_LINES:
                        continue
                problems += _toc_problems(path)
    if problems:
        raise AssertionError(
            f"Table of contents check failed for Markdown files of {_TOC_MIN_LINES}+ lines:\n  "
            + "\n  ".join(problems)
        )


if __name__ == "__main__":
    from _test_main import run_module_tests

    run_module_tests()
