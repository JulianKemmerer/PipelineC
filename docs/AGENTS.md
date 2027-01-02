# AGENTS.md: docs, reviews, issues and handing work over

Adds to the [root AGENTS.md](../AGENTS.md) for documentation, the code reviews, the
[issues inventory](issues_inventory.md), pull requests and handoffs.

## Documentation

- **Every source change updates its docs:** every design doc describing the changed code,
  and the user docs, including the top-level [`README.md`](../README.md) (with its
  Pypeline-versus-PipelineC feature table) and [`docs/README.md`](README.md) when a
  user-visible feature is added, removed or limited. Those two name features and link to
  their guides: a new option or variant of a listed feature changes its guide, not them.
- **Fix every occurrence:** for a changed flag, configuration variable, output path or
  function name, grep all of `docs/` and `README.md`, tables included. Rewrite only what
  the change makes false or incomplete: a command that still works keeps its one
  spelling.
- **Contributor docs include the GitHub templates:** a change to what an issue or pull
  request should say updates [`CONTRIBUTING.md`](../CONTRIBUTING.md), this file and both
  templates in `.github/` (`ISSUE_TEMPLATE/issue.md`, `PULL_REQUEST_TEMPLATE.md`)
  together. `rg` skips that hidden directory unless you pass `--hidden`.
- **Audience separation:** the user guides (`README.md`, `docs/README.md`,
  `docs/pypeline_guide.md`) are for people who use `pypelinec`, not for compiler
  contributors, and cover workflows, CLI usage and behavior in plain terms.
  Implementation details and internal data structures belong in the module's
  `*_DESIGN.md`, test coverage in `docs/pypeline_TESTS.md`, and PipelineC equivalents in
  `docs/pipelinec_to_pypeline.md`.
- **No simulation-speed warnings in user docs:** where an example would run long, choose a
  quicker command instead of adding a caveat.
- **Only planning docs link to planning docs:** a `docs/*_planning.md` file or gap
  analysis is a work plan, deleted when its work is done. Guides, READMEs, design docs,
  the issues inventory and comments in library, example and test code state what they
  need, or link to a guide or design doc that does.
