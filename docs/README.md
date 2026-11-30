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

On Linux, clone the repo and put `pypelinec` on your `PATH`:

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

Example console output: (final product is VHDL/Verilog files)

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
  it a [single-cycle RISC-V CPU](../examples/pypeline/riscv/README.md) that runs C
  firmware and upstream ISA tests, with a UART console and optional machine-mode
  traps and CSRs.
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
hardware: an `if` on a hardware value becomes a MUX, compile-time loops are unrolled,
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
100 MHz clock to `CLK100MHZ`. Designs on more than one clock are described in the guide's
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
Libraries can also define [custom operators](pypeline_guide.md#custom-operators), allowing
a reusable type to carry an implementation rather than forcing every design to
reconstruct it from low-level wires.

This elaboration model goes beyond a fixed set of HDL `generate` constructs: Python code
can define new hardware abstractions, and those abstractions compose with the same
functions, structs, arrays, streams, and interfaces used by hand-written Pypeline logic.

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

**Multi-cycle paths.** The test design
[auto_multi_cycle_sweep_design.py](../src/tests/pypeline_tests/inst/auto_multi_cycle_sweep_design.py)
puts a 16-round add/xor mixing chain behind `make_stream_auto_multi_cycle`, with a 100 MHz
goal on an Artix-7 with Vivado. The compiler measures its launch-to-capture
path (~56.5 ns, too slow for one 10 ns cycle), raises the multi-cycle count from
1 to 6 cycles, elaborates the design again with 6, and a confirmation run passes:

```
Synthesizing function: func_mcp_func_pypeline_design_mix_latency_None_start_latency_None_max_latency_None_sd46bd87df9db [stream_multi_cycle.py:168] (AUTO_MULTI_CYCLE endpoint evidence)
...
[sweep] AUTO_MULTI_CYCLE pypeline_design_mix_mcp: isolated endpoints ~56.528 ns raw; provisional seed 1->6
...
[sweep] AUTO_MULTI_CYCLE pypeline_design_mix_mcp (unconstrained): 6 cycle(s) constrained on 1 multi-cycle path(s)
...
================== AUTO_PIPELINE Pass 2: Re-elaborating with Discovered Latencies ================================
AUTO_MULTI_CYCLE pypeline_design_mix_mcp: 6 cycles
...
Running confirmation synthesis with pipelining pinned from the previous pass...
...
PASS auto_multi_cycle_sweep_main: 106.15 MHz vs 100.00 MHz goal; worst reported path (confirmation run)
```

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
  Artix-7 FPGA, built with Vivado. Example: [examples/pypeline/arty](../examples/pypeline/arty).

### Video

[![PipelineC overview video](https://img.youtube.com/vi/wWdvuAQXeS0/0.jpg)](https://www.youtube.com/watch?v=wWdvuAQXeS0)

The video walks through this flow with the PipelineC C front end. The board, tool and
timing steps are the same for Pypeline.

### Recommended Approach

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
* Xilinx FPGAs: [Vivado](https://www.xilinx.com/support/download.html) download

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
reset ([Resets](pypeline_guide.md#resets)), as both board examples' `top.py`
([pico-ice](../examples/pypeline/pico_ice/top.py), [Arty](../examples/pypeline/arty/top.py))
do.

#### Synthesis and place-and-route reports

Synthesis converts HDL into a netlist of FPGA elements, and place and route finds
positions for those elements and connects them. The timing `pypelinec` reads comes from
the same reports you will see when building a bitstream for a board, so it pays to be
familiar with them.

##### Resources

Synthesis tells you how your HDL compiled down into FPGA resources. The
[pico-ice blinky](../examples/pypeline/pico_ice/top.py) uses a handful of lookup tables
(LUTs), carry logic and flip-flops (FFs), plus the PLL:

* [yosys](https://github.com/YosysHQ/yosys)'s `stat` command prints a resource summary
  like so:

```
   Number of cells:                121
     $scopeinfo                     10
     SB_CARRY                       30
     SB_DFF                          2
     SB_DFFESR                       1
     SB_DFFSR                       32
     SB_LUT4                        45
     SB_PLL40_PAD                    1
```

* [nextpnr](https://github.com/YosysHQ/nextpnr) prints something similar:

```
Info: Device utilisation:
Info:              ICESTORM_LC:      50/   5280     0%
Info:             ICESTORM_RAM:       0/     30     0%
Info:                    SB_IO:      26/     96    27%
Info:                    SB_GB:       2/      8    25%
Info:             ICESTORM_PLL:       1/      1   100%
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
  board build that misses timing stops the same way, ex. the pico-ice Makefile with
  `PLL_CLK_MHZ=100.0`:
  `ERROR: Max frequency for clock 'pll_clk_$glb_clk': 59.73 MHz (FAIL at 100.00 MHz)`.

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

Both example projects run `pypelinec` with `--comb --no_synth`, which only writes the
VHDL; removing those flags adds [timing feedback](#measures-timing-with-a-synthesis-tool)
and [automatic implementation adjustments](#automatically-adjusts-implementations-hls-like). The tools' reports are
described in [Synthesis and place-and-route reports](#synthesis-and-place-and-route-reports).

#### pico-ice Example

The [pico_ice](../examples/pypeline/pico_ice) example is based on the original
`ice_makefile_blinky` example, modified to include Pypeline in the build flow as described
in its [README](../examples/pypeline/pico_ice/README.md) file.

* [top.py](../examples/pypeline/pico_ice/top.py) is the Pypeline design: the logic for
  counting off to blink an LED, plus its top-level IO (ex. which pin is the LED). Its
  `Input[T]`/`Output[T]` names must match the `.sv` wrapper and `.pcf` files below, and
  `make_clock` names its clock port `pll_clk` to match the PLL output in the wrapper.
* [vga_top.py](../examples/pypeline/pico_ice/vga_top.py) is another design for the same
  flow: a VGA test pattern on a VGA PMOD, using the `board.pico_ice.vga_pmod01` module
  for its PMOD pins (`make clean all PYPELINE_TOP_FILE=vga_top.py`).
* [i2s_rx_eth_tx](../examples/pypeline/pico_ice/i2s_rx_eth_tx/i2s_rx_eth_tx_top.py) sends
  audio from an I2S PMOD as Ethernet frames through an RMII PHY, on two clocks. It is the
  Pypeline version of the old PipelineC
  [i2s_rx_eth_tx](../examples/pico-ice/ice_makefile_pipelinec/i2s_rx_eth_tx/i2s_rx_eth_tx_top.c)
  design, with the I2S and Ethernet libraries in
  [include/pypeline/i2s](../include/pypeline/i2s) and
  [include/pypeline/net](../include/pypeline/net); see its
  [README section](../examples/pypeline/pico_ice/README.md#i2s-audio-to-ethernet).
* [top.sv](../examples/pypeline/pico_ice/top.sv) is the wrapper around the Pypeline
  generated code, where things like PLL modules are instantiated.
* [ice40.pcf](../examples/pypeline/pico_ice/ice40.pcf) is the pinout for this design.
* The [Makefile](../examples/pypeline/pico_ice/Makefile) runs `pypelinec`, `icepll` for
  the PLL, GHDL+yosys for synthesis, nextpnr for place and route, and `icepack` for the
  bitstream, then can upload it to the board with `make prog_pico` (`make prog_pico2`
  for the pico2-ice).
* The full build and program can be done like so:
  `make clean all OSS_CAD_SUITE=/path/to/oss-cad-suite && make prog_pico OSS_CAD_SUITE=/path/to/oss-cad-suite`

#### Arty Example

The [arty](../examples/pypeline/arty) example uses the same pieces in a Vivado flow, as
described in its [README](../examples/pypeline/arty/README.md) file.

* [top.py](../examples/pypeline/arty/top.py) is the Pypeline design: blinking RGB LED 0,
  plus a VGA test pattern on a VGA PMOD in headers JA and JB. It imports
  `board.arty.part35t` to set the FPGA part and `board.arty.vga_pmod_ja_jb` for the PMOD
  pins. Its top-level IO must match the `.vhd` wrapper and `.xdc` files below.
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
* The full build and program can be done like so: `make clean all && make prog`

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

This section owns tool invocation and generated artifacts. Source syntax and semantics
belong in the [Pypeline HDL Language Guide](pypeline_guide.md).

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

- **Repeat `-D` for each value.** A bare `-D NAME` means `True`.
- **Undeclared names.** A name no `param()` declares becomes a global the design reads by
  name, like a C preprocessor macro.
- **Unused names.** A name the design never uses stops the build, with suggestions.
- **Bad values.** A bad value stops the build before elaboration, naming the parameter,
  the value, where it came from and the declaration line.
- **Recorded values.** The build prints every parameter's value and its source (`-D`,
  environment or default) after importing the design. It also records them in
  `<out_dir>/source_provenance.json` under `design_params`.
- **Shared by every pass and simulation.** Values are fixed for the whole build. Every
  re-elaboration pass and the simulation of a `--sim` build see the same values.

### Automatic pipelining
**Quickly render basic un-pipelined combinatorial logic VHDL:**
```
pypelinec ./examples/pypeline/pipeline.py --comb
```
**To produce a pipeline that meets timing at operating frequency `F`**:

* First [have tools installed](#set-up-your-tools).
  * Or use `PART("sky130")` / `--syn_tool device_models` to use a custom internal ASIC timing model.
* Then give the target frequency and FPGA part on the command line:
  * `-D MHZ=F` sets the clock rate. In [`pipeline.py`](../examples/pypeline/pipeline.py), `@MAIN(MHZ)` says the `my_pipeline` function is a single top level `@MAIN` function intended to run at `F`MHz, read from a [build parameter](pypeline_guide.md#build-parameters-param-and--d) that defaults to 90 — see [Top-Level Entry Points](pypeline_guide.md#top-level-entry-points).
  * `--part LFE5UM5G-85F-8BG756C` selects the `ghdl+yosys+nextpnr` `ECP5U` flow.
  * Or name the tool instead and let it pick its own default part: `--syn_tool quartus`. A design can also fix these in its source with `PART(...)` / `SYN_TOOL(...)` — see [FPGA target device](pypeline_guide.md#fpga-target-device).

* Since `my_pipeline` is a pure function the Pypeline tool will auto-pipeline the function to meet the target operating frequency.
```
pypelinec ./examples/pypeline/pipeline.py --part LFE5UM5G-85F-8BG756C -D MHZ=F
```

**To produce a pipeline of user selected `N` clock cycles** (N+1 total stages) run this command:
```
pypelinec ./examples/pypeline/pipeline.py --coarse --sweep --start N --stop N
```

**For fast iteration**, to see a pipelined result quickly without waiting on
sweep synthesis (timing is not verified -- raise the `@MAIN` mhz target for
more stages) or on hierarchical delay measurement:
```
pypelinec ./examples/pypeline/pipeline.py --no_sweep --no_hier_syn
```

### Simulation

Use native strict simulation for fast source-level tests, then include at least one
generated-VHDL check for every reusable block. Native simulation cannot expose
VHDL-only identifier restrictions, unknown-value warm-up or raw-VHDL mismatches.

```sh
# Native source simulation for a fixed number of cycles
pypelinec examples/pypeline/blink.py --sim --comb --run 10

# Run until source calls sim_finish()
pypelinec design_tb.py --sim --comb --run all

# Simulate generated VHDL through cocotb + GHDL
pypelinec design_tb.py --sim --comb --cocotb --ghdl --run all

# Run the language guide's VGA example for one 800x525 frame
pypelinec examples/pypeline/vga_test_pattern.py --sim --comb --run 420000
```

`pypelinec DESIGN.py --sim --run N` simulates the final, possibly automatically
adjusted implementation. Add `--comb` to simulate the source
without running automatic implementation first. With no external simulator selected,
Pypeline uses its native Python simulator in strict, width-accurate mode. It prints a
clock cycle counter and any `sim_print` output, ex. for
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

For lower-level native-simulator control:

```sh
python3 src/pypeline_sim.py DESIGN.py --run 1000 --mode strict
```

| Mode | Behavior |
|---|---|
| `strict` (default) | Typed values with masking/sign behavior at every operation and assignment |
| `loose` | Typed `SimVal` values and bit indexing, without arithmetic-width masking |
| `raw` | Plain Python integers for maximum speed; no casting and no reliable bit indexing on arithmetic results. A struct or array local stops the run, `make_stream_fifo`'s included ([known issue](issues_inventory.md#41-415i415---mode-raw-native-simulation-crashes-on-struct-and-array-locals)) |

The direct simulator accepts a numeric cycle count or `all` to run until
`sim_finish()` (subject to its safety cap). `pypelinec --sim` currently always uses
strict mode.

A design's `@initial(sim=True)` / `@final(sim=True)` hooks run once before the first
clock and once after the last, with every simulator (native or cocotb+GHDL, `--comb`
or not). The final hooks run however the run ended, which makes them the place for
end-of-run checks. The bare decorators have the same simulation-only meaning. See
[`@initial` / `@final`](pypeline_guide.md#initial--final--startend-of-run-hooks).

`PYPELINE_SIM_SOFT_OPS` controls whether matcher-registered operators execute their
structural implementation during native simulation. Leave it unset (or set `all`/`1`)
to dispatch every registered operation, use `none`/`0` for the faster built-in
value-equivalent paths, or provide a comma-separated list such as
`NEGATE,LT,LTE,GT,GTE`. Source can make the same choice with
`set_sim_soft_ops(spec)` before simulation; it does not change elaborated hardware.

#### VHDL (cocotb+GHDL) simulation: `--cocotb --ghdl`

Passing `--cocotb --ghdl` on the `pypelinec` command line elaborates the design to VHDL
and simulates it with a real GHDL simulator via cocotb, instead of using the native
Python simulator. Use this when you need cycle-accurate confirmation against the actual
generated VHDL (e.g. verifying a `vhdl()` passthrough or a hand-written `@sim_model`
really matches its hardware), or when a design uses a feature the native simulator
doesn't model yet.

`pypelinec` writes a template cocotb testbench that drives the clock and prints the cycle
count along with `sim_print` output, ex.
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

The template drives only the clock, so any other inputs stay undriven ('U').
Native simulation reads the same undriven inputs, `Input[T]` wires and `@MAIN`
arguments, as zero, so the two simulations can differ on a design that depends on them.
`--makefile FILE` supplies an existing simulator Makefile instead of the generated one.
Without [`--wave`](#waveforms), the simulation also writes a standard `.vcd` waveform
file, `<out_dir>/cocotb/top.vcd`, for viewers like
[GTKWave](https://gtkwave.github.io/gtkwave/) and
[Surfer](https://surfer-project.org/). For the counter, `counter_return_output` is always
`the_counter_reg` plus one, from the adder before the output port:

![Waveform of the counter: clk_25p0, counter_debug, counter_return_output, and the_counter_reg inside the counter instance, counting up each clock cycle](images/counter_waveform.svg)

For designs with automatic latency, omit `--comb` from both native and generated-VHDL
simulation and reuse or copy a warm output directory so both runs see the same converged
implementation. Pair hand-written `vhdl()` with `@sim_model`; use the cycle-diff tool
below when their timing may disagree.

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
path below the top scope matches the glob: `<module>/<wire>`, with each `.` in the
module's name as `_` (the hardware's name prefix), or `<wire>` for a `Wire` of the
top-level file. `*` matches any characters, `/` included, so `'*'` adds every `Wire`.
`python3 src/pypeline_sim.py DESIGN.py --run N --wave FILE` takes the same two flags.
With `--makefile`, `--wave` is refused: set GHDL's waveform option in your Makefile's
`SIM_ARGS` instead.

A native waveform takes one clock period per cycle at 1 ps resolution: cycle N's values
change at N·P, where the clock rises, and the clock falls half a period later. A run
ended by `sim_finish()` includes its last cycle, and a run that fails still leaves the
waveform of its complete cycles. The cocotb testbench's first clock edge is at 1 ps, so
from cycle 1 on, GHDL's waveform runs P − 1 ps ahead of native simulation's.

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

`src/pypeline_sim_debug.py` runs a testbench both ways — native sim, and `--cocotb
--ghdl` VHDL sim — and diffs their `sim_print(..., debug=True)` output cycle by cycle.
It exists to localize *cycle-timing* mismatches (data correct, but arriving on the
wrong clock cycle) that ordinary `sim_assert`s don't catch. Invoke it exactly like
`pypelinec ... --sim ...`; it adds `--cocotb --ghdl` itself for the VHDL run:

```
pypeline_sim_debug.py ./src/my_design_tb.py --sim --comb --run all   # comb compare
pypeline_sim_debug.py ./src/my_design_tb.py --sim --run all          # PIPELINED compare
```

`--comb` runs compare zero-latency native sim against comb VHDL, concurrently. Without
`--comb`, the tool first does a single build-only pass into `<out_dir>/build`, then
runs the native and VHDL `--sim` invocations concurrently, each in its own copy of that
warm directory (`<out_dir>/native`, `<out_dir>/vhdl`), so both converge on the same
discovered pipeline latencies. The build is repeated only if installing a discovered
latency changes the realized pipeline shape; both simulator directories are copied from
the same converged build, so native and VHDL compare the same implementation.

There are three constraints on a pipelined (non-`--comb`) compare:
- **Valid-gate every probe.** VHDL pipeline registers read `'U'` during warm-up; native
  delay lines start at typed zeros — an un-gated data print can never match there. Gate
  on a valid bit carried through the same pipeline.
- **Probe from stateful code, not inside the pipelined comb.** A print inside a
  pipelined region fires at stage-0 timing natively but at its retimed stage in VHDL.
- **Use global wires only in the pipelined function's own body.** Native sim models a
  pipelined function's non-`VOLATILE` globals there exactly, and stops with
  `SimPipelineModelError` otherwise (see the guide's
  [Global wires in pipelined code](pypeline_guide.md#global-wires-in-pipelined-code)).

The tool reports the first cycle where the two runs' debug-tagged lines differ, plus
the total mismatch count, and exits non-zero on any mismatch. Full raw stdout from both
runs is always saved to `<out_dir>/native.log` and `<out_dir>/vhdl.log` (`--out_dir`
defaults to a fresh `./pypeline_sim_debug_out_<design>_<pid>` directory if not given).
On mismatch, the tool also prints a side-by-side dump of both runs' debug-tagged lines
for `--context` cycles before and after the first divergence (default 10; pass
`--context 0` to suppress it). `--wave FILE.vcd` (or `.fst`) records both runs'
[waveforms](#waveforms), as `<out_dir>/native.vcd` and `<out_dir>/vhdl.vcd`, since the two
run at once; `--wave_signals` goes to the native run. See the guide's
[`sim_print(..., debug=True)`](pypeline_guide.md#sim_print-debugtrue--tagged-prints)
section for how to tag prints for this tool.

### Output directories: `--out_dir`

`--out_dir <path>` sets the build/simulation output directory explicitly (VHDL, logs,
timing-params caches, etc.), instead of a freshly generated default directory.

A build leaves several kinds of results behind. Each has one job:

| Result | Where | Used for |
|---|---|---|
| Synthesis logs | the output directory; with `--syn_cache`, the shared store | Reused whenever a later run synthesizes exactly the same inputs, in any output directory sharing the store |
| Latency memory (`latency_memory.json`, store pieces) | the output directory; the store | Starting depths, counts, locks and MAIN implementations for later builds of unchanged hardware. Synthesis confirms every reuse |
| AUTO_FSM search results (`auto_fsm_searches/`, store `auto_fsm/`) | the output directory; the store | A later build that schedules an FSM from identical inputs (its own function and the alternatives it considers, the delays and cached measurements it reads, the clock goal, its carried schedule and the compiler) reuses the result instead of searching again. Editing another FSM's function, or code no FSM uses, keeps it |
| `latency_profile.json` | the output directory | What the build built for each AUTO_PIPELINE / AUTO_MULTI_CYCLE. Keep a copy to pass as `--latency_hints` |
| `--latency_hints FILE` | a file you keep | Starting latencies only, like `start_latency=` |
| `built_hardware.json` | the output directory, once the build met timing | The finished hardware and the inputs that built it: a testbench simulated in this directory runs on it without any build, and the same build again has nothing to do |

Only the last one fixes the hardware. The others make the next build cheaper, and
that build still synthesizes and sweeps the top you give it.

- **Nothing changed, nothing runs.** The same build command on the same `--out_dir`
  again, after a build that met timing, prints `Up to date: ...` and does nothing: no
  elaboration, search or synthesis. It is the same build when the design sources the
  build read (its Python files, and the files its import declares with `depends_on`),
  the `-D` values, the build options (not `-j`, `--out_dir`, `--syn_cache` or
  simulation options), the compiler's own code and its `PIPELINEC_*` / `PYPELINEC_*` /
  `PYPELINE_*` environment variables are all unchanged. Anything else builds again,
  and the build first says what changed. A design that reads a ROM image, or compiles
  firmware, while it is imported declares those files, so editing them builds again
  ([Code that runs during design import](pypeline_guide.md#code-that-runs-during-design-import)).
  `--rebuild` builds anyway, for example after upgrading the synthesis tool or
  changing a file the design reads without declaring it, which the comparison does not
  cover. A `--sim` of that same top still builds; simulate a separate testbench file
  instead to skip the build
  ([Simulating a testbench on built hardware](#simulating-a-testbench-on-built-hardware)).
- **Reusing a warm directory.** A later invocation pointed at the same `--out_dir`
  that does need to build reuses the earlier run's warm sweep/build results instead of
  paying for them again. So does an invocation pointed at a copy of that directory.
- **One process at a time.** Never run two invocations in one `--out_dir` at the same
  time. To run several from the same warm results, give each its own copy.
- **Example.** The cycle-diff tool uses separate copies of one warm directory so its
  native and VHDL runs agree on the same discovered pipeline latencies.
- **Resuming.** If a run stops before it finishes, rerun it with the same `--out_dir` to
  pick up where it left off. This helps with large designs and long synthesis sweeps.
- **Reusing after edits.** A synthesis log is reused only for exactly the same inputs:
  HDL bytes, constraints, part, tool and recipe.
  - **Edits.** After you edit the design, each log whose inputs changed is set aside
    (`<log>.stale`) and re-run, and the build says which input changed. Generated
    VHDL is rewritten whenever its content changes.
  - **Interrupted runs.** A run stopped during synthesis leaves a log with no input
    record, and the next run sets it aside the same way.
  - **Vivado** keeps its stricter rule: an errored or incomplete log stops the build
    until you move that exact log aside. See
    [SYN_DESIGN.md](SYN_DESIGN.md#synthesis-logs-in-the-output-directory).
- **Sharing results between directories.** `--syn_cache DIR` adds a store that any
  number of output directories share. A run whose exact inputs were synthesized for
  another directory, or another build profile, reuses that result instead of
  re-synthesizing. Entries are validated in full on every use. `--syn_cache_prune DAYS`
  drops entries unused for that long, and deleting the store is always safe. See
  [SYN_DESIGN.md](SYN_DESIGN.md#shared-synthesis-store---syn_cache-dir).
- **Measurements instead of estimates.** Before estimating a function's delay or area,
  a build checks the output directory and the store for an earlier synthesis of that
  function's exact inputs, and uses it if found. It never runs the tool just to look.
  A plan can therefore depend on what earlier builds left behind;
  `--no_stored_measurements` turns this off. See
  [SYN_DESIGN.md](SYN_DESIGN.md#stored-measurements).
- **Estimated primitive widths.** A built-in add, subtract, equality or bitwise
  operator at a width this tool and part haven't measured is estimated from the
  widths they have, instead of synthesized on its own. AUTO_FSM still measures an
  estimate close enough to its state budget to change a decision, and full-design
  synthesis checks the result. `--no_primitive_delay_model` turns this off. See
  [SYN_DESIGN.md](SYN_DESIGN.md#shared-operator-cache-cache).
- **Results remembered from earlier builds.** A synthesizing build reuses what
  earlier builds verified, piece by piece: AUTO_PIPELINE depths, AUTO_MULTI_CYCLE
  counts, mini-sweep locks and whole MAIN implementations. A piece is reused only
  for unchanged hardware on the same part and tool, at the same clock goal or as
  the start for a higher one. The output directory's `latency_memory.json` holds
  them, and with `--syn_cache` so does the store, which shares them across output
  directories. Everything reused is confirmed by synthesis. `--latency_hints FILE`
  supplies starting latencies from a file you keep, and `--no_latency_memory` turns
  the memory off. See
  [pypeline_guide.md](pypeline_guide.md#starting-latencies-the-latency-memory-and---latency_hints)
  and [SWEEP_DESIGN.md](SWEEP_DESIGN.md#5-latency-memory).
- **Simulating a testbench on built hardware.** See
  [Simulating a testbench on built hardware](#simulating-a-testbench-on-built-hardware).
- **Default and layout.** Without `--out_dir`, a new output directory is created inside
  the current one. `built_in/` holds the VHDL for built-in operators and muxes, `<top>/`
  (named by `--top`) holds the final top level (and, with `--module_prefix`, the `vhdl/`
  copy of the final files), and code from each source file goes in a
  directory named after that file's path. For example, code from
  `examples/pypeline/blink.py` goes in `examples/pypeline/blink.py/`. This layout may
  change ([#331](https://github.com/JulianKemmerer/PipelineC/discussions/331),
  [#214](https://github.com/JulianKemmerer/PipelineC/discussions/214)). Use the manifests
  in [Generated files and reports](#generated-files-and-reports) rather than relying on it.

### Simulating a testbench on built hardware

Build the design's real top, with its real input and output ports, then simulate its
testbench in that output directory:

```
pypelinec design_top.py --out_dir build_out           # synthesis and the timing sweep
pypelinec design_tb.py --sim --run all --out_dir build_out
```

The second command builds nothing: no elaboration, AUTO_FSM search or synthesis. Native
simulation of the testbench runs with the MAIN latencies, AUTO_PIPELINE depths,
AUTO_MULTI_CYCLE counts, AUTO_FSM schedules and RAM plans recorded in
`build_out/built_hardware.json`, and leaves the directory unchanged.

**Why not build the testbench instead.** A testbench drives the design with constants or
with `@sim_input` values that do not exist in hardware. Synthesis can then remove logic
the testbench never exercises, and a sweep that trusts that timing removes pipeline
stages the real design needs. A region whose own measured delay cannot meet the clock at
the depth it was built, while the design met timing anyway, gets a build warning, and the
latency memory does not remember it.

The simulation stops with an error, instead of guessing, when:
- a source file the build read, or a file its import declared with `depends_on`, has
  changed since (rebuild the top first);
- another version of the compiler built the hardware (rebuild the top first);
- a design parameter both runs declare has a different value;
- the testbench uses an AUTO_PIPELINE, AUTO_FSM, AUTO_MULTI_CYCLE or auto-pipelined RAM
  the build never decided, at the testbench's clock goal when the build built it for
  several goals, or has a `@MAIN` the sweep could pipeline that the build
  never built. A testbench's own processes are
  [simulation-only `@MAIN`s](pypeline_guide.md#simulation-only-mains) (`@MAIN` over
  `@sim_input` or `@sim_output`), which need no build; so do stateful and `@wires` MAINs.
  A tag the built design read but never used, such as a factory's unused alternative,
  is allowed as long as the testbench only reads its `.latency`: it gets the value the
  build read.

This applies to native simulation without `--comb` of a file other than the one built in
that directory. Simulating the built file itself in its own directory builds it again, as
before; `--comb` simulation never builds. To simulate generated VHDL instead
(`--cocotb --ghdl`), build the testbench top in its own output directory.

### Build modes and output options

| Option | Meaning |
|---|---|
| *(no mode flag)* | Run the planned timing-driven pipeline sweep for each eligible `@MAIN` with a clock goal |
| `--comb` | Keep the design combinational and run one timing characterization per clock |
| `--no_synth` | Write the final VHDL and `vhdl_files.txt`. Skip whole-design synthesis and timing-driven pipelining. |
| `--full_hier_syn` | Measure every hierarchy level individually instead of estimating its delay. Opaque `vhdl()` text still starts at zero. |
| `--no_hier_syn` | Estimate hierarchy delays from primitive measurements and disable hierarchical fallback. Automatic multi-cycle and FSM decisions still receive required measurements. |
| `--no_stored_measurements` | Estimate hierarchy delays and areas even when this `--out_dir` or the `--syn_cache` store holds an earlier synthesis of the same exact inputs (by default such a measurement replaces the estimate) |
| `--no_primitive_delay_model` | Synthesize every built-in add, subtract, equality and bitwise operator at an unmeasured width, instead of estimating it from the widths this tool/part has measured |
| `--latency_hints FILE` | Starting latencies for AUTO_PIPELINE / AUTO_MULTI_CYCLE tags, by tag key (a named tag's key is its name): a `latency_profile.json` from an earlier build, or `{"AUTO_PIPELINE": {key: N}, "AUTO_MULTI_CYCLE": {key: N}}`. Each is a start, like `start_latency=`. Repeatable; a result remembered at this goal takes precedence, and one remembered at a lower goal is a floor that a deeper hint starts above |
| `--no_latency_memory` | Neither use nor update the results earlier builds verified (`latency_memory.json` and the `--syn_cache` store's pieces); `latency_profile.json` is still written and hints still apply |
| `--pipeline_min_effort N` | After timing is met, allow up to N additional full-design runs to reduce register count; zero accepts the first passing result |
| `--mult infer\|fabric` | Infer target multiplier/DSP primitives or force multipliers into fabric logic |
| `--verilog` | Convert the final VHDL top to Verilog through GHDL and Yosys |
| `--yosys_json` | Stop after writing the Yosys JSON netlist |
| `--xo_axis` | Write the packaging script for a Vitis AXI-Stream `.xo` IP |
| `--pins FILE` | Supply the pin-constraint file used for the final implementation (see [Full bitstream builds](#full-bitstream-builds---pins)) |
| `--top NAME` | Change the generated top-level module name from `top` |
| `--module_prefix PREFIX` | Start the name of every VHDL entity and package of the final files with `PREFIX` (for example `enc_`), except the `--top` entity, so the output of separate builds can share one project (see [Two builds in one project](#two-builds-in-one-project)) |
| `--rebuild` | Build even when `--out_dir` already holds the timing-met build of this top from identical inputs (by default that build is up to date and nothing runs; see [Output directories](#output-directories---out_dir)) |

`--mux_delay_by_width` and `--no_mux_delay_by_width` force mux timing-cache keys to
include or ignore operand width. The default is backend-dependent: PyRTL uses its
measured width-independent model, while the sky130 device model keys by width.

`-j N` / `--jobs N` limits concurrent synthesis processes, and the worker processes an
AUTO_FSM area search builds its candidates in. Treat it primarily as a memory limit:
each synthesis job is a complete vendor process, and each search worker is a copy of
the compiler. Efinity place-and-route has been observed near 3.7 GB per leaf, so use
`-j 1` on a memory-constrained machine. The AUTO_FSM result is the same at any `-j`.

An implemented netlist with no timing paths is an error, commonly because all logic was
optimized away and no top-level output remains. Mark intentionally path-free source with
`@wires`; otherwise connect an observable output.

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

### Automatic implementation and sweeps

The default planned sweep places cuts through eligible combinational logic and uses
timing feedback to refine the result. Coarse mode instead treats the design as a single
uniform slicing problem:

```sh
# Search a coarse latency range one cycle at a time
pypelinec design.py --coarse --sweep --start 2 --stop 8

# Write only the first planned placement; timing is not verified
pypelinec design.py --no_sweep
```

`--no_sweep` performs zero sweep synthesis iterations and must never be described as a
timing-passing build. The coarse sweep also has a known limitation on designs with many
1–3-bit leaves at high cut counts: it can fail with an interior zero-bit-stage error ([#365](https://github.com/JulianKemmerer/PipelineC/issues/365));
use the default planned sweep for those designs.

Automatic latency values depend on the workflow. A normal timing-driven build starts
`AUTO_PIPELINE(start_latency=S)` at S, discovers the implemented value, and
re-elaborates until every source read of `.latency` agrees with the hardware. A
non-`--comb` native simulation uses that converged configuration. `--comb`,
`--no_synth`, `--yosys_json`, and direct source simulation do not
discover an unconstrained pipeline or FSM latency: `AUTO_PIPELINE`/`AUTO_FSM` read zero
there unless a fixed pipeline latency applies. `AUTO_MULTI_CYCLE` reads `latency=`, else
`start_latency=`, else one. An automatic RAM without a fixed or selected plan uses its
mandatory one-cycle synchronous baseline. Fixed `AUTO_PIPELINE(latency=N)` and RAM
latencies are honored in every mode.

Automatic features add these controls and reports:

- `AUTO_PIPELINE` and `AUTO_MULTI_CYCLE` participate in the latency feedback pass.
  `sweep_history.json` records the actual cuts, constraints, timing measurements, final
  outcome, and confirmation run. Fixed `latency=` remains fixed; `max_latency=` is a hard
  limit.
- `AUTO_COMB_AREA_OPT` and `AUTO_COMB_DELAY_OPT` write
  `auto_comb_area_opt_report.json` / `auto_comb_delay_opt_report.json` and candidate
  source under `auto_comb_opt_generated/`.
- `AUTO_FSM` writes generated implementations, schedules and `.provenance.json`
  source maps under `auto_fsm_generated/` for debugging generated hardware.
  `--auto_fsm_budget_scale` sets the initial fraction of one clock available to a
  state. `--auto_fsm_no_area_sweep`, `--auto_fsm_abstract_area`,
  `--auto_fsm_sweep_debug`, repeatable `--auto_fsm_open SUBSTR`, repeatable
  `--auto_fsm_unshare SUBSTR=N`, and `--auto_fsm_ctl {auto,v3,v2,onehot}` are
  diagnostic/A-B controls; the defaults perform the normal minimum-area search and
  automatically select a control encoding.
- Auto-pipelined RAM plan search supports Vivado and the ECP5 open-tools flow.
  Target-specific BRAM geometry is resolved before choosing plans, including fixed
  latency builds. Passing candidates rank by total latency, then BRAM/LUT/register
  counts; Vivado area ranking counts each RAMB36 as two RAMB18 units and excludes
  the overlapping Block RAM Tile subtotal. Raw Vivado RAMB18/RAMB36/LUT/FF/DSP and
  ECP5 DP16KD/LUT4/DFF counts remain visible in the reports.
  Selected plans also appear in `sweep_history.json`, while
  `auto_pipeline_ram_history.json` records all tried plans, frequencies, resources, and
  the winner. Two-writer inferred memories use a shared variable and separate clocked
  port processes; `--cocotb --ghdl` supplies their required `-frelaxed` option.

### Generated files and reports

The output directory contains intermediate sweep shapes as well as the final design.
Consume the explicit manifests and indexes instead of globbing generated directories:

- `vhdl_files.txt` is the authoritative list of final VHDL sources. It is one
  whitespace-separated line of absolute paths and can be used as a GHDL response-file
  list. The packages come first, but the entity files are not in compile order
  (parents are listed before the entities they instantiate), so give the list to a
  tool that resolves the order itself: `ghdl -i` then `ghdl -m`, a ModelSim project
  with `project calculateorder` (what `--modelsim` does), or Vivado `read_vhdl`.
  Analyzing it one file at a time in list order (`ghdl -a`, bare `vcom`) fails. Do not
  compile a directory glob: it can mix incompatible timing variants left by sweep
  iterations.
- `top/top.vhd` is the stable public top after final timing selection.
  `c_structs_pkg.pkg.vhd` contains translated structs, arrays, enums, and conversions;
  `global_wires_pkg.pkg.vhd` contains shared-global records.
- `name_index.log` maps emitted entities, types, helpers, instances, wires, shortened
  names, source paths/lines, generated sources, and pipeline variants back to Pypeline
  source. Use it instead of parsing a generated identifier or timing hash.
- `diagram.html` is the design diagram: open it in a browser to see the files, MAINs,
  global wires and call hierarchy ([Viewing the design](#viewing-the-design)). Every
  build writes it; a build that stops early leaves none.
- `pypeline_generated_source/` contains navigable Python source for generated interface,
  cast, byte-conversion, and other helper functions.
- `<top>/sweep_history.json` records every whole-design timing iteration and its final
  verified or unverified status.
- `latency_profile.json` (synthesizing builds of Pypeline designs) records what the build
  built for each AUTO_PIPELINE / AUTO_MULTI_CYCLE and whether that met timing. Copy it to
  keep as a `--latency_hints` file. `latency_memory.json` holds the verified results
  (depths, counts, mini-sweep locks, MAIN implementations) later builds reuse; deleting
  it is always safe.
- `built_hardware.json` (synthesizing builds of Pypeline designs that met timing) records
  what native simulation needs from the build: every MAIN latency, AUTO_PIPELINE depth,
  AUTO_MULTI_CYCLE count, AUTO_FSM schedule and RAM plan, the `.latency` values the
  design read for tags it never instantiated, the hashes of the sources the build
  read (including the files its import declared with `depends_on`), and the build's
  other inputs (options, `-D` values, compiler). A testbench
  simulated in this output directory runs on this hardware
  ([Simulating a testbench on built hardware](#simulating-a-testbench-on-built-hardware)),
  and the same build again is up to date
  ([Output directories](#output-directories---out_dir)). A new build in the directory
  removes it first.
- `clock_crossings.log` (and `clock_crossings.json` for scripts) lists every async wire
  leaf and global FIFO of a Pypeline design, with its clocks, kind, hardware, depth and
  source line ([The crossing report](pypeline_guide.md#the-crossing-report)).
- `software/pypeline_host_types.py` is a standalone standard-library-only Python module for
  types registered by byte serialization or `host_export(...)`. Copy it beside host
  software; exported structs are namedtuples with `zero()`, `_replace`, `to_bytes`,
  `from_bytes`, and `BYTE_LENGTH`, while exported enums are `IntEnum`s.
- `software/firmware/` holds the Makefile, sources, generated firmware inputs,
  ELF and any device archive for a RISC-V design that builds firmware during import. Copy this
  project to rebuild the firmware. The [firmware guide](../include/pypeline/riscv/pypeline_riscv_guide.md#building-firmware)
  describes the export.

Timing-specific generated entities are not a stable integration API. Depend on the
stable top, import record declarations from `c_structs_pkg`, or add a small scalar-port
wrapper when external HDL needs a durable boundary.

### Viewing the design

Every build writes `diagram.html` into `--out_dir` and prints its path
(`Design diagram: ...`). It is one self-contained page: open it in any browser,
offline, with nothing to install. Each view is one level of your code's hierarchy,
and by default it is drawn the way you would sketch that block next to a description
of it: the data path between the blocks it calls, named as your code names it, with
the details below one click away.

- **Left pane:** *whole design* and the top `.py` file both open the design view;
  below them are the files the top file imports, each with its `@MAIN`s. Expand a
  MAIN to walk its instance hierarchy.
- **Design view:** the MAINs, global instances, FIFOs and top-level pins, joined by
  the global wires between them. Each wire field is drawn in the direction it flows.
  Pins that an `@wires` I/O MAIN packs into one global wire (the `tdata`, `tkeep`,
  `tlast` and `tvalid` of an AXIS port) are drawn as the one port they form,
  `s_axis`. Click another file to see only its MAINs and what they connect to; the
  banner at the top links back.
- **Function views:** click a MAIN or a block to see that function's graph: its
  inputs on the left, its outputs on the right, and the functions it calls in
  between, each labeled with its latency (`L=n`) and, after synthesis, its measured
  delay. A function returning a struct has an output per field, as a Python function
  returning several values does. Click a block to go down a level, and a global wire
  read or write to jump to the other end of the wire. The breadcrumb and the
  browser's back button go back up. A generated interface function shows the name
  you gave the function it was made from.
- **Wires:** hover an edge to see its wire's name and type, `x: frag_t (290b)`, or
  for an edge that bundles several wires, each of them; the edge lights up, and
  hovering a block lights up all its edges. A wire is named as your code names it:
  `p.second` for a field of a call's result, `o.first` for a field it fills in, a
  variable, or, with no name in the code, by its two ends,
  `make_pair.first → bump.v`. Each edge is labeled with its wires' names, the fields
  of one variable on one line (`result: valid, data`); untick **wire labels** to hide
  the labels, or right-click an edge to hide or show just its label; *filters* picks
  whether a label says the name, the type or both. Types show the names your modules
  give them (`axis_if_t.fwd_t`). An edge through a `Feedback` or a register is
  dashed.
- **Logic blocks:** operators (`+`, `==`, muxes, ...) and registers are grouped:
  each connected cluster of them is one block, a cloud when it is combinational. An
  operator the compiler implements with a call (the default soft comparator for
  `<`) counts as the operator. Hover to see what a block holds.
- **Colors:** one color per clock domain, with a legend. A wire between clock domains
  is red.
- **filters** sets what each view leaves out, by kind: inputs, outputs, registers,
  global wire reads and writes, feedback data, `Feedback` edges, wiring (`@wires`
  functions and MAINs, casts, MAINs and operators with no logic), operators,
  constants, and other files' MAINs. Each kind can be shown, or hidden either with
  its edges passing straight through or with its edges; operators and registers can
  also be grouped. Inputs, outputs, registers, wire reads and writes, and `Feedback`
  edges also choose by [interface](pypeline_guide.md#bidirectional-ports-interface)
  role: forward (streams `{data, valid}` and `.fwd_t`), feedback (`.fb_t`) or plain.
  So *inputs: hide, all but forward* keeps only the stream inputs. By default:
  - feedback data (an interface's `ready`, whatever carries it) is hidden, and so is
    a `Feedback` edge carrying an `.fb_t`, while forward data fed back to an earlier
    call stays;
  - in a view whose inputs and outputs both include forward interfaces, the plain
    ports beside them are sideband and hidden (an `aad_len` next to the streams); a
    view without such interfaces keeps its plain ports;
  - wiring passes through, operators and registers are grouped, logic that feeds
    nothing drawn is hidden, and constants are hidden.

  The browser remembers the settings.
- **Hiding one node:** right-click it. **N hidden** lists what you hid, to show it
  again; a MAIN's checkbox in the left pane hides it too.
- **hardware scale:** sizes each block by its delay (width) and bus width (height).
  In a synthesizing build, a function the compiler can pipeline also gets a time
  axis: each block starts at the time its inputs arrive.
- **find instance** searches instance names. **source** opens the current function in
  VS Code; Ctrl- or Cmd-click a block to open its call site. **copy as Mermaid**
  copies the current view as a Mermaid `flowchart`, for a README: the blocks, and
  the edges with the labels the view shows, inputs in a column on the left and
  outputs on the right. The blocks keep the view's left-to-right order, loops
  included. The [RISC-V library guide](../include/pypeline/riscv/pypeline_riscv_guide.md#the-datapath)
  shows one.

The page does not show AUTO_PIPELINE or AUTO_FSM internals. An AUTO_FSM call site is
one block. C designs get the same page, with whole global wires rather than fields.

To share the diagram, send `diagram.html` by itself: it needs no other file from the
output directory and loads nothing from the network. It contains the build machine's
file paths and the design's function, wire and type names, and its **source** links
open only where those paths exist. GitHub shows a committed `.html` file as source
text; a repository's GitHub Pages site serves it as a page. How it is built:
[`DIAGRAM_DESIGN.md`](DIAGRAM_DESIGN.md).

### Using the output in an existing project

The simplest and most flexible way to use Pypeline is to add only the generated VHDL to
an existing bitstream build flow. Add the files listed in `vhdl_files.txt`, plus
whatever tool-specific file the backend generates:

| Backend | Generated files to use |
|---|---|
| Xilinx Vivado | `read_vhdl.tcl` |
| Intel Quartus | `pipelinec_top.qip` Quartus IP file |
| Lattice Diamond | `vhdl_files.txt` and the top module's project file |
| GHDL + Yosys + nextpnr | `vhdl_files.txt` and the top module's build script (`.sh`) |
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

Names in the generated HDL are unique within one build only. Two builds can declare
the same entity or package name (every build has a `c_structs_pkg`) with different
contents, and a project that holds both then fails, or silently uses one build's text
for both: Verilator keeps one of two same-named modules, Yosys stops with
"Re-definition of module", and GHDL replaces the first `c_structs_pkg` with the second.
Giving each build a prefix makes its names its own:

```sh
pypelinec core.py --top core_enc --module_prefix enc_ -D DESIGN=encrypt --verilog
pypelinec core.py --top core_dec --module_prefix dec_ -D DESIGN=decrypt --verilog
```

* **What is renamed.** Every entity and package the final files declare, and every
  reference to them, except the `--top` entity: generated entities, the clock-crossing
  entities, the built-in FIFOs, `c_structs_pkg` and `global_wires_pkg` (`enc_c_structs_pkg`,
  and so on). `--verilog` converts those files, so each Verilog module gets the prefix.
  The top keeps its name, which is the one instance a project makes.
* **Where.** The renamed files are written to `<out_dir>/<top>/vhdl/`, with the prefix on
  their file names too, and `vhdl_files.txt`, `read_vhdl.tcl` and `pipelinec_top.qip` list
  that directory. The build itself, its caches and its timing reports keep the names
  without a prefix, so a prefix does not cost a re-synthesis.
* **Choosing the prefix.** Start with a letter, then letters, digits and single
  underscores (`enc_`). Choose one per build that is unique in your project, and keep
  each build's `--top` name unique as well. A prefix that would rename a name onto
  another name the design uses is refused.
* **Hand-written wrappers.** VHDL that uses a build's types names its package with the
  prefix (`use work.enc_c_structs_pkg.all;`). Type names keep no prefix, so a wrapper that
  uses two builds' packages names a type that both declare through its package
  (`work.enc_c_structs_pkg.<type>`): `use ... .all` of both hides a name they share. A
  VHDL-only project can skip the prefix and compile each build into a library of its own.

### Full bitstream builds: `--pins`

Some backends can also run the full build through to bitstream generation. Pass the
pin-constraint file with `--pins`:

* **Gowin EDA**: Pass a `.cst` pin-mapping file. By default the flow writes a `top.fs`
  bitstream to a directory like `<out_dir>/top/impl/pnr/`.
  * Test: `pypelinec ./examples/tool_tests/gowin_bitstream.c --pins ./examples/gowin/blink.cst`
* **OpenXC7**: Pass an `.xdc` pin/IO-standard file, an explicit XC7 part, and
  `--syn_tool open_tools`. The flow runs nextpnr-xilinx, converts its FASM output with
  Project X-Ray, and writes `<out_dir>/top/top.bit`.
  * Test: `pypelinec ./examples/pypeline/blink.py --part xc7a35tcpg236-1 --syn_tool open_tools --pins ./src/tests/pypeline_tests/constraints/openxc7_basys3_blink.xdc`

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
* **GHDL + Yosys + ghdl-yosys-plugin + nextpnr**: The easiest install is the
  [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build). Extract a current build
  and set `OSS_CAD_SUITE` to its root. Without it, Pypeline looks for the executables on
  the `PATH`.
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
    [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build).
  * Set `OPENXC7` to an OpenXC7 bundle, or edit the `OPENXC7_PATH` default in
    [OPEN_TOOLS.py](../src/OPEN_TOOLS.py):
    * [FPGAwars/OpenXC7 prebuilt releases](https://github.com/FPGAwars/tools-openxc7/releases).
    * [openXC7/toolchain-installer](https://github.com/openXC7/toolchain-installer) for a source build.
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
* **Verilator or CXXRTL**: The easiest install is the
  [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) with `OSS_CAD_SUITE` set
  (see above). Without it, Pypeline looks for the executables on the `PATH`. Use
  `--verilator` or `--cxxrtl`.
* **cocotb + GHDL**: Follow the [cocotb install instructions](https://docs.cocotb.org/).
  GHDL is currently the only simulator supported, and `ghdl` must be on the `PATH`. Use
  `--cocotb --ghdl`.
* **GTKWave** (optional): Views waveforms (`--wave`), as does
  [Surfer](https://surfer-project.org/). Its `vcd2fst` must be on the `PATH` for native
  simulation to write `.fst` files.

### Environment variables

These describe the machine and its tools, not the design. A design's own choices are
[`-D` parameters](#design-parameters--d).

| Variable | Sets |
|---|---|
| `XILINX_VIVADO` | Vivado install root, when `vivado` is not on the `PATH` |
| `OSS_CAD_SUITE` | OSS CAD Suite root (Yosys, nextpnr, GHDL, icepack, ...) |
| `OPENXC7` | OpenXC7 bundle root (nextpnr-xilinx) |
| `OPENXC7_CHIPDB`, `PRJXRAY_DB_DIR` | Nonstandard OpenXC7 chipdb and Project X-Ray database locations |
| `PYPELINEC_YOSYS_GHDL_PLUGIN` | Yosys GHDL plugin module to load (default `ghdl`) |
| `PIPELINEC_SKY130_LIB_PATH` | A sky130 liberty file other than the vendored one |
| `PIPELINEC_OPEN_TOOLS_SEED` | nextpnr placement seed (default 1) |
| `PYPELINEC_CACHE_DIR` | Root of the shared built-in operator delay/area cache (default: `cache/` in the checkout) |
| `PYPELINE_SIM_SOFT_OPS` | Which software operator models native simulation executes (see [Simulation](#simulation)) |

### Nix

For a more officially-packaged install currently limited to a minimal set of open source tools, the repo provides a Nix package
(`default.nix`/`nix/package.nix`). It installs a self-contained PyRTL + GHDL + Yosys toolchain in one step, the same flow tools like [Latchup.app](https://latchup.app) are built around:
```
nix-build default.nix
export PATH=$PATH:$(pwd)/result/bin
pypelinec examples/pypeline/blink.py --comb   # runs the real PyRTL+GHDL+Yosys flow
# can specify --syn_tool device_models (or source code PART('sky130')) to use an alternative ASIC timing model instead
```
