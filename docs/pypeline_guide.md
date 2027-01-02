# Pypeline HDL Language Guide

This guide describes the Pypeline language: its syntax, types and libraries, and what each
construct means in hardware. To install and run `pypelinec`, start with the
[README](README.md); its [Tools & CLI](README.md#tools--cli) section covers commands,
build modes, synthesis tools and output files. Coming from the PipelineC C front end?
[pipelinec_to_pypeline.md](pipelinec_to_pypeline.md) translates its patterns.

## Table of Contents

**Part I — The language**

1. [What is Pypeline?](#what-is-pypeline)
2. [Worked Example: VGA Test Pattern](#worked-example-vga-test-pattern)
3. [Digital Logic Basics](#digital-logic-basics)
4. [Python vs Hardware Execution](#python-vs-hardware-execution)
5. [Simulation](#simulation)
6. [Top-Level Entry Points](#top-level-entry-points)
    - [MAINs made in code: `MAIN(fn, name=...)`](#mains-made-in-code-mainfn-name)
7. [Your First Hardware Function](#your-first-hardware-function)
8. [Calling Functions](#calling-functions)
9. [Registers: `Reg[T]`](#registers-regt)
10. [Feedback Wires: `Feedback[T]`](#feedback-wires-feedbackt)
11. [Bit Manipulation](#bit-manipulation)
12. [Basic Types](#basic-types)
13. [Build Parameters: `param()` and `-D`](#build-parameters-param-and--d)
14. [Parametric Hardware with Factory Functions](#parametric-hardware-with-factory-functions)
15. [Factory-Generated Types](#factory-generated-types)
16. [Custom Operators](#custom-operators)
17. [Global Signals](#global-signals)
    - [`Inst[f]` — global instances](#instf--global-instances)
    - [`Fifo[T]` — global FIFOs](#fifot--global-fifos)

**Part II — Temporal behavior**

18. [Resets](#resets)
19. [Multi-Cycle Paths: `MULTI_CYCLE[...]`](#multi-cycle-paths-multi_cycle)
20. [Automatic (HLS-like) Implementation](#automatic-hls-like-implementation)
    - [`AUTO_PIPELINE(...)`](#auto_pipeline)
      - [`AUTO_PIPELINE_RAM`](#auto_pipeline_ram)
    - [`AUTO_MULTI_CYCLE(...)`](#auto_multi_cycle)
    - [`AUTO_COMB_AREA_OPT(...)` / `AUTO_COMB_DELAY_OPT(...)` (Experimental)](#auto_comb_area_opt--auto_comb_delay_opt-experimental)
    - [`AUTO_FSM(...)` (Experimental)](#auto_fsm-experimental)

**Part III — Ports and streams**

21. [Keep-Tagged Lanes: `kept_data_bus_t`](#keep-tagged-lanes-kept_data_bus_t)
22. [N-Dimensional Stream Fragments: `ndarray_fragment_t`](#n-dimensional-stream-fragments-ndarray_fragment_t)
23. [Streams: `stream_t`](#streams-stream_t)
24. [Bidirectional Ports: `@interface`](#bidirectional-ports-interface)
25. [AXI-Stream: `axis_t`](#axi-stream-axis_t)
26. [Byte-Stream Serialization: `make_serializer` / `make_deserializer`](#byte-stream-serialization-make_serializer--make_deserializer)
27. [Struct ↔ AXI-Stream: `make_axis_to_type` / `make_type_to_axis`](#struct--axi-stream-make_axis_to_type--make_type_to_axis)
28. [Host Type Export Declarations](#host-type-export-declarations)
29. [FIFOs: `make_stream_fifo`](#fifos-make_stream_fifo)
30. [RAMs: `make_ram` / `make_stream_ram`](#rams-make_ram--make_stream_ram)
31. [Skid Buffers: `make_skid_buffer`](#skid-buffers-make_skid_buffer)
32. [Pipelined Stream Wrappers: `make_stream_auto_pipeline`](#pipelined-stream-wrappers-make_stream_auto_pipeline)
33. [Multi-Cycle Stream Wrapper: `make_stream_multi_cycle`](#multi-cycle-stream-wrapper-make_stream_multi_cycle)
34. [Combinational Optimization Stream Wrappers: `make_stream_auto_comb_area_opt` / `make_stream_auto_comb_delay_opt` (Experimental)](#combinational-optimization-stream-wrappers-make_stream_auto_comb_area_opt--make_stream_auto_comb_delay_opt-experimental)
35. [Stream Wrapper for AUTO_FSM: `make_stream_auto_fsm` (Experimental)](#stream-wrapper-for-auto_fsm-make_stream_auto_fsm-experimental)
36. [Stream Performance Measurement: Probes & Bottlenecks](#stream-performance-measurement-probes--bottlenecks)

**Part IV — Multiple clock domains**

37. [Clock Domains](#clock-domains)
38. [Async Wires: `Wire[T, ASYNC]`](#async-wires-wiret-async)
39. [Clock-Crossing FIFOs](#clock-crossing-fifos)
40. [Building and Simulating Multi-Clock Designs](#building-and-simulating-multi-clock-designs)

**Part V — Escape hatches**

41. [Raw VHDL Passthrough: `vhdl()`](#raw-vhdl-passthrough-vhdl)
42. [Fixed User Pipelines: `@pipeline_latency`](#fixed-user-pipelines)
43. [Just-Wires Synthesis Hint: `@wires`](#just-wires-synthesis-hint-wires)

**Part VI — Reference**

44. [Simulation Reference](#simulation-reference)
45. [DSP: Filters & Signal Conditioning](#dsp-filters--signal-conditioning)
46. [RISC-V CPU](#risc-v-cpu)
47. [Source Naming Rules](#source-naming-rules)
48. [Limitations / Not Yet Supported](#limitations--not-yet-supported)

---

## What is Pypeline?

Pypeline describes digital hardware in Python. A design file is a regular Python module:
module-level code (constants, type definitions, helper factories) runs as plain Python
when the design is loaded, and functions whose arguments and return value carry type
annotations describe hardware circuits, which the compiler translates into VHDL.

**A hardware function is a circuit module, not a subroutine.** Its arguments and return
value are ports, its local variables are wires, and every line of its body describes
combinational or sequential logic. Pure (combinational) functions can be pipelined
automatically: you write the dataflow, and the tool inserts registers where they are
needed to meet the target clock frequency.

Pypeline is actively evolving; see [Limitations](#limitations--not-yet-supported) for
known gaps.

---

## Worked Example: VGA Test Pattern

A complete design that draws a colour test pattern on a VGA monitor:
[examples/pypeline/vga_test_pattern.py](../examples/pypeline/vga_test_pattern.py). Each
piece it uses is explained in its own section later; the walkthrough links to them.

### Imports

```python
from pypeline import *

import board.arty.part35t          # sets PART for the Arty A7-35T
import board.arty.vga_pmod_ja_jb as board_vga   # board-level output wires

from vga.types import vga_timing_signals_t, vga_12bpp_t
from vga.timing import make_vga_timing, VGA_640_480

vga_timing = make_vga_timing(VGA_640_480)  # factory: produces a timing generator function
```

`PART(...)` (called inside `board.arty.part35t`) sets the FPGA target device — see
[Top-Level Entry Points](#top-level-entry-points).
`vga_timing_signals_t` and `vga_12bpp_t` are struct types — see [Basic Types](#basic-types).
`make_vga_timing` is a factory closure — see
[Parametric Hardware with Factory Functions](#parametric-hardware-with-factory-functions).
Calling it with a resolution spec produces a hardware function (`vga_timing`) that
generates VGA sync signals and pixel coordinates.

### Code that runs during design import

Module-level Python in a design (factory calls, `make_ram(init=...)`, `MAIN()`, `param()`,
a helper that compiles firmware) runs on **every import** of the design, and one
`pypelinec` run imports it several times: a build imports it again once it knows a
pipeline's depth, and native simulation imports it for its own run. So import-time code
must be repeatable: given the same inputs, it builds the same hardware and leaves nothing
behind that breaks the next import. Running a compiler again is fine. These are not:

- appending to a file, or counting across imports;
- writing to a fixed shared path that a build in another `--out_dir` may be writing too
  (use a private temporary directory);
- results that depend on the time or on randomness;
- changing state in modules that are not imported again (`pypeline`, the standard
  library, installed packages).

Keep the files an import reads unchanged while a build runs: a later pass that reads
other contents builds other hardware. There is no way to run import-time code once per
build. Call a firmware helper on every import, right before passing its image to
`make_ram(init=...)` (the same sources give the same image), and do anything that must
happen exactly once in the script that launches `pypelinec`.

**Declare the files the import reads.** A repeat build of the same top is
[up to date](README.md#output-directories---out_dir) only while the files it read are
unchanged. The build tracks its Python files itself; declare any other file the import
reads (a ROM image, the sources a firmware helper compiles) with `depends_on`:

```python
from pathlib import Path
from pypeline import depends_on

words_file = depends_on(Path(__file__).with_name("rom_words.txt"))
words = [int(w) for w in words_file.read_text().split()]
rom = make_ram(uint8_t, 4, ports=("r",), read_latency=0, init=words)
```

`depends_on(path)` returns `path`, so it can wrap the read: `depends_on(p).read_text()`,
or `open(depends_on(p))`. Once a declared file changes, the next build of that top builds
again, and a testbench simulated on the earlier build refuses to run. Declare inputs, not
generated files: a firmware helper declares the sources it passes to gcc, not the ELF it
writes (the
[RISC-V firmware helper](../include/pypeline/riscv/pypeline_riscv_guide.md#building-firmware)
does this). After editing a file the import reads without declaring it, build with
`--rebuild`. For setup and checks that belong to a simulation, use
[simulation hooks](#initial--final--startend-of-run-hooks).

### Combinational pixel function

```python
def test_pattern(sig: vga_timing_signals_t) -> vga_12bpp_t:
    r: uint4_t = sig.pos.x[7:4]          # upper 4 bits of X coordinate
    g: uint4_t = sig.pos.y[7:4]          # upper 4 bits of Y coordinate
    b: uint4_t = sig.pos.x[3:0] ^ sig.pos.y[3:0]   # XOR diagonal
    out_r: uint4_t = 0
    out_g: uint4_t = 0
    out_b: uint4_t = 0
    if sig.active:          # only output colour inside the visible region
        out_r = r
        out_g = g
        out_b = b
    return vga_12bpp_t(r=out_r, g=out_g, b=out_b, hs=sig.hsync, vs=sig.vsync)
```

- `sig.pos.x[7:4]` — bit-slice of the X pixel coordinate; see
  [Bit Manipulation](#bit-manipulation).
- `sig.active` — hardware `if`, synthesised as a MUX: colour inside the image, black
  outside; see [Your First Hardware Function](#your-first-hardware-function).
- `vga_12bpp_t(...)` — compound struct initialiser; see [Basic Types](#basic-types).

### Top-level entry point

```python
@MAIN(vga_timing.pixel_clk_mhz)   # frequency comes from the resolution spec
def vga_test_pattern():
    sig = vga_timing()             # call the timing generator (stateful — contains registers)
    px  = test_pattern(sig)        # compute pixel colour (combinational)
    board_vga.vga_pmod = px        # drive the board's output wire
    capture_pixel(sig, px)         # @sim_output — invisible to the hardware compiler
```

`@MAIN(mhz)` declares a top-level entry point with a frequency constraint — see
[Top-Level Entry Points](#top-level-entry-points).
`vga_timing()` is a hardware function call (submodule instance) that contains
registers — see [Registers: `Reg[T]`](#registers-regt).
`board_vga.vga_pmod` is a `Wire[T]` declared in the imported board file; assigning to it
drives the FPGA pins — see [Global Signals](#global-signals).

### Simulation display

```python
@sim_output
def capture_pixel(sig, px):
    # accumulate pixels into a numpy array and refresh a matplotlib window
    ...
```

`@sim_output` marks a simulation-only function
([`@sim_output`](#sim_output--side-effects-once-per-cycle)): the hardware compiler skips
it, and simulation calls it once per clock cycle. One frame of 640×480 video is
800 × 525 = 420,000 cycles, so this simulates one frame:

```
pypelinec examples/pypeline/vga_test_pattern.py --sim --comb --run 420000
```

### Reference: HDL concept → Pypeline syntax

For readers coming from a traditional HDL (or the PipelineC C front end):

| HDL concept | Pypeline syntax |
|---|---|
| Flip-flop | `Reg[T]` |
| Wire | `Wire[T]`, or a plain local variable |
| Clock domain | `@MAIN` |
| Module | `@hw_func` (or any type-annotated function) |
| Input / output port | `Input[T]` / `Output[T]`, or a function argument / return value |
| Combinational logic | A plain function (no `Reg`/`Feedback`) |
| State machine | `AUTO_FSM(...)`, or a hand-written `Reg[state_t]` FSM with `match state:` |

### Reference: Python construct → hardware meaning

| Python construct | Meaning | Restriction |
|---|---|---|
| `if` / `else` | Multiplexer selecting between both elaborated branches | No early return from inside a branch ([#343](https://github.com/JulianKemmerer/PipelineC/discussions/343)) |
| `match` / `case` | First matching case wins, using the same MUX chain as `if` / `elif` | [Value patterns, alternatives, wildcards and guards](#match--ifelif-chain) |
| `for range(N)` | Unrolled N times at compile time | `N` must be a compile-time constant ([#344](https://github.com/JulianKemmerer/PipelineC/discussions/344)) |
| `while` | Unrolled at compile time | Condition must be compile-time evaluable ([#344](https://github.com/JulianKemmerer/PipelineC/discussions/344)) |
| Function call | Instantiates a hardware submodule | Each call site is a distinct instance |
| `record[name]`, `record[name] = value` | Reads or writes a [struct field](#struct-types) | The field name must be known at elaboration |
| Assignment | Drives a wire/register | — |
| Ternary (`a if c else b`) | Same MUX as `if`/`else`, as an expression | — |
| `return` | Declares the module's output port(s) | At most one, as the final top-level statement ([#343](https://github.com/JulianKemmerer/PipelineC/discussions/343)) |
| Augmented assignment (`+=`, etc.) | Sugar for `x = x <op> y` | — |
| `and` / `or` | Boolean combine, each operand normalised to `uint1_t` | Result is always `uint1_t` |

---

## Digital Logic Basics

This section is a brief primer for readers new to hardware description languages.
Skip ahead if you already know VHDL or Verilog.

### The clock

Digital circuits are driven by a periodic clock signal.
Every clock cycle — typically nanoseconds — all flip-flops sample their inputs and latch
new values simultaneously.
Everything that happens *between* two clock edges is **combinational logic**:
pure boolean/arithmetic computation with no memory.

### Combinational logic

A circuit that computes an output purely from its current inputs, with no stored state,
is called combinational.
It is the hardware equivalent of a pure function: same inputs always produce the same
output, instantaneously.

```python
def add(a: uint32_t, b: uint32_t) -> uint32_t:
    return a + b
```

### Registers (sequential logic)

A register is a flip-flop: it stores one value and updates it on every clock edge.
Functions that contain registers are **sequential** — their output depends on past history
as well as current inputs.

```python
@hw_func
def counter(increment: uint1_t) -> uint32_t:
    count: Reg[uint32_t]   # register, initialised to 0 at power-on
    if increment:
        count = count + 1
    return count
```

`count` reads its stored value at the start of each clock cycle and writes a new value
that will be latched at the next clock edge.

### Wires

Local variables inside a hardware function are **wires**: named signal paths that carry a
value from one point in the circuit to another within the same clock cycle.
They have no memory; they are recomputed fresh every cycle.

### The execution model

From a user's perspective:
- Each clock cycle the `@MAIN` function (and everything it calls) runs once.
- Registers hold their value from the *previous* cycle; their new value is committed at
  the *end* of the cycle.
- Everything else is combinational and happens "instantly" within the cycle.

---

## Python vs Hardware Execution

**Python runs the elaboration; hardware is what the annotated function describes.**
Every rule in this section follows from that:

- **Module-level code runs once, at elaboration time.** Constants, type definitions and
  factory calls are not hardware; they are the Python that produces hardware.
- **Calling a hardware function instantiates it.** Two calls are two separate circuits
  with independent state ([Calling Functions](#calling-functions)).
- **`if`/`else` on a hardware value becomes a MUX,** not a branch: both arms become
  logic, and a multiplexer picks between their results every cycle. A runtime
  `match` selects its first matching case with the same chain of multiplexers
  ([Control flow](#control-flow)).
- **`for`/`while` loops unroll at elaboration time.** The loop variable is a plain Python
  value, and the body is emitted once per iteration.
- **Registers have cycle semantics.** A `Reg[T]` read returns the value latched at the
  previous clock edge, and the value written by the end of the cycle is latched at the
  next one ([Registers](#registers-regt)).

### What compile-time Python may do

Because module-level code runs before any hardware exists, it can do what a hardware
function's body cannot:

- build specialized hardware with [factories](#parametric-hardware-with-factory-functions),
  ordinary Python functions that return a hardware function or type;
- generate types on demand: `make_uint_t(N)`, `make_fixed_t(I, F)`, a factory-built
  `@struct`;
- compute constants and lookup tables with any Python (comprehensions, math, numpy);
- introspect types: `T.typeof(field)`, `hw_arg_types(func)`, `hw_return_type(func)`.

None of this is hardware by itself; it makes the functions, types and constants that
become hardware when a hardware function uses them.

### Glossary

| Term | Meaning in this guide |
|---|---|
| Factory | A plain Python function (usually a closure) that returns a hardware function or type, specialized by its arguments |
| Decorator | `@hw_func`, `@MAIN`, `@struct`, ...: Python syntax that tags a function or class for the compiler |
| Register | A flip-flop: stores one value and updates on the clock edge (`Reg[T]`) |
| Wire | A signal with no memory, recomputed every cycle (a local variable, or `Wire[T]`) |
| MUX | A multiplexer: the hardware an `if` or ternary compiles to |
| Port | An input or output of a hardware module: an argument, the return value, or `Input[T]`/`Output[T]` |
| Elaboration time, compile time | When plain Python runs: module-level code, factories, loop unrolling |
| Native simulation | Python simulation of the Pypeline source (`sim_call`, or `pypelinec --sim`) |
| VHDL simulation | A simulator such as GHDL running the generated VHDL |

Native and VHDL simulation should always agree; this guide says where they can differ.

---

## Simulation

Pypeline source can be simulated directly in Python: one function at a time with
`sim_call`, or a complete design with `pypelinec --sim`
([Simulation](README.md#simulation) in Tools & CLI). This section covers the basics;
[Simulation Reference](#simulation-reference) covers testbench functions, console output,
waveforms and simulation models.

### `@hw_func`

Decorate hardware helper functions with `@hw_func`. Simulation needs it on a function
with registers (`Reg[T]` or `Feedback[T]`), and it is harmless on a combinational one.
`@MAIN` implies `@hw_func`.

```python
from pypeline import hw_func, uint32_t, Reg

@hw_func
def accumulator(data: uint32_t) -> uint32_t:
    acc: Reg[uint32_t]
    acc = acc + data
    return acc
```

### `sim_call` — single-function simulation

```python
from pypeline import sim_call, sim_reset

sim_reset()                          # power-on state, non-zero initial values included
r0 = sim_call(accumulator, 10)       # cycle 1: acc=0+10, returns 10
r1 = sim_call(accumulator, 5)        # cycle 2: acc=10+5, returns 15
assert (r0, r1) == (10, 15)
```

Each `sim_call` advances the function by one clock cycle; call `sim_reset()` at the start
of each independent test. Each call site of a stateful function keeps its own registers,
as in hardware ([Each call site is a separate instance](#each-call-site-is-a-separate-instance)).
`sim_zero(T)` builds the typed zero an uninitialized `Reg[T]` starts with, for any scalar,
struct or array type (the first member, for an `@enum`), `sim_zero_bits(T)` the value whose
bits are all 0, which an unwritten RAM holds, and `sim_wire_reset()` clears only the global
wires' values.

> ⚠ Simulation tells call sites apart by source line: two calls to one stateful function
> on one line, such as `accumulator(a) + accumulator(b)`, share one register in
> simulation but are two in hardware
> ([#353](https://github.com/JulianKemmerer/PipelineC/issues/353)). Put each call on its
> own line.

### Testbenches

A design with several `@MAIN`s, or with global wires, is simulated as a whole: each
cycle, the simulator evaluates the `@MAIN`s until the global wires settle, then commits
the registers. A combinational loop that does not settle within 10,000 iterations is an
error.

Keep the hardware top, with its real input and output ports, in its own file, and import
it from a testbench. Build the top, then simulate the testbench in the top's output
directory (`pypelinec tb.py --sim --run all --out_dir <the top's>`): the testbench runs
on the latencies that build chose, without building anything itself
([Simulating a testbench on built hardware](README.md#simulating-a-testbench-on-built-hardware)).

---

## Top-Level Entry Points

### `@MAIN`

`@MAIN` marks a function as a top-level entry point: the generated top level holds one
instance of it, and it and everything it calls run on one clock.

Declare design entry points as module-level functions with `@MAIN`. To configure
the hardware they call, pass [build parameters](#build-parameters-param-and--d)
or values derived from them to factories at module level.

```python
from pypeline import MAIN, Reg, uint1_t, uint32_t

@MAIN
def blink() -> uint1_t:
    cnt: Reg[uint32_t]
    cnt = cnt + 1
    return cnt[23]   # bit 23 of a counter blinks an LED
```

Each argument of a `@MAIN` function becomes a top-level input port named
`<main>_<argument>`, and its return value an output port named `<main>_return_output`
(`blink_return_output` above). See
[Top-level ports and clocks](README.md#top-level-ports-and-clocks) for every kind of port
a design can have.

Native simulation has nothing to drive those argument ports with, so they read as zero
every cycle (it prints a notice saying so), and the return value is not observed. To
give a design stimulus and check its results in simulation, use `Input[T]`/`Output[T]`
globals with [`@sim_input`](#sim_input--driving-simulation-inputs) and `@sim_output`,
called from a `@MAIN` or made into [`@MAIN`s of their own](#simulation-only-mains).

### Frequency constraint

Pass the target clock frequency in MHz:

```python
@MAIN(100.0)
def my_design(x: uint32_t) -> uint32_t:
    ...

@MAIN(mhz=25.0)        # keyword form
def vga_pixel_gen():
    ...
```

The rate names the `@MAIN`'s clock (its port is `clk_100p0`) and is the goal a
timing-driven build meets ([What the Tool Does](README.md#what-the-tool-does)).

### MAINs made in code: `MAIN(fn, name=...)`

`MAIN` can also be called on a function. This form is mainly for libraries and
generators that create entry points themselves. For example, a build parameter
can select how many separate lane MAINs the design generates.

```python
from pypeline import MAIN, Reg, Wire, hw_func, param, uint8_t

LANES = param("LANES", 4, choices=(1, 2, 4, 8))
counts: Wire[uint8_t[LANES]]

def make_lane(i):
    @hw_func
    def lane():
        n: Reg[uint8_t]
        counts[i] = n
        n += i + 1
    return lane

lanes = [MAIN(make_lane(i), name=f"lane{i}") for i in range(LANES)]
```

Each call makes one `@MAIN`: four entities by default, `lane0` to `lane3`, each with its own
counter. `MAIN(fn, name="rx", mhz=100.0)` also gives a rate, and
`MAIN(fn, name="rx", clock=eth_clk)` a [clock](#declaring-a-clock-make_clock). The decorator takes `name=`
too: `@MAIN(name="top0")`, `@MAIN(100.0, name="top0")`.

**Names.**
- Without `name=`, a `@MAIN` is named after its function: `lane` above. In an imported
  module the name gets the module's prefix (`io_lane`), as a `@MAIN` def's does. A
  function with its own [`@hw_func(name=...)`](#naming-factory-produced-hardware-name)
  keeps that name.
- `name=` is used exactly as written, with no module prefix. It follows the same
  identifier rules as `@hw_func(name=...)`.
- The name starts the MAIN's port names: `lane0_<argument>` and `lane0_return_output`.
- Two `@MAIN`s with one name are an error that names both and asks for `name=`. Names
  that differ only in case count as one, as in VHDL. So lanes made in a loop each need a
  `name=`. A `@MAIN` named like another function of the design is an error too.
- A name must not change between runs of the design: the build runs it more than once,
  and simulation after a build finds each `@MAIN` by its name.

**Where.**
- Call `MAIN()` in code that runs while the design is imported: at module level, in a
  loop, or in a factory or library function the design calls.
- Calling it from a hardware function or a simulation hook is an error, because by then
  the design's `@MAIN`s have been collected.
- Each `@MAIN` needs a function of its own. Passing one function to `MAIN()` twice is an
  error: call the factory once per `@MAIN`.

**Wires.** A made `@MAIN` uses global wires like any function. It can use the wires
declared in its function's own module, `module.w` for a module that module imports, and
the wires of a module the factory is given (`make_writer(ports)`, then `module.w` in the
body; see [`Wire[T]`](#wiret--shared-combinational-signal)). So a factory in a library
reaches the wires of the design that calls it only through a module the design passes
it, or is written in the design's own module.

**Simulation.** Native simulation runs every `@MAIN`, including made ones. Each keeps its
own registers and [`@sim_model`](#sim_model--python-simulation-models-for-hardware-functions)
state, even when two are made by one factory from one source line.

### FPGA target device

Call `PART()` once at module level to tell the synthesiser which device to target:

```python
from pypeline import PART

PART("xc7a35ticsg324-1l")   # Arty A7-35T
```

The part also determines the compatible synthesis backend. To make the backend the
source-level declaration and use its default part, call `SYN_TOOL()` instead:

```python
from pypeline import SYN_TOOL

SYN_TOOL("quartus")   # builds on Quartus, part 5CEBA4F23C8
```

Declare at most one `PART()` and one `SYN_TOOL()` per design. When both are present,
they must describe a compatible pair. See [Synthesis backends and target
selection](README.md#synthesis-backends-and-target-selection) for supported backend
names, default parts, and command-line selection rules.

### Elaboration context: clock and target information

Inside a `@hw_func`, a `@MAIN`, or a Python helper evaluated from one of their bodies,
read the current build context through `context`:

```python
from pypeline import context, hw_func, uint32_t
from uart.uart_mac import uart_clks_per_bit

@hw_func
def bit_period() -> uint32_t:
    clocks_per_bit = uart_clks_per_bit(context.clock.mhz, 115200)
    return clocks_per_bit
```

`context.clock.mhz` and `context.clock.name` describe the MAIN's declared clock domain.
`context.part` is the selected part string or `None`; `context.syn_tool` is the selected
backend name (for example, `"vivado"`), or `"pyrtl"` when no target selects another
backend. Target values include source `PART()` / `SYN_TOOL()` declarations and compatible
`--part` / `--syn_tool` options. `context.is_sim` is `True` in a fresh native or HDL
`--sim` run and `False` in a regular build.

These are read-only Python values used while the compiler elaborates a hardware body.
They do not become hardware ports. A hardware function that reads context, directly or
through a Python helper, is specialized automatically for each context that uses it, so
one ordinary `@hw_func` can serve MAINs in different clock domains without receiving the
device information as a hardware argument. A `make_*` factory called at module import
does not have a context; use a factory only when the design needs explicit configuration
or distinct source-level functions.

`context.clock` needs a resolved clock. An explicitly clocked `@MAIN(clk)` always has
one. A bare `@MAIN` can inherit one from independent plain-wire connections to an
explicitly clocked MAIN or a wire with a clock marker, and a global instance `Inst[f]`
gets its users' clock the same way. Inference follows statically
named helpers. Use an explicit clock if Python selects the wiring dynamically.
If the clock itself selects the only possible source, or the wire graph reaches more
than one clock, elaboration reports a circular or ambiguous clock and recommends
`@MAIN(clk)`.

Use context for physical implementation details such as UART divisors and wrappers around
device primitives. Keep general algorithm and area/latency choices independent of the
clock rate. Pypeline explores those tradeoffs automatically using measured timing.
`context.clock.mhz` keeps the declared domain rate even when the compiler uses a
different timing goal to measure the design.

Fresh native simulations and GHDL `--sim` elaborations see `context.is_sim=True`. A native
simulation that replays a built design keeps the recorded value for that hardware.
Testbench-only code sees `True`. A testbench that omits the target inherits the recorded
part and backend. When `--sim` and `--pins` are combined, the driver first
elaborates and simulates with `True`, then elaborates again with `False` for the device
build, so a simulation-only implementation cannot be carried into the bitstream.

### Naming a clock with `make_clock`

By default the clock of `@MAIN(mhz)` is a top-level port named after its rate, such as
`clk_100p0`. To bring a clock in on a pin with a fixed name, for example to match a board
constraints file, bind a clock from `make_clock` to a global `Input[uint1_t]`: the pin
replaces the rate-derived port.

```python
from pypeline import MAIN, Input, uint1_t, make_clock

# External clock on a fixed-name port (e.g. to match a board constraints file)
pll_clk: Input[uint1_t] = make_clock(85.0)

@MAIN(85.0)
def solution(x: uint1_t) -> uint1_t:
    ...
```

`make_clock(85.0)` is the unnamed 85 MHz clock, the one `@MAIN(85.0)` runs on. A clock bound
to a pin must be the clock of some `@MAIN`, and a clock has one pin: two clocks of one rate
on two pins need names, `make_clock(85.0, name=...)`. A clock bound to a `Wire[uint1_t]` is
driven by logic instead ([Clocks made by logic](#clocks-made-by-logic)); a clock cannot be
bound to an `Output[T]`. Named clocks, board clocks and moving data between clocks are
covered in [Part IV — Multiple clock domains](#part-iv--multiple-clock-domains).

---

## Your First Hardware Function

### Functions as modules

A Python function with type annotations on its arguments and return value is a hardware
module.

```python
from pypeline import uint32_t

def add(a: uint32_t, b: uint32_t) -> uint32_t:
    return a + b
```

This describes a combinational adder: two 32-bit input ports, one 32-bit output port,
and the logic `output = a + b`.

A type is always written as the type itself, never as a string: `a: "uint32_t"` is an
error, here and everywhere else a type goes.

### Void functions

A function with no return annotation and no `return` statement is void — it has outputs
only via global signals (see [Global Signals](#global-signals)).

```python
def drive_leds(val: uint8_t):   # no return type → void
    leds_out = val
```

### Local variables

Local variables that are assigned from hardware expressions become wires — they carry
a value within the current clock cycle:

```python
def saturate(x: uint8_t, limit: uint8_t) -> uint8_t:
    result: uint8_t = x
    if x > limit:
        result = limit
    return result
```

Annotating a local variable (`result: uint8_t`) declares it with an explicit type.
The annotation is optional if the type can be inferred from the right-hand side.

A local has one type: its annotation, or the type of the first value assigned to it. A
later integer value is truncated to that type, so `total = a` then `total = total + b`
keeps `a`'s width. A declaration that runs again, such as one inside an unrolled loop,
repeats the type and starts the local again at zero or at its initializer.

> ⚠ **Not everywhere yet:** an unannotated local assigned a wider value, a repeated
> struct declaration with no initializer, and a local assigned a value of another struct
> type behave differently in native simulation and in hardware. Annotate a local whose
> value can grow, give a repeated struct declaration an initializer, and use a new name
> for a value of another type. See
> [#425](issues_inventory.md#issue-425).

### Control flow

#### `if` / `else` → hardware MUX

An `if` statement with a runtime condition does **not** branch in the traditional sense.
Both branches are elaborated into hardware; a multiplexer selects the result based on the
condition each clock cycle.

```python
def abs_val(x: int32_t) -> int32_t:
    result: int32_t = x
    if x < 0:
        result = -x
    return result
```

> **Required:** a hardware function may have **at most one** `return` statement, and it
> must be the function's final top-level statement — there is no early return from
> inside an `if`/`else` branch. To make a value conditional, assign to a variable in
> each branch (as above) and return it once at the end.

> ⚠ **Declare the variable before the `if` or `match`.** A local first assigned inside the arms
> of either runtime statement is unknown after it, even when every arm assigns it, and the
> build stops with `Unknown name`. Native simulation accepts it. Write
> `result: int32_t` (or `result: int32_t = x`, as above) first. A ternary that
> introduces a name, `out = a if c else b`, needs its annotation for the same reason.
> When the arms assign constants instead (`k = 3` and `k = 4`, or `k = 3 if c else 4`),
> the build doesn't stop: the hardware always holds the last arm's constant, while
> native simulation follows the condition. Declaring `k: uint8_t` first fixes this too.
> A plain constant before the statement is no declaration: after `k = 0`, `if c: k = x`
> also builds, and the hardware's `k` is always 0. Write `k: uint8_t = 0`.
> See [#411](issues_inventory.md#issue-411).

#### `match` → `if`/`elif` chain

Match a hardware value against integer literals, dotted integer constants, or
enum members. An integer subject can match an enum member by its encoding.
The [RV32I decoder](../include/pypeline/riscv/pypeline_riscv_guide.md#the-datapath)
uses this to recognize opcodes and reject reserved encodings. Use `|` to group
values. A guard (`if`) can decline a case and let a later case match the same
value. Write enum members as `state_t.IDLE` because Python treats a bare
`IDLE` as a capture.

```python
result: uint8_t = 0
match command:
    case 1 | 2 if enabled:
        result = 10
    case 1:
        result = 20
    case _:
        result = 30
```

The subject is evaluated once. The first matching case whose guard is true
runs. With no matching case, execution continues after the statement.
An unguarded `case _:` supplies a default. For an enum, you can name the
final state explicitly. When every pattern names members of that enum,
unguarded cases cover every member, and the last case is unguarded, the last
case supplies the default in hardware.
Assignments and the single final `return` follow the same rules as for `if`.

#### Ternary expression

```python
out: uint8_t = a if condition else b    # equivalent to the if/else above
```

> ⚠ **Both branches must have the same type.** A bare integer literal gets its minimum
> width, and native simulation doesn't check widths here, so a mixed-width ternary
> simulates fine and fails only when the VHDL is built. Give a bare constant a typed
> local first:
> ```python
> zero32: uint32_t = 0
> flag_bit: uint32_t = STATUS_ADC_CLIP     # infers uint1_t if left bare
> bits: uint32_t = flag_bit if clipped else zero32
> ```

#### Augmented assignment

`+=`, `-=`, `*=`, `<<=`, `>>=`, `|=`, `&=` and `^=` are supported and expand to the equivalent binary operation:

```python
total: uint32_t = 0
total += arr[0]   # equivalent to: total = total + arr[0]
```

The target can be any assignable path, not just a name: an array element, a struct field
or a nested path, including on `Reg[T]` and `Feedback[T]` values. As with the expanded
form, the result is truncated to the target's declared type. Simulation and hardware agree
on this:

```python
count: Reg[uint8_t] = 254
hist: Reg[uint8_t[4]]
pkt: Reg[pkt_t]
count += 1            # 254, 255, 0, 1, ... (wraps at uint8_t)
hist[bin] += 1        # hist[bin] = hist[bin] + 1, variable index
pkt.stats.len += 4    # nested struct field
```

A register's new value is visible only after the clock edge. This holds for `+=` as much
as for plain assignment, and for writes to function parameters too: a callee's writes to its
arguments never reach the caller's values.

#### Boolean operators

Python's `and` / `or` keywords work in hardware conditions.
Each operand is normalised to `uint1_t` (non-zero → 1, zero → 0) before combining:

```python
if (x > 0) and (y < 100):   # both conditions must be true
    ...

if valid or overflow:         # either condition triggers the branch
    ...
```

This is equivalent to `(x > 0) & (y < 100)` with each side coerced to 1 bit.
The result type is always `uint1_t`.

#### `for` / `while` → loop unrolling

Loops are **fully unrolled at compile time**. The loop variable is a plain Python value,
not a hardware signal: usually an int, but anything Python can iterate works (a tuple or
list, also of tuples unpacked into the target, a `dict`, a `str`, `enumerate(...)`,
`zip(...)`, a generator expression). The compiler emits one copy of the body per
iteration.

```python
def sum_array(arr: uint32_t[4]) -> uint32_t:
    total: uint32_t = 0
    for i in range(4):        # unrolled 4 times; i is 0, 1, 2, 3 at elaboration time
        total = total + arr[i]
    return total

def sum_scaled(arr: uint32_t[3]) -> uint32_t:
    total: uint32_t = 0
    for i, scale in [(0, 2), (1, 3), (2, 4)]:   # tuple target, tuple-valued iterable
        total = total + arr[i] * scale
    return total
```

`while` loops work the same way: the condition may only use plain Python values, not
hardware signals. The loop body can contain hardware expressions, but the loop control
(the range, the condition, the loop variables) is always plain Python
([#344](https://github.com/JulianKemmerer/PipelineC/discussions/344) discusses loops over
several clock cycles).

- Declare [registers](#declaration) and [feedback wires](#feedback-wires-feedbackt) before the loop:
  in its body they are an error. An ordinary local can be declared in the body, with the
  same type in every iteration.
- Don't iterate a `set` or `frozenset`: its order can change between runs. Iterate
  `sorted(...)` of it instead.
- A `while` loop unrolls at most 65,536 iterations; past that it counts as a loop that
  never ends.
- Starred loop targets such as `for first, *rest in items` are not supported
  ([#345](https://github.com/JulianKemmerer/PipelineC/discussions/345)).

---

## Calling Functions

### Functions call functions

Calling a hardware function from another hardware function **instantiates** it as a
submodule.
Each call site in the source corresponds to a distinct hardware instance.
The docs say it this way: a function use instantiates a module, and a use inside an `if`
clock-enables that instance for the cycles the condition holds
([Clock enable via `if` around a call](#clock-enable-via-if-around-a-call)). Nothing is
called at run time: every instance is built once and is always there.

```python
def add(a: uint32_t, b: uint32_t) -> uint32_t:
    return a + b

@MAIN
def two_adders(x: uint32_t, y: uint32_t, z: uint32_t) -> uint32_t:
    partial = add(x, y)     # one adder instance
    return add(partial, z)  # a second, independent adder instance
```

Calls may use positional arguments, keyword arguments, or a positional prefix followed
by keywords, with ordinary Python binding rules:

```python
add(x, y)
add(a=x, b=y)
add(x, b=y)
```

An argument may be omitted when the parameter has a default that is an int or
string constant, as in `def add(a: uint8_t, b: uint8_t = 0)`.

An unrolled loop can pick the hardware function to call from a tuple or list.
Both the loop variable and an indexed element can provide the callable.
Each iteration instantiates its own hardware:

```python
ADDERS = (make_adder(1), make_adder(2), make_adder(4))
for i in range(3):
    values[i] = ADDERS[i](values[i])

for i, adder in enumerate(ADDERS):
    values[i] = adder(values[i])
```

A void function can be called as a bare statement. A non-void function may also be
called this way when only its state or global-signal effects matter; its return value is
discarded.

### Feed-forward hierarchy

Functions can call other functions to any depth.
This is the primary way to build hierarchical designs — a top-level `@MAIN` calls
sub-functions which call sub-sub-functions, forming a tree of combinational logic and
registers.

```python
def compute_pixel(pos: vga_pos_t) -> rgb_t:
    r: uint8_t = pos.x[7:0]
    g: uint8_t = pos.y[7:0]
    b: uint8_t = pos.x[7:0] ^ pos.y[7:0]
    return rgb_t(r=r, g=g, b=b)

def vga_scan(timing: vga_timing_signals_t) -> rgb_t:
    px: rgb_t
    if timing.active:
        px = compute_pixel(timing.pos)
    return px

@MAIN(25.0)
def top():
    sig = vga_timing()
    px  = vga_scan(sig)
    video_out = px
```

Every build draws this tree in `diagram.html` in its output directory: one graph per
function, from each `@MAIN` down through its calls
([Viewing the design](README.md#viewing-the-design)).

### Each call site is a separate instance

Two calls to the same function produce two independent hardware instances.
If the function contains registers, each instance has its own independent register state.

```python
@hw_func
def accumulator(data: uint32_t) -> uint32_t:
    acc: Reg[uint32_t]
    acc = acc + data
    return acc

@MAIN
def dual_accum(a: uint32_t, b: uint32_t) -> uint32_t:
    sum_a = accumulator(a)   # instance 1 — its own flip-flop
    sum_b = accumulator(b)   # instance 2 — independent flip-flop
    return sum_a + sum_b
```

### Clock enable via `if` around a call

Wrapping a function call in an `if` block automatically gates the **clock enable** of
that instance's registers.
The registers inside the called function only update when the condition is true.

```python
@MAIN
def conditional_accum(update: uint1_t, data: uint32_t) -> uint32_t:
    rv: uint32_t
    if update:
        rv = accumulator(data)   # accumulator's register only latches when update=1
    return rv
```

When `update=0`, `accumulator`'s internal `acc` register holds its previous value
unchanged — no explicit clock-enable wiring is needed.

### Calling functions across files

Large designs can be split across multiple `.py` files, imported at module level:

- **Use `import file_a` and `file_a.func`.** `from file_a import func` and
  `from file_a import *` also work for functions, types and constants, but not for global
  wires: a `Wire[T]` has no Python value to import, so reach it as `file_a.w`.
- **Hardware names use the module's name, not an alias.** After `import file_a as fa`,
  `fa.func()` works in Python, but the generated names start with `file_a`.
- **Imports are followed transitively.** If `file_a.py` imports `file_b.py`, `file_b` is
  elaborated too, so each file imports only what it uses, as in plain Python. Module-level
  imports are followed, including those inside a module-level `if` or `try` that ran; an
  `import` inside a function body is not.

**Choosing modules at elaboration time.** A module-level `if` (or `try`/`except`) can
select which file becomes hardware, usually by a
[build parameter](#build-parameters-param-and--d) (`pypelinec top.py -D SHARE_MAC=1`):

```python
from pypeline import param

if param("SHARE_MAC", False, help="one MAC shared by both directions"):
    import mac_shared as mac     # one resource, shared by both directions
else:
    import mac_private as mac

@MAIN
def top(x: uint8_t) -> uint8_t:
    return mac.compute(x)
```

Only the branch that ran becomes hardware: its wires, functions and `@MAIN`s, named with
the chosen module's name (`mac_shared_...`). The other module stays out even if something
else loaded it.

- **Import the module in the branch.** A conditional `from X import f` counts only while
  `f` is still bound to `X`'s object, so don't rebind it later in the file.
- **Import a module that holds a `@MAIN` and other hardware at module level.** If it is
  imported only inside a function (`def setup(): import mac_shared`), Python runs it but
  the hardware never sees its wires and functions, and the build stops with an error
  naming its `@MAIN`.

Call hardware functions and reach global wires of imported files with dotted names:

```python
# top.py
import file_a
import file_b

@MAIN
def connector():
    file_b.input_wire = file_a.output_wire           # write file_b's wire, read file_a's
    file_b.state.count = file_a.counters.total[0]    # fields and elements, at any depth
    file_b.sum_wire = file_a.accumulator(file_b.x)   # an instance of file_a's accumulator
```

Wire names in the hardware get the module's name as a prefix (`file_a_output_wire`).
Module-level constants of imported files work in hardware functions like any Python
name: `my_lib.SHIFT_AMOUNT`, or a bare `SHIFT_AMOUNT` after `from my_lib import
SHIFT_AMOUNT`.

#### Choosing board pins

A board top can select port declarations during import. For example, the green
LED uses `ICE_39` on pico-ice and `led0_g` on Arty:

```python
from pypeline import MAIN, Output, Wire, param, uint1_t

led_on: Wire[uint1_t]  # written by the design's logic

if param("PICO_ICE", False):
    ICE_39: Output[uint1_t]

    @MAIN
    def green_led():
        ICE_39 = led_on
else:
    led0_g: Output[uint1_t]

    @MAIN
    def green_led():
        led0_g = led_on
```

Elaboration and native simulation use the declarations and `@MAIN`s from the
branch that ran. This also applies to `try`/`except` and to `Input`, `Wire`,
`Inst` and `Fifo`. Drive each pin from code in its own branch: in a branch that
did not run, the name is not a port, and assigning it in a `@MAIN` only makes a
local. If both branches declare the same port name, the active declaration
supplies its type.

### Tuple and list unpacking

Compile-time values support nested tuple/list unpacking. Hardware expressions support a flat tuple or list on each side, including swaps and
struct-field or array-element targets; all right-hand expressions are evaluated before any
target is written:

```python
a, b = b, a
lo, hi = x[7:0], x[15:8]
o.out_if.stream, o.in_if.ready = in_if.stream, out_if.ready
```

For a hardware-valued right side, nested targets, starred targets, and unpacking a
non-literal tuple/list expression are not supported ([#345](https://github.com/JulianKemmerer/PipelineC/discussions/345)). Assign fields or elements
explicitly in those cases.

---

## Registers: `Reg[T]`

```text
        +----------+      +-----------------+      +-----------+
current |          |      |                 |      |           | next
--state>|  Reg[T]  |----->|  combinational  |----->| (assign   |---state
        |  (flop)  |      |     logic       |      |  to Reg)  |
        |          |      |                 |      |           |
        +----------+      +-----------------+      +-----+-----+
             ^                                            |
             |                clock edge                  |
             +--------------------------------------------+
```

A `Reg[T]` read returns the value latched at the *previous* clock edge; the value
assigned by the end of the cycle is what latches at the *next* one.

### Declaration

Annotate a local variable with `Reg[T]` inside a hardware function to declare a register
of type `T`. Its initial value is zero: its power-up value on an FPGA, and the value a
[reset](#resets) gives it. A function with registers needs
[`@hw_func`](#hw_func) unless it is a `@MAIN`.

```python
from pypeline import Reg, uint32_t, uint1_t, hw_func

@hw_func
def counter(increment: uint1_t) -> uint32_t:
    count: Reg[uint32_t]
    if increment:
        count = count + 1
    return count
```

A register that only one option of a factory needs can be declared inside the compile-time
`if` that uses it. The hardware for the other option doesn't have it:

```python
def make_tagger(count_words):
    @hw_func
    def tagger(data: uint32_t) -> uint32_t:
        result: uint32_t = data
        if count_words:
            words: Reg[uint8_t]
            words += 1
            result = data + words
        return result

    return tagger
```

Declare each register once. These are errors, in native simulation and in the build:

- a declaration in the body of a loop: declare an array of registers, or one register of a
  struct, before the loop;
- a declaration inside an `if` or `match` on a hardware value: declare the register before
  it, and use it inside;
- a second declaration of the same name, except in another branch of a compile-time `if`.

In a `@sim_input` or `@sim_output` function, which only native simulation runs, a register
can be declared in any `if`.

### Read / write semantics

Registers use **blocking assignment** semantics, just like ordinary software variables.
Reading a register before any assignment gives the value stored from the previous clock
cycle.
After you assign to a register, subsequent reads within the same function call see the
new value.
The final value assigned is what gets latched into the flip-flop at the next clock edge.

```python
# Example: read old, then write new, then read new
acc: Reg[uint32_t]
old = acc         # old = value from previous cycle
acc = acc + 1     # register will latch acc+1 at next clock edge
new = acc         # new = acc+1  (the value just written, not the old one)
```

To return the value *before* an update, capture it first:

```python
prev = acc
acc  = acc + data
return prev        # returns the pre-update value
```

### Non-zero initial values

An optional initialiser sets the initial value (the power-up value, and the value a
[reset](#resets) restores):

```python
cnt: Reg[uint32_t] = 10                  # scalar — starts at 10

buf: Reg[uint8_t[4]] = [10, 20, 30, 40] # array — each element initialised

pt:  Reg[point_t] = point_t(x=5, y=2)  # struct — NamedTuple constructor form
```

Without an initialiser the initial value is zero.

A register does not have to be written. A read-only declaration is legal and behaves as
a constant power-on value: zero without an initializer, or the declared initializer when
the type supports one.

### Counter example

```python
@hw_func
def free_counter() -> uint32_t:
    cnt: Reg[uint32_t]
    cnt = cnt + 1       # increments every cycle
    return cnt          # returns the incremented value (cnt+1)
```

[examples/pypeline/counter.py](../examples/pypeline/counter.py) is a complete counter
`@MAIN`, with an extra `Output[T]` port for watching the register, and
[blink.py](../examples/pypeline/blink.py) uses a counter to blink an LED.

### Clock enable via `if`

Placing a register write inside an `if` block gates the update with that condition —
the register only changes when the condition is true.

```python
@hw_func
def latch(load: uint1_t, data: uint8_t) -> uint8_t:
    stored: Reg[uint8_t]
    if load:
        stored = data   # updates only when load=1
    return stored
```

When `load=0`, `stored` keeps its previous value.

---

## Feedback Wires: `Feedback[T]`

A `Feedback[T]` wire is a combinational signal whose **driver appears later in the
function body than its first use**.
This models reverse-propagating signals — a common pattern in hardware where a
downstream signal feeds back to a computation upstream.

```python
from pypeline import Feedback, hw_func, uint1_t

@hw_func
def feedback_nand(a: uint1_t, b: uint1_t) -> uint1_t:
    f: Feedback[uint1_t]   # declare before use
    result: uint1_t = f | a  # read f — it hasn't been assigned yet in Python order
    f = ~b                   # drive f here (appears after the read)
    return result
```

In the generated hardware all signals are concurrent, so source order doesn't matter.

**`Feedback[T]` vs `Reg[T]`:**

| | `Reg[T]` | `Feedback[T]` |
|---|---|---|
| Storage | flip-flop (persists across cycles) | none (combinational only) |
| Initial value | zero, or its initializer | none |
| Clock edge | yes | no |

Where a `Feedback[T]` can be declared is the same as for a [register](#declaration): once,
and not in a loop or a runtime `if`.

Do not initialise a `Feedback[T]` wire at its declaration:

```python
f: Feedback[uint1_t] = x   # error
```

---

## Bit Manipulation

Hardware frequently needs sub-word access that Python integers do not support natively.
pypeline adds the following syntax and built-in functions.

### Single-bit select

```python
bit: uint1_t = x[15]      # extract bit 15 of x
```

### Bit-slice read

```python
lo: uint16_t = x[15:0]    # bits 15 down to 0
hi: uint4_t  = x[7:4]     # bits 7 down to 4
rev: uint8_t = x[0:7]     # same eight bits, reversed (bit 0 becomes bit 7)
```

Slice bounds are inclusive compile-time constants. The first index supplies the most
significant result bit. A constant `slice(0, 7)` is equivalent to writing `0:7` in the subscript.

### Bit-slice assignment

```python
x[7:0] = y    # overwrite bits [7:0] of x with y; other bits unchanged
x[0:7] = y    # reverse y as it is stored (its bit 7 goes to x's bit 0)
x[0] = b      # overwrite bit 0 of x with the uint1_t b
```

`x` is an integer local (typed or not), a parameter, a `Reg`, or a global wire the
function has already written whole. The bit index and the slice bounds must be
compile-time constants, and the value must be exactly as wide as the slice: a one-bit
store takes a `uint1_t`, and `x[15:8] = 0` is an error, because the literal `0` is one bit
wide. To store into a bit chosen at run time, split the value into bits:

```python
bits: uint1_t[32] = uint_to_array_le(x, 1)
bits[i] = b
x = array_to_uint_le(bits)
```

To change bits of a struct field or an array element, copy it to a local, store into the
local and write it back.

### Bit concatenation — `concat()`

`concat` packs multiple values end-to-end, **first argument in the most-significant
position**:

```python
from pypeline import concat

out: uint64_t = concat(hi_word, lo_word)   # uint32_t ++ uint32_t → uint64_t
packed: uint24_t = concat(r, g, b)         # three uint8_t values → uint24_t
```

### Built-in bit helpers

| Function | Description |
|---|---|
| `bit_dup(x, n)` | Replicate `x` exactly `n` times → `uintW*n_t` |
| `rotl(x, n)` | Rotate left by `n` bits |
| `rotr(x, n)` | Rotate right by `n` bits |
| `bswap(x)` | Reverse byte order (width must be a multiple of 8) |
| `bit_assign(base, val, offset)` | Overwrite bits `[offset+W-1:offset]` of `base` with `val` |
| `array_to_uint_be(arr)` | Concatenate array elements, big-endian (arr[0] = MSB) |
| `array_to_uint_le(arr)` | Concatenate array elements, little-endian (arr[0] = LSB) |
| `uint_to_array_be(x, w)` | Split integer into `w`-bit elements, big-endian (element 0 = MSBs) |
| `uint_to_array_le(x, w)` | Split integer into `w`-bit elements, little-endian (element 0 = LSBs) |

All size/count arguments must be compile-time constants.

`make_clz(value_t)` (from `bits`) builds a leading-zero counter for one width, as a
`log2(n)`-level binary search: much shorter than the obvious chain of `n` muxes.

---

## Basic Types

This section covers the built-in types (integers, `char_t`) and the types you declare
with `@struct` and `@enum`. Types built by `make_*` factories, such as `float32_t` and
fixed-point types, are in [Factory-Generated Types](#factory-generated-types).

### Integer types

| Type | Width | Range |
|---|---|---|
| `uint1_t` … `uint64_t` | Every width from 1 through 64 bits | 0 … 2^N−1 |
| `int1_t` … `int64_t` | Every width from 1 through 64 bits, signed | −2^(N−1) … 2^(N−1)−1 |

Use `make_uint_t` / `make_int_t` for widths that are computed at module level:

```python
from pypeline import make_uint_t, make_int_t

N = 24
uint24_t = make_uint_t(N)
int33_t  = make_int_t(N + 9)
```

Integer literals in hardware function bodies receive the smallest type that represents
them. Non-negative literals are unsigned with at least one bit (`0` → `uint1_t`, `5` →
`uint3_t`, `255` → `uint8_t`); negative literals are signed (`-1` → `int1_t`, `-2` →
`int2_t`).

At elaboration time, `len(T)` reports an integer type's bit width or an array's outer
dimension. Scalar integer and `char_t` types also expose `T.width`; array types do not.

#### Integer arithmetic result types

Arithmetic grows to retain its mathematical result rather than silently truncating,
except subtraction of two unsigned operands, which wraps:

| Expression | Result width after operand promotion |
|---|---|
| `a + b`, signed `a - b` | `max(width(a), width(b)) + 1` |
| `a - b`, both operands unsigned | `max(width(a), width(b))` (wraps) |
| `a * b` | `width(a) + width(b)` |
| `a << b`, `a >> b` | `width(a)` |
| Other integer binary operations | `max(width(a), width(b))` |
| `-a` | `width(a) + 1`, signed |

For mixed signed/unsigned arithmetic, if the unsigned operand is at least as wide as the
signed operand, the signed side is first extended by one bit so every unsigned value and
every signed value remain representable; the result is signed. Assigning that result to a
narrower annotated destination performs the explicit truncation. Bitwise operations do not
add a carry bit—their result uses the promoted maximum width—and comparisons produce
`uint1_t`.

An unsigned subtraction wraps before any wider destination sees it. With `uint8_t`
operands, `d: int16_t = a - b` gives `254` for `3 - 5`, not `-2`. Cast one operand to a
signed type first to keep the sign: `d: int16_t = int9_t(a) - b` gives `-2`.

#### Shifts

A shift preserves the left operand's width and signedness. The amount may be an
unsigned integer of any width. An amount at least as large as the left operand's
width shifts out every bit. A signed right shift fills with copies of the sign bit.
Cast a signed amount to an unsigned type to use the standard shifter. A custom
shifter can explicitly declare a signed amount port of the same type.

The destination does not set the shift width. With a signal `n`, `5 << n` shifts
a three-bit value and `1 << n` shifts a one-bit value. Use `uint16_t(1) << n`
to generate a 16-bit mask. When both operands are plain Python constants, the
expression is evaluated during elaboration as ordinary Python arithmetic.

### Casting

`T(x)` — a type called with exactly one positional argument and no keywords — is a cast.

```python
def widen(x: uint16_t) -> uint32_t:
    return uint32_t(x)      # identical to: tmp: uint32_t = x; return tmp
```

Between integer types (and `char_t`), a cast behaves **exactly like an annotated
assignment**: `y = int8_t(x)` and `y: int8_t = x` both truncate when narrowing and sign- or
zero-extend when widening. A cast to the same width and signedness costs nothing.

A cast to an array type (`uint8_t[4](x)`) is an error. A cast to an `@enum` is not
supported (`state_t(2)` is `IntEnum` member lookup): inside a hardware function any
`state_t(...)` call currently crashes with an internal `TypeError`
([#362](https://github.com/JulianKemmerer/PipelineC/issues/362)), so use the members
(`state_t.RUN`).

A cast to a struct (or an `@interface` half) calls a **registered conversion function**,
an ordinary hardware function `def f(x: src_t) -> dst_t` with whatever logic the
conversion needs (float to float, float to int, ...):

```python
from pypeline import cast

@cast
def f(x: src_t) -> dst_t:
    ...

y = dst_t(some_src_t_value)   # dispatches to f
```

`register_cast(src_t, dst_t, func)` registers a function a factory already built (the
float conversions of `floating_point` register themselves this way), and
`register_lazy_cast(src_t, dst_t, build)` defers calling `build()` until the conversion is
first used. Casting to a struct with no registered conversion is an error, except for a
struct with exactly one field, which the cast fills directly.

Stream interfaces register casts between their halves and the plain values, so these
are the same:

```python
axis_out_if = axis128_if_t.fb_t(some_ready_value)      # same as fb_t(ready=some_ready_value)
in_stream_if = axis128_if_t.fwd_t(some_stream_value)   # same as fwd_t(stream=some_stream_value)
```

### Struct types

Use `@struct` + `NamedTuple` to declare compound record types.

```python
from typing import NamedTuple
from pypeline import struct, uint32_t

@struct
class point_t(NamedTuple):
    x: uint32_t
    y: uint32_t
```

The `@struct` decorator makes `point_t` usable as an array element type
(`point_t[10]`) and enables field-wise wrapping during simulation.

A field left out of the constructor is 0 (an `@enum` field is its first member):
`point_t(x=5)` has a `y` of 0, also where it replaces an older value. A field may declare
that default (`pad: uint8_t = 0`). Any other default is an error, in an `@interface` too
([limitations](#limitations--not-yet-supported)).

Access fields with the usual dot notation:

```python
def add_points(a: point_t, b: point_t) -> point_t:
    return point_t(x=a.x + b.x, y=a.y + b.y)
```

An `@struct` can also define hardware methods with plain `def` (or `@hw_func`). The
receiver is the first `self` parameter. Its type comes from the containing struct. Each
method call instantiates a hardware function, just like a free function call.

```python
@struct
class point_t(NamedTuple):
    x: uint32_t
    y: uint32_t

    def area(self) -> uint32_t:
        return self.x * self.y

    def move(self, dx: uint32_t, dy: uint32_t):
        self.x += dx
        self.y += dy

    def advance(self, dx: uint32_t) -> uint32_t:
        before = self.x
        self.x += dx
        return before

@hw_func
def example() -> uint32_t:
    point: point_t = point_t(x=3, y=4)
    area = point.area()
    point.move(1, 2)     # updates point in this function
    return area + point.x
```

A method that only reads `self` can also be called through its struct, as in
`point_t.area(point)`, with a receiver of that struct.

A method that writes `self` writes the updated struct back to its receiver. If it also
declares a return type, that value remains the call's visible result while the updated
receiver is written back. Updates take effect in expression evaluation order, so a later
operand reads the new value. In the example above, after the move, `point.x` is 4.
Then `total = point.advance(1) + point.x` adds 4 and 5, leaving `point.x` at 5.
The reverse order, starting again at 4, adds 4 and 4. Only the selected arm of
a conditional expression runs. An operand skipped by `and` or `or` also leaves the
receiver alone.

Use a writable receiver for a method that changes it. Locals, parameters,
registers, writable wires, nested fields and array elements follow the same
assignment rules as an explicit update. A temporary such as `make_point(x)`
can answer a query like `make_point(x).area()`. Assign it to a local before
using a method that writes back.

Define a struct before the hardware functions that use its methods that write back.
Native simulation prepares the writeback when it decorates the calling function, so it
stops with an error for a function decorated earlier, or for a method used other than
as `value.method(...)`.

Methods may contain registers and instantiate other hardware functions, just like any
other hardware function. Prefer methods without registers or stateful function calls
when the operation is naturally a pure value transformation.

Use a string subscript to select a field by name, as in `record["x"]` or
`record[name] = value`. In hardware code the name must be known at elaboration.
The same syntax works on typed locals, parameters, registers, feedback and wires,
and can be combined with dot notation and array indices for nested fields.

```python
def add_points_by_field(a: point_t, b: point_t) -> point_t:
    result: point_t
    for name in point_t._fields:
        result[name] = a[name] + b[name]
    return result
```

### Enum types

Use `@enum` on a Python `IntEnum` subclass to declare an integer-encoded enumeration type.
The bit width is computed automatically from the largest member value.

```python
from enum import IntEnum
from pypeline import enum, MAIN, Reg, uint1_t

@enum
class state_t(IntEnum):
    IDLE    = 0
    RUNNING = 1
    DONE    = 2
```

Members are accessed with dot notation and compare with `==`:

```python
@MAIN
def is_idle(s: state_t) -> uint1_t:
    rv: uint1_t = 0
    if s == state_t.IDLE:
        rv = 1
    return rv
```

Use `Reg[state_t]` for FSM state registers:

```python
@MAIN
def simple_fsm(trigger: uint1_t) -> state_t:
    st: Reg[state_t]
    match st:
        case state_t.IDLE if trigger:
            st = state_t.RUNNING
        case state_t.RUNNING:
            st = state_t.DONE
    return st
```

[examples/pypeline/fsm.py](../examples/pypeline/fsm.py) is a complete state machine, with
`@struct` outputs and an `Input[T]` port driven by a `@sim_input` function in simulation.

The `@enum` decorator also accepts a plain class (auto-converted to `IntEnum`):

```python
@enum
class direction_t:         # @enum detects int members and converts
    NORTH = 0; EAST = 1; SOUTH = 2; WEST = 3
```

#### `auto()` values (0-based)

With `auto()` you don't write the values. In a Pypeline enum the first `auto()` member
is 0, not Python's default of 1.

**Form 1 — plain class (no base class needed):**
```python
from enum import auto
from pypeline import enum

@enum
class state_t:
    IDLE    = auto()   # 0
    RUNNING = auto()   # 1
    DONE    = auto()   # 2
```

**Form 2 — `PypelineEnum` base class (IntEnum-subclass style):**
```python
from enum import auto
from pypeline import enum, PypelineEnum

@enum
class state_t(PypelineEnum):
    IDLE    = auto()   # 0
    RUNNING = auto()   # 1
    DONE    = auto()   # 2
```

Both forms produce identical enum types. You can also mix explicit int values with
`auto()` — an explicit value resets the counter for subsequent `auto()` members:
```python
@enum
class code_t:
    ALPHA = 10
    BETA  = auto()   # 11
    GAMMA = auto()   # 12
```

#### Parameterizable enums

Write a user factory that calls `enum(IntEnum(...))` — the same pattern as
parameterizable structs:

```python
def make_traffic_t(include_yellow=True):
    members = {"RED": 0, "GREEN": 2}
    if include_yellow:
        members["YELLOW"] = 1
    return enum(IntEnum("traffic_t", members))

traffic_t = make_traffic_t(include_yellow=True)
```

#### Introspection helpers

```python
from pypeline import enum_bit_width, enum_uint_type

enum_bit_width(state_t)   # → 2  (minimum bits to represent 0..2)
enum_uint_type(state_t)   # → uint2_t
```

Enum types can also be used as struct fields:

```python
@struct
class packet_t(NamedTuple):
    state: state_t
    data:  uint8_t
```

### Char arrays (strings)

`char_t` is an 8-bit character type; `char_t[N]` is a fixed-size string:

```python
from pypeline import char_t, strlen

def greet() -> char_t[16]:
    name: char_t[16] = "hello"    # Python string literal as a compile-time initializer
    return name
```

A shorter literal is zero-padded on the right; a literal longer than the declared array
raises an error at elaboration time. String literals also work as direct
assignments to struct fields, function return values, and call arguments. Inside a
struct constructor or a list of rows they don't elaborate yet
([Limitations](#limitations--not-yet-supported)), so assign the field as `make_packet` does:

```python
@struct
class packet_t(NamedTuple):
    name: char_t[16]
    value: uint32_t

@hw_func
def make_packet(v: uint32_t) -> packet_t:
    p: packet_t
    p.name = "sensor1"
    p.value = v
    return p

@hw_func
def log_event(tag: char_t[16]) -> uint32_t:
    ...

@MAIN
def call_site() -> uint32_t:
    return log_event("startup")   # string literal passed directly as an argument
```

`strlen(arr)` returns the array's **declared size**, a constant, not the length of the
text in it: `strlen()` of the `name` field above is `16`, even when it holds `"sensor1"`.

A single `char_t` holds a character code, not a string: write `ord("A")` (C's `'A'`), not
`"A"`. A Python builtin with constant arguments (`ord`, `min`, `len` of a constant list,
...) becomes a constant. Assigning a `str` to a single `char_t` is an error that points to
`ord(...)`:

```python
c: char_t = ord("A")   # 65
c = "A"                # error: a Python str is not an integer -- use ord('A')
```

In simulation, a `char_t[N]` value also behaves like the Python string it holds: pass
and compare plain `str` values directly:

```python
r = sim_call(greet)
assert r == "hello"

p = sim_call(make_packet, v=42)
assert p.name == "sensor1"

r = sim_call(log_event, tag="customtag")
```

> ⚠ A string literal containing `_` produces invalid VHDL
> ([#356](https://github.com/JulianKemmerer/PipelineC/issues/356)): the build and native
> simulation succeed, but GHDL and synthesis tools reject the generated file. Spell it
> without underscores, or initialize the `char_t[N]` with numbers.

Each element of a char array is an 8-bit value, with ordinary arithmetic:

```python
@MAIN
def increment_chars(s: char_t[16]) -> char_t[16]:
    out: char_t[16] = s
    for i in range(16):
        out[i] = s[i] + 1
    return out
```

A `Reg[char_t]` or `Reg[char_t[N]]` cannot have an initializer yet
([#357](https://github.com/JulianKemmerer/PipelineC/issues/357)); zero-initialized char
registers work. In a struct register's initial value, a `char_t` field isn't rejected but
starts wrong in hardware ([#492](issues_inventory.md#issue-492)).

### Arrays

Append `[N]` to any type to get a fixed-length array of that type:

```python
uint32_t[4]       # 4-element array of 32-bit values
point_t[10]       # 10-element array of point_t structs
uint8_t[4][2]     # 4-element outer array; each element is a 2-byte array (like C)
```

Arrays are meant to behave as they do in C. `T[A][B]` declares the same shape as C's
`T x[A][B]`: `A` is the outer dimension and `B` the inner one, and `x[i][j]` selects
outer element `i`, then inner element `j`. Python lists of lists index the same way, and
native simulation stores the value as one: `uint8_t[4][2]` is a list of 4 lists of 2.
The order is fixed no matter how many brackets you chain or how they are grouped.

That has one consequence when types are built in steps. If `T` is already an array,
`T[N]` keeps C order and adds `N` as the *innermost* dimension; it does not make N
copies of `T`. `(uint8_t[4])[2]` is still `uint8_t[4][2]`, four rows of two. A factory
that takes a caller's type and needs N values of it uses `make_array_t(T, N)`, which
adds N as the outer dimension: `make_array_t(uint2_t[4], 5)` is `uint2_t[5][4]`, five
`uint2_t[4]` elements. For a scalar or struct `T` it is the same as `T[N]`.

Index arrays with a compile-time constant or with a hardware signal:

```python
def swap(arr: uint32_t[4], i: uint2_t, j: uint2_t) -> uint32_t[4]:
    tmp     = arr[i]
    arr[i]  = arr[j]
    arr[j]  = tmp
    return arr
```

A hardware index (`i` or `j` above) builds a multiplexer tree, for reads and for writes,
also inside other control flow (`if arr[i] == 0: arr[j] = val`).

Keep hardware indices within the array's bounds. An out-of-range constant index is a
compile-time error, but an out-of-range hardware index silently selects another element
in hardware (its high bits are dropped), while native simulation raises an `IndexError`.

### Compound initialisers

A struct or array variable can be initialised from a constructor call or list literal
in one go:

```python
def make_point(a: uint32_t, b: uint32_t) -> point_t:
    p: point_t = point_t(x=a, y=b)   # NamedTuple constructor (preferred)
    return p

def zero_pair() -> uint32_t[2]:
    v: uint32_t[2] = [0, 0]          # list literal
    return v

def make_point_dict(a: uint32_t, b: uint32_t) -> point_t:
    p: point_t = {"x": a, "y": b}    # dict form (also supported)
    return p
```

The constructor form is preferred. A plain Python function that returns such a value
built from constants works as an initializer too:

```python
def zero_point():          # ordinary Python function
    return point_t(x=0, y=0)

def my_func(...) -> point_t:
    p: point_t = zero_point()   # elaboration-time call → compound init
    return p
```

### Struct/type ↔ bytes conversion

`make_type_to_bytes(t)` and `make_type_from_bytes(t)` pack any type (scalar, array,
struct, or any nesting of them) into a `uint8_t[N]` array and back:

```python
from pypeline import struct, uint8_t, uint16_t, uint32_t, byte_length, make_type_to_bytes, make_type_from_bytes
from typing import NamedTuple

@struct
class header_t(NamedTuple):
    version: uint8_t
    length: uint16_t
    flags: uint32_t

header_to_bytes   = make_type_to_bytes(header_t)     # -> hardware function
header_from_bytes = make_type_from_bytes(header_t)   # exact inverse

def pack(h: header_t) -> uint8_t[byte_length(header_t)]:
    return header_to_bytes(h)
```

`byte_length(t)` is the byte size of `t` (a Python "sizeof"). The layout is packed in
declaration order, without C's alignment padding: each scalar leaf takes whole bytes
(`ceil(width / 8)`, so a `uint3_t` takes one), and `endian=` (`"little"` by default, or
`"big"`) sets the byte order within each multi-byte leaf. The functions are pure wiring
([`@wires`](#just-wires-synthesis-hint-wires)). An `@enum` leaf takes
`ceil(enum_bit_width / 8)` bytes, like any scalar:

```python
@enum
class mode_t(PypelineEnum):
    OFF = auto(); ON = auto(); STANDBY = auto()

@struct
class record_t(NamedTuple):
    mode: mode_t     # 2 bits -> 1 byte
    seq:  uint16_t   # 2 bytes

byte_length(record_t)   # 3
```

An array of enums (`mode_t[4]`) is not supported
([#362](https://github.com/JulianKemmerer/PipelineC/issues/362)): put the enum in a
struct and make an array of that.

### Software-side conversion: `type_to_bytes` / `T.to_bytes`

The functions above build hardware. Their plain-Python twins convert the same values in
software:

```python
from pypeline import type_to_bytes, type_from_bytes, byte_length

raw = type_to_bytes(header_t, h)         # -> bytes, len == byte_length(header_t)
write_stream(raw)

h2 = type_from_bytes(header_t, read_stream(byte_length(header_t)))

# equivalently, as classmethods on any @struct:
raw = header_t.to_bytes(h)
h2  = header_t.from_bytes(raw)
```

Software that talks to the design in bytes gets the structs on its side with no
hand-written `struct.pack` format to keep in sync: software and hardware share one
layout. Both take the same optional `endian` argument.

| `t` | `type_to_bytes` accepts | `type_from_bytes` returns |
|---|---|---|
| scalar | `int`, `bool`, `SimVal` | `SimVal` typed to `t` (signed leaves come back negative) |
| `@enum` | an `IntEnum` member or an int | an integer `SimVal`; compare it with members directly (`rv.mode == mode_t.ON`) |
| array | `list`, `tuple`, `bytes`, `bytearray`, a `char_t[N]` value | `list` (for `char_t[N]`, one that `str()` converts to text) |
| `@struct` | an instance of `t` | an instance of `t` |

`type_from_bytes` returns values as native simulation holds them, so its result can be
passed straight to `sim_call()`. It raises `ValueError` if `len(data) != byte_length(t)`.


---

## Build Parameters: `param()` and `-D`

Most designs have a few choices made per build: a clock goal, a data width, whether
two blocks share one resource, a testbench mode. Declare each one with `param()`, and
set it on the command line with `-D NAME=VALUE`:

```python
from pypeline import MAIN, make_uint_t, param

WIDTH = param("WIDTH", 8, choices=(8, 16, 32), help="data path width in bits")
CLK_MHZ = param("CLK_MHZ", 100.0, help="clock goal")

data_t = make_uint_t(WIDTH)

@MAIN(CLK_MHZ)
def top(x: data_t) -> data_t:
    return x + 1
```

```
pypelinec top.py -D WIDTH=16 -D CLK_MHZ=125     # build
pypelinec top.py --sim --comb -D WIDTH=16       # native simulation, same values
python3 src/pypeline_sim.py top.py --run 100 -D WIDTH=16
pypelinec top.py --list_params                  # what can be set, and to what
```

`param()` returns a plain Python value. Use it anywhere elaboration-time Python is
allowed:
- clock rates (`@MAIN(CLK_MHZ)`);
- widths (`make_uint_t(WIDTH)`);
- factory arguments;
- array sizes;
- which module to import (see [Choosing modules at elaboration time](#calling-functions-across-files));
- `max_latency=` caps.

Inside a hardware body, an `int` or `bool` parameter is a constant, like any other
module-level constant.

- **Where the value comes from.** In order: `-D NAME=VALUE`, then the `env=` variable
  if you gave one and it is set, then the default. A name resolves once per build, so
  every re-elaboration pass and every simulation import sees the same value.
- **Types.** The default's type converts the `-D` text:
  - `int` accepts `16` or `0x10`;
  - `float` accepts `125`;
  - `bool` accepts `1/0`, `true/false`, `yes/no` and `on/off`, and a bare `-D NAME` means `True`;
  - a tuple default takes a comma list (`-D SIZES=16,64,256`).

  For a parameter with no default (`param("DEPTH", type=int)`), `type=` converts the
  text; `None` means "not given". Without a `type`, the text is read as a Python
  literal, else kept as a string.
- **`choices=`** lists the allowed values. Anything else stops the build with one line
  naming the parameter, the value, where it came from and where it is declared:
  ```
  ERROR: Design parameter WIDTH: 12 is not one of (8, 16, 32) (from -D on the command line; declared at top.py:3)
  ```
- **Declare each parameter once.** Put shared parameters in one module and import the
  values (`from config import WIDTH`, or `config.WIDTH`, which also works inside
  hardware bodies). A second `param()` with the same name must match the first.
- **Every build records its values.** The build prints the table after the design is
  imported, and writes it to `<out_dir>/source_provenance.json` (`design_params`):
  ```
  Design parameters:
    CLK_MHZ = 125.0 (-D)  top.py:4
    WIDTH   = 16 (-D)  top.py:3
  ```
- **A misspelled `-D` name is an error**, not silently ignored (see below).
- **`env=`.** Pass `env="VAR"` only if a build system can set nothing but the
  environment. `-D` and the default are the normal paths.

### Values read by name: injected globals

A `-D NAME=VALUE` that no `param()` declares becomes a global name in every design
module, like a C preprocessor macro. Its text is read as a Python literal (`3`, `2.5`,
`(1, 2)`, `'x'`), else kept as a string:

```python
data_t = make_uint_t(WIDTH)      # built with: pypelinec top.py -D WIDTH=12

@MAIN
def top(x: data_t) -> data_t:
    return x + INC               # ... -D INC=3
```

After the design is imported, the build checks every `-D` name and stops if:
- **No design module reads the name and no `param()` declares it.** The message suggests close matches, so `-D WIDHT=16` fails with "Did you mean WIDTH?".
- **A design module assigns the name at module level.** That module would silently ignore the command line.
- **A module reads a `param()`-declared name as a bare global.** That only works while `-D` happens to give it.

Prefer `param()` for anything with a sensible default. It documents itself in
`--list_params`, and editors and type checkers can see it. Injected names suit
required values without a default; add `# pyright: reportUndefinedVariable=none` to
files that read them.

### Top-down and bottom-up values

Two kinds of build-time values flow through a design:

| | Top-down (`param()`, `-D`) | Bottom-up (`.latency`) |
|---|---|---|
| Decided by | you, before elaboration | the build itself, during implementation |
| Examples | clock goal, width, sharing choice, testbench mode | AUTO_PIPELINE depth, AUTO_MULTI_CYCLE cycle count, AUTO_FSM latency, auto-pipelined RAM plan |
| Read with | `param()` (or an injected global) | the AUTO object's `.latency`, or a library factory's [sizing attributes](#passing-a-bottom-up-value-to-the-rest-of-the-design) |
| Fixed when | before the first import, for the whole build | after re-elaboration: the build re-imports the design until every value read equals what was built |

Keep the directions apart:
- A parameter never depends on a bottom-up value.
- A parameter can bound one. For example, `max_latency=param("MAX_LANES", 8) - 2`
  caps a pipeline whose depth sets a lane count.

The [`.latency` section](#latency-reading-back-the-discovered-pipeline-depth) shows how
bottom-up values reach the rest of a design, and the report each build prints about them.

---

## Parametric Hardware with Factory Functions

Because module-level Python code runs at elaboration time, you can generate specialised
hardware functions and types using ordinary Python factories (closures).

### Factory results and attributes

An HDL factory returns one object: the function, struct, enum, or interface it
creates. Related types and configuration are attributes of that object. A
function's `.return_t` is its **complete return type**, matching its `->`
annotation; use it in annotations, `Reg[...]`, `Feedback[...]`, or to construct
a result value:

```python
pipeline = make_stream_auto_pipeline(compute, start_latency=4)

@hw_func
def stage(
    stream_in_if: pipeline.in_fwd_t, stream_out_if: pipeline.out_fb_t
) -> pipeline.return_t:
    return pipeline(stream_in_if, stream_out_if)
```

A stream function's result contains both output data and input feedback.
`.return_t` therefore differs from the output payload type. Directional
attributes name the port's role at the returned function:

| Attribute, when supported | Meaning |
|---|---|
| `.return_t` | Complete function result; `None` for an unannotated or void return |
| `.in_if_t`, `.in_fwd_t`, `.in_fb_t` | Input interface, data received as an argument, and feedback returned to the producer |
| `.out_if_t`, `.out_fwd_t`, `.out_fb_t` | Output interface, data returned to the consumer, and feedback received as an argument |
| `.out_t` | Library-specific output type: a DSP payload type, or the complete result on RAM functions; see that factory's reference |

Every `@hw_func` callable exposes `.return_t`, including functions produced by
factories. Struct and enum factories return the type itself; they do not need a
`.return_t`. Input parameter types remain available through `hw_arg_types(func)`.

| Library factories | Other attributes on the returned object |
|---|---|
| Stream AUTO_PIPELINE, MCP, AUTO_FSM, and combinational-optimization wrappers | `.in_if_t`, `.out_if_t` and all four directional halves; AUTO_PIPELINE adds `.auto_pipeline`, `.max_in_flight`; automatic MCP adds `.mcp`; AUTO_FSM adds `.fsm` |
| Stream FIFO and skid buffers, including probed variants | `.stream_if_t`, `.fwd_t`, `.fb_t`; FIFO sizing uses `.depth`, `.capacity_beats`; skid sizing uses `.n_slots`, `.mode`, `.latency`; probed variants add `.tap_name`, `.capacity_beats` |
| AXIS width converters | Widening: `.narrow_in_if_t`, `.wide_out_if_t`; narrowing: `.wide_in_if_t`, `.narrow_out_if_t`; each interface exposes `.fwd_t` and `.fb_t` |
| Raw and stream RAM | Element/address/port metadata, timing and `.force_block_ram`; raw `.<name>.in_t`/`.<name>.out_t`, stream `.<name>.req_if_t`/`.<name>.resp_if_t` for each port name; `.return_t` is the whole multi-port result |
| DSP blocks | Payload, arithmetic, and timing metadata described in the DSP guide; `.out_t` is distinct from `.return_t`; FIR core additionally exposes `.accum_t` |
| `make_fixed_t`, `make_float_t` | The numeric type, including `.as_const`; fixed-point types also expose `.int_bits`, `.frac_bits`, `.signed` |
| `register_fixed_ops`, `register_float_ops` | One operations object with `.operand_t`, `.add`, `.subtract`, `.multiply`, plus fixed `.negate` or float `.divide`; each operation has its own `.return_t` |

Only use attributes documented for the chosen factory. An AUTO_PIPELINE stream
wrapper exposes core depth as `.auto_pipeline.latency`, rather than a fixed
end-to-end `.latency`. Factories that produce several peer objects return a
named bundle, with one attribute per object.

### Generic functions

```python
from pypeline import hw_func, uint8_t, uint32_t

def make_adder(T):
    @hw_func
    def add(a: T, b: T) -> T:
        return a + b
    return add

add_u32 = make_adder(uint32_t)   # specialise for 32-bit
add_u8  = make_adder(uint8_t)    # specialise for 8-bit

@MAIN
def top(x: uint32_t, y: uint8_t) -> uint32_t:
    big  = add_u32(x, x)         # 32-bit adder instance
    small = add_u8(y, y)         # 8-bit adder instance
    return big + small
```

Each specialization (`add_u32`, `add_u8`) becomes its own VHDL entity with the right bit
widths; calling one specialization several times makes several instances of it.

### Generic structs

```python
from typing import NamedTuple
from pypeline import struct

def make_pair_t(T):
    @struct
    class pair_t(NamedTuple):
        a: T
        b: T
    return pair_t

pair_u32_t = make_pair_t(uint32_t)
pair_u8_t  = make_pair_t(uint8_t)
```

### Size-parametric example

```python
def make_sum_array(T, N):
    @hw_func
    def sum_array(arr: T[N]) -> T:
        total: T = 0
        for i in range(N):
            total = total + arr[i]
        return total
    return sum_array

sum4_u32 = make_sum_array(uint32_t, 4)
sum8_u8  = make_sum_array(uint8_t, 8)
```

The factory runs as plain Python; only the inner function's body becomes hardware, with
its loop unrolled `N` times.

### Naming factory-produced hardware: `name=`

You don't have to name what a factory produces. Pypeline names it automatically from
the factory and the arguments it was called with. `make_adder(uint32_t)` above becomes
the entity `add_from_<module>_make_adder_T_uint32_t`, and every specialization gets a
distinct name. Most designs never need anything else.

When you want a shorter or more meaningful name, give one to the decorator inside the
factory:

```python
def make_quarter_round(a, b, c, d):
    @hw_func(name=f"quarter_round_{a}_{b}_{c}_{d}")
    def quarter_round(s: state_t) -> state_t:
        ...
    return quarter_round

def make_pair_t(T, n):
    @struct(name=f"pair{n}_t")
    class pair_t(NamedTuple):
        a: T
        b: T
    return pair_t
```

`@enum(name=...)` works the same way.

The VHDL entity or type is then named exactly what you wrote, `quarter_round_0_4_8_12`
(pipelined variants add the usual `_<N>CLK_<hash>`). If two specializations end up with
one name, or a name collides with another name, a `@MAIN` or a port, each gets an
`_h<digest>` suffix, so they never merge. The automatic description stays in each
entity's `-- Specialization:` comment and in `name_index.log`.

A name is used verbatim, so it must be a VHDL basic identifier, or the build stops:
- a letter first, then letters, digits and single underscores, with no trailing `_`;
- at most 64 characters;
- not a VHDL reserved word;
- not ending like a generated name (`_top`, `_NULL`, `_to_slv`, `_<n>CLK_<hex>`,
  `_s<hex>`, `_h<hex>`).

`name=` is for what factories produce: a top-level function's Python name already is its
hardware name, so `@hw_func(name=...)` on one is an error. `@MAIN(name=...)` names a
`@MAIN` ([MAINs made in code](#mains-made-in-code-mainfn-name)), and an AUTO_PIPELINE or
AUTO_MULTI_CYCLE tag's `name=` names a [latency group](#naming-a-latency-group-name).

### Introspecting a function's types: `hw_arg_types` / `hw_return_type`

A factory that wraps a function supplied by its caller, such as
`make_stream_multi_cycle(func, latency)`, often needs that function's types to build the
rest of its hardware (a stream of its payload type, a result struct to match).
`hw_arg_types(func)` and `hw_return_type(func)` read them from its annotations:

```python
from pypeline import hw_arg_types, hw_return_type, is_hw_func

(in_type,) = hw_arg_types(func)   # the parameter types, in declaration order
out_type = hw_return_type(func)   # the declared return type (same as func.return_t)
assert is_hw_func(func)           # True for @hw_func and @MAIN functions
```

They work on undecorated functions too, but a factory that calls `func` in its own
hardware needs `func` to be `@hw_func` (so that its registers simulate):
`AUTO_PIPELINE`, `make_stream_multi_cycle` and `make_stream_auto_pipeline` raise
`TypeError` otherwise. Use these helpers or `.return_t` rather than reading
`func.__annotations__` yourself.

A port annotation may reach its type through any factory argument, even one the function
body never mentions:

```python
def make_consumer(src):
    @hw_func
    def consumer(p: src.return_t) -> uint16_t:   # `src` appears only here
        return p.a + p.b
    return consumer
```

Python evaluates the annotations once, when the `def` runs, and simulation and hardware
both use the resulting type.

---

## Factory-Generated Types

Library factories build number types that are ordinary structs with operators:
`float32_t` is `make_float_t(8, 23)`, and fixed-point types come from `make_fixed_t`.

### Floating-point types

`from floating_point import float32_t, float64_t` gives IEEE 754-style struct types with
`sign` (1 bit), `exp` and `man` fields, in IEEE 754 layout, with `+`, `-`, `*` and `/`
ready to use:

```python
from floating_point import float32_t, float64_t

def bias_one(x: float32_t) -> float32_t:
    one: float32_t = float32_t.as_const(1.0)   # Python float → hardware constant
    return x + one                              # dispatches to the library's adder
```

A bare Python float literal is not a hardware value
([#345](https://github.com/JulianKemmerer/PipelineC/discussions/345)):
`float32_t.as_const(value)` converts it to a constant, and `float(x)` converts a simulated
value back to a Python `float`.

For another precision, `make_float_t(E, M)` builds the type and `register_float_ops(t)`
registers `+`, `-`, `*` and `/` for it, as the library does for `float16_t`, `float32_t`
and `float64_t`. To register just one operator, or to reuse an adder for subtraction
(`make_float_subtractor`'s `adder=` argument), use `make_float_adder`,
`make_float_subtractor`, `make_float_multiplier` and `make_float_divider`.

#### Converting between float precisions, or to/from an int

`make_float_converter(src_t, dst_t)` builds a conversion between two float types and
registers it as a [cast](#casting), so `dst_t(value)` then works:

```python
from floating_point import float32_t, float64_t, make_float_converter

float32_to_float64 = make_float_converter(float32_t, float64_t)
float64_to_float32 = make_float_converter(float64_t, float32_t)
y64: float64_t = float64_t(some_float32_value)   # same conversion, via the cast
```

The library provides those two (`from floating_point import float32_to_float64,
float64_to_float32`). `make_float_to_int(float_t, int_t)` (truncating toward zero, like
C's `(int)f`) and `make_int_to_float(int_t, float_t)` register casts the same way, and
`float64_to_int32` / `int32_to_float64` come ready-made. None of these handle subnormals,
`inf`/`NaN` or overflow specially.

Float values also provide `value.to_uint()` and `value.to_uint(uintN_t)` for truncating
numeric conversion toward zero. The default result width matches the float's packed
storage width. Pass an unsigned integer type to choose another width. `value.to_bits()`
returns the packed sign, exponent and mantissa fields without converting the number.

#### Converting to/from a raw bit pattern (e.g. `uint32_t`)

A cast converts the value, never reinterprets the bits, so there is no cast between
`float32_t` and `uint32_t`. To carry a float through a port or payload typed `uintN_t`,
pack and unpack its fields with bit slices and `concat()`:

```python
from pypeline import concat

E_LEN = len(float32_t.typeof("exp"))   # 8  -- generic: works for any make_float_t result
M_LEN = len(float32_t.typeof("man"))   # 23
S_BIT = E_LEN + M_LEN                  # 31 -- sign is the top bit

def uint32_to_float32(bits: uint32_t) -> float32_t:
    return float32_t(
        sign=bits[S_BIT],
        exp=bits[S_BIT - 1 : M_LEN],
        man=bits[M_LEN - 1 : 0],
    )

def float32_to_uint32(f: float32_t) -> uint32_t:
    return concat(f.sign, f.exp, f.man)   # first arg = MSB, matching IEEE 754 layout
```

`T.typeof(field)` gives the type of a struct's field, and `len()` of that its width, so
the same code works for `float64_t` or any other float type.

### Fixed-point types

`make_fixed_t` from `fixed_point` builds a struct wrapping one raw integer: an
`intN_t`/`uintN_t` with an implied binary point `frac_bits` bits up from the LSB:

```python
from fixed_point import make_fixed_t, register_fixed_ops

q4_12_t = make_fixed_t(4, 12)          # signed Q4.12: 4 integer bits, 12 fraction bits
ops = register_fixed_ops(q4_12_t)   # registers +, -, *, unary - globally

def bias_one(x: q4_12_t):
    one: q4_12_t = q4_12_t.as_const(1.0)   # Python float -> hardware constant
    return x + one                          # dispatches to the registered adder
```

`q4_12_t.as_const(value)` converts a Python `float` to a constant (rounding half to
even, like Python's `round()`), and `float(x)` converts a simulated value back. Every
fixed-point type has `.int_bits`, `.frac_bits` and `.signed`, for generic code such as a
filter choosing its accumulator width.

Fixed-point values provide the same `value.to_uint()` and
`value.to_uint(uintN_t)` numeric conversions, truncating toward zero after removing the
fractional bits. The method `value.to_bits()` returns the raw stored integer bits. The default
conversion width matches the fixed-point storage width.

#### `+`, `-`, `*` always grow — they never truncate

The fixed-point operators return a type **wider** than their operands, wide enough for
the exact result: `a + b` of two `q4_12_t` values is a Q5.12, not a `q4_12_t`. Bind the
result to its own type, or let Python infer it:

```python
sum_t = ops.add.return_t   # the result type of +: Q5.12 (ops.operand_t is q4_12_t)
```

`+` and `-` need operands with the same `frac_bits` (otherwise building the operator
raises `TypeError`; resize one operand first). `*` returns the exact product, with the
sum of the operands' `frac_bits`. Mixing a signed and an unsigned operand grows the result
one more bit, by the same rule as integer arithmetic (`int8_t + uint10_t` gives
`int12_t`). Arithmetic never narrows; to get a smaller result, resize explicitly (next
section).

`make_fixed_adder(a_t, b_t)`, `make_fixed_subtractor(a_t, b_t)` and
`make_fixed_multiplier(a_t, b_t)` build one operator for any pair of fixed-point types,
for example an accumulator of one width adding products of another, without registering a
global operator for every combination. `make_fixed_negate(a_t)` (for a signed `a_t`)
builds unary `-` at the input's width: negating the most negative value wraps to itself.

#### Resizing (rounding + saturation)

`make_fixed_resize(src_t, dst_t, rounding="truncate", overflow="wrap")` is the only
operation that drops bits on purpose. It converts between any two fixed-point types,
for example rounding a wide accumulator down to a narrow output sample:

```python
from fixed_point import make_fixed_t, make_fixed_resize

acc_t = make_fixed_t(12, 20)      # wide accumulator
sample_t = make_fixed_t(4, 12)    # narrow output sample
round_to_sample = make_fixed_resize(acc_t, sample_t, rounding="round_half_even", overflow="saturate")
```

`rounding` applies when the fraction narrows:
- `"truncate"`: drop the low bits, which rounds down (`-1.5` becomes `-2`);
- `"round_half_up"`: ties round toward `+∞`;
- `"round_half_even"`: ties round to the even neighbor;
- `"round_half_away"`: ties round away from zero.

`overflow` is `"wrap"` (two's-complement truncation) or `"saturate"` (clamp to the range
of `dst_t`).

`quantize_coeffs(taps, coeff_t, rounding="round_half_even")` is the plain-Python
counterpart: it quantizes a list of float filter taps to `coeff_t`'s raw integers ahead
of time, each tap on its own.

---

## Custom Operators

You can overload Python's binary and unary operators for specific pypeline types using
the registration functions:

```python
from pypeline import register_operator, register_left_operator, register_unary_operator
```

| Function | Matches | Use case |
|---|---|---|
| `register_operator(op, lhs_t, rhs_t, impl)` | exact `(lhs, rhs)` pair | custom addition on a struct type |
| `register_left_operator(op, lhs_t, impl)` | left type only | variable-width shift where rhs type is inferred |
| `register_unary_operator(op, operand_t, impl)` | operand type | custom negation |

`op` strings: `"PLUS"` (`+`), `"MINUS"` (`-`), `"INFERRED_MULT"` (`*` — not
`"MULT"`/`"TIMES"`), `"DIV"` (`/` — not `"DIVIDE"`), `"SL"` (`<<`), `"SR"` (`>>`),
`"NEGATE"` (unary `-`), `"GT"`/`"GTE"`/`"LT"`/`"LTE"` (`>`/`>=`/`<`/`<=`), `"EQ"`/`"NEQ"`
(`==`/`!=`).

An implementation is combinational: one with `Reg` state stops the build with an internal
`KeyError`, and native simulation gives all its uses one state. Call a stateful function
directly instead of through an operator
([#414](issues_inventory.md#issue-414)).

`lhs_t`/`rhs_t`/`operand_t` can also be a **type matcher** (`any_uint_t`, `any_int_t`,
`any_integer_t`, `uint_upto(n)`, `int_upto(n)`), so that one registration covers every
width. Then `impl` is a **factory** `func(lhs_t[, rhs_t]) -> hw_func`, called once for
each concrete type (pair) used:

```python
from pypeline import register_operator, any_integer_t
from operators.soft_add import make_soft_add_ripple

register_operator("PLUS", any_integer_t, any_integer_t, make_soft_add_ripple)
```

The `operators` library has such factories: soft (bitwise-gate) implementations of every
integer operator, in several flavors (ripple or carry-select add, shift-add or Karatsuba
multiply, subtract or bitwise compare):

```python
from operators.soft import register_soft_ops
register_soft_ops()                  # whole design, soft all the way to bitwise leaves
register_soft_ops(scope=my_func)     # only my_func's own body

from operators.soft import register_soft_mult_karatsuba
register_soft_mult_karatsuba()       # swap in a different flavor; last registration wins
```

Karatsuba's default leaves are soft shift-and-add multipliers below 16 bits, all fabric
logic, meant for ASIC-style builds. On an FPGA, the leaves can instead be ordinary
inferred `*`, which the vendor tool maps to DSP blocks:

```python
from operators.soft import register_mult_karatsuba_inferred_leaves
register_mult_karatsuba_inferred_leaves()   # every unsigned * above 34 bits

# Or for one width only, as an exact-type registration or a direct call:
from operators.soft_mult import make_mult_karatsuba_inferred_leaves
mul130 = make_mult_karatsuba_inferred_leaves(uint130_t, uint130_t)   # threshold=34
register_operator("INFERRED_MULT", uint130_t, uint130_t, mul130)
```

At threshold 34, a 130 × 130 product becomes nine 32–34-bit inferred leaves (measured DSP
and LUT counts: [`SYN_DESIGN.md`](SYN_DESIGN.md#karatsuba-with-inferred-leaves)). The leaves
always use the built-in `*`; for another leaf, pass a multiplier factory as
`make_soft_mult_karatsuba(l_t, r_t, threshold, leaf=...)`.

Five operator families have soft implementations registered **by default**, because
nothing else implements them: integer unary negate, integer `>`/`>=`/`<`/`<=`, `/`, `%`,
and shifts by a variable amount. A registration in your design overrides them.

The `floating_point` library registers its operators for you (`from floating_point import
float32_t` makes `a + b` work), and `register_float_ops` registers them for a new float
type. One operator by hand:

```python
from floating_point import make_float_t, make_float_adder, register_operator

my_float_t = make_float_t(6, 9)             # a non-standard precision
my_adder = make_float_adder(my_float_t)
register_operator("PLUS", my_float_t, my_float_t, my_adder)
```

Registrations are global. To limit a registration to a single function's
elaboration, use the `scope=` keyword:

```python
register_unary_operator("NEGATE", my_t, negate_my_t, scope=my_function)
```

The hardware doesn't always follow a scope
([#385](issues_inventory.md#issue-385)). It is ignored on a plain module-level
`@hw_func`. It is also ignored for an operator on types that another function has
already used, when the global registration is a type matcher, as the defaults are. Check
the operator's entity names in the generated VHDL, or register globally instead.

Registered operators work in native simulation too: `a + b` on two registered struct
values calls the implementation, and an operator with no registration raises
`TypeError`.

Whether simulation runs the matcher registrations (`any_integer_t` and friends) is a
choice, set with `set_sim_soft_ops(spec)` in the source or the `PYPELINE_SIM_SOFT_OPS`
environment variable:

| spelling | meaning |
|---|---|
| `None`, `all`, `1` | every registered operator runs (**default**) |
| `none`, `0` | matcher registrations don't run; Python's built-in arithmetic does |
| `NEGATE,LT,LTE,GT,GTE` | only those operators run |

Both give the same values. Running the registered logic checks the operator
implementation itself, but it is much slower (a 16-bit soft `/` takes about 42 ms per
call, against 1.5 µs built in), so turn it off for long simulations that only need the
values. Registrations for exact types always run.

> **Unary `-` widens.** `-x` on an integer produces `int<width+1>_t`, signed, in both
> layers: `-uint24_t(5)` is `int25_t -5`, and negating a signed minimum widens rather
> than wrapping. Annotate the destination accordingly. A registered `NEGATE`
> implementation must return that type too, or registering it would change the type of
> every negate in the design — see `make_soft_negate`.

### Cheap and expensive ways to say the same thing

An operator you write is an operator you get. Two things make an innocent-looking line
expensive:

- **A constant operand still counts as an input when timing is measured.** `x * -1` is
  timed as a full multiplier, even where the vendor tool would later simplify it, and
  automatic pipelining plans around that delay.
- **A soft-registered operator is a whole submodule.** Under `register_soft_ops()`, a
  stray `1 - bit` is a ripple-borrow subtractor, not an inverter.

| Instead of | Write | Why |
|---|---|---|
| `-x` as `x * -1` | `wide: out_t = x` / `not_wide: out_t = ~wide` / `result: out_t = not_wide + 1` | An inverter row plus an increment, not a multiplier. The widen must be its own statement *before* the `~`, or the inversion happens at `x`'s width and a trailing annotation cannot recover the sign. |
| `1 - bit` (a `uint1_t`) | `bit ^ 1` | One bitwise operation instead of a subtract. |
| `k * x` for a Python-constant `k` | a Python `if` on `k`, or `operators/comb_opt.py`'s `make_constant_mult` | A branch on an elaboration-time constant costs nothing; only the taken arm is elaborated. |
| `x / 2**n`, `x % 2**n` | `operators/comb_opt.py`'s `make_power_of_two` | A shift or a mask instead of a divider. |
| widening by arithmetic | an annotated assignment (`wide: big_t = x`) | Pure wiring — zero-extend or sign-extend, no operator at all. |

`include/pypeline/bits.py` (`make_clz`, `make_shifter_sl`, `make_shifter_sr`) and
`include/pypeline/operators/comb_opt.py` hold the ready-made cheap primitives.

---

## Global Signals

Global signals are module-level wires shared between `@MAIN` functions.
They are declared at module scope (outside any function) using a type annotation.
Keep any name used in a global declaration's type bound to the same value throughout
the module, since Python versions can evaluate that type at different points.
A build's `diagram.html` shows every `@MAIN` and the global wires between them, field
by field and in the direction each field is driven
([Viewing the design](README.md#viewing-the-design)).

### `Wire[T]` — shared combinational signal

```python
main_a_in: Wire[uint1_t]  # input into main_a
main_a_out: Wire[uint1_t]  # output from main_a
@MAIN
def main_a():
    main_a_out = ~main_a_in

main_b_in: Wire[uint1_t]  # input into main_b
main_b_out: Wire[uint1_t]  # output from main_b
@MAIN
def main_b():
    main_b_out = ~main_b_in

# Connect output of A into B
# and output of B into A
# (nevermind this is bad combinatorial loop in synthesis)
@MAIN
def a_b_connect():
    main_b_in = main_a_out
    main_a_in = main_b_out
```

Rules:
- Each `Wire[T]` must have at least one writer function, and each writer function has
  exactly one instance in the design hierarchy. Several writer functions may split a
  compound wire between them (see
  [Splitting a compound wire](#splitting-a-compound-wire-across-multiple-writer-functions)).
- Any number of functions may read it.
- `Wire[T]` is **not** a register — it carries no value across clock cycles.
- No `global` statement is needed: inside the module that declares it, `w = ...` writes
  the wire and `w` reads it. So the name can't also be a local there (a parameter, an
  annotated local, a loop variable, ...), and neither can the name of an imported module
  that declares wires; that is an error. Other files can use the name freely and reach
  the wire as `module.w`.
- `module` can be any Python value holding the module: a closure variable (a factory
  given the module), a tuple element (`MODULES[0].w`), a loop variable
  (`for m in MODULES: m.w = x`) or a local assigned one (`m = MODULES[0]`). Hardware
  can't pick a module by a run-time condition, so assigning one inside a runtime `if` or
  ternary is an error: write each module's wire in its own branch instead.
- Unpacking assignment writes wires like any other assignment:
  `w, count = x, count + 1`.

### Reading and writing the same wire in its writer function

A function that drives a wire can also read it, like a local variable: reads and writes
follow program order, and every other function sees the value at the end of its body.

```python
w: Wire[uint8_t]

@MAIN
def writer():
    w = 0
    w += 1   # read-after-write: normal local semantics — w is now 1
```

Reading a field **before** the function writes it returns **zero**, as an undriven field
does (see below):

```python
point_out: Wire[point_t]   # point_t has fields .x, .y

@MAIN
def writer():
    # point_out.x has not been written yet this function -- reads as 0.
    point_out.x = point_out.x + 1   # writes 0 + 1 = 1
```

This applies to the leaves a function writes itself. Leaves of a split wire that
another function writes read that function's live value (see
[Splitting a compound wire](#splitting-a-compound-wire-across-multiple-writer-functions)).

### Partially-driven compound wires read undriven fields as zero

Fields (or array elements) that the writer never assigns read as zero everywhere:

```python
point_out: Wire[point_t]   # point_t has fields .x, .y

@MAIN
def writer():
    point_out.x = 5   # .y is never assigned

@MAIN
def reader():
    v = point_out   # v.x == 5, v.y == 0
```

### Splitting a compound wire across multiple writer functions

A struct or array `Wire[T]`/`Output[T]` may have **several** writer functions, each
driving different fields. The wire behaves **like one independent wire per scalar
field**: each is driven by the function that writes it, fields nobody drives read as
zero, and every reader, the writers included, sees each field's current value.

```python
main_ab_in:  Wire[uint1_t]   # input into main_a and into main_b
main_ab_out: Wire[point_t]   # output .x from main_a and .y from main_b

@MAIN
def main_a():
    main_ab_out.x = ~main_ab_in

@MAIN
def main_b():
    main_ab_out.y = ~main_ab_in

@MAIN
def a_b_connect():
    main_ab_in = main_ab_out.x ^ main_ab_out.y
```

- A writer may claim any fixed path: a field (`w.x`), a nested field (`w.a.x`), a whole
  sub-struct (`w.a`), or an array element at a constant index (`w.arr[2]`, also from an
  unrolled loop).
- A write may be conditional (`if en: w.x = v`): on cycles it doesn't happen, that field
  reads zero.
- A writer can be any function in the hierarchy, not only a `@MAIN` body, and it has
  exactly one instance.
- Two writers claiming overlapping parts (the same field, a field inside another's
  sub-struct, or the whole wire) is an error naming both.
- With several writers, writes through a hardware (variable) array index are not
  supported ([#350](https://github.com/JulianKemmerer/PipelineC/discussions/350)).
- Each field is on its writer's clock, and its readers must be on that clock too, unless
  the wire is an async wire ([Which clock a global wire is on](#which-clock-a-global-wire-is-on)).

### `Input[T]` / `Output[T]` — top-level FPGA ports

`Input[T]` and `Output[T]` work like `Wire[T]` but also appear as ports in the generated
VHDL entity, matching FPGA pin constraint files.

```python
from pypeline import Input, Output, uint1_t

button: Input[uint1_t]    # physical FPGA input pin
led:    Output[uint1_t]   # physical FPGA output pin

@MAIN
def blinker():
    led = ~button          # invert the button to drive the LED
```

Port names match the pin names in your constraint (XDC/PCF) file exactly.

In simulation, drive an `Input[T]`'s per-cycle value with `@sim_input` — see
[Simulation](#simulation).

### Wire declarations have no initialiser

```python
my_wire: Wire[uint32_t]       # correct
my_wire: Wire[uint32_t] = 0  # error — initialisers are not allowed on Wire/Input/Output
```

### Global wires in pipelined code

A function has pipeline stages when the compiler adds registers to it (see
[Part II](#part-ii--temporal-behavior)). That covers an `AUTO_PIPELINE`-tagged
function, a `@MAIN` the sweep pipelines, and a helper the sweep slices inside one of
those. A [`@pipeline_latency`](#fixed-user-pipelines) function supplies its own
registers and gets none added, so its body keeps ordinary same-cycle wire timing.
Inside a function with pipeline stages, every global wire it touches behaves like an
extra argument or return value of **that function**:

- **Reads** are sampled together with the function's arguments, at its first stage.
  Every read of a wire in the function sees that one sample, however late the
  pipeline uses it; delay registers carry the value to its uses.
- **Writes** are published together with its return value, at its last stage. A wire
  computed early is held in delay registers until then. Several writes in the function
  still follow program order, and other functions see the final value.
- The input/output registers the sweep may add to a function hold its global reads
  and writes too, so they stay lined up with its arguments and return value.

A global wire is connected straight to the function that uses it, with no registers in
between, and the alignment above concerns only that function's own stages. A function
called inside a pipeline sits at some stage of it. Its global reads and writes line up
with *its own* arguments and return value at that stage, not with the enclosing
pipeline's inputs and outputs:

```python
g: Wire[uint16_t]

@hw_func
def read_g(x: uint16_t) -> uint16_t:
    return x + g              # no stages of its own: reads g when it runs

@hw_func
def core(x: uint16_t) -> pair_t:
    q: uint16_t = slow(x)     # say this fills core's 2 stages
    early: uint16_t = read_g(x)   # at core's stage 0: g as x entered
    late: uint16_t = read_g(q)    # at core's stage 2: g two cycles later
    return pair_t(a=early, b=late)

AP = AUTO_PIPELINE(core, latency=2)
```

`early` and `late` see `g` from different cycles. If `core` read `g` itself, both uses
would see the sample taken with `x`. For a compound wire, the fields one function
writes are published together. Another function writing other fields of the same wire
keeps its own timing.

#### `VOLATILE` wires

Alignment costs delay registers when a wire is used far from a function's first or last
stage. Some signals don't need to line up with the data, for example configuration and
mode settings or status and debug outputs. Declare those `VOLATILE`:

```python
threshold: Input[uint32_t, VOLATILE]   # Wire[T, VOLATILE] and Output[T, VOLATILE] too
status: Wire[status_t, VOLATILE]
```

Inside pipelined functions a `VOLATILE` wire is neither aligned nor registered:

- Each operation that consumes it reads it at the stage where that operation runs, so
  two reads in one function can see values from different cycles.
- A write is driven as soon as its value is ready, wherever the pipeline's stages put
  that. Different `VOLATILE` wires, and different writer functions, can change at
  different times.
- Limitation: the fields one function writes into one compound `VOLATILE` wire are
  driven together, when the last of them is ready. Use separate wires (or separate
  writer functions) for outputs that should appear independently.

In code without pipeline stages, such as a stateful `@MAIN` or a `--comb` build,
`VOLATILE` makes no difference.

#### Limitations

- **Arguments and return values are always aligned.** There is no `VOLATILE` argument
  or return value yet. For an unaligned input, read a `VOLATILE` wire inside the
  function instead of passing the value in.
- **Native simulation models only some global wires in pipelines.** For a pipelined
  `@MAIN` or an `AUTO_PIPELINE` call with latency, it evaluates the function's body at
  the cycle the inputs enter. It publishes the writes with the delayed return value.
  That is exact for non-`VOLATILE` wires used directly in that function's own body.

  Two cases stop native simulation with `SimPipelineModelError`: a global wire used
  by a function called inside the pipeline, and a `VOLATILE` wire used by the
  pipelined function. Simulate the generated hardware instead (`--cocotb --ghdl`), or
  move the access into the pipelined function and pass the value as an argument or
  return value.

  Code that runs without pipeline stages has no such limit. That covers stateful
  `@MAIN`s and every `--comb` simulation apart from `AUTO_PIPELINE(..., latency=N)`
  call sites.

### `Inst[f]` — global instances

A global instance is one instance of a hardware function placed at module level. Its ports
become a global wire, so any function in the design can drive its inputs and read its
outputs. The compiler adds the `@MAIN` that holds the instance:

```python
from pypeline import *                    # Inst included

@hw_func
def alu(a: uint8_t, b: uint8_t) -> uint8_t:
    return a + b

alu0: Inst[alu]                           # one alu, shared by the design

@MAIN
def decoder():
    alu0.a = 3                            # drive its inputs
    alu0.b = 4

@MAIN
def writeback():
    result = alu0.out                     # read its output, in the same cycle
```

This replaces declaring a wire per input and output and writing a wiring `@MAIN` that calls
the function. It suits an instance that several modules or clocks must reach, such as a FIFO
between two clocks. For anything else, prefer to call the function in a `@MAIN`: there the
order of the calls and assignments shows how data flows.

**Ports.** Each port of `f` is a field of the instance:

| Port of `f` | Field | Driven by |
|---|---|---|
| argument `a` | `alu0.a` | your functions |
| the return value | `alu0.out` | the instance |
| an [interface port](#bidirectional-ports-interface) `x_if`: a `.fwd_t` or `.fb_t` argument plus the return field of the same name | `alu0.x_if`, one field holding both halves (`.stream` and `.ready` for a stream; a field that is itself an interface holds both of its halves too, `alu0.x_if.wr_req_if.ready`) | an input port: your functions drive the feedforward half and the instance the reverse half (`.ready`), leaf by leaf through nested interfaces; an output port the other way round |
| a plain field of a returned port bundle, such as an `idle` flag next to stream ports | `alu0.idle` | the instance |

A stream module is an instance with its stream ports as fields:

```python
sb: Inst[make_skid_buffer(cmd_t)]

@MAIN
def producer():
    sb.stream_in_if.stream.data = next_cmd()
    sb.stream_in_if.stream.valid = 1
    if sb.stream_in_if.ready:             # accepted
        ...

@MAIN
def consumer():
    sb.stream_out_if.ready = 1
    if sb.stream_out_if.stream.valid:
        run(sb.stream_out_if.stream.data)
```

The compiler adds one `@MAIN` per instance, `<name>_INST` (`alu0_INST` for `alu0`,
prefixed with the module's name for an instance declared in an imported module).
Generated VHDL shows it under that name, and timing reports call it
`global instance alu0 [top.py:7]`.

Rules:

- `f` is a `@hw_func`, including one made by a factory or written in raw VHDL, or an
  `AUTO_PIPELINE(f)` tag. A `@MAIN` cannot be an instance.
- Its ports follow the [`Wire[T]` rules](#wiret--shared-combinational-signal) leaf by
  leaf: several functions may drive different inputs, each function with exactly one
  instance in the hierarchy; any number of functions may read; an input that no function
  drives reads zero.
- Driving a field the instance drives is an error that names the instance and its inputs.
- Writes into an input use constant indices or whole values. An instance's wire always has
  several writers (your functions and the instance), and a variable-index write is not
  supported on a wire with more than one writer function
  ([Splitting a compound wire](#splitting-a-compound-wire-across-multiple-writer-functions)).
- `Inst[f]` takes no initializer and is declared at module level only.
- An argument named `out` next to a plain return value is an error, as is a return field
  that has an argument's name without being the other half of its interface port. So is a
  function named `<name>_INST`, which would clash with the instance's `@MAIN`.
- In the generated VHDL a field whose name is a VHDL reserved word gets a suffix, as struct
  fields do: `alu0.out` is the record field `out_v`.

**Clock.** An instance runs on the clock of the functions that use it. Clock inference
passes through it as through a wire: a bare `@MAIN` that uses an instance takes the rate of
another `@MAIN` that uses it. Users on two different clocks are an error, unless `f` was
written to be [used on several](#instances-on-several-clocks). A
[global FIFO](#fifot--global-fifos) is the exception: inference does not pass through it.

**Latency.** An instance adds no registers of its own, so its outputs follow its inputs
like a function call's: in the same cycle, or after `f`'s own registers. The sweep never
pipelines an instance's `@MAIN`. To pipeline an instance, make its hardware an
`AUTO_PIPELINE` tag, `alu0: Inst[AUTO_PIPELINE(alu)]` (or `AUTO_PIPELINE(alu, latency=2)`
for a fixed latency): its inputs are then sampled and its outputs driven
[aligned with the pipeline](#global-wires-in-pipelined-code). A function that both drives
and reads one interface port of an instance, as a producer driving `.stream` and reading
`.ready` does, never gets pipeline stages: its handshake would break. `AUTO_PIPELINE` of
such a function is an error that points to
[`make_stream_auto_pipeline`](#pipelined-stream-wrappers-make_stream_auto_pipeline).

**Simulation.** Native simulation runs each instance as the same compiler-made `@MAIN`, with
its own state: two instances of one stateful function keep separate registers.

**Reset.** An instance resets with its clock's primary reset (`make_clock(..., reset=)`),
every register in it, as if its `@MAIN` had `reset_registers="all"`; on a clock without
one it is not reset. The declaration takes no reset keyword. See
[Resets and global instances](#resets-and-global-instances).

### `Fifo[T]` — global FIFOs

A global FIFO is a buffer between a producer function and a consumer function anywhere in
the design. It is declared at module level like a wire, with the FIFO hardware as its
initializer:

```python
from pypeline import *                    # Fifo and global_fifo included

cmds: Fifo[cmd_t] = global_fifo(16)       # holds at least 16 cmd_t words

# Both MAINs run on the default clock, so this is a synchronous FIFO.
@MAIN
def parser():
    n: Reg[uint8_t]
    cmds.wr.stream.data = make_cmd(n)     # the write end
    cmds.wr.stream.valid = 1
    if cmds.wr.ready:                     # accepted: build the next command
        n += 1

@MAIN
def executor():
    slow: Reg[uint1_t]
    cmds.rd.ready = slow                  # the read end: take a word every other cycle
    if cmds.rd.xfer():
        run(cmds.rd.stream.data)
    slow = ~slow
```

A global FIFO is always a valid/ready stream. `T` is the data type, and the FIFO supplies
the handshake, so each end is a
[valid/ready stream](#the-stream-interface-validready-handshaking) of `T` (`.xfer()`,
`.stall()`, `.waiting()`, `.idle()`, `hs_wave`, and `INTRF_ASSIGN` accept `.wr`/`.rd` ends directly). The producer uses
the write end `.wr`, and the consumer the read end `.rd`:

| End | It is the FIFO's | The function using it drives | and reads |
|---|---|---|---|
| `cmds.wr` | input port | `.stream` (`.data` and `.valid`) | `.ready` |
| `cmds.rd` | output port | `.ready` | `.stream` (`.data` and `.valid`) |

An end's halves are the ones a stream module's ports carry: `.stream` is a
`make_stream_t(T)` value and `.ready` a `uint1_t`. Two `Fifo[T]` ends, or a
`Wire[stream_if_t]` and a `Fifo[T]` end, connect directly with `INTRF_ASSIGN(dst, src)`;
connecting an instance call's output port to a FIFO end passes `ready` in and writes
`.stream`:

```python
cmd_if_t = make_stream_interface(cmd_t)

@MAIN
def cmd_source():                         # the producer, written with a stream module
    r = parse(..., cmd_out_if=cmd_if_t.fb_t(ready=cmds.wr.ready))
    cmds.wr.stream = r.cmd_out_if.stream
```

**The hardware.** `global_fifo(n)` builds the library FIFO,
[`make_stream_fifo`](#fifos-make_stream_fifo). `global_sync_fifo(n)` builds the same
FIFO and also states that both ends stay on one clock. Any other single-clock module with
one valid/ready input port and one valid/ready output port of `T` can be the initializer
instead, written in Pypeline or in raw VHDL: for example `make_stream_fifo(T, 256)` or
`make_skid_buffer(T)`. Its ports must carry `make_stream_t(T)` with a `uint1_t` ready, as
the stream modules built on `make_stream_interface(T)` do. The compiler checks them and
names the module if they don't match.

A global FIFO is a [global instance](#instf--global-instances) of its hardware whose two
stream ports are the ends `.wr` and `.rd`, with the stricter rules below. The compiler adds
one `@MAIN` per global FIFO, `<name>_FIFO` (`rx_FIFO` for `rx`, prefixed with the module's
name for a FIFO declared in an imported module). It holds the FIFO hardware and runs on its
ends' clock. Generated VHDL shows it under that name, and timing reports call it
`global FIFO rx [top.py:14]`.

**Across clocks.** The same `global_fifo(n)` becomes an async FIFO when its two ends are
used on different clocks. `global_sync_fifo(n)` and `global_async_fifo(n)` say which one you
expect. See [Clock-Crossing FIFOs](#clock-crossing-fifos).

**A whole port.** `Fifo[X_if_t]`, with an [interface](#bidirectional-ports-interface) whose every
part is a valid/ready stream, is one declaration for a FIFO per stream. Each end is a whole
port, an `X_if_t.wire_t`, so the FIFO goes between two ports as a wire would, with an
`INTRF_ASSIGN` at each end:

```python
@interface
class bus_if_t(NamedTuple):
    req_if: make_stream_interface(req_t)               # wr -> rd
    resp_if: Feedback[make_stream_interface(resp_t)]   # rd -> wr

bus_fifo: Fifo[bus_if_t] = global_fifo(16)

@MAIN(cpu_clk)
def cpu_side():
    INTRF_ASSIGN(bus_fifo.wr, cpu.bus_if)       # cpu: Inst[...], with an output port bus_if

@MAIN(ddr_clk)
def ddr_side():
    INTRF_ASSIGN(ddr.bus_if, bus_fifo.rd)       # ddr: Inst[...], with an input port bus_if
```

The words of a `Feedback[...]` stream go in at `rd` and come out at `wr`, so there the
function using `bus_fifo.wr` drives `.resp_if.ready` and reads `.resp_if.stream`. Nested
interfaces and arrays of them work too. A function can also drive and read the streams one
by one (`bus_fifo.wr.req_if.stream.data = ...`). Each stream's FIFO holds `n` words, and the
streams don't wait for each other. The one-clock hardware is the library's
[`make_interface_fifo(X_if_t, n)`](#fifos-make_stream_fifo).

Rules:

- Exactly one function uses each end, so a FIFO is point-to-point. Fan out through a
  broadcast module, as for any interface ([Array ports](#array-ports-fan-out)). That
  function may be a helper anywhere in the hierarchy, with exactly one instance.
- Both ends must be used. An unused end is an error that names it.
- Driving a half that the FIFO drives (`cmds.wr.ready`, `cmds.rd.stream`), or a whole end,
  is an error that names the end.
- Ends on two clocks make an async FIFO ([Clock-Crossing FIFOs](#clock-crossing-fifos)),
  except for `global_sync_fifo(n)` and a single-clock module, where they are an error. Clock
  inference does not pass through a FIFO, so a bare `@MAIN` does not take its clock from
  the other end.
- Writes into an end use constant indices or whole values. A FIFO's wire always has
  several writers (the producer, the consumer and the FIFO), and a variable-index write
  is not supported on a wire with more than one writer function
  ([Splitting a compound wire](#splitting-a-compound-wire-across-multiple-writer-functions)).
- `T` is a data type, or a whole interface whose every part is a valid/ready stream (a
  `stream` of `data` and `valid`, and a one-bit `ready`). `Fifo[make_stream_interface(T)]`
  is `Fifo[T]`. A port half, an interface with any other field, and an array of interfaces
  (put it in a field of one interface) are errors.
- A `Fifo[X_if_t]` takes `global_fifo(n)`, `global_sync_fifo(n)` or `global_async_fifo(n)`,
  not a FIFO module.
- `n` is the minimum number of words. It is rounded up to a power of two, at least 2. The
  output register holds one word more, as in `make_stream_fifo`.
- Wider words are an array type: `Fifo[uint8_t[4]]`.
- Unlike a `Wire[T]`, a `Fifo[T]` needs its initializer.
- A function named `<name>_FIFO` would clash with the FIFO's `@MAIN` and is an error.

**In pipelined code.** A function that both drives and reads one end, as a producer
driving `.stream` and reading `.ready` does, never gets
[pipeline stages](#global-wires-in-pipelined-code). With stages its reads would be sampled
at the first stage and its writes published at the last, so the handshake would break. The
sweep leaves such a function unpipelined, and `AUTO_PIPELINE` of it is an error. Keep the
handshake outside the pipeline with
[`make_stream_auto_pipeline`](#pipelined-stream-wrappers-make_stream_auto_pipeline). A
function that only drives an end, or only reads one, pipelines as usual. A global FIFO
itself is never pipelined. A critical path inside a FIFO fails the build naming the FIFO,
since auto-pipelining cannot cut it; a path from the FIFO into a function's logic belongs
to that function's `@MAIN`.

**Simulation.** Native simulation runs each global FIFO as the same compiler-made
`@MAIN`, so the library FIFO runs through its
[`@sim_model`](#sim_model--python-simulation-models-for-hardware-functions), and any other
initializer through its own simulation.

**Reset.** A global FIFO on one clock resets with that clock's primary reset, like a
global instance: it empties. A FIFO between two clocks is not reset. See
[Resets and global instances](#resets-and-global-instances).

---

### Part II — Temporal behavior

An ordinary call finishes in the same cycle. Part II covers time: resets, which put
registers back to their initial values; `MULTI_CYCLE[...]`, which gives one slow
register-to-register path `N` cycles to settle; and the **automatic** (HLS-like)
constructs, which choose an implementation for you. Each automatic construct also has a
valid/ready stream wrapper in Part III, so neighboring hardware doesn't depend on which
one it talks to.

## Resets

A register's initial value (`count: Reg[uint8_t] = 3`, or zero without one) is its
power-up value on an FPGA. A **reset** puts registers back to those values while the
design runs: while the reset signal is 1 at a rising clock edge, each register it resets
takes its initial value instead of its next value. Pypeline resets are synchronous and
active high.

### Declaring a reset: `make_reset()`

Bind `make_reset()` to a module-level `uint1_t` `Input` (a top-level pin) or `Wire`
(driven by one `@MAIN`), on the line that declares it:

```python
from pypeline import *

rst: Input[uint1_t] = make_reset()     # the top-level pin rst
clk = make_clock(100.0, reset=rst)     # rst is clk's primary reset
```

`make_clock(..., reset=)` makes the reset the clock's **primary reset**: every `@MAIN` on
that clock has it unless it names another, `@MAIN(100.0)` as much as `@MAIN(clk)`, since an
unnamed `make_clock(100.0)` is the clock `@MAIN(100.0)` runs on. `clk.reset` reads it back.
A bare `@MAIN` uses the primary reset of the clock it is given (see
[Which clock a bare `@MAIN` gets](#which-clock-a-bare-main-gets)). The default clock, the
one bare `@MAIN`s run on when no clock is named or inferred, has no `make_clock` and so no
primary reset: its `@MAIN`s can name a reset with `MAIN(reset=)`, but its global
instances and FIFOs cannot reset. Name the clock (`make_clock(rate, reset=rst)`) for that.

### Which registers reset: `reset_registers=`

A reset being available resets nothing by itself. Each `@MAIN` says which registers below
it reset:

```python
@MAIN(clk, reset_registers="all")   # every register below dut resets with rst
def dut():
    count: Reg[uint8_t] = 3           # resets to 3
    hist: Reg[uint8_t, NO_RESET]      # never resets

@MAIN(clk)                            # the default, "requested"
def ctrl():
    pc: Reg[uint32_t, RESET]          # resets with clk.reset
    last: Reg[uint8_t]                # does not reset
```

- `reset_registers="requested"` (the default) resets only `Reg[T, RESET]` registers.
- `reset_registers="all"` resets every register below the `@MAIN` except
  `Reg[T, NO_RESET]` ones: your own `Reg[T]`s, the state inside library blocks (FIFOs,
  skid buffers, RAM requests in flight), and the registers the compiler adds (pipeline
  stages of `AUTO_PIPELINE`, an `AUTO_FSM`'s state, I/O registers).
- `MAIN(..., reset=other)` resets with another reset; `MAIN(..., reset=None)` has none.

The markers go in any order with a `MULTI_CYCLE` role: `Reg[T, RESET, MC.start]`. A
function called from two `@MAIN`s resets under each one's choice; it becomes two hardware
modules when the choices differ.

In hardware code the reset's name is an ordinary `uint1_t` signal: `if rst:` is plain
logic, and a register you clear that way is not reset in the sense above.

### What a reset does

- Each register that resets takes its initial value: its `= value`, else zero (the first
  member for an enum). The reset has priority over a [clock enable](#clock-enable-via-if-around-a-call):
  a register resets in a cycle its call is skipped.
- A FIFO (`make_stream_fifo`, a same-clock global `Fifo[T]`) empties: no word is valid in
  the cycle after the reset, and its write side shows free space.
- A RAM keeps its contents. Requests in flight are cancelled, and the write at the reset
  edge does not happen. Only valid bits reset: `rd_data` keeps its last value, so read it
  with its `valid`. No reset reaches the memory or the registers beside it, so the RAM
  still maps to block RAM.
- Global wires are combinational and are not reset. Where a reset design meets hardware
  that is not reset (a top-level AXI-Stream port, say), gate `valid` and `ready`
  yourself.
- [Raw VHDL](#raw-vhdl-passthrough-vhdl) keeps its state unless it says
  `vhdl(text, reset="sync")`, which lets the text use `RESET`.

### Resets and global instances

A global instance (`Inst[f]`) and a same-clock global FIFO run on one clock and reset with
that clock's primary reset, under `"all"`. Their declarations take no reset keyword. A
`reset_registers="all"` `@MAIN` that uses one must reset with the same reset; make it the
clock's reset (`make_clock(..., reset=...)`). A global FIFO between two clocks is not
reset, and a `reset_registers="all"` `@MAIN` at either end of one is an error.

An instance [used on several clocks](#instances-on-several-clocks) resets only its parts on
its own clock. During that reset they take nothing from the FIFOs to its other parts and put
nothing in, so the words in those FIFOs are kept. Words that the reset parts themselves held are
lost, as in any reset. A `Reg[T, RESET]` in a part on another clock is an error, and so is a
`reset_registers="all"` `@MAIN` that uses the instance there.

### Resets and clocks

A reset is synchronous to the clock of each `@MAIN` it resets: a reset pin may reset
`@MAIN`s on one clock only, and a reset `Wire` must be driven on the clock it resets.
Bring an asynchronous source into a clock through two registers of that clock:

```python
BTN: Input[uint1_t, ASYNC]             # a button, synchronous to nothing
cpu_rst: Wire[uint1_t] = make_reset()
cpu_clk = make_clock(100.0, name="cpu", reset=cpu_rst)

@MAIN(cpu_clk, reset=None)             # the synchronizer is not reset by its own output
def btn_sync():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    cpu_rst = s1
    s1 = s0
    s0 = BTN
```

A `@MAIN` cannot be reset by a reset that logic below it drives. An active-low reset is
inverted the same way: `rst = ~rst_n` in the `@MAIN` that drives the reset `Wire`.

### Resets in simulation

Native simulation and the generated cocotb testbench drive a reset pin to 1 in cycle 0 and
to 0 after it, so registers that reset start from their initial values. A reset pin that
Python code drives (a `@sim_input`) gets no such pulse, and a reset `Wire` comes from its
logic. `sim_call` runs with every reset inactive. Under a reset, `sim_print`,
`sim_assert` and `@sim_output` keep running, and the `Reg[T]` state of a `@sim_output` or
`@sim_input` resets like a register of the `@MAIN` that calls it.

### ASIC targets

An ASIC has no register power-up values, so an initial value there holds only through a
reset. When a design targets one (`PART("sky130")`, `--syn_tool device_models` or
`--syn_tool pyrtl`), every register declared with `= value` must reset: its `@MAIN` has a
reset and resets it (`reset_registers="all"`, or `Reg[T, RESET]`). Otherwise the build
stops and names each such register. Registers without an initializer are not checked, nor
is a build that names no part or tool.

## Multi-Cycle Paths: `MULTI_CYCLE[...]`

Combinational logic normally has one clock period to settle. When a slow operation (a
division, a deep arithmetic chain) sits between two registers whose result the
surrounding logic only samples every `N` cycles, `MULTI_CYCLE[N]` tells the synthesis
tool to allow `N` cycles for that one register-to-register path. The compiler adds no
pipeline registers to the logic between them (an explicit `AUTO_PIPELINE` call inside it
is still pipelined, outside the `N` cycles).

```python
from pypeline import Reg, MULTI_CYCLE

def my_fsm(i: my_struct_t) -> my_struct_t:
    o: my_struct_t
    MC = MULTI_CYCLE[32]                      # allow up to 32 cycles between these two regs
    data0: Reg[my_struct_t, MC.start]
    data1: Reg[my_struct_t, MC.end]
    o = data1
    data1 = big_comb_multi_cycle_func(data0)  # slow combinational logic — gets up to 32 cycles
    data0 = i
    return o
```

`.start` marks the register whose output feeds the slow logic and `.end` the register
that captures its result. Each tag is used exactly twice, on two `Reg[T]` declarations
in the same function. The tag only relaxes the timing check: it changes nothing in
simulation or in the registers' values.

**Requires Vivado.** Without a `PART()` target it does nothing, and with another
synthesis tool the build stops with an error
([#346](https://github.com/JulianKemmerer/PipelineC/discussions/346)). The tagged registers
are kept out of DSP blocks so the constraint applies to them, which can cost a few fabric
registers. An `MCP timing coverage error` means a reported path conflicts with its
multi-cycle constraint ([details](AUTO_MULTI_CYCLE_DESIGN.md#2-constraints)).

[`AUTO_MULTI_CYCLE(...)`](#auto_multi_cycle) chooses `N` for you, and
[`make_stream_multi_cycle`](#multi-cycle-stream-wrapper-make_stream_multi_cycle) wraps a
whole slow function in this pattern behind a valid/ready stream.

---

## Automatic (HLS-like) Implementation

Describe *what* to compute as an ordinary pure `@hw_func`, and let the tool choose how:

| Feature | Trade-off | Core `.latency` | Stream wrapper |
|---|---|---|---|
| `AUTO_PIPELINE` | Extra registers for timing, II=1 | Inserted register slices | `make_stream_auto_pipeline` (`latency + 4` cycles, II=1) |
| `AUTO_MULTI_CYCLE` | Longer settling interval, lower throughput | Allowed path cycles | `make_stream_auto_multi_cycle` (II=`latency + 1`) |
| `AUTO_COMB_AREA_OPT` (Experimental) | Smaller estimated area, potentially longer combinational delay | Always 0 | `make_stream_auto_comb_area_opt` (two boundary cycles, II=1) |
| `AUTO_COMB_DELAY_OPT` (Experimental) | Shorter estimated delay, potentially larger area | Always 0 | `make_stream_auto_comb_delay_opt` (two boundary cycles, II=1) |
| `AUTO_FSM` (Experimental) | Share resources across states while meeting timing | Accepted input to result | `make_stream_auto_fsm` |

`AUTO_PIPELINE`, `AUTO_MULTI_CYCLE` and `AUTO_FSM` work toward the `@MAIN`'s clock goal.
`AUTO_PIPELINE` and `AUTO_MULTI_CYCLE` take `latency=`, `start_latency=` and
`max_latency=`, and `AUTO_FSM` takes `max_latency=`. The combinational optimizations add
no cycles and can be combined with the others (`AUTO_PIPELINE(AUTO_COMB_AREA_OPT(f))`).

Rules shared by the AUTO tags:

- **Construct the tag once, eagerly, as plain Python** (at module level or at a factory
  function's top level) and capture it by closure in the `@hw_func` that uses it. That is
  what lets the surrounding Python read `.latency`.
- **`.latency` is an ordinary Python `int` at elaboration time**, so you can use it to size
  FIFOs, counters and handshakes. A fixed value is visible immediately. An automatically
  chosen value is zero (or its starting value, where supported) until timing-driven
  implementation chooses it; the source is then elaborated again with the chosen value so
  constants derived from `.latency` match the implemented hardware.
  AUTO_COMB_AREA_OPT's latency is always zero and needs no latency feedback pass.
- **Write handshakes that react to the chosen value**, not to a number you guessed. The tool is
  free to change its mind when the clock goal or the design changes.
- **An object is implemented for the clock goals of the `@MAIN`s that use it.** To use
  one function in several clock domains, construct one object per domain
  ([AUTO objects in several clock domains](#auto-objects-in-several-clock-domains)).

### `AUTO_PIPELINE(...)`

A pure `@MAIN` is pipelined as a whole. A function called from stateful code (a function
with registers or feedback) must instead finish **in the same cycle** as its caller.
To call a large combinational function (a multiplier, a divider, a deep arithmetic chain)
from stateful code and let it take several cycles, call it through an `AUTO_PIPELINE`
tag: the tool may insert pipeline registers inside calls made through the tag, and the
result arrives `.latency` cycles later. This is per call site: untagged calls of the same
function stay combinational.

The function need not be split into helpers that each fit one clock: registers can go
between any two operations, and inside wide additions, comparisons and muxes. A `vhdl()`
body is opaque and is only cut where its [fixed latency](#fixed-user-pipelines) says.

```python
MY_AP = AUTO_PIPELINE(some_func)           # tool picks how many registers

@hw_func
def my_pipeline(i: my_struct_t) -> my_struct_t:
    return MY_AP(i)                       # some_func(i), auto-pipelined

MY_AP.latency    # int: the number of registers (clocks of latency) built
```

`.latency` and the `latency` arguments below count inserted registers (clocks of
latency), not combinational stages: `latency=2` separates three stages. Registers you add
around the call count separately. `func` must be a `@hw_func`. In simulation, `MY_AP(x)`
runs `func(x)` delayed by `.latency` cycles, so with `.latency` 0 it behaves as an untagged
call.

`make_auto_pipeline_with_io_regs(func, has_input_reg, has_output_reg)` builds the tag with an
optional register before and after the call, and returns a function to call in its
place. Its `.auto_pipeline` is the tag, whose `.latency` leaves out those two registers.
It takes the tag's latency arguments and `name=`, described below.

#### Controlling the latency: `latency=`, `start_latency=`, `max_latency=`

By default timing-driven implementation decides how many registers a call site gets,
starting from none. Three optional keyword arguments change that:

```python
AUTO_PIPELINE(some_func, latency=3)                       # fixed: exactly 3 registers, always
AUTO_PIPELINE(some_func, start_latency=2)                 # a starting guess
AUTO_PIPELINE(some_func, max_latency=5)                   # a hard limit
AUTO_PIPELINE(some_func, start_latency=2, max_latency=5)  # guess and limit together
```

- **`latency=N` is fixed:** exactly `N` registers, always. `.latency` reads `N` from the
  start, and native simulation delays the call by `N` cycles. If `N` registers can't meet
  the clock goal, the build fails. It can't be combined with the other two.

  Any `N` builds, down to the clocks that [`@pipeline_latency`](#fixed-user-pipelines) calls
  inside the function take. The registers go where they shorten the longest path most. At
  some point more of them don't help, because the longest path is one operation that can't
  be split: the rest follow the last operation, and the build says which `latency=` has the
  same estimated clock:

  ```
  NOTE: AUTO_PIPELINE scale_latency_2 latency=2: register 2 doesn't shorten its longest stage,
  a 16-bit INFERRED_MULT (scale.py:22). latency=1 has the same estimated clock.
  ```
- **`start_latency=S` is a starting guess:** the build starts with `S` registers, adds
  more if timing fails, and may remove unneeded ones once timing is met. A good guess
  saves synthesis runs but never changes the result the search can reach. Plain
  simulation reads `.latency` as 0.
- **`max_latency=M` is a limit:** never more than `M` registers. If that can't meet the
  clock goal, the build fails.

Values are integers of at least 0, `start_latency` can't exceed `max_latency`, and on a
[`@pipeline_latency(k)`](#fixed-user-pipelines) function they must agree with `k`. A
function called through a constrained tag can't contain another AUTO_PIPELINE call. The
library wrappers built around one AUTO_PIPELINE take the same arguments:
[`make_stream_auto_pipeline`](#pipelined-stream-wrappers-make_stream_auto_pipeline) (also
`name=`) and the DSP factories (`make_fir`, `make_fir_decim`, `make_fir_interp`,
`make_dc_block`, `make_moving_avg`, `make_magnitude`).

#### Naming a latency group: `name=`

All call sites of one *latency group* get one register count, the one `.latency`
reports. By default the group is the wrapped function (with its latency arguments), and
`name=` names a group of your own:

```python
body_encrypt = AUTO_PIPELINE(poly1305_body, name="poly1305_body_encrypt")
body_decrypt = AUTO_PIPELINE(poly1305_body, name="poly1305_body_decrypt")
```

- **Two names on one function are two groups,** each with its own latency. (Two unnamed
  tags on one function are one group.)
- **The name is the group's key** in sweep reports
  (`AUTO_PIPELINE poly1305_body_encrypt: 3 clks`), latency hints, the
  [latency memory](#starting-latencies-the-latency-memory-and---latency_hints) and
  `name_index.log`; a `latency=` or `max_latency=` adds a suffix
  (`poly1305_body_encrypt_max_latency_6`). It doesn't rename any VHDL.
- **Tags that share a name** must wrap the same function with the same latency
  arguments; a conflict is an error naming both.

Name a tag for a stable handle (a hints file you keep, a report you parse) or for a
second, independent group over one function.

#### Starting latencies: the latency memory and `--latency_hints`

A synthesizing build remembers what it verified, so later builds need fewer synthesis
runs: each tag's depth or cycle count, and each `@MAIN`'s whole implementation. Pieces
are kept in `<out_dir>/latency_memory.json` (and, with `--syn_cache DIR`, in the shared
store, so a 60 MHz build can start an 85 MHz one), once every `@MAIN` using them met
timing.

A later build reuses a piece only for unchanged hardware (same part, tool and
function VHDL):
- **at the same clock goal**, it restores the depths, and an unchanged design is rebuilt
  with a single confirming synthesis run;
- **at a higher goal**, results from the nearest lower goal are a floor to start from;
- **at a lower goal**, results from higher goals are not used, since they would build
  more registers than needed.

Stale pieces cost time, never correctness: synthesis confirms everything reused, and
deleting `latency_memory.json` or the store is always safe. (A region that met timing
only because a testbench's constant stimulus let synthesis remove its logic is not
remembered, and the build warns about it.) How pieces are matched:
[SWEEP_DESIGN.md](SWEEP_DESIGN.md#5-latency-memory).

`--latency_hints FILE` supplies starting latencies from a file you keep, for builds with
no memory yet (a fresh clone, a new machine): a `latency_profile.json` (written by every
synthesizing build) copied from an earlier build, or a hand-written one:

```json
{"AUTO_PIPELINE": {"chacha20": 17, "poly1305_body_encrypt": 3},
 "AUTO_MULTI_CYCLE": {"poly1305_prologue_shared": 6}}
```

- Keys are tag keys; a [named](#naming-a-latency-group-name) tag's key is its name, which
  keeps a hints file readable as code changes.
- A hint is a start, like `start_latency=` (and wins over it). A result remembered at the
  same clock goal wins over a hint. `--latency_hints` can repeat; a later file wins.
- The build prints each starting latency it used and where it came from, and names any
  hint no tag took.
- `--no_latency_memory` neither reads nor writes remembered results; hints still apply.

#### `.latency`: reading back the discovered pipeline depth

`.latency` is an ordinary Python `int` for sizing the FIFOs and counters next to the
pipeline, the way `make_stream_auto_pipeline` sizes its output FIFO. A fixed `latency=N`
always reads `N`. Otherwise `.latency` reads 0 (or `start_latency=` during a
timing-driven build) until the build has chosen a depth; the build then elaborates the
source again until every value read matches the hardware, and native simulation of the
built design delays the call by the same amount. Which build modes do this:
[Automatic implementation and sweeps](README.md#automatic-implementation-and-sweeps).
Construct the tag outside the `@hw_func` that calls it (see the rules
[above](#automatic-hls-like-implementation)): a tag constructed inside a body still
pipelines, but nothing else can read its `.latency`.

#### Passing a bottom-up value to the rest of the design

Read the value where the producing block is built, then pass the plain `int` into the
factory of whatever it sizes. Don't send it through a module-level variable that some
other file reads later:

```python
core = make_stream_auto_pipeline(round_func)
# Storage that must cover everything the core can have in flight
fifo = make_stream_fifo(data_t, 4 * core.max_in_flight + 8)
```

The library factories expose these bottom-up values, updated by every elaboration pass:

| Factory | Attribute | Value |
|---|---|---|
| `make_stream_auto_pipeline` | `.auto_pipeline` | the core `AUTO_PIPELINE`; `.auto_pipeline.latency` is its depth L, excluding the two boundary registers |
| | `.max_in_flight` | the credit limit, L+5 |
| `make_stream_auto_multi_cycle` | `.mcp` | the `AUTO_MULTI_CYCLE` tag; `.mcp.latency` is the cycle count (the fixed `make_stream_multi_cycle` takes its count as an argument) |
| `make_stream_fifo` | `.depth` | the requested depth |
| | `.capacity_beats` | words it can hold: the power-of-two memory plus the FWFT output register |
| `make_skid_buffer`, `make_stream_ram`, `make_stream_auto_fsm` | `.latency` | their fixed latency |

A stream wrapper around an AUTO_PIPELINE has no `.latency` of its own, because a
valid/ready handshake is not a fixed latency. Read its `.auto_pipeline` and
`.max_in_flight` instead.

Three rules keep the re-elaboration loop short:
- **Size storage and counters outside AUTO_PIPELINE'd functions.** A value captured by
  an AUTO_PIPELINE'd function's closure is part of that function's identity, and the
  set of AUTO_PIPELINE call sites must not change between passes.
- **Every value that reshapes logic can cost a pass.** A chain like depth → lane count →
  multi-cycle count → FIFO depth may need one pass per link. The build stops after
  three passes that don't settle.
- **Cap a depth that sizes compute.** When a depth sets how much compute you build (for
  example interleaved lanes = depth + 2), cap it with `max_latency=`, often a
  [build parameter](#build-parameters-param-and--d), so that a faster clock goal cannot
  silently grow the design past the device.

#### The pass report

After each implementation pass whose elaboration read a bottom-up value, the build
prints what was read, what the build then made, and where in the source it was read:

```
Bottom-up values read during pass 1 elaboration (read -> built):
  AUTO_PIPELINE func_core_start_latency_1: 1 -> 5  <- differs
      read at include/pypeline/stream/stream_auto_pipeline.py:111 (via top.py:20)
      read at top.py:21
  => re-elaborate with the built values (pass 2)
Bottom-up values read during pass 2 elaboration (read -> built):
  AUTO_PIPELINE func_core_start_latency_1: 5 -> 5
      ...
  => converged: every read matches what was built
```

A read inside a library factory names both the library line and the design line that
called the factory. `sweep_history.json` records the same as `latency_passes`. A
`start_latency=` that matches what gets built saves the extra pass.

#### Example

A slow combinational function called from a function with a register, which without
`AUTO_PIPELINE` would have to finish in one cycle:

```python
@hw_func
def pipeline_stage(x: uint32_t) -> uint32_t:
    return x / ~x   # deep, slow combinational logic

PIPELINE_STAGE_AP = AUTO_PIPELINE(pipeline_stage)

@hw_func
def wrapper(pipeline_in: uint32_t) -> uint32_t:
    phase: Reg[uint2_t]       # some state alongside the pipeline (a small FSM, say)
    phase = phase + 1
    return PIPELINE_STAGE_AP(pipeline_in)   # may take several cycles
```

#### Boundary registers around an AUTO_PIPELINE'd call

To register the pipeline's inputs and outputs, wrap the call with unconditional
`Reg[T]`s, as `make_stream_auto_pipeline` does:

```python
@hw_func
def pipeline_stage_registered(x: uint32_t) -> uint32_t:
    in_reg: Reg[uint32_t]
    out_reg: Reg[uint32_t]
    rv: uint32_t = out_reg
    out_reg = PIPELINE_STAGE_AP(in_reg)
    in_reg = x
    return rv
```

`.latency` counts only the core's registers; the total here is
`1 + PIPELINE_STAGE_AP.latency + 1`.

#### AUTO_PIPELINE_RAM

`make_auto_pipeline_ram` builds a block RAM whose input/output registers and banking the
build chooses to meet the clock goal. `make_stream_auto_pipeline_ram` adds valid/ready
request and response streams, with enough response buffering for downstream
backpressure.

```python
from pypeline import hw_func, uint1_t, uint32_t
from ram import make_auto_pipeline_ram
from stream.stream_ram import make_stream_auto_pipeline_ram

ram = make_auto_pipeline_ram(
    uint32_t, 65536, ports=("w", "r"), max_latency=9
)
stream_ram = make_stream_auto_pipeline_ram(
    uint32_t, 65536, ports=("w", "r"), max_latency=9
)
```

Both factories have this signature:

```python
factory(elem_t, size, ports=("rw",), init=None, byte_write_enables=False,
        *, latency=None, start_latency=None, max_latency=None)
```

The raw factory is called once per enabled clock with one request per port. Its
response `.valid` and data describe the request from `.latency` enabled clocks ago:

```python
addr_t = ram.addr_t
write_t = ram.w.in_t
read_t = ram.r.in_t

@hw_func
def access_ram(write_addr: addr_t, write_data: uint32_t,
               read_addr: addr_t, do_write: uint1_t) -> ram.return_t:
    write: write_t
    write.addr = write_addr
    write.valid = do_write
    write.wr_en = 1
    write.wr_data = write_data

    read: read_t
    read.addr = read_addr
    read.valid = 1

    return ram(w=write, r=read)  # caller uses .r.valid and .r.rd_data
```

The stream factory takes the request-forward and response-feedback halves for every
port. A request transfers on `request.xfer(result.*_req_if)`
(`request.stream.valid & result.*_req_if.ready`); a response transfers on
`result.*_resp_if.stream.xfer(response_ready)`:

```python
write_req_fwd_t = stream_ram.w.req_if_t.fwd_t
write_resp_fb_t = stream_ram.w.resp_if_t.fb_t
read_req_fwd_t = stream_ram.r.req_if_t.fwd_t
read_resp_fb_t = stream_ram.r.resp_if_t.fb_t

@hw_func
def access_stream_ram(w_req_if: write_req_fwd_t, w_response_ready: uint1_t,
                      r_req_if: read_req_fwd_t, r_response_ready: uint1_t
                      ) -> stream_ram.return_t:
    return stream_ram(
        w_req_if,
        write_resp_fb_t(ready=w_response_ready),
        r_req_if,
        read_resp_fb_t(ready=r_response_ready),
    )
```

Ports, initial contents, byte write enables and clock enables work as in
[`make_ram`](#rams-make_ram--make_stream_ram). `latency`, `start_latency` and
`max_latency` count the **total** request-to-response latency, including the one-cycle
memory read, so each is at least 1. Without a fixed `latency` or a chosen plan, the RAM
uses that one-cycle baseline. There is no reset or flush port.

The returned function has `.latency` (shared by all ports), `.plan` (the chosen layout),
`.read_after_write_gap`, and the same `.pN_in_t`, `.pN_out_t`, `.addr_t` and other
attributes as `make_ram`. A read of an address waits `.read_after_write_gap` enabled
clocks after the write to it (or, with streams, for the write's response) to see the new
value. What a read returns while the same address is being written, and the order of
overlapping simultaneous writes, are unspecified; simulation assertions flag both.

One write port with any number of read ports works (the memory is replicated per reader),
as do two writable ports that fit the RAM's two physical ports; more writers are
rejected. As with `make_ram`, an address past the end of a non-power-of-two memory wraps
in simulation and is undefined in hardware.

An unsplit RAM can place registers before and/or after its synchronous read:

```text
request --> [optional input register] --> [BRAM read: 1 cycle]
        --> [optional local output register] --> response
```

For a deep memory, splitting uses high address bits to choose contiguous banks and
pipelines two-way request and response trees. The valid bit travels with each branch,
avoiding one high-fanout global bank selector:

```text
                         REQUEST TREE       MEMORY LEAVES       RETURN TREE
                         /--[R]-------> [BRAM 0] -->[O]--\
              /--[R]----<                               [M]--\
request->[I]<           \--[R]-------> [BRAM 1] -->[O]--/     [M]-->response
             \           /--[R]-------> [BRAM 2] -->[O]--\     /
              \--[R]----<                               [M]--/
                         \--[R]-------> [BRAM 3] -->[O]--/

[I] input register  [R] request-routing register
[O] per-bank output register  [M] registered response selection
```

The stream version admits a request only when there is room for its response, so a
stalled consumer never loses one. It accepts one request per clock while the consumer
is ready, and its `.min_response_latency` is `.latency + 2`.

Automatic RAM plans are chosen with Vivado and the ECP5 open-source flow
([reports](README.md#automatic-implementation-and-sweeps)).

<a id="auto_multi_cycle"></a>

### `AUTO_MULTI_CYCLE(...)`

`AUTO_MULTI_CYCLE(...)` is `MULTI_CYCLE[N]` with the build choosing `N`: too small fails
timing, too large wastes throughput.

```python
from pypeline import Reg, AUTO_MULTI_CYCLE, uint8_t

MC = AUTO_MULTI_CYCLE(start_latency=3)                # selection starts at 3 cycles
# MC = AUTO_MULTI_CYCLE(start_latency=3, max_latency=8)   ...and never goes past 8
# MC = AUTO_MULTI_CYCLE(latency=4)                         fixed: exactly 4 cycles

@hw_func
def my_fsm(i: my_struct_t) -> my_struct_t:
    o: my_struct_t
    data0: Reg[my_struct_t, MC.start]
    data1: Reg[my_struct_t, MC.end]
    count: Reg[uint8_t]
    if count == MC.latency + 1:              # the handshake follows the chosen count
        ...
    data1 = big_comb_multi_cycle_func(data0)
    ...
```

- **`.latency` is the cycle count.** Until the build chooses one it reads `latency=`, else
  `start_latency=`, else 1. The build raises it as needed, never past `max_latency=` (a cap
  that prevents meeting the clock goal is a build failure), and elaborates the source
  again with the final count, so everything derived from `.latency` matches.
- **Your logic must read `.latency`:** a synthesizing build refuses an
  `AUTO_MULTI_CYCLE` whose count nothing reads. For a hand-timed path, use
  `MULTI_CYCLE[N]` or `AUTO_MULTI_CYCLE(latency=N)`.
- **`name=` gives the tag a stable key** for hints, the latency memory and reports, as for
  [AUTO_PIPELINE](#naming-a-latency-group-name); without one, the key is the source line
  that constructs it. Tags sharing a name share one count (and must have the same latency
  arguments).
- **Construct it once, outside any `@hw_func` body,** and capture it by closure;
  constructing it inside a body is an error.
- **Vivado only,** like `MULTI_CYCLE[...]`.

For the common case of one slow function behind a valid/ready handshake, use
[`make_stream_auto_multi_cycle`](#multi-cycle-stream-wrapper-make_stream_multi_cycle),
which does all of this for you.

<a id="auto_comb_area_opt--auto_comb_delay_opt-experimental"></a>

### `AUTO_COMB_AREA_OPT(...)` / `AUTO_COMB_DELAY_OPT(...)` (Experimental)

`AUTO_COMB_AREA_OPT(func)` returns a combinational function with the same types and
bit-exact behavior that uses less logic, possibly with a longer delay, but never adds
registers or cycles.

```python
from pypeline import AUTO_COMB_AREA_OPT, AUTO_PIPELINE, hw_func, uint1_t, uint8_t, uint16_t

@hw_func
def selected_product(a: uint8_t, b: uint8_t, c: uint8_t, d: uint8_t,
                     select: uint1_t) -> uint16_t:
    x: uint16_t = a * b
    y: uint16_t = c * d
    return x if select else y

AREA_OPT = AUTO_COMB_AREA_OPT(selected_product)  # may mux operands into one multiplier
AP = AUTO_PIPELINE(AREA_OPT)                      # pipeline the reduced combinational graph
```

Construct the tag once at module or factory level; `.func` is the original function and
`.latency` is always 0. It tries sharing units between alternatives (as above), common
subexpressions, simpler constant arithmetic, narrower widths and the soft operator
implementations, and keeps the original unless a candidate has a lower estimated area
(an estimate, not a guaranteed minimum). The function must be pure: no registers, no
temporal calls, no raw VHDL.

Native simulation runs the original function. To meet timing after sharing, pipeline
the result (`AUTO_PIPELINE(AREA_OPT)`), give it multiple cycles, or use the stream
wrapper
[`make_stream_auto_comb_area_opt`](#combinational-optimization-stream-wrappers-make_stream_auto_comb_area_opt--make_stream_auto_comb_delay_opt-experimental).
`AUTO_FSM` already considers these optimizations by itself.

`AUTO_COMB_DELAY_OPT(func)` makes the opposite trade: a shorter estimated delay, at any
area cost. The original stays unless a candidate is faster, and area breaks ties; it
doesn't stop at the clock goal.

```python
from pypeline import AUTO_COMB_DELAY_OPT

DELAY_OPT = AUTO_COMB_DELAY_OPT(my_comb_func)
AP = AUTO_PIPELINE(DELAY_OPT)  # pipeline the selected combinational implementation
```

It tries computing both sides of a mux before selecting, balanced reductions, carry-save
sums, carry-select adders, prefix comparators and other multipliers, using timing
estimates, with no extra synthesis runs. Native simulation runs the original.
`AUTO_COMB_DELAY_OPT(AUTO_COMB_AREA_OPT(f))` applies both, inside out. The stream
wrapper is `make_stream_auto_comb_delay_opt`, and the pipeline, multi-cycle and FSM
factories accept either tag. `AUTO_PIPELINE` doesn't apply this optimization by itself.

<a id="auto_fsm-experimental"></a>

### `AUTO_FSM(...)` (Experimental)

> **Experimental.** `AUTO_FSM`'s scheduler and minimum-area search may still change.
> It has no `ready` backpressure of its own; for a
> real valid/ready port use
> [`make_stream_auto_fsm`](#stream-wrapper-for-auto_fsm-make_stream_auto_fsm-experimental).

`AUTO_PIPELINE` spends area to get throughput: a full copy of your function's hardware,
sliced into stages, taking a new input every cycle. `AUTO_FSM` spends time to get area:
a few units reused over several cycles. It chooses by the area of the whole schedule
(muxes, registers and control included), also considering `AUTO_COMB_AREA_OPT`'s rewrites.

```python
@hw_func
def next_state(s: state_t) -> state_t:    # pure: no Reg, no Feedback, no globals
    ...

UPDATE = AUTO_FSM(next_state)              # tool picks how many states

@MAIN(40.0)
def top() -> state_t:
    state: Reg[state_t]
    req: UPDATE.in_stream_t               # auto-generated {data, valid} struct
    req.data = state
    req.valid = start_pulse
    resp = UPDATE(req)                    # resp: {data, valid}
    if resp.valid:
        state = resp.data
    return state

UPDATE.latency                            # fixed in→out cycle count; 0 until known
```

Twelve identical adds in `next_state`, written as a loop or as twelve lines, can become
one adder used in twelve states. The tool schedules the operations against the clock
goal and chooses which ones share a unit; you set only the clock goal and, optionally, a
latency cap. This suits computations with a lot of *slack*, such as something done once
per video frame or per packet, whose parallel logic would sit idle most of the time.

**The contract**

- `func` must be a **pure** `@hw_func` (no `Reg`, `Feedback` or global wires anywhere
  below it) with exactly **one** annotated argument and an annotated return type; bundle
  several inputs into an `@struct`.
- The argument is a `{data, valid}` struct: `MY_FSM.in_stream_t`, or any type of the same
  shape (`make_stream_t(in_t)`).
- An input is accepted **only while the FSM is idle**; a `valid` pulse while it is busy is
  ignored, since there is no `ready`. Space requests at least `.latency` cycles apart, or
  use the stream wrapper
  [`make_stream_auto_fsm`](#stream-wrapper-for-auto_fsm-make_stream_auto_fsm-experimental),
  which does that bookkeeping and holds results for a stalled consumer.
- The result arrives with a one-cycle `valid` pulse exactly `.latency` cycles after the
  accepted input, and `.data` holds the last result in between.
- Construct `AUTO_FSM(...)` once, at module or factory level, like `AUTO_PIPELINE`.
- The function may be sized from an `AUTO_PIPELINE`'s `.latency` (lanes = depth + 2, say);
  the build reschedules it when that depth changes.

**Write the caller to react to `valid`, not to count cycles.** Before an implemented
schedule is supplied, `.latency` is 0 and the call is a combinational passthrough.
Code that waits for `resp.valid` is correct both then and with a multi-cycle schedule,
and stays correct when the state count changes:

```python
busy: Reg[uint1_t]
req.valid = 0
if busy == 0:
    req.valid = 1
    busy = 1
resp = MY_FSM(req)
if resp.valid:
    result = resp.data
    busy = 0
```

Each operation needs an implementation that meets the clock: the tool can use a
pipelined unit or split supported arithmetic into pieces, but an opaque operation that
is too slow on its own can't be helped by adding states.

**Capping the latency.** `AUTO_FSM(func, max_latency=N)` requires the result within N
cycles, which may take extra copies of the units that cause the delay:

```python
UPDATE = AUTO_FSM(next_state, max_latency=8)
```

The cap is a hard constraint: if nothing the tool tries fits N cycles, the build fails
and reports the latency it found. The search prefers the smallest schedule within the
cap, so it often uses most of it. For an FSM serving one request at a time, latency is
throughput, so the build log shows the trade it saw: an `area vs states` line lists the
estimated area at each state count it visited (`45 states 28715, 50 states 26100, 64
states 23388`), to pick a cap from without synthesizing.

Sharing is not free: every shared unit needs a multiplexer choosing its operands in each
state, and more states need more registers in between. Sharing an expensive unit (a
multiplier, a wide adder) pays off; for a cheap one the mux can cost more than a second
copy, and the search doesn't share it. The search can also split operations into smaller
pieces that different operations then share. The result is never bigger, by its
estimate, than sharing everything.

**A low clock goal gives the search the most room.** A high goal forces operations that
don't fit one state to be split, whether or not that saves area; with a low goal,
splitting is a choice made for area. For the smallest design, ask for a low clock.
(Unsigned integer operators can be split; signed multiplies and floating-point operations
stay whole.)

`register_output=False` drops the default result register: the result and its valid
pulse come straight from the last state, one cycle sooner, but `.data` no longer holds
between pulses. The shortest schedule is two cycles with the output register, one
without, and a smaller `max_latency` is an error.

Examples: [auto_fsm_donut_update.py](../examples/pypeline/auto_fsm_donut_update.py)
(per-frame rotation math) and [float_sine_auto_fsm.py](../examples/pypeline/float_sine_auto_fsm.py)
(a float64 polynomial on one multiplier). Build options and reports:
[Automatic implementation and sweeps](README.md#automatic-implementation-and-sweeps).

---

### Part III — Ports and streams

The first sections of Part III build up one layered stack: `kept_data_bus_t` (lanes of
data with a "keep" bit each), inside `ndarray_fragment_t` (adding end-of-row/frame/...
flags), inside `stream_t` (adding `valid`), paired with a reverse `ready` by
`@interface`. AXI-Stream is that stack with byte lanes. The rest of Part III covers the
stream building blocks: FIFOs, RAMs, skid buffers and the stream wrappers.

## Keep-Tagged Lanes: `kept_data_bus_t`

N parallel lanes of data, each with its own "this lane holds data" bit, as in
AXI-Stream's `tdata`/`tkeep`: `kept_data_bus_t` (from `kept_data_bus`) has that shape, for
any lane count and element type:

```python
from pypeline import uint8_t
from kept_data_bus import make_kept_data_bus_t

bus4_t = make_kept_data_bus_t(uint8_t, 4)   # 4 lanes of uint8_t + a 4-bit keep mask

def make_lane(b: bus4_t, i: int) -> uint8_t:
    return b.data[i] if b.keep[i] else 0
```

`make_kept_data_bus_t(data_t, n)` returns a struct with two fields:

| Field | Type | Meaning |
|---|---|---|
| `.data` | `make_array_t(data_t, n)` | the N lanes of payload (`data_t[n]` for a scalar or struct) |
| `.keep` | `uint1_t[n]` | per-lane "this lane is valid" flag |

`data_t` can be any type, a struct or an array included; with `uint8_t` it is
AXI-Stream's shape. This layer has no `valid` bit and no end-of-transfer flag; the
layers above add those.

---

## N-Dimensional Stream Fragments: `ndarray_fragment_t`

AXI-Stream's `tlast` marks the end of one dimension, a packet. A video stream has two
nested boundaries, end of line and end of frame. `ndarray_fragment_t` (from `ndarray`)
has one end-of-dimension flag per dimension of the array the stream carries:

```python
from pixel import pixel_t   # whatever your pixel struct is
from ndarray import make_ndarray_fragment_t

video_frag_t = make_ndarray_fragment_t(pixel_t, 2)   # eod[0]=end of row, eod[1]=end of frame

def track_position(frag: video_frag_t, x: uint16_t, y: uint16_t) -> ...:
    next_x: uint16_t = x + 1
    next_y: uint16_t = y
    if frag.eod[0]:           # end of row
        next_x = 0
        next_y = y + 1
    if frag.eod[1]:           # end of frame
        next_y = 0
    ...
```

`make_ndarray_fragment_t(frag_t, ndims)` returns a struct with two fields:

| Field | Type | Meaning |
|---|---|---|
| `.frag` | `frag_t` | the payload for this one transfer |
| `.eod` | `uint1_t[ndims]` | per-dimension "end of dimension k" flags; `eod[0]` is the innermost dimension (AXIS `tlast`'s direct equivalent) |

`frag_t` can be any type: one whole element per transfer, as above, or a
[`kept_data_bus_t`](#keep-tagged-lanes-kept_data_bus_t) of several lanes, as in
[AXI-Stream](#axi-stream-axis_t).

---

## Streams: `stream_t`

A stream carries a payload forward, one beat per clock, with a **valid** bit saying
whether this cycle's payload is really there. `stream_t` is exactly that pair, flowing
**forward only**. `from stream import make_stream_t, make_stream_interface` gets the types,
and the stream blocks are modules of the same package (`stream.stream_fifo`, ...):

```text
   upstream                                   downstream
      |----data, valid (forward)------------------>|
      |<---ready (reverse, from @interface)---------|

   A transfer happens on any cycle where valid=1 AND ready=1 (once paired
   with a ready signal via @interface -- stream_t alone carries no ready).
```

```python
from stream import make_stream_t

uint32_stream_t = make_stream_t(uint32_t)

@hw_func
def scale_by_two(s: uint32_stream_t) -> uint32_stream_t:
    o: uint32_stream_t
    o.data = s.data * 2
    o.valid = s.valid      # a valid input this cycle produces a valid output
    return o
```

`make_stream_t(data_t)` returns a `@struct` with two fields — so `make_stream_t(uint32_t)` is
the struct `{data: uint32_t, valid: uint1_t}`:

| Field | Type | Meaning |
|---|---|---|
| `.data` | `data_t` | the payload |
| `.valid` | `uint1_t` | whether `.data` is valid this cycle |

`data_t` can be any type, such as an
[`ndarray_fragment_t`](#n-dimensional-stream-fragments-ndarray_fragment_t) or a plain
integer. Use `stream_t` alone where data only flows forward, to a consumer that can
always accept it. A consumer that must be able to say "not this cycle" (apply
**backpressure**) needs a `ready` signal going the other way: the valid/ready stream of
the next section, an [`@interface`](#bidirectional-ports-interface).

**See also:** [Bidirectional Ports: `@interface`](#bidirectional-ports-interface) ·
[Keep-Tagged Lanes: `kept_data_bus_t`](#keep-tagged-lanes-kept_data_bus_t) ·
[N-Dimensional Stream Fragments: `ndarray_fragment_t`](#n-dimensional-stream-fragments-ndarray_fragment_t) ·
[FIFOs: `make_stream_fifo`](#fifos-make_stream_fifo)

---

## Bidirectional Ports: `@interface`

Real ports are rarely one-directional. A valid/ready stream sends `data` and `valid`
downstream and takes `ready` back; a credit-based bus sends a payload and receives
credits. An **`@interface`** bundles the signals of one port in both directions: plain
fields travel **forward** along the port, and `Feedback[T]` fields travel **back**. There
can be any number of reverse fields, of any type:

```python
from interface import interface

@interface
class bus_if_t(NamedTuple):
    payload: uint32_t
    go:      uint1_t
    credit:  Feedback[uint4_t]   # reverse: any width, not just a ready bit
    halt:    Feedback[uint1_t]
```

```text
   upstream                                     downstream
      |----- payload, go (forward, .fwd_t) --------->|
      |<---- credit, halt (reverse, .fb_t) -----------|
```

### The two halves

A hardware function never takes a whole interface as one port. `@interface` makes two
ordinary structs, one per direction:

```python
bus_if_t.fwd_t     # forward half: {payload, go}
bus_if_t.fb_t      # reverse half: {credit, halt}, with the Feedback fields' inner types
bus_if_t.stream_t  # stream-shaped interfaces only: the plain {data, valid} (else None)
```

Messages and generated VHDL name the halves `bus_if_fwd_t` and `bus_if_fb_t`. An alias
of a half (`bus_fwd_t = bus_if_t.fwd_t`, or a factory's `.in_fwd_t`) is the same type:
it pairs as a port, and is
[refused where a half is](#where-fwd_tfb_t-may-appear--and-where-it-may-not).

A call that gives a port a whole interface, such as `relay(in_if=a_if)` with
`a_if: Wire[bus_if_t]`, is an error in elaboration and in native simulation. A function's
inputs come in through its arguments and its outputs go out through its return, so pass
one half, `in_if=bus_if_t.fwd_t(...)`, and connect the other from the result. To chain
modules without connecting the reverse signals yourself, write an
[interface function](#interface-functions-write-feedforward-get-the-reverse-wired).

**Naming convention.** An interface type ends in `_if_t` (`bus_if_t`), and a port, the
argument or field holding one of its halves, ends in `_if` (`x_if`, `stream_in_if`). A
lint warns about a name holding an interface or one of its halves (in an array of any
depth too) that doesn't end in `_if`: a `@hw_func` argument, a `@struct` field, an
`@interface` field, an interface function's parameter and a global `Wire`, `Input` or
`Output` (when the design is elaborated; native simulation doesn't check globals).

### Ports: two halves under one name

A module carries a port as **both** halves under the **same name**: one as an argument,
the other as a field of its return struct. Which side holds the forward half gives the
direction:

- an **input** port takes the forward half as an argument and returns the reverse half;
- an **output** port takes the reverse half and returns the forward half.

```python
@struct
class x_to_y_t(NamedTuple):
    x_if: bus_if_t.fb_t   # input port x_if: its reverse half goes back out
    y_if: bus_if_t.fwd_t  # output port y_if: its forward half goes out

@hw_func
def x_to_y(x_if: bus_if_t.fwd_t, y_if: bus_if_t.fb_t) -> x_to_y_t:
    o: x_to_y_t
    o.y_if = x_if    # forward: pass payload/go on
    o.x_if = y_if    # reverse: pass credit/halt back
    return o
```

Declaring only one half of a port is an `InterfacePortError` when the function is
decorated, since a lone half would be wired wrong without notice. So are an argument and a
return field of one name that aren't the two halves of one interface with the same array
dimensions. A port with no reverse
direction at all is a plain [valid-only stream](#streams-stream_t) (`make_stream_t`,
`make_axis_t`), not the `.fwd_t` of an interface with its `.fb_t` left out.

### The stream interface: valid/ready handshaking

The valid/ready stream is the interface the streaming library is built on.
`make_stream_interface(T)` is this interface, whose forward half nests a plain
`make_stream_t(T)`:

```python
from stream import make_stream_interface, make_stream_t

# make_stream_interface(uint32_t) is:
@interface
class uint32_stream_if_t(NamedTuple):
    stream: make_stream_t(uint32_t)   # the plain {data, valid}
    ready:  Feedback[uint1_t]         # the reverse field
```

So `uint32_stream_if_t.fwd_t` is `{stream: {data, valid}}`, `.fb_t` is `{ready}`, and
`.stream_t` is `make_stream_t(uint32_t)`. Moving between a plain stream value and a port
half is one `.stream` access:

```python
plain: uint32_stream_if_t.stream_t = uint32_stream_if_t.stream_t(data=5, valid=1)
port_val = uint32_stream_if_t.fwd_t(stream=plain)   # wrap into a port half
plain_again = port_val.stream                        # and unwrap
```

A module with an input stream returns its `ready`, and one with an output stream takes
one:

```python
@struct
class relay_t(NamedTuple):
    stream_in_if:  uint32_stream_if_t.fb_t   # input port: ready goes back out
    stream_out_if: uint32_stream_if_t.fwd_t  # output port: data and valid go out

@hw_func
def relay(
    stream_in_if: uint32_stream_if_t.fwd_t, stream_out_if: uint32_stream_if_t.fb_t
) -> relay_t:
    o: relay_t
    INTRF_ASSIGN(o.stream_out_if, stream_in_if)   # forward stream + reverse ready
    return o
```

When connecting modules, prefer writing an
[interface function](#interface-functions-write-feedforward-get-the-reverse-wired)
annotated with whole `@interface` types whenever possible, so reverse wiring is generated
automatically without manual feedback plumbing. When writing explicit port-half or global
`Wire`/`Fifo` connections instead, prefer `INTRF_ASSIGN(dst, src)` over manual field assignments
or tuple unpacking (`o.out_if.stream, o.in_if.ready = in_if.stream, out_if.ready`), falling
back to tuple unpacking only when `INTRF_ASSIGN` cannot connect separate interfaces or fields.

Handshake methods work across whole `Wire[stream_if_t]` values, `Fifo[T]` ends, split
stream+ready values, paired port halves, and any `@struct` with `data` and `valid` fields.
Use the free helpers only for raw 1-bit pairs:

- `value.xfer()` / `value.xfer(ready_or_peer)` (`valid & ready`)
- `value.stall()` / `value.stall(ready_or_peer)` (`valid & ~ready`)
- `value.waiting()` / `value.waiting(ready_or_peer)` (`~valid & ready`)
- `value.idle()` / `value.idle(ready_or_peer)` (`~valid & ~ready`)
- `hs_xfer(valid_bit, ready_bit)`, `hs_stall(valid_bit, ready_bit)`,
  `hs_waiting(valid_bit, ready_bit)` and `hs_idle(valid_bit, ready_bit)` for bit pairs
- `hs_wave(prefix, ...)` records `<prefix>_valid` and `<prefix>_ready` waveforms in native simulation
- `INTRF_ASSIGN(dst, src)` connects any `@interface` (including nested interfaces, array elements,
  `Wire[if_t]`, `Fifo[T]` ends, and forward-only interfaces) forward `src -> dst` and feedback `dst -> src`.
  A part in `Feedback[...]` runs [the other way](#reversed-interfaces-feedbackx_if_t).
  Either operand can be one part of a port, such as `o.pair_if.a_if` or
  `in_if.parts_if[i]`. Select a named part with `o.pair_if[name]` inside a loop over
  its field names. The same field and index path locates the feedback half.

The reverse channel can be wider than a ready bit: `make_stream_interface(data_t,
feedback_t=...)` carries a credit count or a struct of flags. Every streaming block in the
library ([AXI-Stream](#axi-stream-axis_t), [FIFOs](#fifos-make_stream_fifo), the
[stream wrappers](#pipelined-stream-wrappers-make_stream_auto_pipeline), the
[DSP blocks](#dsp-filters--signal-conditioning)) declares its ports as these halves.

### Reversed interfaces: `Feedback[X_if_t]`

A field can hold another interface, which then runs the same way as the port around it.
In `Feedback[...]` it runs the other way. A bus host's port is the usual case: requests go
out and responses come back, each a stream with its own `ready`:

```python
word_if_t = make_stream_interface(uint8_t)

@interface
class host_if_t(NamedTuple):
    req_if:  word_if_t             # requests: host -> device
    data_if: Feedback[word_if_t]   # responses: device -> host
```

```text
   host                                              device
     |---- req_if.stream, data_if.ready (.fwd_t) ------>|
     |<--- req_if.ready, data_if.stream (.fb_t) ---------|
```

The reversed part is still a `word_if_t`. It joins any other one, such as a FIFO's end,
and has the handshake methods:

```python
bus: Inst[device]   # its input port is host_if
words: Fifo[uint8_t] = global_sync_fifo(16)

@MAIN
def host():
    ...
    INTRF_ASSIGN(words.wr, bus.host_if.data_if)   # the responses into a FIFO
    if bus.host_if.data_if.xfer():
        ...
```

Joining the part itself goes by the part's own direction: `src` is where its data comes
from. Joining whole ports goes by the port's: in `INTRF_ASSIGN(device_side_if, host_side_if)`
the requests run from `src` to `dst`, and the responses from `dst` to `src`.

In `host_if_t.fwd_t` the field `data_if` is a `word_if_t.fb_t`, and in `host_if_t.fb_t` it
is a `word_if_t.fwd_t`. So inside a `@hw_func`, a host gets the responses from the argument
and a device sends them in the return struct:

```python
INTRF_ASSIGN(o.words_if, host_if.data_if)   # a host: host_if is its output port
INTRF_ASSIGN(o.host_if.data_if, words_if)   # a device: host_if is its input port
```

- Any interface can be reversed, not only a stream, and one inside another reversed
  interface runs forward again.
- An array of them is `Feedback[word_if_t[4]]`, not `Feedback[word_if_t][4]`.
- The field holds the whole interface. One of its halves (`word_if_t.fwd_t`,
  `Feedback[word_if_t.fb_t]`, an array of them) is an `InterfaceError`, and so is
  `Feedback[Feedback[...]]`.

### Interface functions: write feedforward, get the reverse wired

Wiring handshaking modules together normally means threading each reverse signal back
by hand through a `Feedback[T]`. A function annotated with whole `@interface` types is
an **interface function**: you write only the forward connections, and the reverse
wiring is generated:

```python
from interface_func import make_hw_func_from_interface_func

def two_in_series(stream_in: chan) -> chan:
    a = inc2(stream_in)
    b = inc5(a.stream_out)
    return b.stream_out

two_series = make_hw_func_from_interface_func(two_in_series)
```

`two_series` is an ordinary module, with a `.return_t` result struct like a hand-written
one, so the two kinds compose freely:

```text
hand-written module          two_series (interface func)
+----------------+           +--------------------------+
| calls          |--fwd_t--->| a = inc2(stream_in)       |
| two_series(x)  |<--fb_t----| b = inc5(a.stream_out)    |  <-- reverse (ready)
|                |           | return b.stream_out       |     wired back for you
+----------------+           +--------------------------+
```

- **The wiring rule:** calls are emitted in source order, and a value used before the
  call that produces it is carried by a generated `Feedback[T]`. That covers the reverse
  signals, and also forward values fed back, such as an FSM using the result of a
  pipeline called after it:

  ```python
  def merge(axis_in: chan) -> chan:
      f = fsm(axis_in, p.stream_out)   # uses a value produced by a later call
      p = pipe(f.to_pipe)
      return f.axis_out
  ```

- **Plain values pass through:** non-interface arguments and fields (configuration, keys,
  flags) are ordinary wires and may fan out, and statements that touch no interface are
  kept as written. A plain value used before the statement that produces it, or by that
  statement itself, goes through a generated `Feedback[T]` of its type, like an interface
  port: `adder(in_if, delay.last)` before `delay = ...`. The producing statement must say
  what `T` is: a hardware function's result or a plain field of it, a type's constructor
  (`uint8_t(...)`, a `@struct`'s), or a local written with its type
  (`prev: byte_stream_t = delay.last`). Using any other local early, such as
  `prev = delay.last`, is an `InterfaceFuncError` that asks for its type. A use after the
  producing statement reads the value directly.
- **Several output ports:** return an `@interface` bundle whose fields are interfaces
  (plain fields may be mixed in, and every field must be assigned). A bare interface
  return is one port named `out_port_if`.
- **Reversed interfaces:** a port with [reversed parts](#reversed-interfaces-feedbackx_if_t)
  is a parameter or a field of the returned bundle, like any other. The return type itself
  can't have such a part, which would be an input: make the part a parameter, or return an
  `@interface` with the whole port as a field.
- **Limitations:** the body is straight-line wiring. `if`, `for`, `while` and conditional
  expressions are rejected, so steer with a mux or demux module. Each interface is
  point-to-point: no fan-out (use an [array port](#array-ports-fan-out)), no unconnected
  output, no input passed straight to an output. Modules whose reverse signal is computed
  from state (a FIFO's ready, an FSM's) are written by hand as ordinary `@hw_func`s.

### Crossing between the two styles

Designs mix both styles: hand-written modules for anything stateful, generated wiring
between them.

**A hand-written function calling an interface function** calls it like any module. The
forward halves of its inputs and the reverse halves of its outputs go in as arguments,
and the other halves come back as return fields, each named after its port:

| | contents | order |
|---|---|---|
| **arguments** | plain parameters; each interface parameter as its forward half; then the reverse half of each **output** port | declaration order, then return-bundle order |
| **return fields** | the forward half of each **output** port; then plain return fields; then the reverse half of each **input** port | bundle order, then parameter order |

A half is left out when that direction has no fields. Build each half inline, in the
call ([where halves may appear](#where-fwd_tfb_t-may-appear--and-where-it-may-not)):

```python
@MAIN(80.0)
def encrypt_dataflow():
    r = encrypt_dataflow_core(
        axis_in_if=axis128_if_t.fwd_t(stream=ports.axis_in),        # forward half, inline
        key=ports.key, nonce=ports.nonce, aad=ports.aad, aad_len=ports.aad_len,
        axis_out_if=axis128_if_t.fb_t(ready=ports.axis_out_ready),  # reverse half, inline
    )
    ports.axis_in_ready = r.axis_in_if.ready
    ports.axis_out = r.axis_out_if.stream         # ports.axis_out is a Wire[.stream_t]
```

**An interface function calling a hand-written module** pairs each port's two halves by
name, so the module only declares its ports
[as above](#ports-two-halves-under-one-name), and its body keeps using `.ready`
explicitly:

```python
@struct
class gate_t(NamedTuple):
    stream_in_if: chan_if_t.fb_t      # input port's reverse half
    stream_out_if: chan_if_t.fwd_t    # output port's forward half
    passed: uint8_t                   # plain status, no reverse direction

@hw_func
def gate(
    stream_in_if: chan_if_t.fwd_t, limit: uint8_t, stream_out_if: chan_if_t.fb_t
) -> gate_t:
    o: gate_t
    count: Reg[uint8_t]
    open_: uint1_t = count < limit          # backpressure computed from state
    o.stream_in_if.ready = stream_out_if.ready & open_
    ...
```

### Where `.fwd_t`/`.fb_t` may appear — and where it may not

> **Not supported:** a `.fwd_t` or `.fb_t` type may appear only as a `@hw_func` argument
> or a field of its return struct, or as a constructor call written where the value
> enters a real port.

So not as a local variable (annotated or not), a `Feedback[T]`, a `Reg[T]`, a global
`Wire[T]`/`Input[T]`/`Output[T]`, or the return value of a plain Python function: each of
these is an `ElaborationError`, for an array of halves of any depth and for an alias of a
half (a factory's `.in_fwd_t`) too. A copy of a port's half, `x = stream_in_if` or
`x = inst.out_if`, is such a local: copy its `.stream` or `.ready` instead. So is a call
that returns a bare half (`-> some_if_t.fwd_t`) bound to a name: return the half as a field
of a struct instead, or pass the call straight to a port. Carry the value
as a `.stream_t` (or a `uint1_t` for a lone ready or valid) and wrap it at the port:

```python
# Wrong -- ElaborationError
dwidth_conv_data_in: axis128_if_t.fwd_t = axis128_null()
block_in_ready: Feedback[axis512_if_t.fb_t]

# Right -- plain .stream_t / uint1_t locally, wrapped at the call
dwidth_conv_data_in: axis128_if_t.stream_t = axis128_stream_null()
block_in_ready: Feedback[uint1_t]
...
in_to_block = axis128_to_axis512(
    narrow_in_if=axis128_if_t.fwd_t(stream=dwidth_conv_data_in),
    wide_out_if=axis512_if_t.fb_t(ready=block_in_ready),
)
```

Nor as an `@interface` field: declare `SomeInterface` there, or
[`Feedback[SomeInterface]`](#reversed-interfaces-feedbackx_if_t).

A global stream with its ready needn't be two wires: `Wire[SomeInterface]` (the bare
interface, not a half) is one compound wire holding both halves, whose `.stream` and
`.ready` different functions drive, like any
[split wire](#splitting-a-compound-wire-across-multiple-writer-functions):

```python
encrypt_pipeline_in_if: Wire[chacha20_loop_body_stream_if_t]

@hw_func
def drive_in():
    encrypt_pipeline_in_if.stream = ...   # written by one function

@hw_func
def drive_ready():
    encrypt_pipeline_in_if.ready = ...    # written by another
```

An array of an interface works the same way: `chans_if: Wire[chan_if_t[2]]` is two such
wires, `chans_if[0].stream` and `chans_if[0].ready` and so on, at any number of dimensions.
So does an interface whose fields are interfaces: each nested field holds both of its
halves. With `bus_if_t` holding `wr_req_if: req_if_t` and `chans_if: req_if_t[2]`, a
`bus_if: Wire[bus_if_t]` has `bus_if.wr_req_if.stream`, `bus_if.wr_req_if.ready`,
`bus_if.chans_if[1].ready` and so on, and each can have its own writer.

### Array ports: fan-out

An interface is point-to-point, so forking a stream takes a module with an **array
port**: `axis_out_if: axis_if_t.fwd_t[n]` in its return struct, paired with
`axis_out_if: axis_if_t.fb_t[n]` as an argument. Each element is an independent port
with its own backpressure. `make_axis_broadcast_interlock` ([AXI-Stream](#axi-stream-axis_t))
is a ready-made one; in an interface function, hand each element to a sink:

```python
def fork_wiring(axis_in_if: axis_if_t) -> fork_ports:
    d = bcast(axis_in_if)
    f = hold_fast(d.axis_out_if[0])
    s = hold_slow(d.axis_out_if[1])
    return fork_ports(fast_if=f.axis_out_if, slow_if=s.axis_out_if)
```

Array ports are for outputs; an array input port is an error.

### Common patterns

- **A stream value in a register:** `buf: Reg[chan_if_t.stream_t]`, never `.fwd_t`.
- **A ready delayed by a cycle:** a `uint1_t` register, `ready_d1 = downstream_if.ready`.
- **An interface through a local variable:** build the `.stream_t`/`uint1_t` locally and
  wrap it at the call: `gated(chan_if_t.fwd_t(stream=data_in), limit)`.
- **One stream to several sinks:** an [array port](#array-ports-fan-out), never the same
  interface handed to two calls.
- **Plain stream to port half and back:** `o.axis_out_if.stream = value`,
  `value = axis_in_if.stream`.
- **A ready only where it is honored:** a module that accepts every input takes a plain
  [`stream_t`](#streams-stream_t), and one that can't hold an output until it is taken
  returns one. Give a port a ready only when the module waits on it.
- **Gate the valid bit, not the data:** drive `.data` every cycle and compute the valid
  bit as its own local. A reader ignores the data while valid is 0, so an `if` around the
  data only adds a mux on every data bit:

  ```python
  sending = (state == SEND) & ~waiting   # the valid bit, computed apart
  req.data.addr = next_addr              # data every cycle
  req.valid = sending
  ```

- **Handshake conditions on the ports:** write a transfer as
  `o.req_if.xfer(req_if)` (`o.req_if.stream.valid & req_if.ready`),
  naming the interface rather than a local copy of the valid bit.

---

## AXI-Stream: `axis_t`

`axi.axis` composes the layers above into AXI-Stream types:

```python
from pypeline import uint8_t, sim_call
from kept_data_bus import make_kept_data_bus_t
from axi.axis import make_axis_t, make_count_to_keep

axis32_t = make_axis_t(4)   # 4 lanes of uint8_t: stream(ndarray_fragment(1, kept_data_bus(uint8_t, 4)))

def axis32_passthrough(x: axis32_t) -> axis32_t:
    return x
```

`make_axis_t(n, elem_t=uint8_t, ndims=1)` is exactly:

```python
bus_t = make_kept_data_bus_t(elem_t, n)
fragment_t = make_ndarray_fragment_t(bus_t, ndims)
return make_stream_t(fragment_t)
```

a plain `{data, valid}` struct with no reverse direction. A module that needs backpressure
uses the halves of `make_axis_interface(n, elem_t=uint8_t, ndims=1)` instead:

```python
from axi.axis import make_axis_interface

axis32_if_t = make_axis_interface(4)
axis32_if_t.fwd_t     # {stream: {data, valid}} -- real port, needs .stream.
axis32_if_t.fb_t      # {ready}
axis32_if_t.stream_t  # the plain {data, valid} nested at .fwd_t.stream
```

`axis32_if_t.fwd_t` is a port half (`.stream.data`, `.stream.valid`, paired with
`axis32_if_t.fb_t`), while `make_axis_t(4)` is a plain value (`.data`, `.valid`). The AXIS
blocks (`make_axis_broadcast_interlock(axis_if_t, n)`, `make_dwidth_widen`,
`make_dwidth_narrow`) declare their ports with these halves. For an `axis32_t` value `x`:

| AXI-Stream signal | Pypeline |
|---|---|
| `tdata[i]` | `x.data.frag.data[i]` |
| `tkeep[i]` | `x.data.frag.keep[i]` |
| `tlast` | `x.data.eod[0]` |
| `tvalid` | `x.valid` |

Another `elem_t` gives the same shape with lanes of that type, and `ndims > 1` adds
nested end-of-dimension flags, as in
[`ndarray_fragment_t`](#n-dimensional-stream-fragments-ndarray_fragment_t).

> ⚠ **`tlast` means something only while `tvalid` is high.** A leg of
> `make_axis_broadcast_interlock` that waits for its sibling can show `eod = 1` with
> `valid = 0`. Inside a design that is harmless, but at a top-level AXI-Stream port, gate
> `tlast` with the leg's valid:
> ```python
> leg0_valid: uint1_t = b.axis_out_if[0].stream.valid & out_en
> m_axis_tlast  = b.axis_out_if[0].stream.data.eod[0] & leg0_valid   # not eod alone
> m_axis_tvalid = leg0_valid
> ```

Two helpers convert between `tkeep` and lane counts:

```python
bus4_t = make_kept_data_bus_t(uint8_t, 4)
count_to_keep_4 = make_count_to_keep(4)          # count -> thermometer-coded .keep[4]

assert sim_call(count_to_keep_4, 3) == [1, 1, 1, 0]
bus = bus4_t(data=[0, 0, 0, 0], keep=[1, 1, 1, 0])
assert bus.keep_count() == 3
```

`bus.keep_count()` counts the set `keep` bits, and `make_count_to_keep(n)` turns a count
into a `keep` array with lanes `[0, count)` set.

### Testbench byte-stream generator/checker

`make_axis_byte_source` and `make_axis_byte_sink` are synthesizable testbench blocks that
send a byte buffer as an AXI-Stream frame (setting `keep` and the end-of-frame flag) and
collect a received frame back into a buffer:

```python
from axi.axis import make_axis_interface, make_axis_byte_source, make_axis_byte_sink

axis128_if_t = make_axis_interface(16)
byte_source = make_axis_byte_source(axis128_if_t, 16, MAX_FRAME_BYTES)
byte_sink = make_axis_byte_sink(axis128_if_t, 16, MAX_FRAME_BYTES)

# byte_source(load, load_data, load_len, stream_out_if) -> byte_source_t
#   .stream_out_if (fwd_t) - the generated stream; .idle - safe to `load` a new frame
# byte_sink(stream_in_if) -> byte_sink_t
#   .stream_in_if (fb_t) - reverse half; .frame_valid/.frame_data/.frame_len - one
#   pulse per completed frame, ready for a single sim_assert/compare
```

Neither stalls the stream: the source sends whenever the sink is ready, and the sink is
always ready. To test backpressure, drive the interface's reverse half yourself.
`make_axis_byte_source(..., use_keep_mask=True)` adds a `load_keep_mask` input to set
`keep` per byte, for a frame made of sub-messages that must each start on a new beat.

For native testbenches written with `@sim_input`/`@sim_output` (often as
[simulation-only `@MAIN`s](#simulation-only-mains)), `axi.axis_sim`'s `AxisSimSource` and
`AxisSimSink` do the same in plain Python, with an API like cocotb's `cocotbext-axi`:
queue-backed `send()`/`recv()`, `send(frame, keep_mask=...)`, and a
`set_pause_generator()` that stalls the source. `AxisSimSink` is always ready, so to stall
a consumer, drive the design's `tready` yourself, ideally with a random pattern (the DSP
testbench helpers' `ready_pattern="random"` does this).

```python
from axi.axis_sim import AxisSimSource, AxisSimSink

src = AxisSimSource(axis128_if_t, 16)
snk = AxisSimSink(axis128_if_t, 16)
src.send(b"...")                       # queue a frame

@sim_input
def drive_in_word():
    return src.step(some_ports.axis_in_ready)

@sim_output
def check_out():
    snk.step(some_ports.axis_out)
    frame = snk.recv_nowait()          # None until a full frame has arrived
    if frame is not None:
        ...
```

`axis_sim` also has a `Scoreboard` for any testbench: `expect(value, **meta)` queues an
expected value with your own metadata (a packet index, say), and `check(got)` compares
against the oldest one, returning `{"passed": bool, "expected": ..., "got": ..., **meta}`.
Given one (`AxisSimSink(axis_if_t, n, scoreboard=sb)`), the sink's `check_nowait()`
receives and checks a frame in one call:

```python
from axi.axis_sim import AxisSimSource, AxisSimSink, Scoreboard

sb = Scoreboard()
src = AxisSimSource(axis128_if_t, 16)
snk = AxisSimSink(axis128_if_t, 16, scoreboard=sb)

@sim_input
def drive_in_word():
    if src.idle():
        frame, meta = generate_next_frame()   # whatever's genuinely testbench-specific
        sb.expect(frame, **meta)
        src.send(frame)
    return src.step(some_ports.axis_in_ready)

@sim_output
def check_out():
    snk.step(some_ports.axis_out)
    result = snk.check_nowait()            # None until a full frame has arrived
    if result is not None and not result["passed"]:
        sim_print(f"ERROR: mismatch, packet {result['idx']}")
```

**See also:** [Bidirectional Ports: `@interface`](#bidirectional-ports-interface) ·
[Keep-Tagged Lanes: `kept_data_bus_t`](#keep-tagged-lanes-kept_data_bus_t) ·
[FIFOs: `make_stream_fifo`](#fifos-make_stream_fifo)

---

## Byte-Stream Serialization: `make_serializer` / `make_deserializer`

`make_serializer` and `make_deserializer` move a value across a narrower bus, one
keep-tagged beat at a time, and back, with valid/ready handshaking on both sides.

```python
from stream.serializer import make_serializer
from stream.deserializer import make_deserializer

ser = make_serializer(uint8_t, 13, 4)    # 13-element value -> 4-lane beats
deser = make_deserializer(uint8_t, 4, 13)  # the inverse
```

The first argument is the element type, which can be any type, a struct or an array
included: `make_serializer(uint4_t[3], 5, 2)` sends values of five `uint4_t[3]` elements
on a 2-lane bus.

Both take the usual paired ports and return a callable with its complete result type at `.return_t`:

```python
@MAIN
def top(stream_in_if: ser.in_if_t.fwd_t, stream_out_if: ser.out_fb_t) -> ser.return_t:
    return ser(stream_in_if, stream_out_if)
```

**Padding lives in `keep`, never in the data:** a value whose length is not a multiple of
the bus width ends in a partial beat whose `keep` gives the real count, so 13 elements on
a 4-lane bus are three full beats and one with a single element.

| Option | Values | Meaning |
|---|---|---|
| `align` | `"beat"` (default), `"packed"` | Whether each value starts on a fresh beat boundary, or values run back-to-back through the stream |
| `padding` | `"pad"` (default), `"exact"` | `"exact"` demands divisibility and raises `ValueError` at factory-call time if it does not hold, naming both sizes |
| `on_eod` *(deserializer)* | `"discard"` (default), `"zero_pad"`, `"ignore"` | What a partial value does when the stream ends: drop and resync (pulsing `.runt`), emit it zero-filled (also pulsing `.runt`), or carry the residue forward |
| `registered_ready` *(deserializer)* | `False` (default) | Break the combinational `ready` path, at the cost of one bubble cycle per value |

Both are **bubble-free**: an output drains and a new input beat is accepted in the same
cycle. `registered_ready=True` (deserializer only) breaks the combinational `ready` path
at the cost of a cycle per value. The serializer's `ready` path is combinational, and
deeper than it looks (it feeds a variable-index buffer write); to cut it, put a
`mode="full"` [skid buffer](#skid-buffers-make_skid_buffer) after it.

**See also:** [Streams: `stream_t`](#streams-stream_t) ·
[Struct ↔ AXI-Stream](#struct--axi-stream-make_axis_to_type--make_type_to_axis) ·
[the library-local guide](../include/pypeline/stream/pypeline_stream_guide.md)

---

## Struct ↔ AXI-Stream: `make_axis_to_type` / `make_type_to_axis`

`axi.type_axis` puts a `@struct` on an AXI-Stream and takes it off again, in the
[byte layout](#structtype--bytes-conversion) of `make_type_to_bytes`:

```python
from axi.type_axis import make_axis_to_type, make_type_to_axis

rx = make_axis_to_type(hdr_t, 4)   # AXIS frames -> hdr_t values
tx = make_type_to_axis(hdr_t, 4)   # hdr_t values -> AXIS frames

@MAIN
def rx_top(axis_in_if: rx.axis_if_t.fwd_t, stream_out_if: rx.out_fb_t) -> rx.return_t:
    return rx(axis_in_if, stream_out_if)
```

The bytes on the wire are exactly `type_to_bytes(hdr_t, value)` — so a host program can
build and parse frames with nothing but
[the software helpers above](#software-side-conversion-type_to_bytes--tto_bytes).

### Framing modes

`frame="one_per_packet"` (default) gives each value its own frame, with `tlast` on its
last beat, and drops any bytes a received frame carries past `byte_length(t)` (such as
Ethernet's padding of short frames to 60 bytes).

`frame="many_per_packet"` packs values back-to-back inside one frame, with `tlast` only
at the end. End a frame either by driving `stream_in_if.stream.data.eod[0]` on the last
value, or by passing `structs_per_packet=k` to have an internal counter do it. Value
boundaries may straddle beats freely; `byte_length(t)` need not divide the bus width.

### Short frames

`on_runt` sets what happens when a frame ends mid-value: `"discard"` (default: drop it,
resynchronize and pulse `.runt`), `"zero_pad"` (emit it zero-filled, also pulsing `.runt`)
or `"ignore"` (carry the partial value on, which desynchronizes later values).

### `tkeep`

`tkeep` is used on receive and produced on transmit as a contiguous prefix (all ones on
every beat but the last): a 7-byte struct on a 4-byte bus is two beats, the second with
`keep == [1, 1, 1, 0]`.

**See also:** [AXI-Stream: `axis_t`](#axi-stream-axis_t) ·
[Byte-Stream Serialization](#byte-stream-serialization-make_serializer--make_deserializer) ·
[Struct/type ↔ bytes conversion](#structtype--bytes-conversion) ·
[the library-local guide](../include/pypeline/stream/pypeline_stream_guide.md)

---

## Host Type Export Declarations

A program on the other end of the wire, often plain Python on a host or board without
Pypeline installed, has to parse the structs the design sends.
[`type_to_bytes`](#software-side-conversion-type_to_bytes--tto_bytes) needs Pypeline, so
each build instead writes a standalone module with the types the host needs. Every type
the hardware serializes (through `make_type_to_bytes`, `make_type_from_bytes` or the
stream and AXI converters built on them) is included automatically. `host_export` adds
types the design never streams, and named constants:

```python
from pypeline import host_export

host_export(some_t,                       # a type never put on a wire
            CTRL_DEFAULTS=CTRL_DEFAULTS,  # a real @struct value
            CTRL_FLAG_LOOPBACK_EN=1,      # a plain constant
            RECORD_T=valid_pdw_t)         # a friendlier alias for a type
```

The exported types use the hardware's byte layout. Builds and native simulations write the
module as `<out_dir>/software/pypeline_host_types.py`
([Generated files and reports](README.md#generated-files-and-reports)). A design can add
its own text or binary files there with `software_file(path, data)` at import time, with
`path` relative to that directory (registering one path twice needs identical bytes).

**See also:**
[Struct/type ↔ bytes conversion](#structtype--bytes-conversion) ·
[Struct ↔ AXI-Stream](#struct--axi-stream-make_axis_to_type--make_type_to_axis)

---

## FIFOs: `make_stream_fifo`

`make_stream_fifo` is a single-clock FIFO with valid/ready
[stream](#the-stream-interface-validready-handshaking) ports. To put a FIFO between two
functions anywhere in the design, declare a [global FIFO](#fifot--global-fifos) instead,
on one clock or across two.

```python
from pypeline import uint32_t, MAIN
from stream.stream_fifo import make_stream_fifo

stream_fifo = make_stream_fifo(uint32_t, 256)   # 256-deep FIFO of uint32_t

@MAIN
def buffered(in_stream_if: stream_fifo.fwd_t, out_stream_if: stream_fifo.fb_t) -> stream_fifo.return_t:
    return stream_fifo(in_stream_if, out_stream_if)
```

`make_stream_fifo(data_t, depth, mode="fwft")` returns `stream_fifo_func`, with its complete return type at `stream_fifo_func.return_t`. It
has one input port `in_stream_if` and one output port `out_stream_if`, each declared as the two
halves of the same [interface](#bidirectional-ports-interface):

| | Type | Meaning |
|---|---|---|
| `stream_fifo_func(in_stream_if, out_stream_if)` | `(fwd_t, fb_t) -> stream_fifo.return_t` | one FIFO instance |
| `stream_fifo.return_t.out_stream_if` | `fwd_t` | the FIFO's output: `.stream.data`/`.stream.valid` |
| `stream_fifo.return_t.in_stream_if` | `fb_t` | backpressure for `in_stream_if` — `.ready` high while the FIFO has room |

The returned function also carries the interface and its halves (`.stream_if_t`, `.fwd_t`,
`.fb_t`) and its sizes (`.depth`, `.capacity_beats`). In an
[interface function](#interface-functions-write-feedforward-get-the-reverse-wired),
`f = stream_fifo(upstream.out_stream)` adds a FIFO with no ready wiring at all. `depth`
must be at least 2 (it is rounded up to a power of two), and `mode` is `"fwft"`
(first-word-fall-through), the only one available.

**A whole port.** `make_interface_fifo(X_if_t, depth)`, from `stream.interface_fifo`,
builds a `make_stream_fifo` for each stream of an interface whose every part is a
valid/ready stream. Its ports are `wr_if`, the port the FIFO takes, and `rd_if`, the port it
gives, each an `X_if_t`; the words of a `Feedback[...]` stream go from `rd_if` to `wr_if`.
A global [`Fifo[X_if_t]`](#fifot--global-fifos) is this module on one clock, and also works
across two.

```python
from stream.interface_fifo import make_interface_fifo

bus_fifo = make_interface_fifo(bus_if_t, 16)

@hw_func
def buffered_bus(wr_if: bus_if_t.fwd_t, rd_if: bus_if_t.fb_t) -> bus_fifo.return_t:
    return bus_fifo(wr_if, rd_if)
```

The FIFO is raw VHDL with a Python model attached, so it works in native simulation with
the same data, handshake, capacity and cycle timing at its ports as the hardware.

**There is no flush, occupancy count or rollback**, only push and pop (for any of those,
build on [`make_ram`](#rams-make_ram--make_stream_ram)):

* **A reset empties a FIFO** in one cycle under a `@MAIN` with `reset_registers="all"`
  ([Resets](#resets)). Otherwise the only way to empty it is to read its contents out.
* **To drop a packet**, keep the payload in one FIFO and one descriptor per completed
  packet in a second, then pop a descriptor and read exactly that many beats, passing them
  on or discarding them. `packet_store` in
  [pulse_extract.py](../examples/pypeline/dsp/pdw/pulse_extract.py) does this.

**See also:** [Streams: `stream_t`](#streams-stream_t) ·
[Skid Buffers: `make_skid_buffer`](#skid-buffers-make_skid_buffer) ·
[Pipelined Stream Wrappers: `make_stream_auto_pipeline`](#pipelined-stream-wrappers-make_stream_auto_pipeline) ·
[Multi-Cycle Stream Wrapper: `make_stream_multi_cycle`](#multi-cycle-stream-wrapper-make_stream_multi_cycle)

---

## RAMs: `make_ram` / `make_stream_ram`

`make_ram` (from `ram`) builds a RAM or ROM of any element type, with any mix of
read-write, read-only and write-only ports, a combinational or registered read, and extra
input and output registers. `make_stream_ram` (from `stream.stream_ram`) puts the same
memory behind valid/ready streams. Both can ask synthesis to use block RAM explicitly.

```python
from pypeline import uint32_t, MAIN
from ram import make_ram

ram = make_ram(uint32_t, 1024, ports=("w", "r"), read_latency=1)
ram_wr_t = ram.w.in_t
ram_rd_t = ram.r.in_t

@MAIN
def memory(w: ram_wr_t, r: ram_rd_t) -> ram.return_t:
    return ram(w, r)
```

Inside a design, pass one struct per named role and read the output struct by role:

```python
o = ram(w=ram.w.in_t(addr=wa, wr_data=wd, wr_en=we, valid=1),
        r=ram.r.in_t(addr=ra, valid=1))
x = o.r.rd_data      # the response to the request made ram.latency clocks earlier
```

### Ports

`make_ram(elem_t, size, ports=("rw",), read_latency=1, in_regs=0, out_regs=0, init=None,
byte_write_enables=False, force_block_ram=False)` returns `ram`, with its complete return type
at `ram.return_t`.
`ports` can be a mapping from role names to kinds, or a sequence of kinds. A mapping keeps
each named role separate, even when two roles have the same kind. A sequence groups repeated
kinds into arrays; `ports=("r", "r", "w")` takes `r: ram.r.in_t[2]` and `w: ram.w.in_t`,
then returns `.r[0]`, `.r[1]`, and `.w`. Array lane order follows the occurrence order of that
kind in the sequence. The underlying physical port order remains the sequence order.
For example, with `ports=("r", "w", "r")`, pass `ram(r=[a, b], w=write)`. The first
and last physical ports return `out.r[0]` and `out.r[1]`. The descriptor `ram.r`
gives the element types and `ram.r.count` gives the number of lanes.

A role name is an ASCII Python identifier starting with a letter. The factory rejects
two roles that become one VHDL name, since VHDL ignores case and Pypeline collapses
repeated underscores, drops trailing underscores and adds `_v` to reserved words: `report`
works as a role, but `report` and `report_v` cannot share a RAM. It also rejects a role
named like a factory attribute (`latency`, `ports`, ...) or a name in the generated VHDL
(`clk`, `ram_mem`, ...).

| Port kind | Input: `ram.<name>.in_t` | Output: `ram_out_t.<name>` (`ram.<name>.out_t`) |
|---|---|---|
| `"rw"` | `addr`, `wr_data`, `wr_en`, `valid` | `addr`, `wr_data`, `wr_en`, `valid`, `rd_data` |
| `"w"` | `addr`, `wr_data`, `wr_en`, `valid` | `addr`, `wr_data`, `wr_en`, `valid` |
| `"r"` | `addr`, `valid` | `addr`, `valid`, `rd_data` |

`ports=("rw",)` is a single-port RAM whose field is `.rw`. `ports=("w", "r")` gives
`.w` and `.r`. `ports=("rw", "rw")` groups the two read/write ports as `.rw[0]` and
`.rw[1]`. For separate roles, use `ports={"rs1": "r", "rs2": "r", "rd": "w"}`; the
result fields are `.rs1`, `.rs2`, and `.rd`.

- `addr` is `ram.addr_t`, a `uintN_t` just wide enough for `size`.
- A write happens when `wr_en & valid`.
- Every output field except `rd_data` is the request's input, **piped through the RAM**, so
  it arrives on the same clock as that request's `rd_data`. Use these instead of delaying
  your own copies. Fields you don't use cost nothing after synthesis.
- Set `valid` when you construct a port struct, or build one field by field
  (`req: ram.w.in_t`, then `req.addr = ...`): a field left out is zero, so that port would
  neither write nor mark its output valid.

### Latency: `read_latency`, `in_regs`, `out_regs`

| Argument | Clocks added | Hardware |
|---|---|---|
| `read_latency=0` | 0 | combinational read (distributed / LUT RAM) |
| `read_latency=1` | 1 | registered read; eligible for block RAM |
| `in_regs=N` | N | input registers before the memory; writes are delayed too |
| `out_regs=N` | N | output registers after the read, e.g. a block RAM's optional output register |

`force_block_ram=True` requires `read_latency=1` and emits `ram_style="block"` for a
writable memory or `rom_style="block"` for a read-only memory. By default, synthesis
chooses.

`ram.latency = in_regs + read_latency + out_regs`. It is the same for every port, and the
function is declared [`@pipeline_latency(ram.latency)`](#fixed-user-pipelines). What that
means for your code:

- **Pure caller** (no `Reg`/`Feedback`): the compiler delays your other signals to meet the
  RAM's outputs. With `o = ram(...)`, `o.rw.rd_data + x` adds the `x` from `ram.latency`
  clocks ago.
- **Stateful caller**: you get the RAM's physical outputs in the current clock. `rd_data`
  responds to the request made `ram.latency` clocks earlier, and the piped-through `addr`/`valid`
  fields tell you which request that was.

The caller's clock enable gates the whole RAM, writes included: `if en:` around the call
holds it. There is no per-port read enable. For a port that must stall on its own, use
`make_stream_ram`.

### Memory semantics

- **Read-first.** A read sees the memory as it was at the start of the cycle. A write and a
  read of the same address on the same edge, from one port or two, read the old value.
- **Write collisions.** When several ports write the same address in one cycle, the
  highest physical port index in declaration order wins (bit by bit, with byte write enables).
  For repeated shorthand kinds, logical array order is separate from physical order.
  Vendor block RAM leaves this undefined, so don't rely on it in hardware.
- **Out-of-range addresses.** If `size` is not a power of two, an `addr` value can exceed
  `size - 1`. Simulation wraps it modulo `size`. Hardware behaviour is undefined.
- **Byte write enables.** `byte_write_enables=True` makes `wr_en` a `uint1_t[N // 8]` for a
  `uintN_t`/`intN_t` `elem_t` whose N is a multiple of 8. Bit `j` writes byte `j`.
- **Reset.** Under a `@MAIN` with `reset_registers="all"` (see [Resets](#resets)) a reset
  cancels every request in flight and the write at the reset edge, and clears the read
  registers. The memory keeps its contents.

### Initial contents: `init=`

The RAM factory consumes its initial words when the module is imported. A helper
that reads data or compiles firmware here must follow the rules for
[code that runs during design import](#code-that-runs-during-design-import).

Pass plain Python values; `make_ram` generates the VHDL initializer.

```python
@struct
class limit_t(NamedTuple):
    mode: mode_t      # an @enum
    level: uint4_t

squares = make_ram(uint16_t, 256, ports=("r",), init=[i * i for i in range(256)])
limits = make_ram(limit_t, 4, init={0: limit_t(mode=mode_t.RUN, level=9), 3: {"level": 2}})
names = make_ram(char_t[8], 3, ports=("r",), init=["boot", "run", "halt"])
```

- `init` is `None` (all zeros), a sequence of up to `size` values (the rest are zero), or a
  dict `{index: value}`.
- Each value is anything native simulation accepts for `elem_t`:
  - ints, including numpy integers, and enum members;
  - for an `@struct`, an instance, a dict of fields (a missing field is zero, or the
    first member for an `@enum` field), or a positional tuple;
  - for an array, a nested list, or a string for `char_t[N]`.
- Integers wider than `elem_t` are masked like any typed assignment. A value of the wrong
  shape raises at the `make_ram` call.
- A RAM with only `"r"` ports and an `init` is a ROM.

RAMs with different contents become different hardware entities automatically. Calling
`make_ram` again with identical arguments returns the same function.

### Stream RAM: `make_stream_ram`

```python
from stream.stream_ram import make_stream_ram

sram = make_stream_ram(uint32_t, 1024, ports=("w", "r"), read_latency=1)

@MAIN
def memory(w_req_if: sram.w.req_if_t.fwd_t, w_resp_if: sram.w.resp_if_t.fb_t,
           r_req_if: sram.r.req_if_t.fwd_t, r_resp_if: sram.r.resp_if_t.fb_t) -> sram.return_t:
    return sram(w_req_if, w_resp_if, r_req_if, r_resp_if)
```

`make_stream_ram` takes the same arguments and has the same memory semantics as `make_ram`,
including `force_block_ram`.
Each named role gets a request stream argument `<name>_req_if` and a response feedback
argument `<name>_resp_if`. The returned struct has flat `<name>_resp_if` and `<name>_req_if`
fields, while each descriptor groups the interface and payload types:

| Stream | Payload type | Fields |
|---|---|---|
| request | `sram.<name>.req_t` | `addr`, plus `wr_data` and `wr_en` for writable ports |
| response | `sram.<name>.resp_t` | the request's fields, plus `rd_data` for readable ports |

Repeated kinds in a sequence become arrays of interface halves and flat result signals. For
example, `ports=("r", "r", "w")` takes `r_req_if: sram.r.req_if_t.fwd_t[2]` and
`r_resp_if: sram.r.resp_if_t.fb_t[2]`; responses are `out.r_resp_if[0]` and
`out.r_resp_if[1]`. A mapping such as `{"rs1": "r", "rs2": "r"}` keeps two separately
named read roles and returns `out.rs1_resp_if` and `out.rs2_resp_if`.

Backpressure uses **ready as a clock enable**, not a skid FIFO:

- A port's whole pipeline advances when its response is taken or its last stage is empty:
  `req_ready = resp_ready | ~last_valid`.
- While a response waits, every stage of that port holds, including the block RAM's own read
  register, so the response's `rd_data` stays stable.
- With `ready` held high, a port responds to one request per cycle, `sram.latency` clocks after
  it. A bubble in the last stage is filled on the next edge.
- A write happens exactly once, when its request advances through the RAM stage. A stalled
  request doesn't write until it moves, and a refused request never writes.
- Ports stall independently.
- With `read_latency=0` and `out_regs=0`, `rd_data` is a live combinational read: another
  port's write to that address during a stall shows through. Any registered configuration
  holds it.

`make_stream_ram` is **not** `@pipeline_latency`: its latency depends on backpressure, so like
a FIFO it is a stateful block. `sram.latency` is its latency when nothing stalls, and
`sram.core` is the raw handshake function underneath.

### Simulation

`make_ram` and `make_stream_ram` have a cycle-exact Python model, so they work under
`sim_call()` and complete-design native simulation, and a large RAM simulates without
copying its contents every cycle. Because `make_ram` is a
[fixed pipeline](#fixed-user-pipelines), a design that reaches a RAM with `latency > 0`
from untagged code takes a moment at simulation start to align its callers, and an
`AUTO_PIPELINE(f, latency=N)` region that reaches one must be simulated as a complete
design.

**See also:** [FIFOs: `make_stream_fifo`](#fifos-make_stream_fifo) ·
[Skid Buffers: `make_skid_buffer`](#skid-buffers-make_skid_buffer) ·
[Fixed User Pipelines](#fixed-user-pipelines) ·
[Raw VHDL Passthrough: `vhdl()`](#raw-vhdl-passthrough-vhdl)

---

## Skid Buffers: `make_skid_buffer`

`make_skid_buffer` (from `stream.skid_buffer`) is a **register slice** for a valid/ready
stream: it breaks the combinational paths through a stream port. Use it when timing fails
on a long `ready` path (a consumer whose `ready` fans back through several blocks), or on
a data path between two modules that each met timing alone. A
[FIFO](#fifos-make_stream_fifo) would also work, but costs memory and several cycles for a
problem that needs one or two registers.

```python
from pypeline import uint32_t, MAIN
from stream.skid_buffer import make_skid_buffer

skid = make_skid_buffer(uint32_t)          # mode="full" by default

@MAIN
def buffered(
    stream_in_if: skid.fwd_t, stream_out_if: skid.fb_t
) -> skid.return_t:
    return skid(stream_in_if, stream_out_if)
```

`make_skid_buffer(data_t_or_if_t, mode="full")` returns a function with an input port
`stream_in_if` and an output port `stream_out_if`. Its first argument is a payload type,
or an `@interface` you already built: pass the interface if you have one, since ports are
matched by the interface object itself, not just its shape.

### Choosing a mode

`mode` names which paths get cut, as in Xilinx's AXI Register Slice:

| `mode` | Slots | Latency | Throughput | Cuts |
|---|---|---|---|---|
| `"full"` (default) | 2 | 1 | 100% | data/valid **and** `ready` |
| `"forward"` | 1 | 1 | 100% | data/valid only |
| `"reverse"` | 1 | 0 | 100% steady, 1 bubble to recover from a stall | `ready` only |
| `"bypass"` | 0 | 0 | 100% | nothing (pure wires) |

Cutting both directions at full throughput takes two slots: one presents a beat
downstream while the other catches the beat already accepted when the consumer stalls.
`"bypass"` lets a design parameterize the slice away without an `if` at each call. A
`"reverse"` slice whose consumer's `ready` is tied to 1 never loads its slot, and
synthesis removes it. The returned function has `.n_slots`, `.latency`, `.mode`,
`.data_t` and the interface (`.stream_if_t`, `.fwd_t`, `.fb_t`).

A `"full"` slice also makes it safe to force a downstream `ready` (say `ready | drain`, to
empty a serializer): the OR then feeds the slice's registered ready instead of the
block's own ready logic, for one cycle of latency.

### On AXI-Stream

An AXI-Stream is a stream interface, so `make_axis_skid_buffer` (from `axi.axis`) is the
same slice for the interface you already built:

```python
from axi.axis import make_axis_interface, make_axis_skid_buffer

axis_if_t = make_axis_interface(4)
axis_skid = make_axis_skid_buffer(axis_if_t, mode="reverse")
```

Whole beats (`tdata`, `tkeep`, `tlast`) are stored and replayed unchanged.

### What it is not

The AXIS width converters (`make_dwidth_widen`, `make_dwidth_narrow`) also hold two beats
at full throughput, but their downstream `ready` still reaches their upstream `ready`
combinationally: they buffer, but do not cut the `ready` path as a `"full"` slice does.

**See also:** [Streams: `stream_t`](#streams-stream_t) ·
[FIFOs: `make_stream_fifo`](#fifos-make_stream_fifo) ·
[AXI-Stream: `axis_t`](#axi-stream-axis_t) ·
[Bidirectional Ports: `@interface`](#bidirectional-ports-interface)

---

## Pipelined Stream Wrappers: `make_stream_auto_pipeline`

```text
in_if -->|Reg|--> [ AUTO_PIPELINE'd func ] -->|Reg|--> [ output FIFO ] --> out_if
        (input reg)   (free-running,             (output reg)   (L+4 words,
                        L-stage pipeline)                        sized from .latency)
```

`make_stream_auto_pipeline` (from `stream.stream_auto_pipeline`) puts a combinational
function behind valid/ready [stream](#the-stream-interface-validready-handshaking) ports:
an [AUTO_PIPELINE'd](#auto_pipeline) instance with registered input and output, feeding an
output FIFO. The FIFO and the count of words in flight are **sized automatically** from
the pipeline's `.latency`, so there is no in-flight limit to guess.

```python
from pypeline import hw_func, uint8_t, MAIN
from stream.stream_auto_pipeline import make_stream_auto_pipeline

@hw_func
def div_inv(x: uint8_t) -> uint8_t:
    return x / ~x

stream_auto_pipeline = make_stream_auto_pipeline(div_inv)

@MAIN(50.0)
def buffered_div_inv(
    stream_in_if: stream_auto_pipeline.in_fwd_t, stream_out_if: stream_auto_pipeline.out_fb_t
) -> stream_auto_pipeline.return_t:
    return stream_auto_pipeline(stream_in_if, stream_out_if)
```

`make_stream_auto_pipeline(func, *, latency=None, start_latency=None, max_latency=None, name=None)`
returns `stream_auto_pipeline_func`, with its complete return type at `stream_auto_pipeline_func.return_t`:

| | Type | Meaning |
|---|---|---|
| `stream_auto_pipeline_func(stream_in_if, stream_out_if)` | `(in_fwd_t, out_fb_t) -> stream_auto_pipeline.return_t` | one pipelined instance of `func`; ports are the two halves of a stream `@interface` |
| `stream_auto_pipeline.return_t.stream_out_if.stream` | `stream_t(out_type)` | `func`'s result, after AUTO_PIPELINE retiming and the output FIFO |
| `stream_auto_pipeline.return_t.stream_in_if.ready` | `uint1_t` | high while the pipeline can accept a new `stream_in_if` word (registered; high while fewer than L+5 words are in flight) |

The returned function also carries `.in_if_t`/`.out_if_t` and their halves
`.in_fwd_t`, `.in_fb_t`, `.out_fwd_t`, `.out_fb_t` for declaring matching ports.

**Throughput: one word per cycle.** With core latency L, the wrapper admits up to
L+5 words that have not yet been read out of the FIFO. That is exactly how many cycles
each admitted word holds a place: the input register, L core registers, the output
register, the FIFO's two cycles from push to output, and the registered `ready`.
So while the consumer keeps `ready` high, the wrapper accepts a new word every cycle
(II=1), and a word accepted on cycle t comes out on cycle t+L+4. `ready` is low on
the first cycle after reset.

If the consumer stalls, the pipeline keeps running into the FIFO. The FIFO's L+4
words of memory plus its output register hold all L+5 admitted words, so nothing is
lost; `ready` drops once L+5 words are waiting and rises as the consumer reads them.

L comes from the core's `.latency`. Native simulation and `--comb` builds use L=0
unless `latency=N` fixes it. A synthesizing build re-elaborates with the implemented
`.latency`, which resizes the FIFO and the in-flight limit to the real pipeline depth.

**Latency arguments.** `latency=`, `start_latency=` and `max_latency=` go to the core's
[`AUTO_PIPELINE`](#auto_pipeline) and count core registers only, not the two boundary
registers. (The stream function has no `.latency` of its own: a handshake has no fixed
latency.) `start_latency=S` makes a synthesizing build start from `S` core registers and
size the FIFO for them; a build usually starts from the depth earlier builds verified
anyway (the [latency memory](#starting-latencies-the-latency-memory-and---latency_hints)).
`max_latency=M` caps the core, and `latency=N` fixes it, in native simulation too; without
`latency=`, plain native simulation and `--comb`/`--no_synth` builds run the core with no
registers.

**`name=`** names the core's [latency group](#naming-a-latency-group-name), so hints and
reports find it under that name, and two wrappers of one function with different names
get separately sized cores:

```python
chacha_pipeline = make_stream_auto_pipeline(chacha_loop_body, name="chacha20")
```

`func` must be a `@hw_func` with one argument; the stream types come from its
annotations. The whole wrapper simulates natively, backpressure included.
[examples/pypeline/stream_pipeline.py](../examples/pypeline/stream_pipeline.py) connects
one to a producer and a consumer `@MAIN` through [global `Wire[T]`s](#global-signals).

**See also:** [Automatic (HLS-like) Implementation](#automatic-hls-like-implementation) ·
[FIFOs: `make_stream_fifo`](#fifos-make_stream_fifo) ·
[Multi-Cycle Stream Wrapper: `make_stream_multi_cycle`](#multi-cycle-stream-wrapper-make_stream_multi_cycle) ·
[Stream Wrapper for AUTO_FSM: `make_stream_auto_fsm` (Experimental)](#stream-wrapper-for-auto_fsm-make_stream_auto_fsm-experimental)

---

## Multi-Cycle Stream Wrapper: `make_stream_multi_cycle`

Where [`make_stream_auto_pipeline`](#pipelined-stream-wrappers-make_stream_auto_pipeline)
spends area to take a word every cycle, `make_stream_multi_cycle` (from
`stream.stream_multi_cycle`) gives one slow combinational function a
[`MULTI_CYCLE[...]`](#multi-cycle-paths-multi_cycle) launch/capture FSM behind valid/ready
[stream](#the-stream-interface-validready-handshaking) ports: one result every
`latency + 1` cycles.

```python
from pypeline import hw_func, MAIN
from stream.stream_multi_cycle import make_stream_multi_cycle

@hw_func
def divider(i: my_struct_t) -> uint32_t:
    return i.x / i.y

divider_mcp = make_stream_multi_cycle(divider, 16)   # 16-cycle MCP

@MAIN(100.0)
def top(stream_in_if: divider_mcp.in_fwd_t, stream_out_if: divider_mcp.out_fb_t) -> divider_mcp.return_t:
    return divider_mcp(stream_in_if, stream_out_if)
```

`make_stream_multi_cycle(func, latency)` takes the stream types from `func`'s annotations
and returns `func_mcp`, with the same ports as `make_stream_auto_pipeline`'s:

| | Type | Meaning |
|---|---|---|
| `func_mcp(stream_in_if, stream_out_if)` | `(in_fwd_t, out_fb_t) -> func_mcp.return_t` | one MCP-wrapped instance of `func` |
| `func_mcp.return_t.stream_out_if.stream` | `stream_t(out_type)` | `func`'s result, valid `latency + 1` cycles after launch |
| `func_mcp.return_t.stream_in_if.ready` | `uint1_t` | high while the FSM is idle and ready to accept a new `stream_in` |

Inside, a counter waits `latency` cycles between the launch and capture registers. As
with `MULTI_CYCLE[...]`, the relaxed timing needs Vivado
([#346](https://github.com/JulianKemmerer/PipelineC/discussions/346)), and simulation
sees `func`'s result in the cycle it is computed.

### Tool-chosen cycle count: `make_stream_auto_multi_cycle`

`make_stream_auto_multi_cycle` is the same wrapper with an
[`AUTO_MULTI_CYCLE(...)`](#auto_multi_cycle) tag in place of the fixed
`MULTI_CYCLE[latency]`, so timing-driven implementation selects the cycle count:

```python
from stream.stream_multi_cycle import make_stream_auto_multi_cycle

divider_mcp = make_stream_auto_multi_cycle(divider)                   # sweep starts at 1
divider_mcp = make_stream_auto_multi_cycle(divider, start_latency=5)  # known-good start
divider_mcp = make_stream_auto_multi_cycle(divider, start_latency=5, max_latency=8)
divider_mcp = make_stream_auto_multi_cycle(divider, latency=5)        # fixed
divider_mcp = make_stream_auto_multi_cycle(divider, name="divider")    # a stable key

divider_mcp.mcp.latency    # the cycle count (results are valid latency + 1 cycles after launch)
```

The ports are the same as `make_stream_multi_cycle`'s, and the handshake always waits the
chosen count. Wrappers of one function with the same arguments share one count and one
hardware definition (each instance with its own state); give them different `name=`s for
separate counts, for example one per clock domain.

---

## Combinational Optimization Stream Wrappers: `make_stream_auto_comb_area_opt` / `make_stream_auto_comb_delay_opt` (Experimental)

For a reduced combinational core between registered valid/ready ports:

```python
from stream.stream_auto_comb_area_opt import make_stream_auto_comb_area_opt

opt = make_stream_auto_comb_area_opt(my_comb_func)  # or an AUTO_COMB_AREA_OPT tag

@MAIN(20.0)
def top(stream_in_if: opt.in_fwd_t, stream_out_if: opt.out_fb_t) -> opt.return_t:
    return opt(stream_in_if, stream_out_if)
```

`my_comb_func` must be a pure `@hw_func` with one annotated argument and an annotated
return type. The result has the same ports as the other stream wrappers, and `.comb_opt`
is the underlying tag. Input and output are registered: the latency is **two cycles**
(`opt.latency`), and it takes a word every cycle while the consumer is ready. The
computation itself is not pipelined; if it can't meet the clock, pass
`AUTO_COMB_AREA_OPT(my_comb_func)` to `make_stream_auto_pipeline` or
`make_stream_auto_multi_cycle` instead. `make_stream_auto_comb_delay_opt` (from
`stream.stream_auto_comb_delay_opt`) is the same wrapper around `AUTO_COMB_DELAY_OPT`.

---

## Stream Wrapper for AUTO_FSM: `make_stream_auto_fsm` (Experimental)

A raw [`AUTO_FSM`](#auto_fsm-experimental) has no backpressure: it ignores inputs while
busy, and its result is a one-cycle `valid` pulse. `make_stream_auto_fsm` (from
`stream.stream_auto_fsm`) does the bookkeeping and gives it valid/ready
[stream](#the-stream-interface-validready-handshaking) ports:

```python
from pypeline import hw_func, MAIN
from stream.stream_auto_fsm import make_stream_auto_fsm

@hw_func
def blob(x: blob_in_t) -> int16_t:
    ...

blob_fsm = make_stream_auto_fsm(blob)   # tool picks the state count

@MAIN(25.0)
def top(stream_in_if: blob_fsm.in_fwd_t, stream_out_if: blob_fsm.out_fb_t) -> blob_fsm.return_t:
    return blob_fsm(stream_in_if, stream_out_if)
```

`make_stream_auto_fsm(func, max_latency=None)` takes the stream types from `func`'s
annotations and returns `func_auto_fsm`, with the same ports as the other stream
wrappers:

| | Type | Meaning |
|---|---|---|
| `func_auto_fsm(stream_in_if, stream_out_if)` | `(in_if_t.fwd_t, out_if_t.fb_t) -> func_auto_fsm.return_t` | one AUTO_FSM-backed instance of `func` |
| `func_auto_fsm.return_t.stream_out_if` | `out_if_t.fwd_t` | `func`'s result, held valid until the consumer takes it |
| `func_auto_fsm.return_t.stream_in_if` | `in_if_t.fb_t` | `.ready` high while the FSM is idle **and** the output slot is free |
| `func_auto_fsm.fsm` | `AUTO_FSM` | the underlying tag object — `func_auto_fsm.fsm.latency` reads the raw FSM's cycle count |
| `func_auto_fsm.latency` | `int` | the wrapper's own latency, `fsm.latency + 1` |

A register holds each result until the consumer takes it, so a stalled consumer never
loses one. Latency and initiation interval are both `fsm.latency + 1`; with a consumer
that is always ready, a new input is accepted in the cycle the result appears. In plain
native simulation the FSM has no schedule (`fsm.latency` is 0), so the wrapper is a
correct one-cycle stream; simulation of a built design uses the built schedule.

## Stream Performance Measurement: Probes & Bottlenecks

The stream performance library measures a valid/ready design in native simulation:
throughput versus packet size, per-packet latency and, through probes placed inside the
design's own hardware functions, which block is the bottleneck and why.

It has four parts:
- the probes (`hs`, `stream_hs`, `state`, `occupancy`, `arb`) and the probed buffers
  (`make_probed_stream_fifo`, `make_probed_skid_buffer`);
- a phase-plan testbench runner (`PhaseRunner`, `StreamMeter`);
- block-graph bottleneck attribution (`stream_bottleneck`);
- report helpers (cycles → Gb/s, CSV, markdown).

The probes are `@sim_output` calls, so they add no hardware. See
[`include/pypeline/stream/pypeline_stream_perf_guide.md`](../include/pypeline/stream/pypeline_stream_perf_guide.md),
next to the library source, for the full reference and a complete testbench.

---

### Part IV — Multiple clock domains

Every `@MAIN` is a clock domain: it and every function it calls run on one clock. A
single-clock design never names its clock. A bare `@MAIN` runs on the default clock, whose
top-level port is `clk_None`. `@MAIN(100.0)` runs on the clock of that rate, port
`clk_100p0`. [`make_clock`](#declaring-a-clock-make_clock) makes a clock with a name, a
synthesis target or a pin. Features planned for later, such as related clocks and
simulating several clocks, are listed in
[Limitations / Not Yet Supported](#limitations--not-yet-supported).

Any two different clocks are unrelated: asynchronous to each other, with the paths between
them untimed. Data moves between clocks in one of two ways:

- an [async wire](#async-wires-wiret-async), `Wire[T, ASYNC]`, which adds no logic. It
  suits flags and slowly changing values that the reader synchronizes itself.
- a [global FIFO](#clock-crossing-fifos), `Fifo[T]`, for a stream of values that must
  arrive whole and in order. Library hardware such as a shared bus can bring its own
  ([instances on several clocks](#instances-on-several-clocks)).

Reading a value written on another clock in any other way is an elaboration error.

One design using all of it:

```python
from pypeline import *                           # Fifo, ASYNC and global_fifo included

eth_clk = make_clock(125.0, name="eth_rx")       # the clock clk_125p0_eth_rx
ETH_RX_CLK: Input[uint1_t] = eth_clk             # arrives on this pin, named to match the board
ETH_RXD: Input[uint8_t]                          # read only on eth_clk: synchronous to it
ETH_RXDV: Input[uint1_t]

rx: Fifo[uint8_t] = global_fifo(64)              # async here: its ends are on two clocks
link_up: Wire[uint1_t, ASYNC]                    # a flag between clocks, unsynchronized

@MAIN(eth_clk)
def eth_rx():
    seen: Reg[uint1_t]
    rx.wr.stream.data = ETH_RXD                  # the write end
    rx.wr.stream.valid = ETH_RXDV
    link_up = seen
    seen = seen | ETH_RXDV

@MAIN(100.0)                                     # a clock with only a rate: clk_100p0
def app():
    sync: Reg[uint1_t[2]]                        # two ordinary registers synchronize link_up
    up = sync[1]
    sync[1] = sync[0]
    sync[0] = link_up
    rx.rd.ready = up                             # the read end
    if rx.rd.xfer():
        handle_byte(rx.rd.stream.data)           # some hardware function of yours
```

## Clock Domains

How clocks are told apart:

- **The default clock.** A bare `@MAIN` that is not placed on another clock (see
  [Which clock a bare `@MAIN` gets](#which-clock-a-bare-main-gets)) runs on the default
  clock. Its port is `clk_None`, and the tool uses 1000 MHz for it only in its own timing
  measurements. The default clock is a clock of its own: `@MAIN(1000.0)` is a different
  clock, `clk_1000p0`.
- **A clock with only a rate** is named after it: `@MAIN(100.0)` runs on `clk_100p0`.
  Every unnamed clock of one rate is the same clock.
- **A name tells apart two clocks of one rate.** Clocks are identified by rate first and
  then by name. Two clocks of one rate with different names are different clocks, and so
  are two clocks of different rates, whatever their names. Most designs need only rates.

### Declaring a clock: `make_clock`

`make_clock(mhz, name=..., syn_mhz=...)` returns a clock, and `@MAIN(clk)` runs a function
on it:

```python
rx_clk = make_clock(25.0, name="eth_rx")       # the clock clk_25p0_eth_rx
tx_clk = make_clock(25.0, name="eth_tx")       # the same rate, a different clock
dsp_clk = make_clock(125.0, syn_mhz=147.0)     # clk_125p0, with a synthesis-only target

@MAIN(rx_clk)
def eth_rx(): ...

@MAIN(clock=tx_clk)                            # keyword form
def eth_tx(): ...

@MAIN(125.0)                                   # the same clock as dsp_clk: rate 125, no name
def filt(): ...
```

- The name becomes part of the clock's name, and of its port unless a pin is bound to it:
  `clk_25p0_eth_rx`.
- `syn_mhz=` asks for margin above the real rate. Tools that only synthesize aim at
  `syn_mhz`, and tools that place and route aim at `mhz`. In a
  [`--pins`](README.md#full-bitstream-builds---pins) build every tool's timing runs aim at
  `syn_mhz`, which leaves margin for the final run that places the board's pins, and that
  run is checked at `mhz`: on a pin clock, `make_clock(100.0, syn_mhz=110.0)` names the
  board's own clock and asks `AUTO_PIPELINE` and `AUTO_FSM` for 10 % more. Logic without
  them has to meet `syn_mhz` in the timing runs too. A clock has one `syn_mhz`,
  however many `@MAIN`s use it: `filt` above aims at 147 MHz too, and two different
  `syn_mhz` for one clock are an error.
- `@MAIN(100.0)` and `@MAIN(mhz=100.0)` are shorthand for the unnamed clock of that rate.
  Name the clock once: a rate or a clock, not both.
- [`@MAIN`s made in code](#mains-made-in-code-mainfn-name) take `clock=` the same way: `MAIN(fn, clock=clk, name=...)`.
- A name is letters, digits and single underscores between them. Two names of one rate
  that differ only in case are an error, since VHDL would read them as one.
- A clock is an ordinary Python value. It can be imported from another module or built
  from a [build parameter](#build-parameters-param-and--d):
  `make_clock(param("ETH_MHZ", 125.0))`.

### Clock pins and board clocks

A clock arrives on a pin when an `Input[uint1_t]` is bound to it:

```python
eth_clk = make_clock(125.0, name="eth_rx")
ETH_RX_CLK: Input[uint1_t] = eth_clk           # eth_clk's port is the pin ETH_RX_CLK
```

`pll_clk: Input[uint1_t] = make_clock(85.0)` binds the unnamed 85 MHz clock, the one
`@MAIN(85.0)` runs on. A `@MAIN` can also read the pin as an ordinary `uint1_t`, to send the
clock out of another pin (the [pico-ice I2S example](../examples/pypeline/pico_ice/README.md#i2s-audio-to-ethernet)
drives its I2S master clock outputs this way). A clock bound to a pin must be some `@MAIN`'s clock, and a clock has
one pin: two clocks of one rate on two pins need names.

Board modules under [include/pypeline/board](../include/pypeline/board) export their
clocks bound to the board's pin names. A design then names the board's clock instead of
repeating its rate. Importing such a module binds its pin, so some `@MAIN` must run on its
clock:

```python
# include/pypeline/board/arty/clocks.py
from pypeline import *
clk100_rst: Wire[uint1_t] = make_reset()       # driven by a power-on reset @MAIN in this module
clk100 = make_clock(100.0, reset=clk100_rst)
CLK100MHZ: Input[uint1_t] = clk100             # the pin name in the Arty constraints file

# a design for the Arty
import board.arty.clocks as arty_clocks

@MAIN(arty_clocks.clk100, reset_registers="all")
def top(): ...
```

| Module | Clock | Pin | Power-on reset |
|---|---|---|---|
| `board.arty.clocks` | `clk100`, 100 MHz | `CLK100MHZ` | `clk100_rst`, 2 cycles |
| `board.pico_ice.clocks` | `clk12`, 12 MHz | `ICE_35` | `clk12_rst`, 63 cycles: iCE40 block RAM reads zero just after configuration |

Import the module, as above, not the clock by name: native simulation doesn't find the reset
of a clock imported with `from board.arty.clocks import clk100`
([#419](issues_inventory.md#issue-419)).

The [power-on reset](#resets) comes from registers that start at their configuration values,
so it uses no pin. It resets only what asks for it, with `reset_registers="all"` or a
`Reg[T, RESET]`. To add a button, give a `@MAIN` a reset of its own that combines the two:

```python
rst: Wire[uint1_t] = make_reset()

@MAIN(arty_clocks.clk100, reset=None)
def reset_button():
    rst = arty_clocks.clk100_rst | arty_buttons.buttons[0]   # board.arty.buttons

@MAIN(arty_clocks.clk100, reset=rst, reset_registers="all")
def app(): ...
```

Global instances and FIFOs still take the clock's own reset
([Resets and global instances](#resets-and-global-instances)). A clock has one reset, so a
design that imports a board's clock can't give the same rate another
`make_clock(..., reset=)`.

With the board's pin file, [`--pins`](README.md#full-bitstream-builds---pins) builds such a
design into a bitstream.

### Clocks made by logic

A clock can be driven by logic. Bind it to a `Wire[uint1_t]` and write that wire from a
`@MAIN` on another clock:

```python
slow_clk = make_clock(1.0)
slow_clk_wire: Wire[uint1_t] = slow_clk        # the clock net, driven by logic

@MAIN(100.0)
def clk_gen():
    count: Reg[uint8_t]
    toggle: Reg[uint1_t]
    slow_clk_wire = toggle
    if count == 49:
        count = 0
        toggle = ~toggle
    else:
        count += 1

@MAIN(slow_clk)
def slow_logic(): ...
```

Like any two clocks, `slow_clk` and `clk_100p0` are asynchronous, so data between them goes
through an async wire or a global FIFO. Where you can, use a clock enable instead
([an `if` around a call](#clock-enable-via-if-around-a-call)): it keeps one clock and needs
no crossings. A clock made by logic is for when a clock enable is not possible, for example
when the slow clock also drives a pin.

### Which clock a bare `@MAIN` gets

A bare `@MAIN` takes the clock of the functions it shares plain global wires with: every
function that writes or reads any part of the wire. A board port module such as
[`vga_pmod_ja_jb.py`](../include/pypeline/board/arty/vga_pmod_ja_jb.py) runs on the clock of
the `@MAIN` that writes its wires. `@MAIN`s connected by plain wires therefore need one
clock named among them, or none at all.

- Inference follows plain wires, pins and [global instances](#instf--global-instances):
  an instance runs on the clock of the functions that use it, and one
  [used on several](#instances-on-several-clocks) passes on only the clock it runs on. It
  never follows async wires or global FIFOs.
- A pin or wire with a stated clock (`Input[T, clk]`, `Wire[T, clk]`) places the bare
  `@MAIN`s that use it on that clock.
- A bare `@MAIN` that inference does not reach runs on the default clock, `clk_None`. If it
  shares async wires or global FIFOs with functions on other clocks, a warning names those
  clocks, in case it was meant to run on one of them.
- A bare `@MAIN` that plain wires connect to two different clocks is an error that names
  both paths, wire by wire with source lines. Through a global instance, the error names
  the instance.
- The build log says which clock each bare `@MAIN` got, and how: `Clock of bare @MAIN
  'vga_to_pmod8': clk_25p175, from @MAIN 'app' -> wire 'vga_pmod' ...`.

**Helper functions need nothing new.** A function that is not a `@MAIN` runs on its
caller's clock, and a helper called from `@MAIN`s on two clocks becomes two instances, one
on each. A function that writes a global wire has exactly one instance, so it is on exactly
one clock.

### Which clock a global wire is on

Each leaf of a global wire belongs to the clock of the function that drives it. A compound
wire already behaves as one independent wire per scalar leaf, each with its own writer
([Splitting a compound wire](#splitting-a-compound-wire-across-multiple-writer-functions)),
so different leaves of one wire can be written on different clocks. Reading a leaf written
on another clock is allowed only when the wire is an
[async wire](#async-wires-wiret-async). A global FIFO crosses clocks inside its own
hardware, and each of its two ends is used on one clock.

Any other read across clocks stops elaboration, naming both ends:

```
ElaborationError: wire 'status.eth_up' crosses clocks without a crossing.
  driven on clock eth_clk (clk_125p0_eth_rx) by eth() at top.py:41
  read on clock clk_100p0 by csr() at top.py:58
Declare it an async wire, and synchronize it in the reader:
  status: Wire[status_t, ASYNC]
or move the values through a global FIFO:
  status_q: Fifo[status_t] = global_fifo(4)
```

A pin read on two clocks is an error too, unless it says so
([Pins with a stated clock](#pins-with-a-stated-clock)).

A wire can also state the clock its writer must be on. The marker documents the wire, and
the compiler checks it:

```python
eth_status: Wire[status_t, eth_clk]            # written on eth_clk, or an error
eth_debug: Wire[debug_t, eth_clk, VOLATILE]    # with VOLATILE too
```

After the type, a `Wire`, `Input` or `Output` takes at most one of `ASYNC` or a clock, and
`VOLATILE` alone or with a clock. `ASYNC` already behaves as `VOLATILE`, so the two
together are an error. `Inst[f]` and `Fifo[T]` take no markers.

---

### AUTO objects in several clock domains

Each AUTO object is implemented for the clock goals of the `@MAIN`s that use it. A faster
`@MAIN` elsewhere does not change it: an AUTO_FSM under a 50 MHz `@MAIN` is scheduled for
50 MHz even when another `@MAIN` runs at 200 MHz.

To use one function in two clock domains, make one object per domain. No `name=` is
needed, and each object's `.latency` is its own domain's value:

```python
def make_lane(f):
    AP = AUTO_PIPELINE(f)
    fifo = make_fifo(word_t, AP.latency + 4)  # sized for this object's domain
    ...

SLOW = make_lane(work)   # used by the 50 MHz @MAIN
FAST = make_lane(work)   # used by the 100 MHz @MAIN
LANES = [make_lane(work) for _ in range(4)]   # objects from a loop work the same way
```

Objects used at the same clock goal share their hardware. A goal is the clock's rate, or
its `syn_mhz` on a synthesis-only tool and in a `--pins` build.

One object used by `@MAIN`s at different goals keeps a single implementation:

| | One object used at several clock goals |
|---|---|
| `AUTO_PIPELINE` | Each instance is pipelined for its own `@MAIN`'s goal. Reading its `.latency` is an error, since no one value matches; make one object per domain instead |
| `AUTO_FSM` | One schedule, built for the fastest goal, with a note saying so |
| `AUTO_MULTI_CYCLE` | One cycle count, enough for the fastest goal |
| Auto-pipelined RAM | One plan per configuration, meeting every clock |

Native simulation runs one clock, so a testbench simulating hardware built at several goals
sees the objects' values at its own clock's goal.

## Async Wires: `Wire[T, ASYNC]`

An async wire carries its writer's value to readers on other clocks unchanged, with no
added logic. It is declared like a [`VOLATILE`](#volatile-wires) wire, with a marker next to
the type:

```python
from pypeline import *                         # ASYNC included

cam_ready: Wire[uint1_t, ASYNC]                # read on clocks other than its writer's
```

The paths from the writer to readers on other clocks are untimed, like every path between
two clocks.

- Every leaf still has one writer, and
  [the writer's clock](#which-clock-a-global-wire-is-on) is still the leaf's clock. `ASYNC`
  only allows reads on other clocks.
- An `ASYNC` wire that no function reads on another clock gets a warning. There the marker
  does nothing, and its paths stay timed.
- `Output[T, ASYNC]` works the same way for a pin that functions on other clocks also read.

### Synchronizing in the reader

A reader that needs a stable value synchronizes it itself, with ordinary registers on its
own clock:

```python
cam_ready: Wire[uint1_t, ASYNC]

@MAIN(100.0)
def app():
    sync: Reg[uint1_t[2]]
    ready = sync[1]                    # cam_ready, two clk_100p0 cycles later
    sync[1] = sync[0]
    sync[0] = cam_ready
    ...
```

Leaves written on different clocks can share one struct, and the reader synchronizes it
like any other value:

```python
@struct
class status_t(NamedTuple):
    eth_up: uint1_t
    pcie_up: uint1_t

status: Wire[status_t, ASYNC]          # leaves written on two clocks, read on a third

@MAIN(eth_clk)
def eth():
    up: Reg[uint1_t]
    status.eth_up = up                 # this leaf is on eth_clk
    up = phy_link_up()

@MAIN(pcie_clk)
def pcie():
    up: Reg[uint1_t]
    status.pcie_up = up                # this one on pcie_clk
    up = pcie_link_up()

@MAIN(100.0)
def csr():
    s1: Reg[status_t]                  # the reader's two synchronizer registers
    s2: Reg[status_t]
    s = s2
    s2 = s1
    s1 = status
    ...
```

For a vendor synchronizer cell, such as Xilinx's `xpm_cdc_single`, wrap it in a
one-clock [`vhdl()`](#raw-vhdl-passthrough-vhdl) function.

### What an async wire does not guarantee

Nothing makes the bits of one multi-bit value, or leaves written on different clocks,
arrive at a reader in the same cycle:

- A multi-bit value read while it changes can mix bits from two different cycles.
- Logic between the writer's registers and the wire can glitch, and a reader's register
  can capture the glitch.

Flags written straight from a register are safe, as are values that change only while the
reader ignores them. A value that must arrive whole, such as a count, an address or a
message, goes through a [global FIFO](#clock-crossing-fifos). The two flags in
`status` above are independent, so reading them separately is fine.

### Pins with a stated clock

A pin read by functions on one clock is synchronous to that clock. A pin
synchronous to some other clock, or to none, says so:

```python
rmii_clk = make_clock(50.0, name="rmii")
RMII_RXD: Input[uint2_t, rmii_clk]             # synchronous to the RMII clock
BTN: Input[uint4_t, ASYNC]                     # synchronous to no clock
```

`Input[T, clk]` puts the pin on that clock: functions on `clk` read it directly, a read on
any other clock is an error, and a bare `@MAIN` that reads it runs on `clk`.
`Input[T, ASYNC]` is an async wire whose writer is the pin: any clock may read it, and
the reader synchronizes it.

### Async wires in pipelined code

Inside a function with [pipeline stages](#global-wires-in-pipelined-code), an async wire
behaves as `VOLATILE`. Each operation reads it at the stage where that operation runs, and
a write is driven as soon as its value is ready. A value from another clock has no cycle to
line up with, so alignment registers would only add delay.

---

## Clock-Crossing FIFOs

A [global FIFO](#fifot--global-fifos) whose write end is used on one clock and
its read end on another is an async FIFO. The FIFO hardware itself crosses the clocks, and
both ends keep their valid/ready handshakes: a global FIFO is always a valid/ready stream,
on one clock or across two. The declaration and the ends are the same as on one clock:

```python
# eth_clk, ETH_RXD and ETH_RXDV as in the Part IV example
rx: Fifo[uint8_t] = global_async_fifo(64)

@MAIN(eth_clk)
def eth_rx():                                  # the producer uses the write end
    drops: Reg[uint32_t]
    rx.wr.stream.data = ETH_RXD
    rx.wr.stream.valid = ETH_RXDV
    if ETH_RXDV & ~rx.wr.ready:                # full: this byte is lost
        drops += 1

@MAIN(100.0)
def app():                                     # the consumer uses the read end
    rx.rd.ready = 1
    if rx.rd.stream.valid:
        handle_byte(rx.rd.stream.data)
```

### `global_fifo`, `global_sync_fifo` and `global_async_fifo`

The initializer says which clocks the ends may be on:

| Initializer | Ends used on one clock | Ends used on two clocks |
|---|---|---|
| `global_fifo(n)` | a synchronous FIFO | an async FIFO |
| `global_sync_fifo(n)` | a synchronous FIFO | an error: declared to stay on one clock |
| `global_async_fifo(n)` | an error: declared to cross clocks | an async FIFO |
| a single-clock module such as `make_stream_fifo(T, n)` | that module | an error: a single-clock module cannot cross |

`global_sync_fifo` and `global_async_fifo` state what the design expects, so a change that
moves a `@MAIN` to another clock, or two `@MAIN`s onto one, is caught at the declaration.
`global_fifo` is for code that works either way, such as a FIFO between a UART and
whatever clock its user runs on. On one clock, `global_fifo` and `global_sync_fifo` both
build the library FIFO.

Across clocks the compiler builds the FIFO as two `@MAIN`s, `rx_FIFO_wr` on the write clock
and `rx_FIFO_rd` on the read clock, around one two-clock FIFO instance, `rx_FIFO`, at the top
level; those are the names timing reports and the generated VHDL show. A
[whole port](#fifot--global-fifos)'s FIFO is still two `@MAIN`s, `bus_fifo_FIFO_wr` and
`bus_fifo_FIFO_rd`, around a FIFO instance per stream: `bus_fifo_FIFO_req_if`,
`bus_fifo_FIFO_resp_if`. An async FIFO's name may not contain `_READ` or `_WRITE`, and
neither may the names of its streams.

### The async FIFO hardware: `impl=`

An async FIFO is one entity with two clocks, which a Pypeline function, with its one clock,
cannot describe. The FIFO comes from the synthesis tool's flow:

| Synthesis tool | Async FIFO |
|---|---|
| Vivado | Xilinx's `xpm_fifo_async` macro |
| every other tool | the built-in `pipelinec_async_fifo_fwft` |

`impl="builtin"` forces the built-in FIFO on every tool, for example so that a VHDL
simulator without the Xilinx libraries can run it. `impl=param("FIFO_IMPL", None)` makes
the choice a [build parameter](#build-parameters-param-and--d). `global_fifo` and
`global_async_fifo` take `impl=`; `global_sync_fifo` has no async FIFO to choose. With no
synthesis tool selected, the built-in FIFO is built.

### Depth and latency across clocks

`n` is the minimum number of words. It is rounded up to a power of two and raised to the
implementation's minimum: 4 for the built-in async FIFO and 16 for `xpm_fifo_async`. The
built-in FIFO holds one word more in its output register. The
[crossing report](#the-crossing-report) shows the depth each FIFO got.

Crossing adds latency, because the FIFO's pointers pass through two synchronizer registers
on each side. In the built-in async FIFO, a word written appears at the read end on the
third read-clock edge after the write. After a pop, the writer sees room again on the
second write-clock edge.

### Instances on several clocks

A library can write hardware whose [global instance](#instf--global-instances) may be used on
several clocks, such as a bus with a host on each. To its users nothing changes: every
`@MAIN` uses its part of the instance as on one clock, and moving a `@MAIN` to another clock
changes only its `@MAIN(clk)`. The compiler builds the instance in parts, one or more on each
clock, with FIFOs between them:

```
 one clock                       cpu() and entry on cpu_clk, the rest on ui_clk

 cpu() --+                       cpu() --> entry --[FIFO]--+
         +--> merge --> uart()                             +--> merge --> uart()
 log() --+                       log() --------------------+
```

What makes that possible is a `split` on the hardware function, which says what the parts
are:

```python
from pypeline import *                                # SplitInstPart included
from stream import make_stream_interface

def make_merge(T):
    """Two streams into one. Words of in_a_if go first."""
    stream_if_t = make_stream_interface(T)

    @struct
    class merge_t(NamedTuple):
        in_a_if: stream_if_t.fb_t
        in_b_if: stream_if_t.fb_t
        out_if: stream_if_t.fwd_t

    @hw_func
    def merge(
        in_a_if: stream_if_t.fwd_t, in_b_if: stream_if_t.fwd_t, out_if: stream_if_t.fb_t
    ) -> merge_t:
        o: merge_t
        o.out_if.stream = in_a_if.stream if in_a_if.stream.valid else in_b_if.stream
        o.in_a_if.ready = out_if.ready
        o.in_b_if.ready = out_if.ready & ~in_a_if.stream.valid
        return o

    @struct
    class entry_t(NamedTuple):
        in_if: stream_if_t.fb_t
        link_if: stream_if_t.fwd_t

    @hw_func
    def entry(in_if: stream_if_t.fwd_t, link_if: stream_if_t.fb_t) -> entry_t:
        """The part on an input's own clock: here only wires."""
        o: entry_t
        o.link_if.stream = in_if.stream
        o.in_if.ready = link_if.ready
        return o

    def split(far):
        parts = []
        joins = {}
        for (port,), clock in far.items():            # ("in_a_if",): cpu_clk
            link = f"{port}_link"
            parts.append(SplitInstPart(port, entry, clock, {"in_if": port, "link_if": link}))
            joins[port] = link
        return [*parts, SplitInstPart(None, merge, ports=joins)]

    merge.split = split
    merge.clock_port = "out_if"                       # it runs on the clock of its output
    return merge

console: Inst[make_merge(uint8_t)]

@MAIN(cpu_clk)
def cpu():
    console.in_a_if.stream.data = next_char           # the same code on one clock
    console.in_a_if.stream.valid = has_char
```

**The instance's own clock.** One of these says which of its users' clocks it runs on:

- `f.clock_port = "out_if"`: the clock of the `@MAIN` that uses that port. This is the usual
  form, since a library doesn't know a design's clocks.
- `f.clock = ui_clk`: a clock the library was given, for hardware whose ports are all
  used on other clocks.

On one clock neither is needed. A bare `@MAIN` that uses the instance takes its clock, as through
any instance. The compiler reads `clock` and `clock_port` only next to a `split`.

**`split(far)`** is called only when a stream of the instance is used on another clock than its
own. `far` is a dict of those streams: the clock (from `make_clock`) of each, by its path in
the instance's ports, such as `("hosts_if", "cpu_if", "req_if")` or `("lanes_if", 1)`. It returns
a list of `SplitInstPart`s:

| `SplitInstPart(...)` | |
|---|---|
| `name` | The part's `@MAIN` is `<instance>_<name>_INST`. `None`, for one part, is `<instance>_INST` |
| `hardware` | The part: a `@hw_func` with ports of its own |
| `clock=None` | The clock it runs on. `None` is the instance's own |
| `ports={}` | What its ports are joined to, where that isn't the port of the instance with the same name |
| `depths={}` | The words that the FIFO of a link's stream holds at least, `{("cpu_link_if", "resp_if"): 32}`. The default is 16 |

- **`ports`** maps a port of the part, or a path in one, to a port or path of the instance, or
  to a **link**. Any name that is no port of the instance is a link's:
  `{("hosts_if", "a_if"): ("hosts_if", "lanes_if", 1), "dev_if": "cpu_link_if"}`.
- **A link** joins two parts on two clocks. One part gives an
  [interface](#bidirectional-ports-interface) and the other takes the same one, and each of
  its streams, `Feedback[...]` ones too, gets a FIFO, as in a
  [`Fifo[X_if_t]`](#fifot--global-fifos).
- **Every stream and plain value of the instance** is in one part, on the clock it is used
  on. Parts on one clock share no link: make them one part.

**What may cross.** Only valid/ready streams of the instance can be used on another clock
than its own. A plain input or output, such as a count, is used on the instance's clock. Each
stream is used on one clock, and the error for a second one names both users. To
[`Wire[T]`'s rules](#wiret--shared-combinational-signal) nothing is added: each leaf has one
driver, and a far stream's other end is a part on its user's clock.

**Reports.** Each link's streams are rows of the [crossing report](#the-crossing-report),
`console.in_a_if_link: cpu_clk -> ui_clk`. Timing reports call the instance's parts, like
the whole, `global instance console [top.py:52]`. Its resets are under
[Resets and global instances](#resets-and-global-instances).

---

## Building and Simulating Multi-Clock Designs

### Timing constraints

Declared clocks reach the constraints the way `@MAIN` rates do today:

- a `create_clock` for each clock, on its port, its pin or the wire that carries it;
- every pair of different clocks declared asynchronous.

Every path between clocks, through an async wire or inside an async FIFO, is therefore
untimed. `xpm_fifo_async` adds Xilinx's own constraints for its synchronizers. Not every
synthesis tool writes multi-clock constraints yet; see
[Limitations](#limitations--not-yet-supported).

### The crossing report

Every build lists its crossings in `clock_crossings.log`, and in `clock_crossings.json`
for scripts, next to the other [generated reports](README.md#generated-files-and-reports):
one row per async wire leaf and reading clock, and one per stream of a global FIFO or of an
[instance's link](#instances-on-several-clocks), on one clock or two. Clocks are called by their Python names where they have one:

```
crossing        clocks                 kind               hardware          depth  source
link_up         eth_clk -> clk_100p0   ASYNC wire         none                     top.py:12
status.eth_up   eth_clk -> clk_100p0   ASYNC wire         none                     top.py:13
status.pcie_up  pcie_clk -> clk_100p0  ASYNC wire         none                     top.py:13
rx              eth_clk -> clk_100p0   global_async_fifo  built-in async    64     top.py:14
cmds            clk_None               global_sync_fifo   make_stream_fifo  16     top.py:15
```

An `Input[T, ASYNC]` pin's rows read `pin -> clk_100p0`.

### Pipelining and the sweep

- Each `@MAIN` is judged against its own clock. Paths between clocks are
  untimed, so they never reach the sweep.
- A critical path that starts and ends inside a global FIFO, synchronous or asynchronous,
  is reported as that FIFO's, with its source line. The sweep does not blame a `@MAIN` for
  it or add pipeline stages for it, and if it misses its clock's goal the build ends
  `TIMING NOT MET: global FIFO rx [top.py:14] ...`. A path from a FIFO's output into a
  `@MAIN`'s logic still belongs to that `@MAIN`.
- An async wire is `VOLATILE` in pipelined code
  ([Async wires in pipelined code](#async-wires-in-pipelined-code)). A function with
  pipeline stages cannot use both halves of one FIFO end, and a global FIFO is never
  pipelined ([`Fifo[T]`](#fifot--global-fifos)).

### Simulation across clocks

Native simulation runs one clock. A design whose `@MAIN`s name more than one clock, two
rates or two named clocks of one rate, is refused with a message that names the clocks and
their `@MAIN`s. A bare `@MAIN` that reads `context.clock` counts toward this limit
using its inferred clock. Other bare MAINs run on the same simulation clock. The build
reports when it assigns one to the default clock. Single-clock designs with global
FIFOs simulate natively through the library FIFO's
[`@sim_model`](#sim_model--python-simulation-models-for-hardware-functions). Simulating
several clocks, natively or with a generated VHDL testbench, is listed under
[Limitations](#limitations--not-yet-supported).

---

### Part V — Escape hatches

When the normal abstraction isn't enough: `vhdl()` for literal VHDL text,
`@pipeline_latency` for a pipeline you wrote yourself, and `@wires` for a function that
is only bit rewiring.

## Raw VHDL Passthrough: `vhdl()`

For a vendor primitive, something awkward to express in Pypeline, or an existing VHDL
block, `vhdl(text)` replaces a function's whole body with VHDL text, inserted into the
generated entity's architecture.

```python
from pypeline import vhdl, uint64_t

@MAIN
def main(x: uint64_t, y: uint64_t) -> uint64_t:
    vhdl(f"""
        begin
        return_output <= x + y;
    """)
```

> **Required:** `vhdl(...)` must be the **only statement** in the body (a docstring may
> come first). The signature still makes the entity's ports (`x` and `y` are `in` ports,
> the return value the `return_output` `out` port), and the text goes inside the
> generated `architecture arch of <name> is ... end arch;`: write only the optional
> declarations, `begin` and the statements, with no `end`.

In the text, name ports as VHDL sees them: the parameter names, `return_output`, and
`clk`/`CLOCK_ENABLE` if needed. (A parameter name with leading, trailing or double
underscores, or one that is a VHDL reserved word, is renamed, so keep them simple.) The
text can be any Python string computed at elaboration time (an f-string, a helper's
result), but not from hardware values:

```python
def make_adder_vhdl(width):
    return f"""
        begin
        return_output <= std_logic_vector(unsigned(x) + unsigned(y))({width-1} downto 0);
    """

@MAIN
def sized_add(x: uint32_t, y: uint32_t) -> uint32_t:
    vhdl(make_adder_vhdl(32))
```

**No timing information.** The compiler can't see inside the text, so it treats it as an
opaque block with no cycles of latency. Write any registers yourself in the text; if they
form a fixed pipeline, declare it with [`@pipeline_latency(N)`](#fixed-user-pipelines) so
callers line up with it.

**Resets.** `vhdl(text, reset="sync")` lets the text use `RESET`, a `std_logic` that is
1 while a [reset](#resets) is active, synchronous to `clk`:

```python
@hw_func
def held(x: uint8_t) -> uint8_t:
    vhdl("""
signal r : unsigned(7 downto 0) := (others => '0');
begin
process(clk) begin
  if rising_edge(clk) then
    r <= x;
    if RESET = '1' then r <= (others => '0'); end if;
  end if;
end process;
return_output <= r;
""", reset="sync")
```

Under a `@MAIN` with `reset_registers="all"` and a reset, `RESET` is that reset; elsewhere
it is a constant `'0'`. Text without `reset=` keeps its state through a reset (a note
says so), and so does its simulation model; with `reset=`, the model is recreated, or
has its `on_reset()` method called. A `vhdl()` function can't have an argument named
`reset` (VHDL ignores case).

**Simulating raw VHDL needs a model.** Native simulation can't run VHDL text, so calling
a `vhdl()` function there raises `NotImplementedError` unless a
[`@sim_model`](#sim_model--python-simulation-models-for-hardware-functions) is attached:
a Pypeline `@hw_func` with the same behavior, or a Python class.

---

## Fixed User Pipelines

`@pipeline_latency(N)` declares that a function you wrote has a fixed latency of N
clocks. It implies `@hw_func`:

```python
from pypeline import Reg, hw_func, pipeline_latency, sim_call, sim_reset, uint16_t

@pipeline_latency(1)
def delay_one(x: uint16_t) -> uint16_t:
    saved: Reg[uint16_t]
    result: uint16_t = saved
    saved = x
    return result

@hw_func
def aligned_add(x: uint16_t) -> uint16_t:
    return delay_one(x) + x

sim_reset()
assert sim_call(aligned_add, 3) == 0
assert sim_call(aligned_add, 8) == 6
assert sim_call(aligned_add, 17) == 16
```

The register in `delay_one` supplies the clock of latency, and callers' other values are
delayed to line up with it, in hardware and in native simulation (which fills the delay
with zeros at the start). The function itself is never changed, though a larger caller
may still be pipelined around it. It describes a fixed pipeline, not a variable-latency
transaction with a handshake.

N is an integer of at least 0. The declaration is trusted: the compiler neither adds
registers nor checks that the body has N cycles. It works on factory-made functions and
stacks with `@MAIN` in either order. An `AUTO_PIPELINE` inside the function is an error,
and `AUTO_PIPELINE` arguments on the function itself must agree with N.

The body may be a [`vhdl()`](#raw-vhdl-passthrough-vhdl) passthrough whose text has the
registers, as [`make_ram`](#rams-make_ram--make_stream_ram) does; its `@sim_model` must
then produce the same N-cycle delay, since native simulation doesn't add one.

## Just-Wires Synthesis Hint: `@wires`

Some functions only rearrange bits: packing a struct into bytes, splitting an integer
into bits, casting between types of one width. There is no delay to measure in them. A
function with no registers and no operators (only casts, bit slices, concatenation,
constant shifts and constants) is recognized as wires automatically; `@wires` says so
explicitly, so the tool never measures or estimates a delay through it, and elaboration
checks the claim.

```python
from pypeline import wires, struct, uint8_t
from typing import NamedTuple

@struct
class pair_t(NamedTuple):
    a: uint8_t
    b: uint8_t

@wires
def pair_to_bytes(p: pair_t) -> uint8_t[2]:
    return [p.a, p.b]
```

`@wires` implies `@hw_func`, so `sim_call(pair_to_bytes, pair_t(a=1, b=2))` returns
`[1, 2]`, and it stacks with `@MAIN` in either order, for a top-level function that is
only wiring:

```python
@MAIN
@wires
def leds_module(): ...
```

It changes nothing in simulation. Since such a function is never timed, nothing in its
hierarchy may hold a register (`Reg`) or compute anything (arithmetic, comparisons,
`if`/ternary muxes, variable array indexing, inversion). These are fine:

- struct/array rewiring, constant indexing, bit slices, concatenation, constant shifts;
- casts;
- `Wire`/`Input`/`Output` connections and `Feedback` wires;
- other `@wires` functions;
- `sim_print`/`sim_assert`/`sim_finish`. Elaboration also allows logic that only feeds
  them, like the condition of `if done: sim_finish()`. That logic is generated like any
  other, and a synthesis tool may keep it.

Anything else is an `ElaborationError` naming the register or operator and its line. A
`@wires` function written in raw VHDL is trusted as-is, since its text can't be checked,
but calling an *untagged* `vhdl()` function from `@wires` is an error.

**A function that wraps real hardware is not `@wires`**, even if its own body looks like
wiring (a synthesizable testbench `@MAIN` that drives a design with counters, say): leave
it untagged, and it is timed from what it instantiates. Nor does `@wires` mark a
testbench: Python that only runs in native simulation is a
[simulation-only `@MAIN`](#simulation-only-mains).

---

### Part VI — Reference

## Simulation Reference

Beyond the [Simulation](#simulation) basics: testbench functions, console output and
simulation control, start and end-of-run hooks, waveforms, and Python models for
hardware functions.

### `@sim_output` — side effects once per cycle

A `@sim_output` function runs once per simulated cycle, after the cycle's values have
settled. Use it for `print`, plots, file writes and checks.

```python
from pypeline import sim_output

@sim_output
def display_result(data):
    print(f"output: {data}")
```

A `@sim_output` call anywhere in hardware code is **invisible to the hardware compiler**:
it builds no logic. Its body can also read global `Wire[T]`/`Input[T]`/`Output[T]` values
directly by name:

```python
out0: Wire[uint32_t]

@sim_output
def check_out():
    print(int(out0))   # direct read, not passed in as an argument
```

A `@sim_output` body can keep state in `Reg[T]` registers, as a hardware function does,
such as a line buffer or a count:

```python
@sim_output
def log_beat(data: uint32_t):
    beats: Reg[uint32_t]          # this call's own count
    print(f"beat {int(beats)}: {int(data)}")
    beats += 1
```

These registers behave like registers of the function that makes the call:

- each call site has its own, and so does each `@hw_func` instance or loop iteration that
  makes the call;
- they start from their initial values (`= value`), update once per cycle, and hold their
  values in a cycle the call is skipped;
- they reset like the registers of the `@MAIN` that makes the call
  ([Which registers reset](#which-registers-reset-reset_registers));
- they exist only in native simulation and build no hardware.

### `@sim_input` — driving simulation inputs

`@sim_input` is the reverse of `@sim_output`: it runs once at the *start* of each cycle,
to drive `Input[T]` wires. Two forms:

```python
from pypeline import sim_input

in0: Input[uint32_t]

@sim_input
def in_global():
    in0 = python_stuff()          # direct-write form: body drives the wire itself

@sim_input
def in_return() -> uint32_t:
    return python_stuff()          # return-value form: caller assigns the return value

in1: Input[uint32_t]

@MAIN
def tb_inputs():
    in_global()
    in1 = in_return()
```

`@sim_input` calls are also invisible to the hardware compiler. The body runs at most
once per cycle, so a value that changes on each call (a counter, a random sample, a queue
pop) advances exactly once per cycle, and a `sim_print`, `sim_assert` or `sim_finish()` in
it runs once per cycle too.

A return-value call must be the whole right-hand side of an assignment to a module-level
`Wire[T]`/`Input[T]`/`Output[T]` (or a field or element of one, also `module.wire.field`).
Storing it in a local (`x = in_return()`) or using it in an expression
(`in_return() + 1`) is an error: the value only exists in simulation, so the hardware has
nothing to build from it, while an `Input[T]` is a real top-level port.

> ⚠ Every call of one `@sim_input` function in a cycle gets the first call's result. Two
> calls with different arguments both return the first one's value, and a body with
> `Reg[T]` state (which works as in [`@sim_output`](#sim_output--side-effects-once-per-cycle))
> advances only the registers of the call that ran
> ([#355](issues_inventory.md#issue-355)).
> Use a separate function for each value, and call a stateful one from one place, normally
> a simulation-only `@MAIN`.

### Simulation-only `@MAIN`s

A `@MAIN` over `@sim_input` or `@sim_output` is a process of the simulator, not hardware:
a testbench's stimulus or checker, written in plain Python.

```python
@MAIN
@sim_input
def drive():            # once per cycle, when first reached, before the cycle converges
    in0 = next_stimulus()

@MAIN
@sim_output
def check():            # in every cycle's final pass, on the converged wires
    assert int(out0) == expected()
```

The hardware build never sees it, so its body may use any Python, and a testbench
simulated on [built hardware](README.md#simulating-a-testbench-on-built-hardware) needs
nothing built for it. It takes no arguments, returns nothing and names no clock or reset
(a bare `@MAIN`, or `MAIN(fn, name=...)`); put the decorator under `@MAIN`, one kind per
function.

It runs on the clock the design's hardware `@MAIN`s name, and its `Reg[T]` registers
reset as under the default `reset_registers="requested"`: only a `Reg[T, RESET]` resets,
with that clock's primary reset (`make_clock(..., reset=rst)`). Without one, a
`Reg[T, RESET]` there is an error.

Keep stimulus and checks in separate `@MAIN`s: a `@sim_input` body runs before its cycle's
wires settle, so a check there reads stale values. `sim_print`, `sim_assert` and
`sim_finish()` work in either kind of body, and `sim_finish()` anywhere in a body still
lets the cycle run to its end ([`sim_finish`](#sim_assert--sim_finish--simulation-control)).
Only native simulation runs simulation-only `@MAIN`s.

> ⚠ A `Wire[T]` that only simulation-only `@MAIN`s read gets no port, so synthesis removes
> the hardware that computes it, and one that only they drive stops the build. Declare
> such a value `Output[T]` or `Input[T]` to make it a top-level port
> ([#416](issues_inventory.md#issue-416)).

### `sim_print` — printf-style console output

`sim_print(...)` prints once per cycle, after the cycle's values settle. Unlike
`@sim_output`, it is also part of the generated VHDL, as a console `write`, so it prints
in VHDL simulation too.

```python
from pypeline import sim_print

n: Reg[uint8_t]
sim_print(f"n={n} hex={hex(n)}")
```

Pass one f-string (or a plain string); a newline is added, as by `print()`. `{expr}` prints
an integer of any width in decimal, with its sign, or a `char_t[N]` as text. `hex(expr)`
prints the value's bits as zero-padded uppercase hex digits (an `int8_t` of -1 prints
`FF`). Format specs such as `{n:x}` are an error, since VHDL can't match Python's
formatting; write `hex(n)`. A single `char_t` needs `chr(expr)`, since a bare `{ch}` could
mean a number or a character:

```python
from pypeline import char_t, strlen

def print_name(name: char_t[16]):
    sim_print(f"name={name} len={strlen(name)}")
```

A `char_t[N]` prints up to its first NUL, or all `N` characters if there is none, like
C's `%s`.

### `sim_assert` / `sim_finish` — simulation control

Like `sim_print`, these work in native simulation and in the generated VHDL:

```python
from pypeline import sim_assert, sim_finish

n: Reg[uint8_t]
sim_assert(n < 100, f"n grew too large: {n}")   # msg is optional
sim_assert(n != 0)                               # bare condition -> default message

if n >= 3:
    sim_finish()
```

`sim_assert(cond, msg=None)` checks `cond` in every cycle it runs (while its call is
enabled). A failure raises `AssertionError` in native simulation, and stops a VHDL
simulation at the end of the failing cycle. `msg` is formatted like `sim_print`'s
argument, with the failing cycle's values. `sim_finish()` stops the simulation at the end
of the cycle that calls it.

Both simulators run the rest of that cycle first: later statements in the same function
and its callers, and the other `@MAIN`s, so the cycle's prints and checks appear in both
logs. The registers don't update at the end of the cycle. A failing `sim_assert` still
stops native simulation immediately, including on the finishing cycle. GHDL reports the
finish time one femtosecond after the last clock edge (`simulation finished @10001001fs`).

### `@initial` / `@final` — start/end-of-run hooks

`@initial` and `@final` mark plain Python functions that run **once**, at the start and at
the end of a simulation, instead of "first cycle?" flags and "all done?" checks in the
per-cycle testbench functions. They never run in a hardware build (prepare hardware
values such as RAM contents in
[code that runs during design import](#code-that-runs-during-design-import)).

```python
from pypeline import final, initial, sim_finish, sim_output, sim_print

state = {"errors": 0, "checked": 0}      # mutate in place, see below

@initial(sim=True)
def start():
    scoreboard.fill(expected_packets)    # once, before the first clock
    sim_print(f"=== my_tb: {len(expected_packets)} packets ===")

@sim_output
def check_done():
    if state["checked"] == len(expected_packets):
        sim_finish()                     # the per-cycle "when to stop" test stays here

@final(sim=True)
def finish_checks():                     # once, after the last cycle, however it ended
    assert state["errors"] == 0, f"{state['errors']} mismatches"
    assert state["checked"] == len(expected_packets), "simulation ended early"
    sim_print("my_tb: all packets PASSED")
```

Bare `@initial` and `@final` mean the same as the `sim=True` forms (`syn=True` is an
error; to act after a build, check `pypelinec`'s exit status in the calling script).

- **`@initial`** runs once, after the design is loaded and reset, before the first cycle,
  with every simulator (native, or just before cocotb + GHDL, Verilator or CXXRTL starts).
- **`@final`** runs once after the last cycle, **however the simulation ended**:
  `sim_finish()`, `--run N` reaching N, or an error (a failed assert, the `--run all`
  safety cap). The original error is still the one reported, so `@final` is the place for
  "did the run actually finish?": a run cut short fails there instead of exiting 0 with
  its end-of-run checks never reached. With an external simulator it runs after the
  simulator exits.

A design may have any number of hooks, run in no particular order. Rules:

- A hook is plain Python, never hardware: it can open files or use numpy, takes no
  arguments, and calling one from hardware code is an error, as is calling `sim_finish()`
  in one.
- With an external simulator, hooks run in the `pypelinec` process, outside the
  simulation, so they can't read the design's registers or wires; check those with
  `sim_assert`.
- Share state with `@sim_input`/`@sim_output` functions through an object mutated in place
  (a dict, a list, a scoreboard), not by rebinding a module-level name: those functions
  see a separate copy of the module's globals.

### `sim_print(..., debug=True)` — tagged prints

`sim_print(s, debug=True)` prints like `sim_print(s)`, prefixed with a
`[SIM DEBUG PRINT: <path>:<line>]` tag naming the call site, which most terminals and
editors make clickable. `debug` must be a literal `True` or `False`:

```python
from pypeline import sim_print, hex

n: Reg[uint8_t]
sim_print(f"n={n} hex={hex(n)}", debug=True)
# prints: [SIM DEBUG PRINT: /home/me/proj/my_design.py:42]: n=3 hex=03
```

Tagged prints are the probes the
[native-vs-VHDL cycle diff tool](README.md#pypeline_sim_debugpy--native-vs-vhdl-cycle-diff-tool)
compares between native and VHDL simulation. Use `from pypeline import hex`, not Python's
builtin, so both print the same text. The likeliest place for the two to differ is a
raw `vhdl()` function with a hand-written
[`@sim_model`](#sim_model--python-simulation-models-for-hardware-functions), since nothing
checks that the two agree: add tagged prints along the suspect path, at the two ends of a
call first and then inward, and the first cycle where the runs disagree points at the
responsible boundary.

### Waveforms

`pypelinec ... --sim --wave run.vcd` records the simulation's waveform
([Waveforms](README.md#waveforms) in Tools & CLI has the options and what each simulator
records). `sim_wave` adds any value as a signal of a native simulation's waveform. Write
it as a statement: it records the cycle's settled value once per cycle, and builds no
hardware.

```python
from pypeline import sim_wave

@MAIN(100.0)
def counter():
    state: Reg[state_t]
    count: Reg[uint8_t]
    sim_wave("state", state)         # top/counter/state: the member's name
    sim_wave(count)                  # top/counter/count: named after its source
    sim_wave("/phase", "warmup")     # top/phase: a str, at the top scope
    sim_wave("dbg.next", count + 1)  # top/counter/dbg/next: "." and "/" make scopes
```

- A name is under the scope of the `@MAIN` being run, unless it starts with `/`. With one
  argument, the signal is named after the argument's source text.
- The value is a Pypeline value, a `bool`, a non-negative `int`, a `str`, or a list of
  these. A signal keeps the type of its first value.
- Inside a pipelined pure `@MAIN` or an `AUTO_PIPELINE` core it raises an error, since
  native simulation computes those values at the wrong cycle; show the pipeline's outputs
  from stateful code instead.
- Without `--wave` it does nothing.

`axis_wave(prefix, axis_if)` (from `axi.axis`) shows an AXI-Stream interface value as the
flat port signals `<prefix>_tdata`, `<prefix>_tkeep` (lane 0 in the low bits),
`<prefix>_tlast`, `<prefix>_tvalid` and `<prefix>_tready`:

```python
import axis_ports  # declares axis_in_if: Wire[axis_if_t]

@sim_output
def port_waves():
    axis_wave("/s_axis", axis_ports.axis_in_if)  # top/s_axis_tdata, ...
```

`hs_wave(prefix, ...)` records just `<prefix>_valid` and `<prefix>_ready` from any valid/ready
form (`Wire[stream_if_t]`, `Fifo[T]` `.wr`/`.rd`, split `stream_t` + `uint1_t`, paired ports
`o.X_if, X_if` / `o, X_if`, or 1-bit `(valid, ready)`). Like `sim_wave`, elaboration deletes
it (`@sim_output` semantics) so it emits no hardware:

```python
hs_wave("/req", w_req_if)         # top/req_valid, top/req_ready
hs_wave("stage0", s, next_ready)  # top/<MAIN>/stage0_valid, top/<MAIN>/stage0_ready
```

### `@sim_model` — Python simulation models for hardware functions

`sim_model(target)` attaches a Python model to a `@hw_func` or `@MAIN`: native simulation
runs the model instead of the function's body, and the hardware is unaffected. This is
how [raw VHDL functions](#raw-vhdl-passthrough-vhdl) simulate, and it can also replace a
slow bit-accurate function with a fast model. A target has one model, of either form:

**Form 1 — a synthesizable `@hw_func` delegate** with the same signature:

```python
from pypeline import hw_func, sim_model, vhdl, Reg, uint32_t

@hw_func
def accum(din: uint32_t) -> uint32_t:   # the hardware: raw VHDL
    vhdl(ACCUM_VHDL_TEXT)

@sim_model(accum)
@hw_func
def accum_model(din: uint32_t) -> uint32_t:
    total: Reg[uint32_t]
    total = total + din
    return total
```

**Form 2 — a Python class:** `__init__` sets up any state (numpy arrays, deques, files),
and `__call__` takes the target's arguments and returns its output:

```python
import numpy as np

@sim_model(accum)
class AccumModel:
    def __init__(self):
        self.samples = np.array([], dtype=np.uint64)
    def __call__(self, din):
        self.samples = np.append(self.samples, int(din))
        return int(self.samples.sum())
```

Each call site gets its own instance, like `Reg[T]` state, so two call sites of `accum`
accumulate separately; `sim_reset()` starts them afresh. Outputs are cast to the target's
return type.

State behaves like a register: each call works on a copy of the state from the last
clock edge, and the changed copy is kept at the next edge. So a call can safely run
several times in one cycle while the design's wires settle, and its state still advances
once per cycle; keep `__call__` free of side effects for the same reason. For large state,
`@sim_model(accum, copy_state=False)` skips the copy and changes the instance in place,
which is correct only when the model's inputs are final the first time it runs in a
cycle (as in single-function `sim_call()` use).

---

## DSP: Filters & Signal Conditioning

The DSP library (`make_fir`, `make_fir_decim`/`make_fir_interp`, `make_magnitude`,
`make_dc_block`, `make_moving_avg`, `make_cordic_atan2`/`make_cordic_rotate`,
`make_lut_nco`, `make_log2_db`, and their testbench helpers) has moved to
[`include/pypeline/dsp/pypeline_dsp_guide.md`](../include/pypeline/dsp/pypeline_dsp_guide.md),
next to the library source it documents. See that file for the full reference.

---

## RISC-V CPU

The single-cycle RV32I core runs import-built C firmware and upstream ISA tests.
The core factory takes a memory map of control, status and FIFO handshake
devices, whose signals the core then takes and returns. The same map supplies
the devices' C declarations in the exported firmware project.
The example top enables machine-mode exceptions and CSRs by default
(`-D WITH_TRAPS=0` turns them off). The core factory and firmware API take
`with_traps=True` to enable them.
[Library guide](../include/pypeline/riscv/pypeline_riscv_guide.md),
[simulation and synthesis commands](../examples/pypeline/riscv/README.md).

## Source Naming Rules

Python names used for locals, parameters, functions, struct fields, global `Wire`s,
and instances are converted to legal VHDL basic identifiers. Leading/trailing
underscores are normalized, repeated underscores collapse, and reserved words gain a
suffix. VHDL identifiers are case-insensitive, so choose source names that remain
distinct after conversion. Pypeline rejects function parameters that would share a
VHDL port name. Not yet rejected ([known issue #456](issues_inventory.md#issue-456)):
two fields of one struct (a `MemoryMap`'s device names included), or two global `Wire`s,
that differ only in case, whose VHDL does not analyze; and two locals, fields or global
`Wire`s that are equal once converted (`x` and `x_`), which become one signal with only
an "auto-mangled" warning, so the hardware no longer matches native simulation. A
keyword argument uses the exact Python name from the function declaration, including
when Pypeline renames the port.

`Input[T]` and `Output[T]` are different: their bare source names become top-level
ports exactly, without a module prefix or silent normalization, so they must already be
legal, globally unique VHDL identifiers. Imported `Wire[T]` names are module-prefixed;
import aliases do not change that prefix. Enum member names are also emitted verbatim,
so a member must not be a VHDL reserved word. It must also differ, ignoring case, from
every parameter of a function that uses it, and from `return_output`
([known issue #358](issues_inventory.md#issue-358)).
Struct field names are normalized.

These source rules are the stable contract. Generated entity/type names and timing
suffixes are implementation artifacts; use the lookup files described under
[Generated files and reports](README.md#generated-files-and-reports) instead of parsing
their spelling.

## Limitations / Not Yet Supported

Known limitations, unsupported features and known bugs, by category. A status that names
a failure, such as *Invalid VHDL* or *Wrong in native simulation*, is a known bug, and its
notes give the workaround. The last column links to a GitHub issue, its inventory entry,
a feature discussion, or a reproducer.

| Category | Feature | Status | Notes | Tracked in |
|---|---|---|---|---|
| Language | **Multiple/early `return` statements** | Not supported | A function may have at most one `return`, and it must be the function's final top-level statement; assign to a variable inside `if`/`else` branches and return it once at the end (see [Control flow](#your-first-hardware-function)) | [#343](https://github.com/JulianKemmerer/PipelineC/discussions/343) |
| Language | **`break` or `continue` inside a loop** | Not supported | Restructure the loop body (e.g. an early-exit flag checked each iteration) instead | [#343](https://github.com/JulianKemmerer/PipelineC/discussions/343) |
| Language | **Hardware signals as loop conditions** | Not supported | `for`/`while` loop bounds must be compile-time Python integers (fully unrollable) | [#344](https://github.com/JulianKemmerer/PipelineC/discussions/344) |
| Language | **More than 65,536 `while` iterations** | Not supported | The elaborator stops at the safety limit rather than hanging on a non-terminating loop | — |
| Language | **Starred unpack targets** | Not supported | Nested unpacking is supported for compile-time values; hardware-valued unpacking must be flat and use a literal tuple/list RHS | [#345](https://github.com/JulianKemmerer/PipelineC/discussions/345) |
| Language | **Iterating a `set`/`frozenset` in a `for` loop** | Not supported | Its order can change from run to run; iterate `sorted(...)` of it. Other iterables are fine | — |
| Language | **Bit index from a hardware signal (`x[i]`)** | Not supported | Bit positions must be compile-time constants. A hardware index currently crashes the elaborator with `ValueError: substring not found` instead of a clear error. Split the value into bits first, `bits: uint1_t[32] = uint_to_array_le(x, 1)`, then index `bits[i]` (see [Built-in bit helpers](#built-in-bit-helpers)) | [#362](https://github.com/JulianKemmerer/PipelineC/issues/362), [#323](https://github.com/JulianKemmerer/PipelineC/discussions/323) |
| Language | **Other `match` patterns** | Build error | Native simulation executes Python patterns. Hardware accepts value patterns, `\|` alternatives, `_` and guards (see [Control flow](#match--ifelif-chain)). | — |
| Language | **A local first assigned inside a runtime `if` or `match`** | Build error, or wrong hardware for constants | A name assigned in the arms of either statement, or introduced by an unannotated ternary, is unknown after it (`Unknown name`), even when every arm assigns it. When the arms assign constants, it silently holds the last arm's constant. A local bound to a plain constant before the statement (`k = 0`) silently holds a constant whatever the arms assign. Native simulation follows the condition. Declare the local with its type before the statement (`k: uint8_t = 0`) (see [Control flow](#if--else--hardware-mux)) | [#411](https://github.com/JulianKemmerer/PipelineC/issues/411) |
| Language | **Casting to an `@enum` or an array type** | Not supported | Scalar int/uint and `char_t` casting, and compound (struct/`@interface`-half) casting via `@cast`/`register_cast`, are supported (see [Casting](#casting)). An array destination is rejected with a clear error. Any `state_t(...)` call inside a hardware function currently crashes with an internal `TypeError`; use the members (`state_t.RUN`) directly | [#362](https://github.com/JulianKemmerer/PipelineC/issues/362) |
| Language | **Assigning or returning an array of a different length, or a plain integer, to an array or struct** | Invalid VHDL | A `uint2_t[4]` value assigned to a `uint2_t[16]` local, or returned from a function declared `-> uint2_t[16]`, is accepted. Native simulation passes the 4-element value through, and GHDL rejects the generated VHDL. Keep array lengths equal. A plain integer written to an array or struct (`x = 0`, `s.pair = 0`, `return 0`) is accepted too: the build stops while writing VHDL (`Cant support this assignment in vhdl?`), and native simulation raises a `TypeError` or `AttributeError`. For a zero, read a local declared without a value, which starts at zero | [#359](https://github.com/JulianKemmerer/PipelineC/issues/359) |
| Language | **Arrays of `@enum` (`some_enum_t[N]`)** | Not supported | The subscript is `IntEnum` member lookup and raises `KeyError`. Wrap the enum in a `@struct` and make an array of that | [#362](https://github.com/JulianKemmerer/PipelineC/issues/362) |
| Language | **`@enum` member names that are VHDL reserved words or port names** | Invalid VHDL | Member names are written into the VHDL unchanged (unlike locals and struct fields, which are renamed), so a member called `ON`, `OPEN`, `OUT`, `BUS`, `RELEASE`, `REGISTER`, `RANGE`, `NEXT`, `REM` or `SIGNAL` produces invalid VHDL. VHDL also ignores case, so in a function with a parameter `read_data` (or the implicit `return_output`), a member `READ_DATA` is hidden by the port. Rename the member or the parameter. Native simulation can't see this; a GHDL simulation or a synthesis run of the design can | [#358](issues_inventory.md#issue-358) |
| Language | **An `@enum` field of a struct that Python computes** | Invalid VHDL | With `JOB = job_t(arg=5, mode=mode_t.SLOW)` at module level, in a list, or returned by a plain Python function, reading the struct or its `mode` in a hardware function builds VHDL that GHDL rejects. Native simulation is right. Call the constructor in the hardware function, or declare the field as an unsigned integer, which takes the members and compares with them | [#491](issues_inventory.md#issue-491) |
| Language | **Underscores in string literals** | Invalid VHDL | The literal is cut at the first `_` and loses its closing quote. The build and native simulation succeed; GHDL and synthesis tools reject the file. Use a string without `_`, or initialize the `char_t[N]` data numerically | [#356](https://github.com/JulianKemmerer/PipelineC/issues/356) |
| Language | **An initializer on a `Reg[T]` whose element type is `char_t`** | Not supported | Rejected with a clear error; a zero-initialized char register works (see [Char arrays](#char-arrays-strings)) | [#357](https://github.com/JulianKemmerer/PipelineC/issues/357) |
| Language | **A `char_t` field in a struct register's initial value** | Wrong hardware, or invalid VHDL | In `config: Reg[config_t] = config_t(offset=9)`, a `char_t` or `char_t[N]` field left out, or given `""`, starts at 48 (`'0'`) in hardware and at 0 in native simulation, with no error. GHDL rejects the VHDL of a field given text. Declare the field as `uint8_t[N]`, which also takes a string, or leave the initial value out | [#492](issues_inventory.md#issue-492) |
| Language | **A string literal inside a struct constructor or a list of rows** | Build error | `rec = record_t(name="ab")` or `grid = ["ab", "cd"]`, also as an annotated initializer or in a `return`, stops elaboration with `Unsupported constant value`; native simulation runs it. The constructor works as a call argument. Declare the value, then assign the literal to each field or row (see [Char arrays](#char-arrays-strings)) | [#362](issues_inventory.md#issue-362) |
| Language | **`sim_print` of a whole multidimensional `char_t` array** | Invalid VHDL | `{grid}` for a `char_t[2][4]` builds, and native simulation prints the list of rows, but GHDL rejects the generated print. Interpolate one row at a time, `{grid[0]}` | [Reproducer](../src/tests/pypeline_tests/inst/sim_print_char_array_grid_design.py) |
| Language | **A struct or `@interface` field default other than 0** | Not supported | `gain: uint8_t = 5` is an error where the struct is declared, since hardware gives a field left out of the constructor 0. Pass the value where the struct is built, for example in a function that returns it | — |
| Language | **Float literals as hardware values** | Not supported | Use `float_t.as_const(value)` at elaboration time | [#345](https://github.com/JulianKemmerer/PipelineC/discussions/345) |
| Language | **Global wires through `from module import ...`** | Not supported | `from module import *` and `from module import name` work for functions, types and constants. A `Wire[T]` has no Python value to import, so use `import module` and `module.w` (see [Calling functions across files](#calling-functions-across-files)) | — |
| Language | **Initializers on `Wire[T]` / `Input[T]` / `Output[T]`** | Not allowed | Assign inside `@MAIN` instead | — |
| Language | **`INTRF_ASSIGN` called by another name** | Error | `pypeline.INTRF_ASSIGN(...)`, or a call through `from pypeline import INTRF_ASSIGN as join_if`, stops native simulation. Between global wires, `pypeline.INTRF_ASSIGN(...)` also stops the build. Use `from pypeline import INTRF_ASSIGN` and call it by that name | [#481](issues_inventory.md#issue-481) |
| Language | **A computed set of separate input ports (`**ins`)** | Not supported | A factory can't compute the names of its function's arguments. `def f(**ins: ins_t)` stops elaboration, and native simulation runs it without converting the values. Vary the types instead: one struct argument for named inputs, `f(ins_t(cpu=n, gpu=10))`, one array argument for numbered ones, or a mix, as with the fields of the returned struct | [#479](issues_inventory.md#issue-479) |
| Language | **Control flow inside an interface function** | Rejected | `if`/`match`/`for`/`while`/`with` and conditional expressions in an interface-function body raise an `InterfaceFuncError`; route conditional steering through an explicit handshake mux/demux module instead (see [`@interface`](#bidirectional-ports-interface)). Interfaces are also point-to-point: fan-out of a single interface, dangling outputs and input-to-output bypass are rejected — fan out through a module with an [array port](#array-ports-fan-out) instead. Array *input* ports are not supported. Compile-time `for`/`while` unrolling in ordinary `@hw_func`s is unaffected | — |
| Language | **A struct method that reads `context.clock`, used on two clocks** | Build error, or the wrong clock's values | Called from the `@MAIN`s, or from a top-level hardware function even on one clock, it stops the build. Called from another method or from a function a factory made, it builds, and every clock gets the hardware made for the first one. Read `context.clock` in a free function that takes the struct as an argument | [#475](issues_inventory.md#issue-475) |
| Language | **A name that the top design file and an imported module both bind** | Wrong hardware, or build error | With `OFFSET = 100` in the design and `OFFSET = 3` in the module, some of the module's functions are built with the design's value, or call the design's function of that name, without a message: a function or `@MAIN` a factory made, a struct method, and a function that reads `context`. Native simulation uses the module's. Give the design's name another spelling | [#441](issues_inventory.md#issue-441) |
| Source model | **Multiple clock domains** | Supported | `@MAIN`s on several clocks, named clocks from `make_clock`, clock pins, async wires and global FIFOs across clocks; see [Part IV](#part-iv--multiple-clock-domains). Every pair of different clocks is asynchronous. The rows below list what is not built yet | [#342](https://github.com/JulianKemmerer/PipelineC/discussions/342) |
| Source model | **Related clocks** | Not supported | Clocks from one source with an integer ratio, whose paths between them would be timed. Until then every pair of different clocks is asynchronous, with untimed paths | [#342](https://github.com/JulianKemmerer/PipelineC/discussions/342) |
| Source model | **Crossings between related clocks** | Not supported | Free-flowing integer-ratio crossings like PipelineC's `volatile` crossings. Use an async wire or a global FIFO | [#342](https://github.com/JulianKemmerer/PipelineC/discussions/342) |
| Source model | **Resets** | Supported | Synchronous, active-high resets from a pin or a `Wire`, per clock and per `@MAIN`, with per-register markers; see [Resets](#resets). The rows below list what is not built yet | — |
| Source model | **Asynchronous or active-low resets** | Not supported | `make_reset(kind="async")` and `make_reset(active="low")` raise `NotImplementedError`. Synchronize an asynchronous source with two registers and drive a reset `Wire`; invert an active-low one there | [#426](issues_inventory.md#issue-426) |
| Source model | **Resetting a global FIFO between clocks** | Not supported | An async `Fifo[T]` is not reset, and a `reset_registers="all"` `@MAIN` at either end of one is an error. Reset the ends with `Reg[T, RESET]` under `"requested"` | — |
| Source model | **Another reset for a global instance** | Not supported | `Inst[f]` and a same-clock `Fifo[T]` always take their clock's primary reset | — |
| Source model | **A reset for the default clock** | Not supported | Bare `@MAIN`s on the default clock (no clock named or inferred) have no `make_clock` to carry a primary reset, so global instances and FIFOs there do not reset | Name the clock: `make_clock(rate, reset=rst)` |
| Source model | **A reset value other than the initial value** | Not supported | A register resets to its initializer, which is also its power-up value; there is no separate `reset_to=`, and a struct or array register resets whole | — |
| Source model | **Reset scopes and inferred reset pins** | Not supported | No `with` blocks of reset settings and no implied `reset_<clock>` ports: declare each reset with `make_reset()` | — |
| Source model | **Synchronizers made for resets** | Not supported | The compiler inserts no reset synchronizer and does not check one; write the two registers yourself (see [Resets and clocks](#resets-and-clocks)) | — |
| Source model | **Resets in simulation side effects and `sim_call`** | Not supported | `sim_print`, `sim_assert` and `@sim_output` run during a reset; `sim_call` runs with every reset inactive and has no reset procedure | — |
| Source model | **Reset driving in other HDL simulators** | Not supported | Only native simulation and the generated cocotb testbench drive the cycle-0 reset pulse; the Verilator, CXXRTL, ModelSim and EDAPlay flows leave a reset pin to the user | — |
| Source model | **ASIC checks beyond explicit initializers** | Not supported | On an ASIC target only registers with an explicit `= value` must reset. Registers without one, compiler-made initial values (an `AUTO_FSM`'s one-hot state gets a warning), raw VHDL signal initializers, RAM contents and builds with no target are not checked | — |
| Source model | **Synchronizer crossings** | Not supported | Bit, pulse, Gray-code and handshake synchronizers as kinds of crossing. Use an async wire with registers in the reader, or a global FIFO | [#342](https://github.com/JulianKemmerer/PipelineC/discussions/342) |
| Source model | **Synchronizer register markers** | Not supported | Registers cannot be tagged for vendor synchronizer attributes such as `ASYNC_REG`. Wrap a vendor cell such as `xpm_cdc_single` in a [`vhdl()`](#raw-vhdl-passthrough-vhdl) function | — |
| Source model | **Crossings written in Pypeline** | Not supported | A crossing cannot be written as a sender function on one clock plus a receiver on another; crossings are async wires, global FIFOs and the FIFOs of [instances on several clocks](#instances-on-several-clocks) | — |
| Source model | **Constraints on individual crossings** | Not supported | No `set_max_delay -datapath_only` or `set_bus_skew` on crossing paths; paths between clocks are untimed | — |
| Source model | **Multi-clock constraints on every synthesis tool** | Not supported | Gowin, Efinity, PyRTL and DEVICE_MODELS stop on designs with more than one clock | — |
| Source model | **Arrays of interface ports on a global instance** | Not supported | `Inst[f]` rejects an argument or return field that is an array of interface port halves, such as a fan-out port. Wrap `f` in a `@hw_func` with one port per element, or declare the wires and a wiring `@MAIN` | — |
| Source model | **Other wrappers as a global instance's hardware** | Not supported | `Inst[f]` takes a `@hw_func` or an `AUTO_PIPELINE(f)` tag. For `AUTO_FSM(f)` or `MULTI_CYCLE[...]`, call it in a `@hw_func` and make that the instance | — |
| Source model | **One AUTO object implemented separately per clock domain** | Not supported | One AUTO object used by `@MAIN`s at different clock goals keeps a single implementation ([AUTO objects in several clock domains](#auto-objects-in-several-clock-domains)); so do identical auto-pipelined RAM configurations. Make one object per domain: a separate constructor or factory call each | — |
| Source model | **A global instance on a stated clock** | Not supported | An instance runs on the clock of the functions that use it ([`Inst[f]`](#instf--global-instances)). Hardware with a `split` can state its clock ([Instances on several clocks](#instances-on-several-clocks)) | — |
| Source model | **Global FIFOs and instances made by library code** | Not supported | A `Fifo[T]` or `Inst[f]` is a module-level declaration, so a factory cannot create one | — |
| Source model | **Global FIFO chains with skid buffers** | Not supported | No `chain(skid, global_fifo(64), skid)` initializer; put a skid buffer inside the producer or consumer function | — |
| Source model | **Global FIFO sizes in Python** | Not supported | No `rx.depth`, `rx.capacity_beats` or crossing latencies (`rx.write_to_valid`, `rx.pop_to_ready`) on a global FIFO for sizing credits and timeouts; the crossing report lists each FIFO's depth | — |
| Source model | **Connecting two wires through a FIFO** | Not supported | No `CONNECT(a, b, global_fifo(64))` between two stream wires; declare a `Fifo[T]` | — |
| Source model | **RAMs, ROMs and stream RAMs** | Supported | [`make_ram` / `make_stream_ram`](#rams-make_ram--make_stream_ram) provide the portable source shapes; vendor-specific memory IP still needs `vhdl()` | — |
| Source model | **Multi-cycle paths with a synthesis tool other than Vivado** | Not supported | Constraints for `MULTI_CYCLE[...]`, `AUTO_MULTI_CYCLE` and `make_stream_multi_cycle` are written only for Vivado. Other tools stop with "Multi cycle paths have only been tested with Vivado!" | [#346](https://github.com/JulianKemmerer/PipelineC/discussions/346) |
| Source model | **`AUTO_PIPELINE(...).latency` before implementation** | Usually reads `0` | `latency=N` reads N immediately; an active automatic implementation bootstraps `start_latency=S` at S. The selected value becomes visible when source is re-elaborated with the implemented plan | — |
| Source model | **Enum members, and structs not written in full, under `AUTO_FSM` or `AUTO_COMB_*_OPT`** | Build error | A function given to `AUTO_FSM`, `AUTO_COMB_AREA_OPT` or `AUTO_COMB_DELAY_OPT` can't use an enum member, or a struct or array local that some path doesn't write in full: the build stops with `cannot be regenerated as a literal yet`. Native simulation runs it. Start the local with every field (`r: point_t = point_t(x=0, y=0)`), and write a member as an integer (`r.op == int(op_t.MUL)`) | [#493](issues_inventory.md#issue-493) |
| Simulation | **Simulation of `vhdl()`** | Needs a model | `vhdl()`-based functions raise `NotImplementedError` in simulation unless a [`@sim_model`](#sim_model--python-simulation-models-for-hardware-functions) is attached (as `make_fifo`, `make_ram` and `make_stream_ram` do, covering `make_stream_fifo`/`make_stream_auto_pipeline` too) | — |
| Simulation | **Two calls to one stateful function on the same source line** | Wrong in native simulation | Native simulation tells call sites apart by source line, so `acc(a) + acc(b)` shares one register there but has two in hardware. Put each call on its own line (see [`sim_call`](#sim_call--single-function-simulation)) | [#353](https://github.com/JulianKemmerer/PipelineC/issues/353) |
| Simulation | **A module imported only with `from module import name`** | Wrong in native simulation | Native simulation doesn't find the module's resets, global wires and global instances: an instance never runs, and a reset or an unwritten wire stops the run with an error. The hardware is right. Import the module itself (`import clocks`, `@MAIN(clocks.clk)`) | [#419](issues_inventory.md#issue-419) |
| Simulation | **A function that uses a module-level name bound below it** | Wrong in native simulation | A function with a `Reg` (so most `@MAIN`s), a `Feedback`, a typed local, a `for` loop, an element or bit store, a global wire or a method's store into `self` sees its module's names as they were at its definition. A function or constant bound below it raises `NameError`, and one bound again below it silently keeps its first value. The hardware uses the final names. Define functions and constants above the functions that use them, and bind each name once | [#477](issues_inventory.md#issue-477) |
| Simulation | **More than one clock** | Not supported | Native simulation and generated cocotb testbenches run one clock. Native simulation refuses a design whose `@MAIN`s name more than one clock, two rates or two named clocks of one rate, naming the clocks and the `@MAIN`s on each; bare `@MAIN`s name no clock and do not count (see [Simulation across clocks](#simulation-across-clocks)). Build with `--comb --no_synth` and drive `top` from a VHDL testbench of your own | [#354](https://github.com/JulianKemmerer/PipelineC/issues/354), [#342](https://github.com/JulianKemmerer/PipelineC/discussions/342) |
| Simulation | **`@sim_input` called with different arguments, or a stateful one from several places, in one cycle** | Wrong in native simulation | The once-per-cycle cache ignores arguments and call sites, so every call in a cycle returns the first call's value, and only that call advances its `Reg[T]` state. Use one function per value, and call a stateful one from one place | [#355](https://github.com/JulianKemmerer/PipelineC/issues/355) |
| Simulation | **A `@sim_input` result stored in a local, or used inside an expression** | Rejected | `x = stim()` and `stim() + 1` raise a clear error in native sim (at import) and in elaboration. Declare a module-level `Input[T]` and assign the call to it as its own statement (`in0 = stim()`); it becomes a real top-level port (see [`@sim_input`](#sim_input--driving-simulation-inputs)) | — |
| Simulation | **`sim_print`/`sim_assert` in a function whose result is unused, or in two calls with the same inputs** | Wrong in VHDL simulation | The generated VHDL leaves out a call whose result nothing reads, with its prints and checks, and keeps one of two calls with the same inputs, so a failing check there can pass in GHDL. Use the result (printing it is enough) and give each call its own inputs | [#410](https://github.com/JulianKemmerer/PipelineC/issues/410) |
| Simulation | **A check of an `AUTO_PIPELINE`'s output before it has filled** | Wrong in VHDL simulation | The generated VHDL gives a pipeline's stage registers no initial value, so GHDL reads the output as undefined for the first `latency` cycles and a `sim_assert` on it fails there, while native simulation and an FPGA start the registers at 0. Count those cycles in a `Reg` and put the check inside that `if` | [#487](issues_inventory.md#issue-487) |
| Simulation | **`sim_wave` / `hs_wave` signals in HDL simulation** | Not supported | `sim_wave`, `hs_wave`, and the stream perf probes record in native simulation only. Elaboration deletes them, so GHDL's `--wave` dump has the generated VHDL's own signals instead | — |
| Simulation | **Records and arrays in GHDL's VCD and FST** | Not supported by GHDL | GHDL's VCD and FST writers skip records and arrays of vectors, which hold most Pypeline data. Write `--wave FILE.ghw`, GHDL's own format, which keeps every VHDL type, or record the native simulation | — |
| Simulation | **`@initial`/`@final` under `sim_call`** | Not run | Hooks run in clocked simulation runs (`pypelinec --sim`, `pypeline_sim.py`) only. A plain Python script that drives `sim_call` itself has no run start/end for the tools to hook — call its setup/teardown code directly | — |

Native simulation can't catch problems that appear only in the generated VHDL, such as
a reserved enum member, an underscore in a string literal or an array-length mismatch.
Give each reusable block a small `@MAIN` wrapper with `Input[T]`/`Output[T]` ports, and
check it at least once with a VHDL simulation or a synthesis run
([Simulation](README.md#simulation)).
