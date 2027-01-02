# Pypeline HDL

[Pypeline](pypeline_guide.md) is the Python front end for [PypelineC](../README.md).

We are happy to help, reach out: [PipelineC Discord](https://discord.gg/Aupm3DDrK2), [Mastodon](http://fosstodon.org/@pipelinec), [BlueSky](https://bsky.app/profile/pipelinec.bsky.social), [Discussions](https://github.com/JulianKemmerer/PipelineC/discussions) :)

Show me what you got. Be inspired by some awesome PypelineC projects others have done, see the [showcase](showcase.md).

## Table of Contents

1. [Quick Start](#quick-start): Install, Simulate, Generate VHDL
2. [Overview](#overview): Semantics, Ports and Clocks, HLS-like Features
3. [What the Tool Does](#what-the-tool-does): Elaboration, Timing Feedback, HLS-like Iterations, Reports
4. [Getting Started on a Dev Board](#getting-started-on-a-dev-board): Board Files, Clocks, Wrapper HDL, Example Projects
5. [Tools & CLI](#tools--cli): Commands, Design Parameters, Simulation, Synthesis Backends, Output Files
6. [Set up your tools](#set-up-your-tools): Synthesis and Simulation Tool Installs, Environment Variables

## Quick Start

Pypeline needs Python 3.10 or newer. Native simulation and VHDL generation use only
Python's standard library. On Linux, clone the repo and put `pypelinec` on your `PATH`:

```
git clone https://github.com/JulianKemmerer/PipelineC.git
cd PipelineC/
export PATH=$PATH:$(pwd)/src
```

Now you can run native Python-based simulation and generate VHDL.
EDA tools for timing feedback and bitstreams are installed separately, see
[Set up your tools](#set-up-your-tools) (or use the [Nix](#nix) package for one possible open source flow).

Try the [blinking an LED](../examples/pypeline/blink.py) demo. It should work right away with no toolchain setup at all:

```
pypelinec examples/pypeline/blink.py --sim --comb --run 3
```

Example console output:

```
Clock:  0
counter=0 led=0

Clock:  1
counter=1 led=0

Clock:  2
counter=2 led=0
```

That's `blink.py`:

```python
from pypeline import *

# 'Called'/'Executing' every 40ns (25MHz)
@MAIN(25.0)
def blink() -> uint1_t:
    # Count to 25000000 iterations * 40ns each = 1 sec
    counter: Reg[uint32_t] = 0

    # LED on/off state
    led: Reg[uint1_t] = 0

    sim_print(f"counter={counter} led={led}")

    # If reached 1 second
    if counter == (25000000 - 1):
        led = ~led  # Toggle led
        counter = 0  # Reset counter
    else:
        counter = counter + 1  # one 40ns increment

    return led
```

Generate the design's real VHDL without running any synthesis tool:

```
pypelinec examples/pypeline/blink.py --comb --no_synth
```

Example console output (the product is the VHDL files listed in `vhdl_files.txt`):

```
Output directory: ./pipelinec_output_blink.py_304105
...
...
...
Output VHDL files: ./pipelinec_output_blink.py_304105/vhdl_files.txt
```

The generated top-level VHDL entity (`top.vhd`) has one input clock (named from the
`@MAIN(25.0)` frequency) and one output port (from `blink`'s `-> uint1_t` return value):

```vhdl
entity top is
port(
  -- All clocks
  clk_25p0 : in std_logic;

  -- IO for each main func
  blink_return_output : out unsigned(0 downto 0)
);
end top;
```

### Next Steps

* [Overview](#overview): how Pypeline HDL translates to hardware.
* The [Pypeline language guide](pypeline_guide.md) walks through a full worked example
  ([VGA test pattern](../examples/pypeline/vga_test_pattern.py)) and then covers every
  language feature in its own section.
* [What the Tool Does](#what-the-tool-does): from Python source to VHDL, timing reports,
  and automatic HLS-like functionality.
* [Getting Started on a Dev Board](#getting-started-on-a-dev-board): from your board's
  own blinking LED example to Pypeline running on hardware.
* [Tools & CLI](#tools--cli) and [Set up your tools](#set-up-your-tools): commands,
  simulators, synthesis backends, and installing them.
* The [examples/pypeline](../examples/pypeline) directory has more example code, among
  it a [RISC-V project you can copy](../examples/pypeline/riscv/README.md#copy-and-run) that runs C
  firmware and upstream ISA tests on single-cycle, FSM or staged cores, with named
  multi-cycle configurations, a UART console and optional machine-mode traps and CSRs. Devices keep their hardware,
  pins and programs in their own directories.
* Coming from the C front end? See [`docs/pipelinec_to_pypeline.md`](pipelinec_to_pypeline.md)
  for a pattern-by-pattern translation reference.

## Overview

Consider the following generic register + combinatorial logic, compared across Pypeline,
VHDL, and Verilog:

<table>
<tr>
<th>Pypeline</th>
<th>VHDL</th>
<th>Verilog</th>
</tr>
<tr>
<td valign="top">

```python
# Combinatorial logic with a storage register
def some_func_name(input: some_type_t) -> some_type_t:
    the_reg: Reg[some_type_t]

    # ... Do work with 'input', 'the_reg'
    # ... and other variables, functions, etc ...
    the_reg = work(the_reg, input)

    return the_reg
```

</td>
<td valign="top">

```vhdl
-- Combinatorial logic with a storage register
signal the_reg : some_type_t;
signal the_wire : some_type_t;
process(input_wire, the_reg) is -- inputs sync to clk
  variable input_variable: some_type_t;
  variable the_reg_variable : some_type_t;
begin
  input_variable := input_wire;
  the_reg_variable := the_reg;

  -- ... Do work with 'input_variable', 'the_reg_variable'
  -- and other variables, functions, etc and it kinda looks like C ...
  the_reg_variable := work(input_variable, the_reg_variable);

  the_wire <= the_reg_variable;
end process;
the_reg <= the_wire when rising_edge(clk);
output_wire <= the_wire;
```

</td>
<td valign="top">

```sv
// Combinatorial logic with a storage register
some_type_t the_reg;
some_type_t the_wire;
always@(input_wire, the_reg) begin // inputs sync to clk
  some_type_t input_variable;
  some_type_t the_reg_variable;

  input_variable = input_wire;
  the_reg_variable = the_reg;

  // ... Do work with 'input_variable', 'the_reg_variable'
  // and other variables, functions, etc and it kinda looks like C ...
  the_reg_variable = work(input_variable, the_reg_variable);

  the_wire <= the_reg_variable;
end
always_ff@(posedge clk) begin
  the_reg <= the_wire;
end
assign output_wire = the_wire;
```

</td>
</tr>
</table>

<img alt="schematic of generic hdl" src="https://github.com/user-attachments/assets/e68811e2-591f-462d-88e7-22723233f33b" />

### Direct RTL semantics

The shorter Pypeline example above describes the same hardware without an event-driven
process model. A typed function is a hardware module: arguments are input ports, its
return value is an output port, and ordinary local variables are combinational wires.
A local annotated with [`Reg[T]`](pypeline_guide.md#registers-regt) is explicit stored
state. Pypeline assumes rising-edge operation, one clock per function, so there are
no sensitivity lists, blocking/nonblocking assignment choices, or separate templates for
combinational and registered logic.

The [Python-versus-hardware execution
model](pypeline_guide.md#python-vs-hardware-execution) defines how each construct maps to
hardware: an `if` on a hardware value becomes a MUX, a `match` becomes the same MUX chain
as `if`/`elif`, compile-time loops are unrolled,
register writes commit on a clock edge, and every call site creates a distinct module instance.
Functions marked [`@MAIN`](pypeline_guide.md#top-level-entry-points) become single-instance
top-level modules whose typed arguments and return value define FPGA ports.

### Top-level ports and clocks

The generated top-level module's ports all come from the source:

| Source | Top-level VHDL port |
|---|---|
| any `@MAIN(25.0)` | clock input `clk_25p0`, one per distinct clock |
| `@MAIN(rx_clk)` with `rx_clk = make_clock(25.0, name="eth_rx")` | clock input `clk_25p0_eth_rx` |
| `pll_clk: Input[uint1_t] = make_clock(25.0)` | clock input `pll_clk`, replacing the clock's own name |
| `my_input: Input[uint1_t]`, `my_output: Output[uint1_t]` | `my_input`, `my_output`, named exactly |
| argument `x` of `@MAIN` `my_main` (its function's name, or its `name=`) | input `my_main_x` |
| return value of `@MAIN` `my_main` | output `my_main_return_output` |

A `uint1_t` port is a VHDL `unsigned(0 downto 0)`, and struct ports use the record types
in `c_structs_pkg`. Global [`Input[T]`/`Output[T]`](pypeline_guide.md#inputt--outputt--top-level-fpga-ports)
signals are the easiest way to give a design ports whose names match a board's pin
constraints, and [`make_clock`](pypeline_guide.md#naming-a-clock-with-make_clock) gives a
clock port a fixed name, as in the
[pico-ice example](#pico-ice-example). The board modules in
[include/pypeline/board](../include/pypeline/board) declare ports like these for supported
boards; [board/arty/clocks.py](../include/pypeline/board/arty/clocks.py) binds the Arty's
100 MHz clock to `CLK100MHZ`. A board top can use a
[module-level `if`](pypeline_guide.md#choosing-board-pins) to declare its
selected board's pins. Designs on more than one clock are described in the guide's
[Part IV — Multiple clock domains](pypeline_guide.md#part-iv--multiple-clock-domains).
In native simulation, drive `Input[T]` ports from
[`@sim_input`](pypeline_guide.md#sim_input--driving-simulation-inputs) functions, as
[fsm.py](../examples/pypeline/fsm.py) does.

### Hierarchy and interconnect by composition

“Invocation is instantiation”: [calling a hardware
function](pypeline_guide.md#calling-functions) creates and connects a module instance.
Functions can call functions to any depth, using typed values and structs instead of
repeating component declarations and one signal assignment per port. Multiple outputs
are grouped in [struct types](pypeline_guide.md#struct-types), while
[`Wire[T]`, `Input[T]`, and `Output[T]` global
signals](pypeline_guide.md#global-signals) connect logic that is not naturally expressed
as feed-forward function calls.

An `@struct` can define methods that receive the struct as `self`; calls instantiate
hardware functions, and methods that write the receiver update its state in the calling
design.

Real buses often carry signals in both directions. Pypeline's
[`@interface`](pypeline_guide.md#bidirectional-ports-interface) associates forward fields
such as payload and valid with reverse fields such as ready or credit, preserving their
direction as the two halves of one typed port. For straight-line composition,
[interface functions](pypeline_guide.md#interface-functions-write-feedforward-get-the-reverse-wired)
let the source describe the forward dataflow while Pypeline generates the reverse-path
wiring.

### Parameterized, reusable hardware

A Pypeline design file is also a regular Python module. Module-level code executes at
elaboration time, so ordinary Python can compute constants, inspect types, build lookup
tables, and create specialized hardware. [Factory
functions](pypeline_guide.md#parametric-hardware-with-factory-functions) parameterize
functions and compound types by widths, element types, counts, or configuration values;
each specialized hardware function receives its own correctly typed VHDL entity.
Unrolled loops can select [hardware functions](pypeline_guide.md#functions-call-functions)
and [struct fields](pypeline_guide.md#struct-types) using elaboration-time values.
Libraries can also define [custom operators](pypeline_guide.md#custom-operators), allowing
a reusable type to carry an implementation rather than forcing every design to
reconstruct it from low-level wires.

### Automatic implementation with visible hardware

Pure, feedback-free functions describe dataflow that Pypeline can transform into a
hardware pipeline: combinational stages separated by inserted registers.

```python
# Simple example of math pipeline
from floating_point import float32_t

def main(x1: float32_t, x2: float32_t, y1: float32_t, y2: float32_t) -> float32_t:
    x_sum: float32_t = x1 + x2
    y_sum: float32_t = y1 + y2
    return x_sum + y_sum
```
The above example instantiates 3 floating point adders. Two in parallel, and a third
for the return. The function behaves as a continuously active dataflow graph, accepting
new inputs as the pipeline permits rather than running like a software subroutine.

The [automatic implementation
features](pypeline_guide.md#automatic-hls-like-implementation) can insert pipeline stages
to meet a clock target or select a multi-cycle implementation. Experimental transforms
can optimize combinational area or delay and explore resource-shared FSM implementations.
The chosen latency remains visible to the design so handshakes and surrounding storage
can adapt to the result. This keeps cycles and interfaces explicit while moving
repetitive implementation search into the compiler.

### Conventional output and incremental adoption

Pypeline resolves factories, parameterized types, and interface composition during its
own elaboration, rather than requiring every downstream EDA tool to implement equivalent
advanced HDL features. It then emits human-readable VHDL, keeping generated designs
inside established FPGA synthesis and HDL simulation flows. Its native Python simulator
supports fast iteration, while [cocotb with GHDL](pypeline_guide.md#simulation) can check
the actual generated VHDL. Existing blocks and vendor primitives can be integrated with the
[raw VHDL passthrough](pypeline_guide.md#raw-vhdl-passthrough-vhdl), so adopting Pypeline
does not require rewriting every block at once.

See the [examples](../examples/pypeline), the complete [language
guide](pypeline_guide.md), and the guide's [Limitations / Not Yet
Supported](pypeline_guide.md#limitations--not-yet-supported) section.

## What the Tool Does

![PypelineC tool flow: Python or C sources become a logic graph, which is written as VHDL directly or auto-pipelined using timing measured by synthesis tools, then simulated or built into a bitstream](images/flow.svg)

A command like `pypelinec DESIGN.py` turns a Python design file into VHDL. When a synthesis tool is
available, it also measures the design's timing with that tool, and makes automatic HLS-like design changes until timing is met. The diagram shows every
path through the tool. The steps below follow one build; each links to the design
document that explains how that part works.

### Runs the design file as Python

The design file is imported like any Python module, so its module-level code runs
first: constants, factory calls, `@struct`/`@enum` types, `PART()`, board module
imports. Then each `@MAIN` function, and every function it calls, becomes hardware: an
`if` becomes a multiplexer, loops unroll, every call site is its own instance, and
operators on library types like `float32_t` become instances of the library's
implementations (see
[Python vs Hardware Execution](pypeline_guide.md#python-vs-hardware-execution)). Source
the elaborator can't turn into hardware stops the build here, before any VHDL is written.
How: [PY_TO_LOGIC_DESIGN.md](PY_TO_LOGIC_DESIGN.md); the logic graph it builds, shared
with the C front end: [LOGIC_DESIGN.md](LOGIC_DESIGN.md).

### Writes VHDL

Every hardware function becomes a human-readable VHDL-2008 entity. The top-level entity
(`top`, or `--top NAME`) instantiates every `@MAIN` and has the design's
[clock and IO ports](#top-level-ports-and-clocks); packages hold the struct, enum and
global wire types. `vhdl_files.txt` lists the files, alongside tool-specific helpers like
Vivado's `read_vhdl.tcl` (see [Generated files and reports](#generated-files-and-reports)).
With `--no_synth` (or `--comb --no_synth`) the build stops here and writes the top-level
VHDL and `vhdl_files.txt`, whether or not a synthesis tool for the part is installed.
The design is as written, plus the registers of any fixed `latency=`: no timing sweep
runs. How: [VHDL_DESIGN.md](VHDL_DESIGN.md#artifact-layers).

### Measures timing with a synthesis tool

The synthesis tool comes from `PART()`/`SYN_TOOL()` in the source or `--part`/
`--syn_tool` (see [Synthesis backends and target selection](#synthesis-backends-and-target-selection)).
With none selected, PyRTL's software delay model stands in. `pypelinec` runs the tool on
required primitives and combinational pipeline frontiers to learn their delays,
then on the whole design, and reads the achieved frequency of each clock and the
slowest path from its timing report. Delays of built-in and library operations are cached per part and tool under
`cache/delay/`, so most builds reuse earlier measurements instead of running the tool.
`--comb` stops after one whole-design timing check, ex. for
[counter.py](../examples/pypeline/counter.py) on the pico-ice's iCE40
(`--comb --part ICE40UP5K-SG48 --syn_tool open_tools`):

```
Clock clk_25p0$SB_IO_IN_$glb_clk FMAX: 68.290 MHz (14.643 ns)
```

How: [SYN_DESIGN.md](SYN_DESIGN.md).

### Automatically adjusts implementations (HLS-like)

When a design asks for it, `pypelinec` searches for an implementation that meets each
`@MAIN` clock goal without changing what the logic computes. Each candidate is
synthesized and its timing checked, so the search takes several iterations of the
measurements above:

| Feature | What is searched | Where it applies |
|---|---|---|
| [`AUTO_PIPELINE`](pypeline_guide.md#auto_pipeline) | How many pipeline registers, and where | A `@MAIN` that is a pure function, and calls tagged `AUTO_PIPELINE` |
| [`AUTO_MULTI_CYCLE`](pypeline_guide.md#auto_multi_cycle) | How many clock cycles a multi-cycle path may take (Vivado only) | Paths tagged `AUTO_MULTI_CYCLE`, ex. inside `make_stream_auto_multi_cycle` |
| [`AUTO_FSM`](pypeline_guide.md#auto_fsm-experimental) (experimental) | An area-oriented state machine schedule with shared combinational or pipelined units and automatic rescheduling | Calls tagged `AUTO_FSM` |
| [`AUTO_PIPELINE_RAM`](pypeline_guide.md#auto_pipeline_ram) | RAM register and bank structure (Vivado / ECP5 open tools) | Automatically pipelined RAMs |

Untagged logic with [`Reg[T]` state](pypeline_guide.md#registers-regt) is never changed,
so it has to meet timing as written.
[`AUTO_COMB_AREA_OPT` / `AUTO_COMB_DELAY_OPT`](pypeline_guide.md#auto_comb_area_opt--auto_comb_delay_opt-experimental)
(experimental) also search, over equivalent combinational rewrites ranked by measured
operation delays and areas, but they add no cycles and need no timing iterations.

Chosen pipeline latencies and cycle counts are visible to the design through `.latency`.
The source is elaborated again with the chosen values and synthesized once more to
confirm them, so FIFOs, counters and handshakes sized from `.latency` match the hardware.

**Pipelining.** For example, `pypelinec examples/pypeline/pipeline.py` pipelines a floating point adder
to meet 90 MHz. With no part selected it uses the PyRTL model. Iteration 4 tries fewer
registers, misses timing, and the 26-register result from iteration 3 is kept:

```
[sweep] iter=1 main=my_pipeline goal=90.00MHz got=53.51MHz (18.69ns) cuts=7 ...
[sweep] iter=2 main=my_pipeline goal=90.00MHz got=53.51MHz (18.69ns) cuts=8 ...
[sweep] iter=3 main=my_pipeline goal=90.00MHz got=94.08MHz (10.63ns) cuts=26 ... action=met
[sweep] iter=4 main=my_pipeline goal=90.00MHz got=77.91MHz (12.83ns) cuts=16 ...
[sweep] my_pipeline: met timing, 26 slice(s) built (27 pipeline stages), cuts=26, locked=0 inst(s), iterations=4
```

**Multi-cycle paths** are chosen the same way. For a slow function behind
`make_stream_auto_multi_cycle` with a 100 MHz goal, the build measures its path (say
56.5 ns, too slow for one 10 ns cycle), raises the cycle count to 6, elaborates the design
again with 6 cycles, and confirms the result with one more synthesis run.

**When a goal can't be met.** The build fails and prints the troublesome path. The
counter has nothing to pipeline (its logic sits between registers and output ports), so
with `@MAIN(400.0)` on the iCE40 it ends with:

```
[sweep] WARNING: counter fails timing (68.29 MHz vs 400.00 MHz goal) and auto-pipelining cannot help it (no sliceable logic and no AUTO_PIPELINE regions in this main) - restructure the design or lower the clock goal.
START:  counter_debug[0]$SB_IO_OUT =>
 ~ 14.643432420559378 ns of logic+routing ~
END: => counter_return_output_SB_DFF_Q_D
...
================== TIMING NOT MET ================================
ERROR: TIMING NOT MET: counter achieved 68.29 MHz vs 400.00 MHz goal (nothing_auto_pipelinable)
```

`sweep_history.json` records every iteration (and `auto_pipeline_ram_history.json` every
RAM plan tried). See [Automatic pipelining](#automatic-pipelining) and
[Automatic implementation and sweeps](#automatic-implementation-and-sweeps). How:
[SWEEP_DESIGN.md](SWEEP_DESIGN.md), [AUTO_PIPELINE_DESIGN.md](AUTO_PIPELINE_DESIGN.md),
[AUTO_MULTI_CYCLE_DESIGN.md](AUTO_MULTI_CYCLE_DESIGN.md),
[AUTO_FSM_DESIGN.md](AUTO_FSM_DESIGN.md).

### Simulates

`--sim` simulates. With `--comb`, the design with no temporal changes or optimizations is simulated. Otherwise the final, possibly automatically adjusted, design is simulated after the build. The native Python simulator runs the source itself,
while `--cocotb --ghdl`, `--verilator` and others simulate the generated VHDL (see
[Simulation](#simulation)). How:
[SIM_DESIGN.md](SIM_DESIGN.md), [pypeline_sim_DESIGN.md](pypeline_sim_DESIGN.md).

### Produces Bitstreams

Supply a `--pins` pin-constraint file used for the final implementation (see [Full bitstream builds](#full-bitstream-builds---pins)).

## Getting Started on a Dev Board

This section takes a design from simulation onto an FPGA development board. Two boards
are used as examples, and the same steps apply to most others:

* [pico-ice](https://pico-ice.tinyvision.ai/): a Lattice iCE40 FPGA, built with open
  source tools. Example: [examples/pypeline/pico_ice](../examples/pypeline/pico_ice).
* [Arty A7](https://digilent.com/reference/programmable-logic/arty-a7/start): a Xilinx
  Artix-7 FPGA, built with the open source OpenXC7 tools or with Vivado. Example:
  [examples/pypeline/arty](../examples/pypeline/arty).

### Video

[![PipelineC overview video](https://img.youtube.com/vi/wWdvuAQXeS0/0.jpg)](https://www.youtube.com/watch?v=wWdvuAQXeS0)

The video walks through this flow with the PipelineC C front end. The board, tool and
timing steps are the same for Pypeline.

### Recommended Approach

A design that runs on one clock from a pin of the board builds into a bitstream with one
`pypelinec` command, given the board's pin file ([`--pins`](#full-bitstream-builds---pins)),
with no HDL of your own. For the two example boards:

```
pypelinec ./examples/pypeline/pico_ice/top.py --comb --syn_tool open_tools --pins ./examples/pypeline/pico_ice/ice40.pcf
pypelinec ./examples/pypeline/arty/top.py --comb --syn_tool open_tools --pins ./examples/pypeline/arty/arty.xdc
```

Such a design takes its clock and power-on reset from the board's
[clock module](pypeline_guide.md#clock-pins-and-board-clocks), and names its ports as the
pin file does. The first command writes `<out_dir>/top/top.bin`, which `dfu-util` loads
(see the [pico-ice README](../examples/pypeline/pico_ice/README.md#build-and-program)). The
second writes `top.bit`, which `openFPGALoader` loads (see the
[Arty README](../examples/pypeline/arty/README.md#build-and-program)).

A design that needs a PLL, several clocks, vendor IP or tristate pins puts the generated
`top` in HDL of your own, a wrapper, next to those. The rest of this section is about
that flow.

![Pypeline generated top.vhd, with @MAIN functions at different clock rates, instantiated inside your top level wrapper HDL next to a PLL, tri-state buffers, and DDR, SERDES and IP blocks, on an FPGA on your dev board](images/dev_board.svg)

The recommended way of getting started is to:

1. Begin with the Verilog or VHDL "blink an LED" example that comes with your development
   board.
   * You likely will not need to instantiate a PLL and can use a clock source provided by
     your board.
2. Once that entire flow is confirmed working and your LED blinks in hardware, swap out the
   hand-written HDL for Pypeline generated code.
   * Pypeline generates a single top-level module. Try
     `pypelinec examples/pypeline/blink.py --comb --no_synth` using
     [blink.py](../examples/pypeline/blink.py) (see [Quick Start](#quick-start)).
   * The top-level module is named `top` by default; change it with `--top`. Its ports
     come from the design, see [Top-level ports and clocks](#top-level-ports-and-clocks).

The sections below detail these steps for the pico-ice and Arty boards.

### Before You Buy

You may be able to find old FPGA dev boards on eBay and such. Be aware that some FPGAs
require paid licenses to use their tools, and that licenses can expire. Also be aware
that old FPGAs may no longer have current versions of the required tooling. You might
need to search for an archived version of the tool and run some old OS in a VM: not
recommended. Instead, double check that the FPGA you want to buy has a current version of
tooling that you can download and use on your modern OS.

* Lattice FPGAs: [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) open
  source tools (iCE40 and ECP5), or Lattice tools
* Xilinx FPGAs: the Vivado tool, or for some 7 Series parts the open source
  [OpenXC7 flow](#synthesis-tools)

Pypeline's native simulator and its VHDL generation need no FPGA tools at all, so you
can start writing and simulating designs before choosing a board.

Your FPGA dev board should come with a pinout listing what each FPGA pin is connected to
on the board. A nice to have is the actual board schematic itself, but the pinout list is
a must.

* Lattice FPGAs: `.pcf` (iCE40) or `.lpf` (ECP5) files with pin locations
* Xilinx FPGAs: `.xdc` files with pin locations

Finally, your dev board should come with some kind of "from the factory" HDL (Verilog or
VHDL) demo you can build and upload to the board. Typically this is simply blinking an
LED.

### Download Tools

Download the tools needed:

* Lattice FPGAs: [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build), or
  [Lattice](https://www.latticesemi.com/en/Products/DesignSoftwareAndIP) tools
* Xilinx FPGAs: [Vivado](https://www.xilinx.com/support/download.html) download, or for
  some 7 Series parts [OpenXC7](#synthesis-tools)

Then see [Set up your tools](#set-up-your-tools) for telling Pypeline about your install
setup.

### Gather Dev Board Files

Working with an FPGA requires HDL to describe the hardware, and pin constraints to say how
the design maps onto the FPGA on your board. Finally, you will want to be familiar with
the flow for going from HDL+constraints to the final bitstream you upload to the board.

#### pico-ice Files

The [pico-ice](https://pico-ice.tinyvision.ai/) board has a Lattice iCE40 FPGA. The
[ice_makefile_blinky](https://github.com/tinyvision-ai-inc/pico-ice-sdk/tree/main/examples/ice_makefile_blinky)
example is a perfect starting point. It provides the FPGA pinout file
[ice40.pcf](https://github.com/tinyvision-ai-inc/pico-ice-sdk/blob/main/examples/ice_makefile_blinky/ice40.pcf)
and example
[Verilog](https://github.com/tinyvision-ai-inc/pico-ice-sdk/blob/main/examples/ice_makefile_blinky/top.sv)
for blinking an LED.

Building the HDL into a bitstream is simple using the provided
[Makefile](https://github.com/tinyvision-ai-inc/pico-ice-sdk/blob/main/examples/ice_makefile_blinky/Makefile)
based flow described in the
[README](https://github.com/tinyvision-ai-inc/pico-ice-sdk/blob/main/examples/ice_makefile_blinky/README.md).
Critically, simply have the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build)
installed and set the `OSS_CAD_SUITE` environment variable. The output of the build is a
bitstream file you can upload to the FPGA.

#### Arty Files

The [Digilent Arty](https://digilent.com/reference/programmable-logic/arty-a7/start)
boards have Xilinx 7 Series FPGAs. Digilent's [GitHub](https://github.com/digilent)
provides many HDL tutorials and examples, and the required pin constraint `.xdc` files,
ex. [Arty_Master.xdc](https://github.com/Digilent/Arty-A7-100-GPIO/blob/master/src/constraints/Arty_Master.xdc),
or [digilent-xdc](https://github.com/Digilent/digilent-xdc) for all their boards.

For instructions on how to put HDL and constraints into a Vivado project you can build,
the [Digilent Vivado tutorial](https://digilent.com/reference/programmable-logic/guides/getting-started-with-vivado)
is recommended.

### Everything Not-Pypeline

It is recommended to get your dev board's build flow working completely separate from
Pypeline before starting. Getting familiar with seeing Verilog or VHDL will hopefully be
similar to how you occasionally need to write assembly for your microcontroller. Getting
this working proves that the whole flow works: tools, power supply, power cable,
programming cable, etc.

Pay attention to how the HDL source files and pin IO constraints are handled in the
example projects you find:

* For the [pico-ice](https://pico-ice.tinyvision.ai/) make flow: HDL (`.sv`) is processed
  by [yosys](https://github.com/YosysHQ/yosys) for synthesis, and the pin constraints
  (`.pcf`) are used by [nextpnr](https://github.com/YosysHQ/nextpnr) for place and route.
* For the Arty flow with Vivado: HDL (`.vhd`) and constraint (`.xdc`) files are added to
  the project before running synthesis or place and route.

#### Power and Programming

Both the pico-ice and Arty boards can be powered and programmed with a single USB cable.

* The pico-ice build flow's `make prog_pico` uses `dfu-util` to upload the
  `gateware.bin` bitstream to the FPGA.
* Vivado's `Generate Bitstream` button and
  [Hardware Manager](https://digilent.com/reference/programmable-logic/guides/vivado-hardware-manager)
  produce the final `.bit` bitstream file and upload it to the FPGA.

#### Clocks and PLL Generated Clocks

Almost all dev boards provide at least one on-board, always running clock for your FPGA
to use.

* On the pico-ice board this is the default 12 MHz clock on pin 35 (`ICE_35`), provided
  by the Raspberry Pi RP2040 as noted in the pin IO `.pcf` file.
* On Arty boards there is typically a 100 MHz `CLK100MHZ` clock defined in the
  constraints `.xdc` file.

If other clock rates are needed then a PLL must be configured and instantiated:

* The [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) provides the `icepll`
  tool for producing configured iCE40 PLL blocks. [This](https://z80.ro/post/using_pll/)
  write-up was helpful in getting started.
  * You must also inform the place and route tool [nextpnr](https://github.com/YosysHQ/nextpnr)
    of this new
    [clock rate constraint](https://github.com/YosysHQ/nextpnr/blob/master/docs/constraints.md).
* In Vivado one mechanism for clock configuration is the
  [Clocking Wizard IP](https://www.xilinx.com/products/intellectual-property/clocking_wizard.html).
  Another is instantiating a PLL/MMCM primitive directly in HDL, as the Arty example's
  [board.vhd](../examples/pypeline/arty/board.vhd) does.

In both cases, the on-board always running clock is the input to the PLL. The PLL is
instantiated in the same area of VHDL or Verilog as your original blinking demo. The
output clock(s) from the PLL can be used once the PLL's "locked" signal is asserted.
Typically "not locked" is used as a reset condition, holding the design in reset until
the PLL is stable. In Pypeline, synchronize `locked` into the PLL's output clock with two
registers in a `@MAIN`, drive a reset `Wire` with its inverse, and make that the clock's
reset ([Resets](pypeline_guide.md#resets)), as the
[pico-ice RISC-V board design](../examples/pypeline/pico_ice/riscv/riscv_top.py) and the
[Arty PLL example](../examples/pypeline/arty/pll_top.py) do. A design on the board's own clock
needs no PLL: the [board clock modules](pypeline_guide.md#clock-pins-and-board-clocks)
bring that clock with a power-on reset.

#### Synthesis and place-and-route reports

Synthesis converts HDL into a netlist of FPGA elements, and place and route finds
positions for those elements and connects them. The timing `pypelinec` reads comes from
the same reports you will see when building a bitstream for a board, so it pays to be
familiar with them.

##### Resources

Synthesis tells you how your HDL compiled down into FPGA resources. The
[pico-ice blinky](../examples/pypeline/pico_ice/top.py) uses a handful of lookup tables
(LUTs), carry logic and flip-flops (FFs):

* [yosys](https://github.com/YosysHQ/yosys)'s `stat` command prints a resource summary
  like so:

```
   Number of cells:                136
     $scopeinfo                     11
     SB_CARRY                       34
     SB_DFFE                         6
     SB_DFFESR                       1
     SB_DFFSR                       32
     SB_LUT4                        52
```

* [nextpnr](https://github.com/YosysHQ/nextpnr) prints something similar:

```
Info: Device utilisation:
Info:              ICESTORM_LC:      56/   5280     1%
Info:             ICESTORM_RAM:       0/     30     0%
Info:                    SB_IO:       4/     96     4%
Info:                    SB_GB:       2/      8    25%
Info:             ICESTORM_PLL:       0/      1     0%
...
```

* Vivado can be asked to `report_utilization`, which writes full reports, ex. the
  [Arty example](../examples/pypeline/arty)'s `utilization.rpt`, with sections like so:

```
+------------+------+---------------------+
|  Ref Name  | Used | Functional Category |
+------------+------+---------------------+
| FDRE       |   67 |        Flop & Latch |
| LUT5       |   45 |                 LUT |
| LUT6       |   22 |                 LUT |
| OBUF       |   17 |                  IO |
| LUT4       |   13 |                 LUT |
| CARRY4     |    8 |          CarryLogic |
| LUT3       |    4 |                 LUT |
| LUT2       |    2 |                 LUT |
| LUT1       |    2 |                 LUT |
| MMCME2_ADV |    1 |               Clock |
| IBUF       |    1 |                  IO |
| BUFG       |    1 |               Clock |
+------------+------+---------------------+
```

##### Timing

Part of solving the place and route problem is making sure the signals propagating
between FPGA elements still meet the
[timing requirements](https://nandland.com/lesson-12-setup-and-hold-time/) of the
circuit, imposed by your selected operating frequency (FMAX) target. Sometimes this is not
possible: the design has "failed to meet timing".

* For the counter at 400 MHz above, [nextpnr](https://github.com/YosysHQ/nextpnr)'s log
  (`<out_dir>/top/open_tools_*.log`) reports:

```
Warning: Max frequency for clock 'clk_400p0$SB_IO_IN_$glb_clk': 68.29 MHz (FAIL at 400.00 MHz)
```

  followed by the path in the design with the worst timing:

```
Info: Critical path report for clock 'clk_400p0$SB_IO_IN_$glb_clk' (posedge -> posedge):
Info:       type curr  total name
Info:   clk-to-q  1.39  1.39 Source counter_0clk_ae495f72.bin_op_plus_counter_py_l25_c4_ec24.left_SB_DFF_Q_15_DFFLC.O
Info:    routing  3.60  4.99 Net counter_debug[0]$SB_IO_OUT (11,8) -> (11,1)
...
Info:      setup  1.23  14.64 Source counter_0clk_ae495f72.bin_op_plus_counter_py_l25_c4_ec24.left_SB_DFF_Q_DFFLC.I0
Info: 8.06 ns logic, 6.58 ns routing
```

  Names point back to the Pypeline source: `counter_0clk_ae495f72` is an instance of the
  `counter` function, and `bin_op_plus_counter_py_l25_c4` is the `+` at line 25, column 4
  of `counter.py` (`the_counter_reg += 1`). `name_index.log` maps every generated name
  to its source (see [Generated files and reports](#generated-files-and-reports)). A
  [`--pins` build](#full-bitstream-builds---pins) that misses timing stops with the clock's
  achieved and goal rates and writes no bitstream.

* When Vivado fails to meet the timing requirements, its implementation log shows:

```
CRITICAL WARNING: [Timing 38-282] The design failed to meet the timing requirements. Please see the timing summary report for details on the timing violations.
```

  and the timing summary shows a failed, red, timing value:

  ![Vivado timing summary showing a negative worst negative slack in red](https://github.com/user-attachments/assets/6bfc36fc-9c38-47e9-998b-375ac95f23a0)

  `report_timing_summary` (the Arty example writes `timing_summary.rpt`) and
  `report_timing` break down the paths with the worst timing. A design that meets timing
  has a positive worst negative slack (WNS), like the Arty example at 25 MHz:

```
    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints
    -------      -------  ---------------------  -------------------      -------      -------  ---------------------  -------------------
     35.508        0.000                      0                   75        0.178        0.000                      0                   75

All user specified timing constraints are met.
```

### Bring In Pypeline

Once you are confident your VHDL/Verilog blinking/basic board setup is working, it is
time to bring Pypeline into your design. Now would be the time to
[ensure the pypelinec tool can find your install locations](#set-up-your-tools). Feel
free to also check out the language guide's
[Digital Logic Basics](pypeline_guide.md#digital-logic-basics) and its
[worked VGA example](pypeline_guide.md#worked-example-vga-test-pattern).

The one-command builds [above](#recommended-approach) run the whole flow inside
`pypelinec`. The wrapper flows run `pypelinec` with `--comb --no_synth`, which only writes the
VHDL; removing those flags adds [timing feedback](#measures-timing-with-a-synthesis-tool)
and [automatic implementation adjustments](#automatically-adjusts-implementations-hls-like). The tools' reports are
described in [Synthesis and place-and-route reports](#synthesis-and-place-and-route-reports).

#### pico-ice Example

The [pico_ice](../examples/pypeline/pico_ice) example is based on the original
`ice_makefile_blinky` example, modified to include Pypeline in the build flow as described
in its [README](../examples/pypeline/pico_ice/README.md) file.

* [top.py](../examples/pypeline/pico_ice/top.py) is the Pypeline design: the logic for
  counting off to blink an LED, plus its top-level IO (ex. which pin is the LED). Its
  `Input[T]`/`Output[T]` names must match the `.pcf` file below. It runs on the
  `board.pico_ice.clocks` module's 12 MHz pin clock, so it needs no wrapper HDL.
* [vga_top.py](../examples/pypeline/pico_ice/vga_top.py) is a design on a PLL clock: a VGA
  test pattern on a VGA PMOD, using the `board.pico_ice.vga_pmod01` module
  for its PMOD pins (`make clean all PYPELINE_TOP_FILE=vga_top.py`). Its ports must also
  match the `.sv` wrapper below, and `make_clock` names its clock port `pll_clk` to match
  the PLL output there.
* [i2s_rx_eth_tx](../examples/pypeline/pico_ice/i2s_rx_eth_tx/i2s_rx_eth_tx_top.py) sends
  audio from an I2S PMOD as Ethernet frames through an RMII PHY, on two clocks. It is the
  Pypeline version of the old PipelineC
  [i2s_rx_eth_tx](../examples/pico-ice/ice_makefile_pipelinec/i2s_rx_eth_tx/i2s_rx_eth_tx_top.c)
  design, with the I2S and Ethernet libraries in
  [include/pypeline/i2s](../include/pypeline/i2s) and
  [include/pypeline/net](../include/pypeline/net); see its
  [README section](../examples/pypeline/pico_ice/README.md#i2s-audio-to-ethernet).
* [top.sv](../examples/pypeline/pico_ice/top.sv) is the wrapper around the Pypeline
  generated code of the PLL designs, where things like PLL modules are instantiated.
* [ice40.pcf](../examples/pypeline/pico_ice/ice40.pcf) is the board's pinout.
* The [Makefile](../examples/pypeline/pico_ice/Makefile) runs `pypelinec --pins` for the
  designs on the pin clock. For the PLL designs it runs `pypelinec`, `icepll` for
  the PLL, GHDL+yosys for synthesis, nextpnr for place and route, and `icepack` for the
  bitstream. Either bitstream can be uploaded to the board with `make prog_pico`
  (`make prog_pico2` for the pico2-ice).
* The full build and program can be done like so:
  `make clean all OSS_CAD_SUITE=/path/to/oss-cad-suite && make prog_pico OSS_CAD_SUITE=/path/to/oss-cad-suite`

#### Arty Example

The [arty](../examples/pypeline/arty) example blinks an LED and draws a VGA test pattern
two ways, as described in its [README](../examples/pypeline/arty/README.md) file: on the
board's 100 MHz pin clock with one `pypelinec` command, and on a PLL clock in a Vivado
flow with a wrapper.

* [top.py](../examples/pypeline/arty/top.py) is the Pypeline design on the pin clock:
  blinking RGB LED 0, plus a VGA test pattern on a VGA PMOD in headers JA and JB. It imports
  `board.arty.clocks` for the clock and its reset, `board.arty.part100t` to set the FPGA
  part and `board.arty.vga_pmod_ja_jb` for the PMOD pins. Its ports are named as in
  [arty.xdc](../examples/pypeline/arty/arty.xdc), and the
  [`--pins` command](#recommended-approach) builds it through OpenXC7.
* [pll_top.py](../examples/pypeline/arty/pll_top.py) is the same demo on a 25 MHz clock
  from a PLL, through Vivado. Its top-level IO must match the `.vhd` wrapper and `.xdc`
  files below.
* [board.vhd](../examples/pypeline/arty/board.vhd) is the top-level wrapper around the
  Pypeline generated `top` entity. An `MMCME2_BASE` primitive (Xilinx's PLL-like MMCM)
  makes the design's 25 MHz clock from the board's 100 MHz `CLK100MHZ`, and the port map
  of `top` connects Pypeline ports to board pins.
* [arty.xdc](../examples/pypeline/arty/arty.xdc) holds the pin constraints, copied from
  Digilent's master `.xdc` file.
* The [Makefile](../examples/pypeline/arty/Makefile) runs `pypelinec`, then Vivado in batch
  mode on [build.tcl](../examples/pypeline/arty/build.tcl): no Vivado project file to go
  stale. The result is `board.bit`, which `make prog` loads onto the board. Prefer the
  Vivado GUI? Make a new project, add `board.vhd` and `arty.xdc`, run
  `source pypeline_output/read_vhdl.tcl` in the Tcl console, and click Generate Bitstream
  (see [Using the output in an existing project](#using-the-output-in-an-existing-project)).
* The full wrapper build and program can be done like so: `make clean all && make prog`

### Tri-State and Other IO

Often a specialized network or memory controller IP will want "direct control" of, or to
be "directly connected" to, the FPGA's top-level IO signals. This is common for
specialized IO like DDR or SERDES, as well as for tri-state high impedance signalling.
Pypeline ports are unidirectional, so instantiate these modules outside of Pypeline, in
the wrapper HDL where PLLs and such also exist. Connect the interface exposed by those
modules to regular unidirectional Pypeline inputs and outputs. (Inside a design,
[raw VHDL](pypeline_guide.md#raw-vhdl-passthrough-vhdl) can instantiate other vendor
primitives and existing VHDL modules.)

## Tools & CLI

### Common workflows

```sh
# Generate combinational VHDL without invoking synthesis
pypelinec examples/pypeline/blink.py --comb --no_synth

# Characterize combinational timing without automatic adjustments
pypelinec examples/pypeline/pipeline.py --comb

# Run timing-driven automatic implementation for a part and clock rate given on the command line
pypelinec examples/pypeline/pipeline.py --part LFE5UM5G-85F-8BG756C -D MHZ=100
```

Run `pypelinec --help` for the complete current option list.

### Design parameters: `-D`

A design declares its per-build choices with `param()` (see
[Build Parameters](pypeline_guide.md#build-parameters-param-and--d)), and `-D NAME=VALUE`
sets them. `pypelinec` and `pypeline_sim.py` take the same options:

```sh
pypelinec design.py --list_params              # what the design declares: type, default, allowed values
pypelinec design.py -D WIDTH=16 -D CLK_MHZ=125
python3 src/pypeline_sim.py design.py --run 100 -D WIDTH=16
```

Repeat `-D` for each value; a bare `-D NAME` means `True`. A name the design never uses,
or a value its `param()` doesn't allow, stops the build with a message saying why. The
build prints each parameter's value and where it came from, records them in
`<out_dir>/source_provenance.json`, and uses the same values in every pass and in the
simulation of a `--sim` build.

For physical configuration that should follow the MAIN using a hardware function, read
the scoped [`context`](pypeline_guide.md#elaboration-context-clock-and-target-information)
inside its body. It exposes the current clock, part, synthesis backend and simulation
mode, so reusable peripherals can choose settings without threading device values through
every factory argument.

### Automatic pipelining

```sh
# Un-pipelined combinational VHDL, with one timing check
pypelinec examples/pypeline/pipeline.py --comb

# A pipeline that meets F MHz on an ECP5 part
pypelinec examples/pypeline/pipeline.py --part LFE5UM5G-85F-8BG756C -D MHZ=F

# A pipeline of exactly N registers (N+1 stages)
pypelinec examples/pypeline/pipeline.py --coarse --sweep --start N --stop N

# A quick pipelined result without timing iterations (timing is not verified;
# raise the clock goal for more stages)
pypelinec examples/pypeline/pipeline.py --no_sweep --no_hier_syn
```

In [`pipeline.py`](../examples/pypeline/pipeline.py), `@MAIN(MHZ)` reads the clock goal
from a [build parameter](pypeline_guide.md#build-parameters-param-and--d) that defaults
to 90 MHz. `my_pipeline` is a pure function, so the tool pipelines it to meet that goal.
A timing-driven build needs a synthesis tool ([Set up your tools](#set-up-your-tools)) or
a built-in model: PyRTL when no part is given, or the sky130 ASIC model
(`--syn_tool device_models`). `--part` selects the tool for that part, and `--syn_tool`
a tool with its default part; a design can also fix them in its source with
[`PART(...)` / `SYN_TOOL(...)`](pypeline_guide.md#fpga-target-device).

### Simulation

```sh
# Native simulation for a fixed number of cycles
pypelinec examples/pypeline/blink.py --sim --comb --run 10

# Run until the source calls sim_finish()
pypelinec design_tb.py --sim --comb --run all

# Simulate the generated VHDL with cocotb + GHDL
pypelinec design_tb.py --sim --comb --cocotb --ghdl --run all

# The language guide's VGA example, for one 800x525 frame
pypelinec examples/pypeline/vga_test_pattern.py --sim --comb --run 420000
```

`--sim --comb` simulates the design as written. Without `--comb`, `--sim` first builds the
design, with any automatic pipelining, and simulates the result. With no simulator
selected, Pypeline's native Python simulator runs, width-accurate. It prints a clock cycle
counter and any `sim_print` output, ex. for
[counter.py](../examples/pypeline/counter.py)
(`pypelinec examples/pypeline/counter.py --sim --comb --run 3`):

```
Clock:  0
Counter register value: 0

Clock:  1
Counter register value: 1

Clock:  2
Counter register value: 2
```

Native simulation is fast, but it runs the Python source, not the VHDL: it cannot catch
VHDL-only problems such as reserved identifiers, unknown values during pipeline warm-up,
or a raw `vhdl()` block that disagrees with its model. Check every reusable block at least
once with a generated-VHDL simulation.

`src/pypeline_sim.py` runs the native simulator directly, with a choice of accuracy
(`pypelinec --sim` always uses `strict`):

```sh
python3 src/pypeline_sim.py DESIGN.py --run 1000 --mode strict
```

| Mode | Behavior |
|---|---|
| `strict` (default) | Typed values with masking/sign behavior at every operation and assignment |
| `loose` | Typed `SimVal` values and bit indexing, without arithmetic-width masking |
| `raw` | Plain Python integers for maximum speed; no casting and no reliable bit indexing on arithmetic results. A string passed to or returned from a hardware function stays a Python string ([#476](issues_inventory.md#issue-476)) |

`--run` takes a cycle count, or `all` to run until `sim_finish()` (with a safety cap).
Native simulation completes the final pass of every `@MAIN` on the finishing cycle.
A design's [`@initial` / `@final`](pypeline_guide.md#initial--final--startend-of-run-hooks)
hooks run once before the first clock and once after the last, with every simulator.
`PYPELINE_SIM_SOFT_OPS` (or `set_sim_soft_ops()` in the source) chooses which
[custom operator](pypeline_guide.md#custom-operators) implementations native simulation
runs; it never changes the hardware.

#### VHDL (cocotb+GHDL) simulation: `--cocotb --ghdl`

`--cocotb --ghdl` simulates the generated VHDL with GHDL through cocotb, instead of the
native simulator. Use it to confirm the real VHDL cycle by cycle, for example that a
`vhdl()` block matches its `@sim_model`, or when a design uses something native
simulation doesn't model. `pypelinec` writes a template cocotb testbench that drives the
clock and prints the cycle count along with `sim_print` output, ex.
`pypelinec examples/pypeline/counter.py --comb --sim --cocotb --ghdl --run 3`:

```
Clock:  0
Counter register value: 0
^End Clock:  0

Clock:  1
Counter register value: 1

Clock:  2
Counter register value: 2
...
```

The template drives only the clock, so other inputs stay undriven ('U'), while native
simulation reads undriven `Input[T]` wires and `@MAIN` arguments as zero: the two can
differ on a design that depends on them. `--makefile FILE` supplies your own simulator
Makefile instead of the generated one. Without [`--wave`](#waveforms), the simulation
writes a `.vcd` waveform, `<out_dir>/cocotb/top.vcd`. For the counter,
`counter_return_output` is always `the_counter_reg` plus one, from the adder before the
output port:

![Waveform of the counter: clk_25p0, counter_debug, counter_return_output, and the_counter_reg inside the counter instance, counting up each clock cycle](images/counter_waveform.svg)

To compare native and VHDL simulation of a design with automatic latency, omit `--comb`
from both and run them from copies of one warm output directory, so both use the same
built latencies. The cycle-diff tool [below](#pypeline_sim_debugpy--native-vs-vhdl-cycle-diff-tool)
does this for you.

#### Waveforms

`--wave FILE` writes the simulation's waveform to FILE, for viewers like
[GTKWave](https://gtkwave.github.io/gtkwave/) and [Surfer](https://surfer-project.org/).
Its extension picks the format:

```sh
# Native simulation: .vcd, or .fst converted with GTKWave's vcd2fst
pypelinec examples/pypeline/counter.py --sim --comb --run 5 --wave counter.vcd
pypelinec design_tb.py --sim --comb --run all --wave run.fst --wave_signals 'my_ports/*'

# Generated VHDL: GHDL writes FILE itself (.vcd, .fst or .ghw)
pypelinec design_tb.py --sim --comb --cocotb --ghdl --run all --wave run.ghw
```

| | Native simulation | `--cocotb --ghdl` |
|---|---|---|
| Formats | `.vcd`, `.fst` (needs `vcd2fst` on the `PATH`) | `.vcd`, `.fst`, `.ghw` |
| Signals | The clock, the top-level `Input`/`Output` ports, each `@MAIN`'s return port, [`sim_wave`](pypeline_guide.md#waveforms) signals, [stream perf probes](../include/pypeline/stream/pypeline_stream_perf_guide.md#waveforms), and the global `Wire`s `--wave_signals` selects | Every signal of the generated VHDL. GHDL's VCD and FST skip records and arrays of vectors, which hold most Pypeline data; `.ghw` keeps them |
| Types | An `@struct` is a scope of its fields, an array one signal per element, an `@enum` its member's name | VHDL's |

`--wave_signals PATTERN` (native simulation only, repeatable) adds the global `Wire`s whose
path matches the glob: `<module>/<wire>` (each `.` in the module name written `_`), or
`<wire>` for the top-level file; `'*'` adds every `Wire`. `pypeline_sim.py` takes the same
two flags. With `--makefile`, set GHDL's waveform option in your Makefile's `SIM_ARGS`
instead.

In a native waveform, cycle N's values change at N clock periods, on the rising edge; a
run that fails still keeps its complete cycles. The cocotb testbench's first clock edge is
at 1 ps, so from cycle 1 on, GHDL's waveform runs one clock period minus 1 ps ahead of the
native one.

#### Other HDL simulators

The other simulator selectors are `--modelsim`, `--verilator`, `--cxxrtl` and
`--edaplay` (see [Simulation tools](#simulation-tools) for installs).

`--modelsim` opens Modelsim with a project that compiles the generated VHDL. From its
console, load the design, drive the clock and run; `sim_print` output shows up in the
console:

```
vsim work.top
add wave sim:/top/*
force -freeze sim:/top/clk_25p0 1 0, 0 {20 ns} -r 40ns
run 120ns
# Counter register value: 0
# Counter register value: 1
# Counter register value: 2
```

`--verilator` first converts the generated VHDL to Verilog with GHDL and Yosys
(`--cxxrtl` converts it to C++ the same way), which drops `sim_print` output. The
conversion drops `sim_finish()` too, so give Verilator a cycle count with `--run N`:
`--run all` crashes ([#406](https://github.com/JulianKemmerer/PipelineC/issues/406)). Print
top-level ports from your own C++ driver instead, passed with `--main_cpp`, like
[counter_verilator_main.cpp](../examples/pypeline/counter_verilator_main.cpp):

```
pypelinec examples/pypeline/counter.py --sim --comb --verilator --main_cpp examples/pypeline/counter_verilator_main.cpp
...
cycle 0: counter_debug: 0
cycle 1: counter_debug: 1
cycle 2: counter_debug: 2
cycle 3: counter_debug: 3
```

#### `pypeline_sim_debug.py` — native-vs-VHDL cycle diff tool

`src/pypeline_sim_debug.py` runs a testbench both ways, in native simulation and as
generated VHDL with cocotb + GHDL, and compares their
[`sim_print(..., debug=True)`](pypeline_guide.md#sim_print-debugtrue--tagged-prints)
output cycle by cycle. It finds data that is right but arrives on the wrong clock cycle,
which `sim_assert`s miss. Call it like `pypelinec ... --sim`:

```
pypeline_sim_debug.py ./src/my_design_tb.py --sim --comb --run all   # compare the design as written
pypeline_sim_debug.py ./src/my_design_tb.py --sim --run all          # compare the pipelined build
```

Without `--comb`, the tool builds the design once and runs both simulations from copies
of that build, so both use the same pipeline latencies. Such a pipelined compare needs
three things from the testbench:
- **Valid-gate every probe.** VHDL pipeline registers start as `'U'`, native ones as
  zeros, so print data only alongside a valid bit carried through the same pipeline.
- **Probe from stateful code,** not inside the pipelined logic: a print there fires at
  stage 0 natively but at its retimed stage in VHDL.
- **Use global wires only in the pipelined function's own body**
  ([Global wires in pipelined code](pypeline_guide.md#global-wires-in-pipelined-code)).

The tool reports the first cycle where the runs differ and the number of mismatches,
prints both runs' tagged lines around it (`--context N`, default 10), and exits non-zero
on any mismatch. Both runs' output is saved as `native.log` and `vhdl.log` in `--out_dir`
(by default a new `pypeline_sim_debug_out_<design>_<pid>` directory), and `--wave
FILE.vcd` records both runs' waveforms there as `native.vcd` and `vhdl.vcd`.

### Output directories: `--out_dir`

`--out_dir <path>` names the directory for a build's or simulation's output: VHDL, logs,
reports, and the results later builds reuse. Without it, a new directory is created
inside the current one. A space in the directory's path stops the build, so keep it
out of `--out_dir` and, without `--out_dir`, out of the design file's name, which
names the new directory ([#451](issues_inventory.md#issue-451)).

- **Nothing changed, nothing runs.** The same build command on the same `--out_dir`,
  after a build that met timing, prints `Up to date: ...` and does nothing. That holds
  while the design's sources (its Python files, and the files its import declares with
  [`depends_on`](pypeline_guide.md#code-that-runs-during-design-import)), the `-D` values,
  the build options (other than `-j`, `--out_dir`, `--syn_cache` and simulation options),
  the compiler and its `PIPELINEC_*` / `PYPELINEC_*` / `PYPELINE_*` environment variables
  are unchanged; otherwise the build says what changed and builds again. `--rebuild`
  builds anyway, for example after upgrading the synthesis tool or editing a file the
  design reads without declaring it. A `--sim` of the same top still builds; to skip the
  build, [simulate a separate testbench file](#simulating-a-testbench-on-built-hardware).
- **Reuse and resume.** A build in a directory that already holds results reuses them,
  and so does a build in a copy of that directory. A run that stopped early picks up
  where it left off when rerun with the same `--out_dir`. After an edit, only the
  synthesis runs whose exact inputs changed are redone, and the build says which input
  changed; their old logs are kept as `<log>.stale`. Vivado is stricter: an errored or
  incomplete log stops the build until you move it aside
  ([details](SYN_DESIGN.md#synthesis-logs-in-the-output-directory)).
- **One process at a time.** Never run two invocations in one `--out_dir` at once; give
  each its own copy of a warm directory.
- **Sharing between directories.** `--syn_cache DIR` adds a store of synthesis results
  that any number of output directories share: a run whose exact inputs were
  synthesized for another directory reuses that result. `--syn_cache_prune DAYS` drops
  entries unused that long, and deleting the store is always safe
  ([details](SYN_DESIGN.md#shared-synthesis-store---syn_cache-dir)).
- **Remembered latencies.** A synthesizing build remembers the pipeline depths, cycle
  counts and implementations it verified (`latency_memory.json`, and the `--syn_cache`
  store), and a later build of unchanged hardware starts from them; synthesis confirms
  everything reused. `--latency_hints FILE` supplies starting latencies from a file you
  keep, and `--no_latency_memory` turns the memory off
  ([Starting latencies](pypeline_guide.md#starting-latencies-the-latency-memory-and---latency_hints)).
  None of these results fix the hardware: the next build still synthesizes and checks
  the top you give it.
- **Layout.** `built_in/` holds the VHDL of built-in operators and muxes, `<top>/` the
  final top level, and code from each source file goes in a directory named after that
  file's path (`examples/pypeline/blink.py/`). The layout may change
  ([#331](https://github.com/JulianKemmerer/PipelineC/discussions/331),
  [#214](https://github.com/JulianKemmerer/PipelineC/discussions/214)): use the files in
  [Generated files and reports](#generated-files-and-reports) instead of relying on it.

### Simulating a testbench on built hardware

Build the design's real top, with its real input and output ports, then simulate its
testbench in that output directory:

```
pypelinec design_top.py --out_dir build_out           # synthesis and the timing sweep
pypelinec design_tb.py --sim --run all --out_dir build_out
```

The second command builds nothing. The testbench runs in native simulation with the
pipeline depths, cycle counts, FSM schedules and RAM plans recorded in
`build_out/built_hardware.json`, and leaves the directory unchanged. (Simulating the
built file itself in its own directory builds it again, and `--comb` simulation never
builds. To simulate the generated VHDL with `--cocotb --ghdl`, build the testbench top in
an output directory of its own.)

**Why not build the testbench instead?** A testbench drives the design with constants or
with `@sim_input` values that do not exist in hardware. Synthesis can then remove logic
the testbench never exercises, and a sweep that trusts that timing removes pipeline
stages the real design needs. A build that met timing only because such logic was
removed gets a warning.

The simulation stops with an error, instead of guessing, when:
- a source file the build read, or a file declared with `depends_on`, changed since, or
  another version of the compiler built the hardware: rebuild the top first;
- a design parameter both runs declare has a different value;
- the testbench uses automatic hardware (an AUTO_PIPELINE, AUTO_FSM, AUTO_MULTI_CYCLE or
  auto-pipelined RAM, or a `@MAIN` the sweep could pipeline) that the build never built,
  or built only for another clock goal. Stateful and `@wires` `@MAIN`s need no build,
  and neither do the testbench's own
  [simulation-only `@MAIN`s](pypeline_guide.md#simulation-only-mains).

### Build modes and output options

| Option | Meaning |
|---|---|
| *(no mode flag)* | Timing-driven build: pipeline each eligible `@MAIN` to meet its clock goal |
| `--comb` | Keep the design as written, with no automatic changes, and check its timing once per clock |
| `--timing_console {misses,all,off}` | Choose how much path detail synthesis prints; default `misses` prints clock summaries and expands the worst path of each clock that misses its goal. Reports are written in all three modes |
| `--timing_compare DIR` | Say what changed on each clock's worst path since the build in the output directory `DIR`, instead of the previous build in this one ([What changed since the last build](#what-changed-since-the-last-build)) |
| `--fmax` | With `--comb`: measure the highest clock of the design as written, using a 1000 MHz goal for every clock ([The highest clock](#the-highest-clock---fmax)) |
| `--no_synth` | Write the final VHDL and `vhdl_files.txt`, with no synthesis |
| `--top NAME` | Name the generated top-level entity (default `top`) |
| `--module_prefix PREFIX` | Start the name of every other entity and package of the final files with `PREFIX` (such as `enc_`), so separate builds can share one project ([Two builds in one project](#two-builds-in-one-project)) |
| `--verilog` | Also convert the final VHDL to Verilog, through GHDL and Yosys |
| `--pins FILE` | Build a bitstream with this pin-constraint file ([Full bitstream builds](#full-bitstream-builds---pins)) |
| `--rebuild` | Build even when the output directory's build is [up to date](#output-directories---out_dir) |
| `-j N`, `--jobs N` | Synthesis runs (and AUTO_FSM search workers) at once. Each is a whole tool process, so lower it on a machine short of memory: Efinity place-and-route has used about 3.7 GB per run |
| `--mult infer\|fabric` | Infer multiplier/DSP primitives, or force multipliers into fabric logic |
| `--stop_on_over_capacity` | Vivado: stop at the first whole-design netlist that does not fit the device. Without it the build only warns, but still fails (`DOES NOT FIT`) if the netlist it ends on does not fit |
| `--pipeline_min_effort N` | After timing is met, allow up to N more full-design runs to reduce the register count |
| `--pipeline_give_up_after N` | While a clock goal is unmet, give up after N full-design runs in a row that add registers without a faster clock than the best before them (default 4; 0 = don't give up for this). The best result is kept and the build fails with `TIMING NOT MET` |
| `--latency_hints FILE` | Starting latencies by tag key (a named tag's key is its name): a `latency_profile.json` from an earlier build, or `{"AUTO_PIPELINE": {key: N}, "AUTO_MULTI_CYCLE": {key: N}}` ([Starting latencies](pypeline_guide.md#starting-latencies-the-latency-memory-and---latency_hints)) |
| `--no_latency_memory` | Neither use nor update the latencies earlier builds verified |
| `--full_hier_syn` / `--no_hier_syn` | Synthesize every level of the hierarchy to measure its delay / estimate every level from primitive measurements |
| `--no_stored_measurements` | Estimate delays and areas even where the output directory or `--syn_cache` store holds a synthesis of the same exact inputs |
| `--no_primitive_delay_model` | Synthesize built-in operators at widths not yet measured, instead of estimating them from measured widths |
| `--mux_delay_by_width` / `--no_mux_delay_by_width` | Make mux delay estimates depend on operand width, or not (the default depends on the tool) |
| `--yosys_json` | Stop after writing the Yosys JSON netlist |
| `--xo_axis` | Write the packaging script for a Vitis AXI-Stream `.xo` IP |

How the delay-estimate options work: [SYN_DESIGN.md](SYN_DESIGN.md#stored-measurements).

With `--timing_console misses`, each synthesis result prints clock summaries and
links to the text and JSON reports. Each clock that misses its goal also shows
its worst path's endpoints, available source locations and hints,
and lists its late paths by register. Use `all` to expand every path and isolated
measurements too. Use `off` to keep just the files. A typical
whole-design summary looks like this.

```text
[timing] clock clk_100p0: pass; target 100 MHz, period 10 ns; delay 9.02 ns, slack 0.98 ns, frequency 110.865 MHz, requirement 10 ns, 1 cycle(s)
```

A `characterization` measures a component under an isolated constraint.
Its slack describes that experiment. Use the whole-design goal and slack to
judge the design. A `missing` clock has no matching result. Shared clocks get
one target even when several MAINs use them. Separate clocks at the same
frequency keep their own results.

A sweep prints this for each build it tries. The one it keeps need not be the last, so the
results at the end name its report:

```text
[timing] report of the kept build: top/timing_..._sweep_iteration_0001.timing.log
```

The list of late paths shows what limits the clock next, slowest first:

```text
[timing] late paths of clk_100p0 by register, slowest first (4 groups, 97 register inputs; ...):
[timing]    14.113 ns  x24   into accumulate.total              without it: at most 158.5 MHz
[timing]     6.308 ns  x8    into timing_feedback.saved_scaled  without these 2: at most 459.1 MHz
```

`x24` counts the late bits. `at most 158.5 MHz` is the clock left by the next group
if every path in the ones above it were cut. It is a limit, not a promise: Vivado gives
only the slowest start of each register input, so another one can be close behind.
nextpnr gives no start at all, hence `into`. The text report begins with the full list,
then shows the slowest path of each group; the JSON has every path.

Registers that the compiler added to a pipeline have the number of the stage they end,
counted from 0 through the whole pipeline. A combinational `MAIN` is a pipeline too,
before and after it gets registers, and the registers at its ports are its edges; a
`MAIN` that holds state, such as a CPU's, is not one. A line says where the path is in a
pipeline:

```text
[timing] clk_400p0 clock_worst: miss; pipeline stage 4 registers -> pipeline stage 5 registers; delay 4.48692 ns, ...
[timing] launch: pipeline_register_names_design.py:50
[timing] capture: pipeline_register_names_design.py:50
[timing] This path stays inside pipeline (latency 7). It is in stage 5.
```

The launch and capture lines are where the pipeline is called. When a library calls it,
they also give the line of your design that called the library. In the text report, each
path has a table of its steps:

```text
   arrival     delay  type      name
     0.540     0.540  SB_LUT4   pipeline stage 4 registers
     1.130     0.590  net
     1.510     0.380  SB_LUT4   BIN_OP_PLUS (pipeline_register_names_design.py:33)
```

A cell whose name leads to no call of the design has no name there. The JSON has the
tool's own names.

When the first quarter or more of a late path needs only the register it starts at, the
report names that logic. Moving it ahead of the register, into a second register loaded
at the same time, takes it off the path without adding a cycle:

```text
[timing] The first 3.5 of this path's 6.4 ns depend only on the register command.code.
[timing]   classify (checksum_unit.py:80) uses nothing else; its result is 4 bits.
```

Follow the launch and capture links in the text report. Check the primitive
pin role and any existing registers before adding a cut. The report distinguishes
the input and output registers of `make_auto_pipeline_with_io_regs` from the
core latency. A possible bypass through a multiplexer still needs a check of
which value the selector chooses each cycle. Advice never changes your design.
Planner delay fields identify the selected analysis root. If that root is an
AUTO_PIPELINE region inside the measured path, its local planner estimate does
not include the surrounding logic. A separately priced measured-interval
estimate is shown only when the represented route costs and candidate
placements are complete. The JSON can also include latest arrivals over those
routes; cut candidates that meet the target rank before candidates that miss,
then by added cycles and worst stage. Missing route costs and alignment
requirements remain explicit. Inspect the affected RTL and align related data
and control signals before adding a register.

The compiler suggests a cut only for a path inside a function that it pipelines itself. For
a path that ends at a `Reg` you wrote, use the list of late paths and the source lines. A
`no cut advice` line says what stopped the compiler, such as a call with registers of its
own, or that the path is in a pipeline whose registers it has already placed. It is
missing when the tool's names don't lead to one register at each end.
Suggestions between your own registers are
[future work](SWEEP_DESIGN.md#no-cut-suggestion-between-registers-that-the-designer-wrote), and so are
[a library's own stage names](SYN_DESIGN.md#10-limitations-and-future-work) in reports
(item 4).

#### What changed since the last build

Each `--comb` or full build into a directory that already holds one says what the edit did
to each clock's worst path:

```text
[timing] compared with the previous build in this output directory:
[timing]   The worst path still goes from timing_feedback.word to accumulate.total (14.140 ns, was 12.839; 70.7 MHz, was 77.9).
[timing]   Registers added: saved_scaled (timing_feedback).
[timing]   The added registers don't cut it.
[timing]   timing_feedback_design.py:62 picks between saved_scaled and the value going into it, so paths get past that register.
```

A new register that leaves the worst path's ends and delay alone isn't on that path.
Usually some logic still reads the value before the register; here the compiler found
the multiplexer that does. `--timing_compare DIR` compares with a build in another
directory. A `--comb` build is compared only with another `--comb` build. The report also
says when a pipeline got more latency and the worst path stayed as it was.

#### The highest clock (`--fmax`)

Synthesis tools stop improving a design near its goal, so an ordinary build can report a
much lower frequency than the design reaches, and miss a goal that it could meet.
`--comb --fmax` gives every clock a 1000 MHz goal in whole-design synthesis. The hardware
stays the same, since anything that depends on a clock's rate still uses the rate the
design asks for. The build prints the result instead of a pass or miss:

```text
[timing] clock clk_100p0: highest clock 70.720 MHz (14.140 ns), measured with a 1000 MHz goal; the design asks for 100 MHz
```

The constraint file in that output directory holds the 1000 MHz goal too, so don't use it
for a bitstream.

An implemented netlist with no timing paths is an error, usually because all logic was
optimized away and no top-level output remains. Connect an observable output, or mark
intentionally path-free source with [`@wires`](pypeline_guide.md#just-wires-synthesis-hint-wires).

### Synthesis backends and target selection

The target is one decision with two inputs. A part can come from source `PART("...")` or
`--part`; a backend can come from source `SYN_TOOL("...")` or `--syn_tool`. Duplicate
settings must agree, and a named backend must be compatible with the part. A backend
named without a part supplies its default part.

| Part/family | `--syn_tool` | Default part | Timing flow |
|---|---|---|---|
| No part | `pyrtl` | none | Generic PyRTL software delay model; default when nothing is selected |
| `xc...` | `vivado`; `xc7...` also `open_tools` | `xc7a35ticsg324-1l` | Vivado, or OpenXC7 open tools when selected |
| `ep...`, `10c...`, `5c...` | `quartus` | `5CEBA4F23C8` | Quartus |
| ECP5 `lfe5u...` | `open_tools` | `LFE5U-85F-6BG381C` | GHDL + Yosys + nextpnr |
| iCE40 `ice...` | `open_tools` or `diamond` | `ICE40UP5K-SG48` | Open tools, or Diamond when selected/available |
| `T8...`, `Ti...` | `efinity` | `Ti60F225` | Efinity |
| `GW...` | `gowin` | `GW2AR-LV18QN88PC8:C` | Gowin |
| `CCGM...` | `cc_tools` | `CCGM1A1` | CologneChip tools |
| `sky130...` | `device_models` | `sky130` | GHDL/Yosys mapping plus internal liberty STA |

Examples:

```sh
pypelinec design.py --syn_tool quartus
pypelinec design.py --part xc7a35ticsg324-1l
pypelinec design.py --part xc7a35tcpg236-1 --syn_tool open_tools
pypelinec design.py --syn_tool device_models
```

`device_models` currently ships only `sky130_fd_sc_hvl` at the
`tt_025C_3v30` corner. It reports a pre-place-and-route estimate and models no
net/interconnect delay; its area and delay results are useful for consistent local
comparisons, not signoff.

Timing a function places it in a top of its own. With `cc_tools`, each of that top's
port bits needs a package pin; with `efinity` on a Trion part, a core input or output.
So a function with more port bits than the
part has of those can't be timed ([#446](issues_inventory.md#issue-446)).
A 64-bit operator has 193 port bits, against the `CCGM1A1`'s 144 pins. Builds time functions inside a fixed-latency
`AUTO_PIPELINE`, inside an `AUTO_FSM`, and everywhere without `--comb`. On those tools,
build with `--comb` and write the registers around a wide function as `Reg`s.

### Automatic implementation and sweeps

The default sweep places pipeline registers through eligible combinational logic and
refines them with timing feedback. Coarse mode instead asks for a number of registers, and
builds the design with one more at a time:

```sh
pypelinec design.py --coarse --sweep --start 2 --stop 8   # try 2 to 7 registers, one at a time
pypelinec design.py --no_sweep                            # the first planned placement only: timing NOT verified
```

It stops as soon as the clock goal is met. Without `--stop`, it also ends when another
register would shorten no stage, which is how the sweep of a single `@MAIN` without a clock
goal ends.

**Which latency the source sees.** A timing-driven build starts each `AUTO_PIPELINE` at
its `start_latency=` (else 0), finds the depth it needs, and elaborates the source again
until every `.latency` the source reads matches the hardware; a later native simulation
of the build uses the same values. `--comb`, `--no_synth`, `--yosys_json` and plain
source simulation choose nothing: there an `AUTO_PIPELINE` or `AUTO_FSM` reads 0, an
`AUTO_MULTI_CYCLE` reads `latency=`, else `start_latency=`, else 1, and an automatic RAM
uses its one-cycle baseline. A fixed `latency=` holds in every mode.

**Reports.** `sweep_history.json` records every timing iteration and the result.
`AUTO_COMB_AREA_OPT` / `AUTO_COMB_DELAY_OPT` write `auto_comb_area_opt_report.json` /
`auto_comb_delay_opt_report.json`, with candidate source under `auto_comb_opt_generated/`.
`AUTO_FSM` writes its generated implementations, schedules and source maps under
`auto_fsm_generated/`; `--auto_fsm_budget_scale` sets the starting fraction of a clock a
state may use, and the other `--auto_fsm_*` options are diagnostics. Automatic RAM plans
(Vivado and the ECP5 open-source flow) appear in `sweep_history.json`, and
`auto_pipeline_ram_history.json` records every plan tried, with its frequency and
resources.

### Generated files and reports

The output directory also holds intermediate results of the sweep. Use these files
instead of globbing its directories:

- `vhdl_files.txt`: the final VHDL sources, as one line of absolute paths. The packages
  come first, but the entities are not in compile order, so give the list to a tool that
  orders files itself: `ghdl -i` then `ghdl -m`, Vivado's `read_vhdl`, or a ModelSim
  project with `project calculateorder`. Analyzing the files one at a time in list order
  (`ghdl -a`, bare `vcom`) fails, and a glob of the directory can mix in leftover variants
  from sweep iterations.
- `top/top.vhd`: the top-level entity. `c_structs_pkg.pkg.vhd` holds the struct, array
  and enum types and their conversions, `global_wires_pkg.pkg.vhd` the global wire records.
- `name_index.log`: maps every generated name (entities, types, instances, wires,
  pipeline variants) back to the Pypeline source it came from. Use it instead of parsing
  generated names.
- `diagram.html`: the design diagram ([Viewing the design](#viewing-the-design)).
- `pypeline_generated_source/`: Python source of generated helper functions (interface
  wiring, casts, byte conversions).
- `<top>/sweep_history.json`: every whole-design timing iteration and the final status.
- `*.timing.json` and `*.timing.log`: a machine-readable timing record and readable path report for each synthesis result. They sit beside the backend log, use the prefix `timing_` followed by its stem, a run identity, purpose and attempt number, and are written even with `--timing_console off`. The JSON keeps clock, endpoint, ordered-path, source-attribution, boundary and diagnostic planner evidence when the backend supplies it.
- `timing_summary.json`: the worst path of each clock and the design's registers, for the
  next build to [compare with](#what-changed-since-the-last-build).
- `latency_profile.json`: what a synthesizing build built for each AUTO_PIPELINE and
  AUTO_MULTI_CYCLE, and whether it met timing; keep a copy to use as `--latency_hints`.
  `latency_memory.json` holds the verified results later builds reuse; deleting it is
  always safe.
- `built_hardware.json`: written when a build meets timing. It records the built
  latencies, schedules and RAM plans and the inputs that built them, so a testbench can
  [simulate on the built hardware](#simulating-a-testbench-on-built-hardware) and the same
  build again is [up to date](#output-directories---out_dir).
- `clock_crossings.log` (and `.json`): one row per async wire and per stream of a global
  FIFO, with its clocks, depth and source line ([The crossing report](pypeline_guide.md#the-crossing-report)).
- `software/pypeline_host_types.py`: a standalone, standard-library-only Python module
  with the [types the design exports](pypeline_guide.md#host-type-export-declarations),
  for host software: structs as namedtuples with `zero()`, `to_bytes`, `from_bytes` and
  `BYTE_LENGTH`, enums as `IntEnum`s.
- `software/firmware/`: the firmware project (Makefile, sources, ELF) of a RISC-V design
  that builds firmware while it is imported
  ([firmware guide](../include/pypeline/riscv/pypeline_riscv_guide.md#building-firmware)).

Only the top level is a stable interface: other generated entity names change with
timing. Instantiate the top, use the types in `c_structs_pkg`, or add a small wrapper
with scalar ports when external HDL needs a durable boundary.

### Viewing the design

Every build writes `diagram.html` and prints its path (`Design diagram: ...`). It is one
self-contained page: open it in any browser, offline. Each view is one level of your
code's hierarchy, drawn the way you would sketch it: the blocks a function calls and the
data paths between them, named as your code names them.

- **Left pane:** *whole design* and the top `.py` file open the design view; below them
  are the files the top imports, each with its `@MAIN`s. Expand a `@MAIN` to walk its
  instance hierarchy.
- **Design view:** the `@MAIN`s, global instances, FIFOs and top-level pins, joined by the
  global wires between them, each field drawn in the direction it flows. Click a file to
  see only its `@MAIN`s and what they connect to.
- **Function views:** click a `@MAIN` or a block to see its function's graph: inputs on
  the left, outputs on the right, and the functions it calls in between, labeled with
  their latency (`L=n`) and, after synthesis, measured delay. Click a block to go down a
  level, or a global wire read or write to jump to the wire's other end; the breadcrumb
  and the browser's back button go back up.
- **Wires and blocks:** hover an edge for its name and type (`x: frag_t (290b)`). Edges
  are named as your code names the values (`p.second`, `result: valid, data`), and an
  edge through a `Feedback` or a register is dashed. Operators and registers are grouped
  into logic blocks, a cloud when combinational. Each clock domain has its own color,
  and a wire between clock domains is red.
- **filters** chooses what each view shows: inputs, outputs, registers, wire reads and
  writes, feedback (such as an interface's `ready`), sideband ports, wiring-only
  functions, operators, constants and other files' `@MAIN`s. By default feedback,
  sideband ports and constants are hidden, and operators are grouped; the browser
  remembers your settings. Right-click a node to hide it (**N hidden** lists them).
- **hardware scale** sizes each block by its delay and bus width, and in a synthesizing
  build lays out pipelinable functions along a time axis.
- **find instance** searches instance names, **source** opens the function in VS Code
  (Ctrl- or Cmd-click a block for its call site), and **copy as Mermaid** copies the view
  as a Mermaid `flowchart` for a README, as in the
  [RISC-V library guide](../include/pypeline/riscv/pypeline_riscv_guide.md#the-datapath).

The page does not show the inside of AUTO_PIPELINE or AUTO_FSM implementations; an
AUTO_FSM call site is one block. C designs get the same page. To share the diagram, send
`diagram.html` alone: it needs no other file and loads nothing from the network, but it
contains the build machine's file paths and the design's names.

### Using the output in an existing project

The simplest and most flexible way to use Pypeline is to add only the generated VHDL to
an existing bitstream build flow. Add the files listed in `vhdl_files.txt`, plus
whatever tool-specific file the backend generates:

| Backend | Generated files to use |
|---|---|
| Xilinx Vivado | `read_vhdl.tcl` |
| Intel Quartus | `pipelinec_top.qip` Quartus IP file |
| Lattice Diamond | `vhdl_files.txt` and the top module's project file |
| GHDL + Yosys + nextpnr | `vhdl_files.txt` and the top module's build script (`.sh`); an iCE40 `--pins` build also writes `top.asc` and `top.bin` |
| OpenXC7 | `vhdl_files.txt` and the top build script (GHDL/Yosys + nextpnr-xilinx); a `--pins` build also writes `top.fasm`, `top.frames` and `top.bit` |
| Gowin EDA | `vhdl_files.txt` and the top module's build script (`.tcl`) |
| Efinix Efinity | `vhdl_files.txt`, the top module's build script (`.sh`), and project (`.xml`) |
| Cologne Chip toolchain | `vhdl_files.txt` and the top module's build script (`.sh`) |
| PyRTL models | `vhdl_files.txt` and the top module's build script (`.sh`) |

For example, this Vivado Tcl removes all old Pypeline files from a project and adds the
newly generated VHDL:

```tcl
remove_files /home/user/pipelinec_output/*;
source /home/user/pipelinec_output/read_vhdl.tcl;
```

The [pico-ice](#pico-ice-example) and [Arty](#arty-example) examples are complete board
projects built this way, with a Makefile and a Vivado batch script respectively.

### Two builds in one project

Names in the generated HDL are unique within one build only. Two builds can declare the
same entity or package name (every build has a `c_structs_pkg`) with different contents,
and a project holding both then fails, or silently uses one build's text for both.
Giving each build a prefix makes its names its own:

```sh
pypelinec core.py --top core_enc --module_prefix enc_ -D DESIGN=encrypt --verilog
pypelinec core.py --top core_dec --module_prefix dec_ -D DESIGN=decrypt --verilog
```

* **What is renamed:** every entity and package the final files declare, and every
  reference to them (`enc_c_structs_pkg`, and so on), except the `--top` entity, which a
  project instantiates by its own name. With `--verilog`, each Verilog module gets the
  prefix too.
* **Where:** the renamed files are written to `<out_dir>/<top>/vhdl/`, and
  `vhdl_files.txt`, `read_vhdl.tcl` and `pipelinec_top.qip` list that directory. The build
  itself keeps the unprefixed names, so a prefix costs no re-synthesis.
* **Choosing the prefix:** a letter, then letters, digits and single underscores
  (`enc_`), unique to each build in your project; keep each build's `--top` unique too.
* **Hand-written wrappers** name a build's package with the prefix
  (`use work.enc_c_structs_pkg.all;`). Type names have no prefix, so a wrapper using two
  builds' packages names a shared type through its package
  (`work.enc_c_structs_pkg.<type>`). A VHDL-only project can instead skip the prefix and
  compile each build into a library of its own.

### Full bitstream builds: `--pins`

Some backends can also run the full build through to bitstream generation. Pass the
pin-constraint file with `--pins`. The design's top-level ports have the names in that
file, which can list the whole board: the
[board clock modules](pypeline_guide.md#clock-pins-and-board-clocks) and pin modules under
[include/pypeline/board](../include/pypeline/board) use the board makers' names.
`pypelinec` writes the clock constraint itself. For example, the pico-ice blinky:

```
pypelinec ./examples/pypeline/pico_ice/top.py --comb --syn_tool open_tools --pins ./examples/pypeline/pico_ice/ice40.pcf
```

* The build ends with `Bitstream: <path>`. An identical later build is up to date and
  prints the path again.
* A build that misses timing exits with an error and writes no bitstream. The design is
  timed once more with the board's pins, so a clock can miss there that met its rate in
  the build's earlier timing runs.
* A build that can't give a bitstream stops before any synthesis: `--pins` with
  `--no_synth` or `--yosys_json`, or with a tool that has no bitstream flow. The error
  names the tools that have one for the part. For the others, add the generated files to
  [your own project](#using-the-output-in-an-existing-project).

The tools with a bitstream flow:

* **iCE40 with the open tools**: Pass a `.pcf` pin file, and `--syn_tool open_tools` if
  Lattice Diamond is also installed. nextpnr places the design on those pins and `icepack`
  writes `<out_dir>/top/top.bin`. A port that the file leaves out is an error.
* **Gowin EDA**: Pass a `.cst` pin-mapping file. By default the flow writes a `top.fs`
  bitstream to a directory like `<out_dir>/top/impl/pnr/`.
  * Test: `pypelinec ./examples/tool_tests/gowin_bitstream.c --pins ./examples/gowin/blink.cst`
* **OpenXC7**: Pass an `.xdc` pin/IO-standard file, an explicit XC7 part, and
  `--syn_tool open_tools`. The flow runs nextpnr-xilinx, converts its FASM output with
  Project X-Ray, and writes `<out_dir>/top/top.bit`.
  * Test: `pypelinec ./examples/pypeline/blink.py --part xc7a35tcpg236-1 --syn_tool open_tools --pins ./src/tests/pypeline_tests/constraints/openxc7_basys3_blink.xdc`

A build that misses a timing goal writes no bitstream and exits with an error. With
OpenXC7 that includes the final run, the only one that places the board's pins: it can
miss a goal that the runs before it met. With `--comb` only the final run is checked.
For Gowin only the synthesis estimate is checked, not the routed design
([#499](issues_inventory.md#issue-499)): open the routed timing report in
`<out_dir>/top/impl/pnr/` after a build.

## Set up your tools

### Requirements

The `pypelinec` tool is pure Python. It only needs extra setup for the synthesis and
simulation tools it calls. You can run it without an FPGA part or any synthesis tool
installed, but then you get no automatic pipelining or timing feedback: only plain
generated VHDL, as in `--comb --no_synth` mode.

Only Linux environments are supported. C designs also need a C preprocessor (`cpp`)
installed; Python designs do not.
Native Windows and [Mac](https://github.com/JulianKemmerer/PipelineC/issues/286) support
still needs work. On those systems, run Pypeline and the synthesis/simulation tools inside
a Linux virtual machine or [Windows Subsystem for Linux (WSL)](https://docs.microsoft.com/en-us/windows/wsl/about).

[ghdl](https://github.com/ghdl/ghdl), [yosys](https://github.com/YosysHQ/yosys), and
[ghdl-yosys-plugin](https://github.com/ghdl/ghdl-yosys-plugin) are required for `--verilog`
and `--verilator` support.

### Synthesis tools

Install one or more synthesis tools. Each backend first looks for its executable on the
user `PATH`. If it isn't there, it falls back to the path constant at the top of that
backend's source file. Each entry below has a small smoke-test design under
[`examples/tool_tests/`](../examples/tool_tests). See
[Synthesis backends and target selection](#synthesis-backends-and-target-selection)
for which part selects which tool.

* **Xilinx Vivado**: Finds `vivado` on the `PATH`. Failing that, set the `XILINX_VIVADO`
  environment variable (a path like `/Xilinx/Vivado/2019.2`) or edit the `VIVADO_DIR`
  constant in [VIVADO.py](../src/VIVADO.py).
  * Test: `pypelinec ./examples/tool_tests/vivado.c`
* **Intel Quartus**: Finds `quartus_sh` on the `PATH`, or edit the `QUARTUS_PATH` constant in
  [QUARTUS.py](../src/QUARTUS.py).
  * Test: `pypelinec ./examples/tool_tests/quartus.c`
* **Lattice Diamond**: Finds `diamondc` on the `PATH`, or edit the `DIAMOND_PATH` and
  `DIAMOND_TOOL` constants in [DIAMOND.py](../src/DIAMOND.py).
  * Test: `pypelinec ./examples/tool_tests/diamond.c`
* **GHDL + Yosys + ghdl-yosys-plugin + nextpnr**: The easiest install without Nix is
  the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (or use
  [`nix-shell nix/dev-shell.nix`](../nix/dev-shell.nix)). Pypeline checks an explicit
  `OSS_CAD_SUITE` environment variable first if set, then `PATH` (for `yosys`, preferring
  a build with GHDL plugin support), then the default `OSS_CAD_SUITE` install path.
  * **Warning:** Tool versions installed with `apt-get` are likely too old to work. If you
    build the tools yourself, use the latest [ghdl](https://github.com/ghdl/ghdl),
    [yosys](https://github.com/YosysHQ/yosys), and
    [ghdl-yosys-plugin](https://github.com/ghdl/ghdl-yosys-plugin).
    [nextpnr](https://github.com/YosysHQ/nextpnr) is needed for automatic pipelining.
  * Older `ghdl` versions do not support the `IEEE` `float` library.
  * Yosys fails to load the `ghdl` shared library if `ghdl-yosys-plugin` isn't installed.
  * Test: `pypelinec ./examples/tool_tests/open_tools.c`
* **OpenXC7 (open-source Xilinx 7-series flow)**:
  * Set `OSS_CAD_SUITE` to a current
    [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (or put Yosys + GHDL on `PATH`).
  * Set `OPENXC7` to an OpenXC7 bundle, or edit the `OPENXC7_PATH` default in
    [OPEN_TOOLS.py](../src/OPEN_TOOLS.py):
    * [FPGAwars/OpenXC7 prebuilt releases](https://github.com/FPGAwars/tools-openxc7/releases).
    * [openXC7/toolchain-installer](https://github.com/openXC7/toolchain-installer) for a source build.
    * A FPGAwars bundle ships no chipdbs: each part's is a separate download. The bundle's
      `XILINX-PARTS-INDEX.json` names the file (`asset`) and the release it is in
      (`release-tag`). Download it from
      `https://github.com/FPGAwars/tools-openxc7/releases/download/<release-tag>/<asset>`
      and unpack it into the bundle's `chipdb/`, with `tar -xzf <asset> -C chipdb`. An Arty
      A7-100T needs the asset for `xc7a100tcsg324`. A chipdb from another release is
      rejected.
    * `OPENXC7_CHIPDB` and `PRJXRAY_DB_DIR` override nonstandard chipdb/database layouts.
    * The chipdb must be the part's own package: `xc7a35tcpg236.bin` for
      `xc7a35tcpg236-1`. To use a chipdb named only by device, such as the
      `xc7a35t.bin` the nextpnr-xilinx README builds, set `OPENXC7_CHIPDB` to that file.
  * Smoke test: `pypelinec ./examples/pypeline/blink.py --part xc7a35tcpg236-1 --syn_tool open_tools --comb`
* **Gowin EDA**: Finds `gw_sh` on the `PATH`, or edit the `GOWIN_PATH` constant in
  [GOWIN.py](../src/GOWIN.py).
  * Test: `pypelinec ./examples/tool_tests/gowin_pipeline.c`
* **Efinix Efinity**: Finds `efx_run.py` on the `PATH`, or edit the `EFINITY_PATH` constant in
  [EFINITY.py](../src/EFINITY.py).
  * Test: `pypelinec ./examples/tool_tests/efinity.c`
* **Cologne Chip toolchain**: Finds `p_r` on the `PATH`, or edit the `CC_TOOLS_PATH` constant
  in [CC_TOOLS.py](../src/CC_TOOLS.py). Either way, Pypeline expects an extracted
  `cc-toolchain` directory from the
  [most recent build](https://www.colognechip.com/programmable-logic/gatemate/gatemate-download).
  * Test: `pypelinec ./examples/tool_tests/cc_tools.c`
* **PyRTL models**: Install the Python packages `pyrtl` and its dependency `pyparsing`. These
  models are the default when no part is specified.
  * Test: `pypelinec ./examples/tool_tests/pyrtl.c`
* **sky130 device models**: Built in. Select them with `--syn_tool device_models` or
  `PART("sky130")`. They use the GHDL/Yosys tools listed above.

### Simulation tools

These are only needed for `--sim` runs (see [Simulation](#simulation)):

* **Native Python**: No install or setup needed. `--sim` with no simulator selected uses
  the native simulator.
* **Modelsim**: Install Modelsim, then put `vsim` on the `PATH` or edit the `MODELSIM_PATH`
  constant in [MODELSIM.py](../src/MODELSIM.py). Use `--modelsim`.
* **Verilator or CXXRTL**: The easiest install without Nix is the
  [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (or use
  [`nix-shell nix/dev-shell.nix`](../nix/dev-shell.nix)). Pypeline checks an explicit
  `OSS_CAD_SUITE` environment variable first, then `PATH`, then the default `OSS_CAD_SUITE`
  fallback. Use `--verilator` or `--cxxrtl`.
* **cocotb + GHDL**: Follow the [cocotb install instructions](https://docs.cocotb.org/);
  cocotb 1.x and 2.x both work. GHDL is currently the only simulator supported, and `ghdl`
  must be on the `PATH`. Use `--cocotb --ghdl`.
* **GTKWave** (optional): Views waveforms (`--wave`), as does
  [Surfer](https://surfer-project.org/). Its `vcd2fst` must be on the `PATH` for native
  simulation to write `.fst` files.

### Environment variables

These describe the machine and its tools, not the design. A design's own choices are
[`-D` parameters](#design-parameters--d).

| Variable | Sets |
|---|---|
| `XILINX_VIVADO` | Vivado install root, when `vivado` is not on the `PATH` |
| `OSS_CAD_SUITE` | Explicit OSS CAD Suite root, overriding `PATH` (Yosys, nextpnr, GHDL, Verilator, ...) |
| `OPENXC7` | OpenXC7 bundle root (nextpnr-xilinx) |
| `OPENXC7_CHIPDB`, `PRJXRAY_DB_DIR` | Nonstandard OpenXC7 chipdb and Project X-Ray database locations |
| `PYPELINEC_YOSYS_GHDL_PLUGIN` | Yosys GHDL plugin module to load (default `ghdl`, falling back to `ghdl` if incompatible) |
| `PYPELINEC_SKY130_LIB_PATH` | A sky130 liberty file other than the vendored one |
| `PYPELINEC_OPEN_TOOLS_SEED` | nextpnr placement seed (default 1) |
| `PYPELINEC_CACHE_DIR` | Root of the shared built-in operator delay/area cache (default: `cache/` in the checkout) |
| `PYPELINE_SIM_SOFT_OPS` | Which software operator models native simulation executes (see [Simulation](#simulation)) |

### Nix

To run the test suite with Nix, enter the self-contained dev shell from the repo root ([nix/dev-shell.nix](../nix/dev-shell.nix)):
```
nix-shell nix/dev-shell.nix
```
It provides Python 3 with `pyrtl`, `cocotb`, `numpy`, `matplotlib`, `pytest`, GHDL, Yosys + the GHDL plugin, `nextpnr`, Verilator, `gcc`/`cpp`, `ruff`, and `riscv32-none-elf-gcc`.

For a packaged `pypelinec` CLI install limited to the core PyRTL + GHDL + Yosys flow (the same flow tools like [Latchup.app](https://latchup.app) are built around), use [`default.nix`](../default.nix) / [`nix/package.nix`](../nix/package.nix):
```
nix-build default.nix
export PATH=$PATH:$(pwd)/result/bin
pypelinec examples/pypeline/blink.py --comb   # runs the real PyRTL+GHDL+Yosys flow
# can specify --syn_tool device_models (or source code PART('sky130')) to use an alternative ASIC timing model instead
```
