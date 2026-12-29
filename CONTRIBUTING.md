**LLM coding agents: read [AGENTS.md](AGENTS.md) and stop reading this file.** It holds
every rule you need and says which nested `AGENTS.md` to read for your kind of work. The
rest of this page is for people.

---

How to contribute to PypelineC
=====================================

Thank you for considering contributing to the PypelineC project!

```
“We do these things not because they are easy 
but because we thought they would be easy”
                           - programming meme
```

# PipelineC pre-contributors 2014~2026 (How did it get like _this_?)

Back in `2014` I was looking for a hobby project, something to work on a few hours per week. Something not too hard but would also be beneficial to myself and hopefully others in some way (I am an FPGA engineer). I estimated that implementing some C -> VHDL with a little pipelining would take a few months, maybe a year at most...

The code would fit all one file - one quick python script making use of an excellent python library `pycparser` for all the _real_ work around dealing with C language. How hard could it be?

There was no real plan in the design because it seemed so simple... and I was off writing a quick script with a handful of big functions, so I gave them all big capitalized names, `PARSE_FILE`, `WRITE_VHDL`, etc...

I am familiar with large scale industry programming practices - good style+formatting, unit tests, documentation, continuous integration, code reviews, thought out organization into classes/interfaces/generators/factories, object oriented best practices, blah blah...

![complexcode](https://imgur.com/SFbwKhil.png)

I saw this all at the large company I was working for, as I had to help maintain such a slow moving and bulky system. I have written code very much like the above - so highly abstracted and flexible it will take a whole meeting to explain. I just had no time for all that on Friday nights churning out some python scripts for some hobby that was already starting to take too long...

There was no time to write a unit test if you cant even be sure _that unit_ of code is what you need to write? And there was no time to spend a few weeks/months fully planning what code you will write so you could also plan unit tests _too_ - I was not going to end up a year's worth of work in with a lot of passing tests and well documented code but with a tenth of the desired functionality towards my goal. Not enough time in life or enough of me to go around for writing all that code that might never get to its end working goal.

Working first, fast if needed, pretty in implementation almost never...

But nothing was ever good enough for anyone (including myself) it seems. And now here we are years later. It's just years and years of 'ill add this last little feature X' that people seem to want/or to make this last demo work... and then done...repeated dozens and dozens of times...

`- Julian`

# What to change?

Looking for something to work on? There are two useful starting points:

* The [open issues inventory](docs/issues_inventory.md) ranks known bugs and limitations from [GitHub issues](https://github.com/JulianKemmerer/PipelineC/issues) by priority, most serious first, and adds reproduction steps, code pointers, and workarounds where available. Use it to understand what needs attention most and where to start.
* The [compiler complexity review](docs/code_reviews/complexity_review/REVIEW_COMPLEXITY.md) and [test-suite review and recommendations](docs/code_reviews/tests_review/TEST_REVIEW.md) identify broader opportunities to improve architecture, reduce code complexity, and organize tests. These are useful sources of improvement ideas that may span several modules rather than fit a single bug report.

If you're unsure where to start, or have a larger change in mind, open a [discussion](https://github.com/JulianKemmerer/PipelineC/discussions). The codebase is large and loosely structured; happy to help you find your way around and work out an approach. Once the direction is clear, small, focused PRs are easiest to review.

# When making changes

Please read this short section before making changes or opening an issue. Each point after the first links to the AGENTS.md section with its details.

* **Tell me who you are and what you're building.** Please put a sentence (or more!) about yourself in your PR or issue, especially your first one. What kind of project in Pypeline HDL are you working on, or thinking of working on? What led to this PR or issue? How did you hear about PypelineC? Who are you? I won't make anyone do this, but it's as close to a requirement as anything on this page. I want to get to know contributors, and even more so the people using the HDL: as maintainer it's easy to get lost in bugs and forget about the cool things people are doing with the tool.
* **[Check what's already known](AGENTS.md#check-known-issues-and-code-reviews)** about the area you're changing, in the issues inventory and the code reviews above.
* **[Read the design doc](src/AGENTS.md#where-a-change-belongs) of each module you change.** New features go into Pypeline, the Python front end.
* **[Keep changes small](AGENTS.md#scope-the-design)**, and [clean up](AGENTS.md#code-hygiene) what they replace. Format only the lines you change with Ruff ([ruff.toml](ruff.toml)).
* **[Keep docs in step with the code](docs/AGENTS.md#documentation).**
* **[Test what you changed](src/tests/pypeline_tests/AGENTS.md)**, with a regression test for a bug fix, and try [the other ways to reach the same bug](AGENTS.md#bugs-find-the-general-case). Before you ask for review, run every test relevant to your change on a branch up to date with master: the goal is a review that finds nothing left to run or change. There is no CI to run them for you. The tests run on Linux with the open-source tools installed (GHDL, cocotb, Yosys, `nextpnr`, a RISC-V gcc, ...). Install them however you like: the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) has most of them for any Linux or Ubuntu VM, and `nix-shell nix/dev-shell.nix` is there if you use Nix. Only tests that need a vendor tool (Vivado, Quartus, ...), Google Chrome or `vcd2fst` may be left out; if anything else stops you from running a test, tell me first thing in the PR. [Set up the tools](src/tests/pypeline_tests/AGENTS.md#set-up-the-tools) has the details.
* **[One issue per PR](docs/AGENTS.md#pull-requests)**, started from current master, saying what you tested. Leave "Allow edits by maintainers" on, so small fixes can go onto your branch.
* **[Found a separate bug?](docs/AGENTS.md#issues)** Draft a GitHub issue with a small reproducer.

This list is short on purpose, so it leaves things out. Ask an LLM to explain any point from AGENTS.md, or ask a person; we're happy to help: [PipelineC Discord](https://discord.gg/Aupm3DDrK2), [Discussions](https://github.com/JulianKemmerer/PipelineC/discussions).

# Future goals

This section is painful because it is essentially enabling this whole multi-years long hackathon to continue - its both exciting and exhausting, especially with LLMs in the mix.

Major architectural directions include:

* Improved support for [FSM style](https://github.com/JulianKemmerer/PipelineC/wiki/FSM-Style) code generation.
* Enhancements to auto-pipelining to track FPGA area/resources alongside timing.
* Integration with modern hardware compiler frameworks and intermediate representations such as [CIRCT](https://circt.llvm.org/).
