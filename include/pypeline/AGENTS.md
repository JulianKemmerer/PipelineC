# AGENTS.md: Pypeline designs and libraries

Adds to the [root AGENTS.md](../../AGENTS.md) for Pypeline code anywhere: the libraries
here, `examples/pypeline/`, test designs and downstream designs.

## Writing Pypeline designs and libraries

- **Library features stay pure Pypeline** (raw `vhdl()`, `@pipeline_latency` and
  `@sim_model` included), with no `src/` changes and no C front-end machinery. If the
  language can't express a module, draft an issue for the missing feature.
- **Don't write source into a string and run it,** as some older libraries do with
  `_exec_generated_func`: users read the libraries to learn how to write Pypeline. Where
  a function's ports vary, the factory varies their types: a struct with a field per
  named port, an array for numbered ones, or a mix.
- **Leave out what is turned off:** no port, field or wire that a design must tie off. The
  factory leaves it out of the types, and a compiler feature that libraries use must not need one
  either.
- **A compiler bug you hit** gets a draft issue and a reproducer right away
  ([Issues](../../docs/AGENTS.md#issues)), a library workaround if a clean one exists
  (described in the draft, so the next design to hit the bug finds it) and a handoff for
  the fix.
- **Synthesize what you build.** Native simulation (`sim_call`, `--sim` without
  `--cocotb`) runs the design as Python and writes no VHDL; it elaborates only the
  callers of a `@pipeline_latency` function, so it misses errors like the next two.
  Elaborate each edit (`--comb --no_synth`) before a long build or test run; that finds
  mismatched ternary branches, but not a bad enum name.
  Register a `*_synth_top.py` synthesis test for each new reusable block, and one for the
  composed top level: per-block tests miss the cross-module paths that often set the
  clock rate.
- **`@enum` member names reach the VHDL unchanged,** so a bad one fails only when a tool
  reads the VHDL (GHDL or synthesis). Don't name a member `release`, `reject`,
  `register`, `next`, `block`, `open`, `range`, `wait`, `file`, `label`, `null` or
  another reserved word. VHDL ignores case, so a member must not match a parameter of a
  function using it either: `READ_DATA` next to a `read_data` port fails GHDL
  ([#358](../../docs/issues_inventory.md#issue-358)). Struct fields and locals are
  renamed instead (`next` becomes `next_v`); locals warn, so grep logs for
  `not a legal VHDL identifier` rather than trusting the exit code.
- **Ternary branches must have identical types:** a bare literal gets its minimum width,
  so `CONST if c else x16` fails for `CONST = 1`. Bind it to a typed local first
  (`k: uint16_t = CONST`).
- **Native sim runs raw `vhdl()` only through a `@sim_model`;** otherwise it raises
  `NotImplementedError`, as expected: use such code anyway, and test it with cocotb +
  GHDL. `make_fifo`, `make_ram` and `make_stream_ram` attach models (so
  `make_stream_fifo` and `make_stream_auto_pipeline` simulate), and the bit primitives
  (`rotl`, `bswap`, `bit_dup`, `array_to_uint_le`, ...) have native bodies.
- **Native sim runs one clock** and refuses a design whose `@MAIN`s name more than one
  ([Simulation across clocks](../../docs/pypeline_guide.md#simulation-across-clocks)).
  Check multi-clock behavior with HDL simulation or synthesis.
- **Library building blocks don't use global wires:** they compose through arguments and
  returns (or `Feedback` pairs). Global wires are the user's choice at the top level.
- **Wire a design with functions called in a `@MAIN`** where that is enough, not with global
  instances: the order of the calls and assignments shows how data flows. `Inst[f]` is for
  an instance that several modules or clocks must reach, such as a clock crossing or a
  SoC's shared bus.
- **Use stateful functions every cycle, outside `if`s,** and send a request with valid 0
  when idle: a use under an `if` infers a clock enable, which works but hides what the
  hardware does. Pure logic and plain `Reg` writes may sit under an `if`.
- **Never reset RAM contents or the registers beside a RAM** (its address, write-data and
  read-data registers), which can stop block RAM inference. Reset only valid flags, FIFO
  pointers and other control state.
- **Never hardcode a latency:** read `.latency` (an `AUTO_PIPELINE` instance has one), and
  give new pipelined blocks one.
- **Read the critical path, don't guess:** read the failing path in the synthesis log in
  the output directory before changing a design for timing.
- **Measure a circuit's highest clock with a 1 GHz goal,** which no design meets, as the
  compiler does when it times a function (`SYN.INF_MHZ`), and compare designs only at
  that goal. Many tools try less hard at a low goal, so the estimate depends on it,
  whether or not the build meets it: with Vivado, a goal 15% lower gave one design an
  estimate 11% lower. A build with a board's clock as its goal answers only whether that
  clock is met. For a routed Vivado build, synthesize at 1 GHz too, and give place and
  route the real clock: a design synthesized at the board's clock can miss it once routed.
- **Ask whether anything takes the critical path.** Static timing counts every path the
  logic has, such as an address timed through a subtractor that only other operations use, or
  a route from before a register stage to after it. More register stages don't cut such
  a path: give the value logic of its own, or read the register.
- **After a register stage, read only registers.** Where everything waits a clock edge,
  later logic reads the saved state and data, never this cycle's live values, even when
  they are equal. Check every case, faults and skips included: one that goes on in the
  same cycle is a bypass, and the stage cuts nothing. Every simulation passes either way,
  so compare the timing report before and after.
- **Measure the design, not its testbench.** Simulation helpers built as hardware (a
  `sim_print` line buffer, a synthesizable testbench) are real logic that synthesis
  counts. Synthesize the design without them instead of hiding them; console-only output
  can go in a native `@sim_output` callback, which builds nothing.
- **Measure a feature's cost on inputs that use it.** Synthesis removes logic nothing
  observes, and constant inputs (ROM firmware, a tied-off port) can leave a feature
  unobserved: a trap unit built with firmware that never trapped reported the same
  register count with and without it. Give both A/B builds inputs that exercise the
  feature, check that the register count moves, and grep the log for the new block's
  removed or constant-propagated registers.

## Streams and handshakes

The guide's [Common patterns](../../docs/pypeline_guide.md#common-patterns) show each rule.

- **Give a port a ready only if the block honors it.** A block that accepts every input
  takes a plain stream (`make_stream_t`: data and valid), and one that can't hold an
  output until it is taken returns a plain stream. A `make_stream_interface` half whose
  ready the block ignores, or ties to 1, is wrong. A reusable block honors ready; a design
  that knows its reader always takes (one item in flight) may use a plain-stream version.
  A controller that keeps one item in flight may also tie a ready it gives to 1, or
  `sim_assert` a ready it gets instead of waiting on it, with a comment saying why; the
  reusable blocks it instantiates still honor ready.
- **Gate only the valid bit.** Drive `.data` every cycle and compute the valid bit as its
  own named `uint1_t` local (`sending = ...`, then `req.valid = sending`): a reader
  ignores the data while valid is 0, so an `if` around the data builds a mux on every
  data bit for nothing.
- **Write handshake conditions on the ports:** `o.req_if.xfer(req_if)` (or
  `o.req_if.stream.valid & req_if.ready`), not a local copy of the valid bit, so a reader
  sees which interface transfers. Use `INTRF_ASSIGN(o.out_if, in_if)` for passthrough
  interfaces. Comment each state change a handshake causes.
- **Name a request and its reply `req` and `resp`** (request and response), `_in` and
  `_out`, or by their path (`decode_to_execute`).

## Source layout and style

A reader should see from a file's order what is a parameter, what is defined and what is
instantiated, without knowing Pypeline's HDL features.

- **Order a file:** docstring, imports, build parameters, definitions, then wires and
  MAINs.
  - Imports in four groups separated by blank lines: Python's standard library and
    third-party packages; `from pypeline import *`; Pypeline libraries
    (`include/pypeline/`); the design's own modules.
  - Every `param()` together after the imports, with the defaults they derive from each
    other and the checks of their combinations. A factory call that takes a parameter
    goes with the definitions, not next to its `param()`.
  - Definitions: types, constants, `@hw_func`s, helper functions and factory calls
    (`make_*`). They define hardware; a call inside a MAIN instantiates it.
  - Global wires that no MAIN in the file owns (a reset, wires only other files drive or
    read), then each `@MAIN` directly after the wires it owns, with nothing between them
    but the two blank lines ruff-format puts before a `def` and the MAIN's own comment.
- **Capitalize compile-time constants** (`DEPTH = config.depth`), or read them in place
  (`config.depth`), so a reader tells them from wires.
- **Name a helper with logic by what it does** (`saturate_sum`), and keep logic in the
  block it belongs to: a helper named like a type or a constructor (`stage_out()`) hides
  logic from a reader tracing a path.
- **Comment by section and line, link for depth:** a short comment over each block of a
  MAIN or function (the inputs it gathers, the instance, the outputs it wires) and on a
  line whose meaning isn't plain. Link to the docs (`guide.md#anchor`) instead of
  explaining at length in comment blocks or docstrings.
- **Simulation output and checks use `sim_print`, `sim_assert` and `sim_finish`** in
  hardware code, so they also run in VHDL simulation. A `@sim_output` with plain `print`
  or `assert` needs a reason, such as state that would otherwise become hardware (a line
  buffer), given in a comment. Put the output with the hardware it observes (a device
  prints its own pins' changes), not in a top behind a condition on one program.
- **Name arguments where the name adds meaning.** Pass them positionally in a
  one-argument call, when they are named like the parameters (`foo(a, b)`, not
  `foo(a=a, b=b)`) and when their roles are plain (`max(a, b)`), struct constructors
  included. Keep keywords for flags, constants and same-typed values whose order isn't
  evident. Define functions without a `*` marker.