- **Say a function use instantiates a module:** an unconditional use of a hardware
  function builds one instance of it, and a use under an `if` clock-enables that instance
  for the cycles the condition holds
  ([Calling Functions](pypeline_guide.md#calling-functions)). Write that in docs and
  comments, never that code "calls a module" or "calls a unit"; "call" names only the
  Python syntax (a call site).
- **Reference, not a logbook:** docs describe the code now, in the present tense, with no
  dated entries, "recently added", "now supports" or session write-ups. A reason worth
  keeping goes in the file's `## History` section, under the entry owning the topic
  ([conventions](pypeline_DESIGN.md#documentation-conventions)).
- **Edit in place:** change the section that covers the subject; never append summary
  paragraphs or trailing notes. Read the text on both sides of what you insert: a new
  subsection must not cut a section off from its last paragraph, nor a new paragraph
  come before the sentence that says what the section is about. Other docs link to that
  section rather than restate what grows with the work (the cores a top accepts, a
  plan's status), so the next change edits one place.
- **Finished plan items leave the plan:** when you complete a plan's to-do list, delete
  the done items (or the section) and every status line or link saying work waits on
  them, and correct the ranges and counts that include them ("rows 1 to 5"). Don't
  rewrite them as a description of the new code. Where the new feature is now the way to
  write something, change the code the plan shows as working today to use it, and run
  that code.
- **A plan's results keep their conditions:** give those, not the work's name ("with the
  cleanup"), and keep the mark that says a run used a prototype: without it, the result
  claims a run of the repository's code that nobody made.
- **Document a limit by the condition the code branches on,** and name every call that
  condition affects, without "usually" where the code decides.
- **Check what you write about generated HDL in a generated file,** not in the generator
  or a plan: the generated VHDL carries an enum as an `unsigned` vector, not a VHDL
  enumeration type.
- **Numbers carry their conditions** (tool, part, model version, a commit hash pinning an
  artifact), not dates. Put each measurement in one doc and link to it. A time taken
  while other jobs shared the machine is rough: say so, and don't rerun it to sharpen it.
- **Follow the file's existing shape:** a coverage section in `docs/pypeline_TESTS.md` is
  a `Test | Category | What it covers` table in the feature's `## ... coverage` section.
  Per-test timing tables and runner shell loops belong in the report.
- **Cite other docs by anchor,** in code comments too: `SYN_DESIGN.md#6-caches`, not
  "section 6".
- **Every `docs/*_DESIGN.md` has the convention note and a complete `## Table of
  Contents`;** a new `##` heading needs a TOC line. `inst/doc_links_test.py` checks both,
  and the links in every Markdown file.
- **Every Markdown file of 400 or more lines has the same TOC:** readers (an LLM
  included) read the TOC first and open only the sections they need, so a long guide,
  review, inventory or README without one can't be used that way. Keep a file in order
  rather than appending to it, and when one grows past 400 lines, add the TOC in the same
  change. `doc_links_test` checks every such file under `docs/`, `include/` and `examples/`.
- **No machine-local absolute paths** in docs or issues. Read every link you add: a
  malformed one (a space in the URL) is not parsed as a link, so the link test passes it.
- **Diagrams are generated:** edit the Python source next to an image (such as
  `docs/images/dev_board.py`) and re-render; never hand-edit the SVG.

## Reviews

- **Keep reviews current.** When a finding is resolved, partly addressed, inaccurate or
  changed by your work, revise it in place with its recommendations, any summary of it
  and the matching `*_DESIGN.md` sections; state what remains and the evidence. A
  revised finding keeps its `(working tree based on <commit>)`, updated to the tree you
  checked. Keep historical measurements tied to their conditions, and claim only checks
  you reran.
- **Add what you learn to the reviews** (`docs/code_reviews/`): what made the code hard
  to work with and isn't recorded yet (a hidden coupling, a misleading name or comment,
  state with no owner, a duplicated rule), not what you changed (`git log` has that). Put
  it in the section that covers it, name the functions and tree (`(working tree based on
  <commit>)`), give evidence, and label suspicions. Write what stays true after your
  change: "in `<commit>`, X did Y" about the bug you just fixed is a change record. A bug
  with a reproducer goes in the issues inventory ([Issues](#issues)), not also in a
  review.

## Introductions

- **Ask the human to introduce themselves** before you draft an issue or a pull request,
  above all for their first one here: what they are building in Pypeline or thinking of
  building, what led to this issue or pull request, how they heard about PypelineC and
  who they are. A sentence is enough, and more is welcome. The maintainer wants to know
  who uses PypelineC: always ask, though nobody has to answer.
- **Put their answer first, in their own words.** Never write it for them or fill it in
  from what you know about them (git config, files, memory). If they decline, leave it
  and its heading out; if you can't ask, say in your report what they should add.
- **Ask once,** not for every draft, and not when the human is the maintainer.

## Issues

- **Issue or discussion?** An issue is something broken in a real design (wrong hardware,
  a sim/hardware mismatch, invalid HDL, a crash, a misleading error) or a missing feature
  that practically blocks designs. Ideas, cosmetics and generated-HDL style go to
  Discussions, after probing for a real bug inside. A feature that a planning doc already
  lists needs neither. Close a C-only issue that Pypeline already solves, saying so.
  Open-ended discussions stay open.
- **Check the guide first:** a form it documents as not supported is no bug, and needs no
  new issue, unless it builds wrong hardware. One that crashes instead of giving a clear
  error belongs on [#362](issues_inventory.md#issue-362).
- **Run the snippet before you draft:** a bug you only read out of the code may be
  stopped by an earlier check (a type refused where it is declared), and then there is
  no bug. Nor is there one if only your own harness fails, such as a wrapper that adds a
  flag the script doesn't offer.
- **When you find a bug to address later,** including a form your own change leaves
  broken, draft a GitHub issue under the headings of the
  [issue template](../.github/ISSUE_TEMPLATE/issue.md): a title, the human's
  [introduction](#introductions), what happens with a minimal reproducing snippet, the
  observed effect and any workaround. It names files by repo path only, never a scratch or
  other machine-local path. File the general case, with its intended behavior
  ([general case](../AGENTS.md#bugs-find-the-general-case)). If an issue and
  reproducer already cover the same bug, extend them. Otherwise register a reproducer
  ([Known-issue reproducers](../src/tests/pypeline_tests/AGENTS.md#known-issue-reproducers))
  and wait for the human to confirm that the GitHub issue exists and provide its number.
- **Then add the inventory entry:** `### Issue #<number>` is its heading, and the
  [priority rules](issues_inventory.md#ranking) place it and its table row. The entry
  holds the trigger, reproducer and fix plan; the guide gives the workaround and the
  design doc gives the code rule. Priority decides where an entry appears and can change
  independently of its links.
- **Cite known issues by GitHub issue number,** the sole identifier in docs and code
  comments, linked to the entry's `#issue-<number>` anchor, as in
  [#82](issues_inventory.md#issue-82). Until the number exists, name the reproducer's
  registration (`known_issues:<name>`), never a TBD placeholder or anchor; when it
  arrives, the inventory entry and the registration's comment take it, and other
  citations switch when next edited.

## Pull requests

- **Prepare one only when the human asks, and leave it mergeable.** Start from current
  master. The maintainer merges with GitHub's Merge or Squash button, or a plain
  `git merge`, so the branch must merge into current master with no conflicts and no
  fixes from them. Before review, and again when the maintainer asks (other work lands
  often), bring it up to date: rebase and push with `--force-with-lease` (the cleanest
  history), or, if you may not rewrite a pushed branch, merge master into it, which is
  also fine. After you push, check that the PR shows no conflicts.
- **It arrives tested: the review finds nothing left to run or change.** Before you ask for
  one, run every test the change reaches on that up-to-date branch, whole categories where
  [Choose what to run](../src/tests/pypeline_tests/AGENTS.md#choose-what-to-run) says so,
  and without being asked. A pull request that lists a reachable test as not run isn't
  ready, unless [Set up the tools](../src/tests/pypeline_tests/AGENTS.md#set-up-the-tools)
  allows it. There is no CI: a test you didn't run hasn't run anywhere. After a review
  round or an update from master, rerun what that changed.
- **Review it yourself first,** by [Reviewing a pull request](#reviewing-a-pull-request),
  and fix what you find. Report what a reviewer would otherwise have to try: the master
  commit you tested on, the new tests failing on unmodified master, and each other form
  you tried ([general case](../AGENTS.md#bugs-find-the-general-case)) with its result in
  native simulation and in GHDL.
- **One issue per pull request.** Write `Fixes #N` only when the change fixes every form
  the issue's intended behavior covers ([general case](../AGENTS.md#bugs-find-the-general-case)),
  since GitHub closes the issue on merge. Otherwise write `Part of #N`, say what remains
  and extend the issue ([Issues](#issues)): the remaining forms keep the inventory entry
  and a reproducer, since a design-doc note that a form is "not covered" tracks nothing.
- **The description is the human's [introduction](#introductions), then your report**
  ([Before you report](../AGENTS.md#before-you-report)), under the headings of the
  [pull request template](../.github/PULL_REQUEST_TEMPLATE.md): one command per line with
  its result, naming by test the failures you also see on unmodified master.
- **Fix a review point's cause, not its example.** The designs and the fix a review
  suggests are only what the reviewer tried: list the other forms that reach the same code
  ([general case](../AGENTS.md#bugs-find-the-general-case)) and run them, on master too.

## Reviewing a pull request

- **Check the author's testing, don't redo it.** Compare the report with what
  [Pull requests](#pull-requests) asks for. What is missing is the author's to run: ask
  for all of it in the first round, with the commands.
- **Read it merged into current master,** in a copy outside the repo. If master moved after
  the author's runs, rerun only the tests of code both sides changed.
- **Look for untested cases in the first round**
  ([general case](../AGENTS.md#bugs-find-the-general-case)): for each condition the new
  code branches on that the report doesn't cover, build a design that takes the other
  branch, using the [forms to try](../src/AGENTS.md#forms-to-try), and compare native
  simulation with GHDL. Run what fails on unmodified master too: a form that passes there is a
  regression, and one that fails there is either part of the issue (so not yet
  `Fixes #N`) or a separate bug ([Issues](#issues)).
- **Treat a later round as a full review:** read the whole diff again for untested forms.
  Don't only check off the last round's points: one given with an example may be fixed
  for that example alone.
- **Give every point at once,** what blocks the merge first and small cleanups apart. Each
  blocking point has a minimal design, what it does and should do, and the cause. Try a
  fix before you suggest it, also on forms that work on master and on forms the point
  doesn't name: the author will build it as written, gaps and regressions included. A
  fix that changes a shared helper is tried through each of the helper's callers, and the
  point names them.
- **If it has no [introduction](#introductions),** end with a friendly request for one,
  never as a condition for merging.

## Handing work over

**Finished work for review** (a tree, copy or patch) is reported like a pull request
([Before you report](../AGENTS.md#before-you-report)). It states the request or plan it
implements, its base commit, the files changed, added and deleted, and generated files not
to copy. Bring it up to the current head first and rerun what changed underneath, or say
what moved.

**A handoff** is a standalone Markdown note for another session or person to act on: if
possible a reproducer, expected vs actual behavior, the suspected code location, a
suggested fix and a regression test. It holds only the handed-off work, not follow-ups
already tracked elsewhere. Keep handoffs out of `docs/`, and tell the human where you put
one.

**A plan for another session** also says what its writer already knows and the reader
would have to guess:

- the human's decisions that apply, those made in other work included: the reader has no
  other way to know them (a handoff left out that no design may have to tie off a port,
  and the feature came back with such ports);
- the code each side will write with the finished work
  ([scope](../AGENTS.md#scope-the-design)), and which of it must run unchanged;
- samples of the data the code will read, copied from a real run (a register's name in
  each tool's report), with the odd ones;
- the field or function to use where the obvious way is wrong;
- what must stay as it is, as cases with their results
  ([scope](../AGENTS.md#scope-the-design));
- for each check, whether it becomes a registered test.
