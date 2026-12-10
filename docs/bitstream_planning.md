# Pypeline Bitstream Planning

This is the plan for building an FPGA bitstream from a Pypeline design with one
`pypelinec` command: no hand-written HDL wrapper and no hand-written constraint file. It
covers what exists today, small experiments (spikes) that put the clock generator inside
the design, related projects, the recommended design, and phases in order. The phases
start with designs on one clock from a pin, tested on blink builds. The CPU plan's
[M7](cpu_planning.md#m7-one-command-board-bitstreams) then builds the RISC-V board tops with
them, once a multi-cycle core from
[M6](cpu_planning.md#m6-multi-cycle-cores-at-the-boards-pin-clocks) meets the boards' pin
clocks. Keep the plan current: when a phase lands, change its section to say what was
built and where, and remove answered questions from [Open questions](#open-questions).

Statements about current behavior say how they were checked. The checks ran against the
working tree based on commit `ce350cd6`, with the OSS CAD Suite (Yosys 0.48+51 with the
GHDL plugin, nextpnr-ice40, icepack), the OpenXC7 bundle (its database covers the
`xc7a35tcpg236` part only), Vivado 2019.2 and Quartus Lite 20.1. No bitstream was loaded
onto a board.

## Table of Contents

- [Goal and scope](#goal-and-scope)
- [What exists today](#what-exists-today)
  - [A single clock from a pin](#a-single-clock-from-a-pin)
- [Spikes](#spikes)
- [Survey of related projects](#survey-of-related-projects)
- [Design](#design)
  - [Command line](#command-line)
  - [Where pins come from](#where-pins-come-from)
  - [Pins in board modules](#pins-in-board-modules)
  - [Clocks, PLLs and resets](#clocks-plls-and-resets)
  - [Constraint files](#constraint-files)
  - [Vendor flows](#vendor-flows)
  - [Simulation](#simulation)
  - [Later: programming and IO primitives](#later-programming-and-io-primitives)
- [Phases](#phases)
- [Open questions](#open-questions)

## Goal and scope

One command takes a design to a bitstream:

```
pypelinec top.py --comb --bit_gen
```

The design, with the board modules it imports, says everything the build needs: the
part, the pins with their IO standards, the clocks (from pins, or from PLLs inside the
design), and the resets. Nothing outside the design is written by hand, and no Pypeline
source is generated: board modules and PLL factories are ordinary Pypeline code, and the
vendor-specific text (the PLL primitive's VHDL, the constraint files) comes from
elaboration-time Python and the compiler.

The scope grows in stages, each useful on its own:

1. **One clock from a pin, no PLL:** a board oscillator drives the whole design. Its
   constraints are the pins and one `create_clock`. Targets, in order: OpenXC7 (exists),
   a new OSS CAD Suite flow for iCE40, then Vivado. These are the
   [phases](#phases) that come first, each tested on a blink build.
2. **Later, one PLL driving the design clock:** the oscillator clocks only the PLL, and
   the design runs on its output. The constraints are what the internal timing runs
   already write: one `create_clock` per clock and every clock asynchronous
   ([Clocks, PLLs and resets](#clocks-plls-and-resets)).
3. **Not planned: several design clocks** (`i2s_rx_eth_tx`). Those designs keep a manual
   flow, or add their own constraints through `--pins`.

The Gowin flow keeps working through `--pins` (the vendor tool does not run on this
machine, so it is not extended here).

Who needs it:

| Design | Today | With this plan |
|---|---|---|
| `openxc7_bitstream_test` | `--pins` with a hand-written Basys 3 XDC | The same build with the pins in a board module (phase 1) |
| A blink on the pico-ice and Arty pin clocks | None | One command each (phases 2 and 3) |
| CPU board tops, [M7](cpu_planning.md#m7-one-command-board-bitstreams) | M5 uses the two examples' wrappers and PLL clocks: 25 MHz on Arty, 15.9375 MHz on pico-ice with `--timing-allow-fail`. The single-cycle board tops estimate 44.82 MHz against the Arty's 100 MHz oscillator and 10.56 MHz against the pico-ice's 12 MHz | One command per board on the pin clocks, after a multi-cycle core from the CPU plan's [M6](cpu_planning.md#m6-multi-cycle-cores-at-the-boards-pin-clocks) meets them |
| `examples/pypeline/arty` (blink and VGA, 25 MHz) | `board.vhd` (an `MMCME2_BASE` and the port map), `arty.xdc`, Makefile with `build.tcl` | One command; Vivado; PLL phase (4) |
| `examples/pypeline/pico_ice` (blink and VGA at 25 MHz) | `top.sv` (an `icepll` PLL), `ice40.pcf`, Makefile | One command; OSS CAD Suite; PLL phase (4) |
| `examples/pypeline/pico_ice/i2s_rx_eth_tx` (two clocks) | The same wrapper, plus a hand-written nextpnr clocks file | Stays manual |

Not in scope until a design needs them: programming the board, tristate, DDR and SERDES
pins ([Later](#later-programming-and-io-primitives)), vendor IP cores (Clocking Wizard,
memory controllers), related (synchronous) clocks, and IO timing constraints.

## What exists today

| Piece | Today | Checked |
|---|---|---|
| `--pins FILE` | After the timing build, `SYN.GENERATE_FINAL_BITSTREAM` calls the backend's `GENERATE_BITSTREAM`, which implements the board-facing top with the file. `--no_synth` ignores `--pins` without a message | Code (`src/pipelinec`) |
| OpenXC7 | Yosys and nextpnr-xilinx (`--xdc`, `--timing-allow-fail`), then Project X-Ray's `fasm2frames` and `frames2bit` write `<out_dir>/top/top.bit`. Internal timing runs synthesize characterization tops without IO pads | `openxc7_bitstream_test` (top.bit has the part's IDCODE; each XDC pin's IOB is configured); [spikes](#spikes) |
| Gowin EDA | The final build adds the `.cst` and runs `run all`, writing `top.fs` | Code only |
| Other open-tools parts (iCE40, ECP5) | `OPEN_TOOLS.GENERATE_BITSTREAM` repeats the timing run on the final top: no pin file, no pack step, no bitstream | Code |
| Vivado | Every run is `synth_design -mode out_of_context`: no pins, no implementation, no bitstream | Code |
| Clock constraints | `SYN.WRITE_CLK_CONSTRAINTS_FILE` writes, for each internal run, one `create_clock` per clock (`get_ports` for a clock on a pin, `get_nets` for a clock on a wire) and an all-asynchronous grouping: one catch-all command for Vivado, pairwise commands for Quartus ([broken with three clocks (#422)](issues_inventory.md#issue-422)), `ctx.addClock` lines (`clocks.py`) for nextpnr. Its comment says the file is for internal runs: real hardware relies on "generated/board provided constraints" | Code; spikes |
| Board modules | `include/pypeline/board/<board>/`: modules that set the part (`board.arty.part100t`), bind a clock to its pin (`board.arty.clocks` puts `clk100` on `CLK100MHZ`), and declare pin ports named as in the vendor's constraint file, some through registers | Code |
| Clocks made by logic | `make_clock(mhz, reset=)` bound to a `Wire[uint1_t]` that a `@MAIN` drives, `Wire[T, ASYNC]` for crossings, `make_reset()` | Guide; spikes |
| Raw VHDL | A component declared in `vhdl()` text is a black box to GHDL and Yosys and resolves to the vendor primitive in nextpnr and Vivado | Spikes |

### A single clock from a pin

Mostly supported, on OpenXC7: `openxc7_bitstream_test` builds `examples/pypeline/blink.py`
for a Basys 3 with `--pins`. The hand-written XDC places the clock port and the LED port,
pypelinec's own clock file sets the period, and the build writes `top.bit`. What is
missing even in this case:

- **Port names.** This is about the text of a port's name, not its VHDL type. A one-bit
  Pypeline port is `unsigned(0 downto 0)`, a vector of width 1, and the tools list it
  differently: Vivado as `led0[0]`, nextpnr as `led0`. In the checks here a constraint
  naming `led0` and one naming `led0[0]` both pinned the port in nextpnr-xilinx, and
  Vivado's `get_ports` matched both, so the spelling of a one-bit port is not a blocker;
  a port wider than one bit needs an index per bit. What does fail today is a vendor
  master file's names: they are not the design's port names, and the user renames by
  hand (M5's `ja_0` to `ja_7` against the vector port `ja`, or the blink test's
  `blink_return_output`, a name the compiler makes up for an unnamed return).
- **The period is unchecked.** The test's own XDC comment notes that `blink.py` is written
  for 25 MHz while the Basys 3 oscillator on W5 runs at 100 MHz.
- **No iCE40 or Vivado bitstream.**
- **No reset source:** registers start from their configuration values. A design whose
  clock has `reset=` needs a button pin or a PLL lock; on a pin clock without a PLL, the
  source is [open question 3](#open-questions).

## Spikes

Each spike brings the PLL into the design, as the request proposed: the board oscillator
on a pin-bound clock; a `@hw_func` whose body is `vhdl()` text instantiating the PLL
primitive (with a `BUFG` on Xilinx), using the `clk` of the `@MAIN` that calls it as the
reference clock; that `@MAIN` drives a clock wire and an asynchronous lock wire; a
two-register synchronizer on the PLL clock turns the lock into the reset; a blinky runs
on the PLL clock. The iCE40 version, shortened:

```python
PART("ICE40UP5K-SG48")

clk12 = make_clock(12.0)
ICE_35: Input[uint1_t] = clk12               # pico-ice: 12 MHz from the RP2040

pll_rst: Wire[uint1_t] = make_reset()
pll_clk = make_clock(15.9375, reset=pll_rst)  # icepll -i 12 -o 16 achieves 15.9375
pll_clk_wire: Wire[uint1_t] = pll_clk
pll_locked: Wire[uint1_t, ASYNC]

@hw_func
def sb_pll40_core() -> pll_out_t:            # pll_out_t: clk_out, locked
    vhdl("""
        component SB_PLL40_CORE is ... end component;
        ...
        begin
        pll_inst : SB_PLL40_CORE
          generic map (FEEDBACK_PATH => "SIMPLE", DIVR => "0000", DIVF => "1010100",
                       DIVQ => "110", FILTER_RANGE => "001")
          port map (REFERENCECLK => clk, PLLOUTCORE => pll_out, LOCK => lock,
                    RESETB => '1', BYPASS => '0');
        ...
        """)

@MAIN(clk12)
def pll_main():
    o = sb_pll40_core()
    pll_clk_wire = o.clk_out
    pll_locked = o.locked

@MAIN(pll_clk, reset=None)
def lock_sync():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    pll_rst = ~s1
    s1 = s0
    s0 = pll_locked
```

| Target and primitive | Command | Result |
|---|---|---|
| pico-ice (`ICE40UP5K-SG48`), `SB_PLL40_CORE`, 12 to 15.9375 MHz | `pypelinec --comb` (open tools) | Builds; the PLL clock's domain is timed at 15.9375 MHz (59.04 MHz Fmax) |
| The same with `SB_PLL40_PAD` | The same | The timing run stops: `PLL ... PACKAGEPIN SB_IO 'ICE_35$sb_io' is unconstrained`. The PAD variant's input pin must be placed, and internal timing runs have no pin file |
| `SB_PLL40_PAD`, final flow by hand: Yosys `synth_ice40`, nextpnr-ice40 with a PCF and `ctx.addClock` for the 12 MHz input, icepack | Shell | Writes a 104,090-byte `.bin`. nextpnr derives the PLL output's constraint from the input clock ("Derived frequency constraint of 15.9 MHz") |
| Basys 3 part (`xc7a35tcpg236-1`), `PLLE2_BASE`, 100 to 25 MHz | `pypelinec --comb --syn_tool open_tools --pins <xdc>` | Writes `top.bit`; the final run meets 25 MHz |
| The same with `MMCME2_BASE`, generics declared `real` as Vivado's library declares them | The same | Timing and routing pass, then the final nextpnr-xilinx run stops: `MMCME2_ADV: CLKFBOUT_MULT_F must be in the range 1..64 (got -2147483648)`. The `real` values do not survive GHDL and Yosys |
| `MMCME2_BASE`, generics declared `string` | The same | Writes `top.bit`. A `string` declaration only suits a black box: Vivado's library has `real` |
| Arty A7-100T part (`xc7a100tcsg324-1`), `MMCME2_BASE`, Vivado | `pypelinec --comb --syn_tool vivado` | Vivado times the 25 MHz domain, then pypelinec stops on its per-`@MAIN` path report ([#420](issues_inventory.md#issue-420)). With other registered logic beside the MMCM the build passes |

Two more findings:

- Selecting the primitive under a module-level `if` (by part, say) stops elaboration when
  the `vhdl()` text starts at column 0
  ([#421](issues_inventory.md#issue-421));
  indenting the text avoids it.
- The PLL's `@MAIN` has no timing paths of its own. The open tools build it; Vivado needs
  [#420](issues_inventory.md#issue-420) fixed.

So the proposed structure works with today's compiler on all three toolchains, with two
bugs to fix and the PLL primitive chosen per family.

## Survey of related projects

Two kinds of project overlap with this plan. Board layers describe boards and generate
constraints, but only for a top written in their own HDL. Tool runners run vendor and open
flows from a project description, with constraint files the user writes, which is where
`--pins` already is.

| Project | Board description | Clocks and PLLs | Build and programming | Worth taking |
|---|---|---|---|---|
| [LiteX](https://github.com/enjoy-digital/litex) with [litex-boards](https://github.com/litex-hub/litex-boards) (BSD-2-Clause) | One Python platform file per board: the part, a list of named IO resources (`Pins("E3")`, `IOStandard("LVCMOS33")`, `Subsignal`, `Misc`), connectors for PMODs and headers, the default clock's name and period | Each board's target has a clock-reset generator; [clock modules](https://github.com/enjoy-digital/litex/tree/master/litex/soc/cores/clock) for Xilinx 7-series (`S7PLL`, `S7MMCM`) and UltraScale, iCE40 (`iCE40PLL`), ECP5 (`ECP5PLL`), Lattice NX, Gowin, Intel, Efinix and others: `register_clkin(pad, freq)`, `create_clkout(domain, freq, margin=1e-2)`; a search over the divider settings that prefers the highest VCO frequency. The reset comes from the lock and a button | Vivado non-project Tcl, F4PGA, Yosys and nextpnr, and an `openxc7` toolchain; generated XDC, PCF or LPF including periods, and asynchronous clock groups (the nextpnr flows ignore false paths with a warning); a programmer class per board (openFPGALoader among them) | The resource data model, the solver approach, the flows. Not a runtime dependency: it brings the whole SoC framework |
| [Amaranth](https://github.com/amaranth-lang/amaranth) with [amaranth-boards](https://github.com/amaranth-lang/amaranth-boards) (BSD-2-Clause) | `Resource("led", 0, Pins("H5", dir="o"), Attrs(IOSTANDARD="LVCMOS33"))`, `PinsN` for active-low pins, `Clock(100e6)` on clock resources, `Connector`; the platform names `device`, `package`, `default_clk`, `default_rst` | A design with no clock domain of its own gets one from the board's default clock, with a reset synchronizer. No PLL settings are computed | `build(do_program=True)`; a build plan of plain scripts that can also run elsewhere; toolchains Vivado, ISE, Symbiflow and Xray (Yosys, nextpnr-xilinx, `fasm2frames`, `xc7frames2bit`); `toolchain_program` per board | Active-low and direction in the board data; the default-clock idea |
| [Edalize](https://github.com/olofk/edalize) and [FuseSoC](https://github.com/olofk/fusesoc) | A tool-neutral project description; constraint files (PCF, XDC, CST, LPF, SDC) are the user's | None | Generates projects and scripts for many tools, among them Vivado, IceStorm, Trellis, Apicula, Gowin, F4PGA and VPR; its nextpnr support for Xilinx stops at FASM | Nothing now: pypelinec already has one backend per tool |
| [fusesoc/blinky](https://github.com/fusesoc/blinky) (MIT) | One blinky per board, about 100 boards, each with its clock pin, LED pin and period | — | FuseSoC targets | Clock and LED pins for blink board modules |
| [topwrap](https://antmicro.github.io/topwrap/) | None: composes IP cores from YAML into a SystemVerilog top | Connects existing clock and reset domains | Through FuseSoC, assuming Vivado; the user writes the XDC | Nothing: block-design composition, not board bring-up |
| [SiliconCompiler](https://docs.siliconcompiler.com/en/stable/) with [Logik](https://github.com/siliconcompiler/logik) | Pin constraint files written by the user | None | FPGA flows for iCE40 (Yosys, nextpnr) and Vivado; Logik targets Zero ASIC's own FPGA fabrics | Nothing now |
| [apio](https://github.com/FPGAwars/apio) (GPL-3.0) | JSON lists of boards (80+), FPGAs and programmers; the user writes the pin file | None | Wraps Yosys, nextpnr and programmers for iCE40, ECP5, Gowin and Xilinx 7-series | Board-to-programmer data, for later |
| [PyFPGA](https://github.com/PyFPGA/pyfpga) | Constraint files written by the user | None | One Python API over Vivado, Quartus, Gowin, Diamond, Libero, ISE, and an open flow for iCE40 and ECP5 that runs Yosys with the GHDL plugin in containers | Nothing now |
| [openFPGALoader](https://github.com/trabucayre/openFPGALoader) | Board names (`arty_a7_100t`, `basys3`, ...) | — | Programs Xilinx, Lattice, Gowin and others over JTAG and more; in the OSS CAD Suite (v0.13.1 here) | The later programming step |
| Vendor master constraint files (Digilent's XDC, the pico-ice PCF) | Pin locations and IO standards | — | — | The pin data, and the port names the board modules already use |

None of them takes a Pypeline design to a bitstream as `--bit_gen` plans to. Using one as
the flow would mean:

- **A top in its HDL.** LiteX would instantiate pypelinec's `top` as a black box in a
  generated Migen script; Amaranth likewise, through an `Instance`.
- **Verilog for the open flows.** LiteX's Yosys script calls `read_vhdl`, which the open
  Yosys here (0.48+51) does not have, and Amaranth's iCE40 flow skips `.vhd` files.
  Edalize's Yosys flow and apio read Verilog only. GHDL can convert: `--synth
  --out=verilog` (GHDL 5.0.0-dev from the OSS CAD Suite) turned the blink build's VHDL
  into a 481-line Verilog `top` with the same ports (working tree `c6d9b4d1`). Vivado
  reads the VHDL in LiteX and Amaranth alike.
- **Timing failures write bitstreams.** LiteX passes nextpnr `--timing-allow-fail`
  unless `--nextpnr-timingstrict` is given, and both projects' Vivado scripts write the
  bitstream whatever the timing ([Command line](#command-line) writes none).
- **Another synthesis run:** the bitstream would come from that project's scripts, not
  from the runs the timing sweep measured.

Pypeline's backends already run the same tools for timing. For a design on a pin clock
the final step adds a pin file, one more place and route, and a pack step.

Recommendation: keep the board data in Pypeline board modules, copied from the vendor's
master files (or litex-boards or fusesoc/blinky, with attribution), or read from those
files ([Where pins come from](#where-pins-come-from)); take PLL settings from the
vendors' tools (`icepll`, `ecppll` and `gowin_pll` are in the OSS CAD Suite) or LiteX's
searches; run the flows from pypelinec's own backends; use openFPGALoader for programming
later. No new runtime dependency.

## Design

### Command line

- **`--bit_gen`** generates the bitstream: after the timing runs it synthesizes, places
  and routes the design once more for the part and writes the bitstream file, and prints
  its path. It takes no argument. The pins come from the design's board modules, plus any
  `--pins FILE`, which is read after the generated constraints so it can add to or
  override them.
- **`--pins FILE` keeps its meaning and implies `--bit_gen`,** so today's commands and
  `openxc7_bitstream_test` keep working.
- **`--no_synth` with either is an error:** today `--no_synth` drops `--pins` without a
  message. A `--no_synth` build still writes the generated constraint files
  ([Constraint files](#constraint-files)) for manual flows.
- **A build whose timing is known to fail writes no bitstream.** A timing run that
  misses its goal exits 1 before the bitstream step (`SWEEP.PRINT_TIMING_FAILURES`), as
  today, and `--bit_gen` keeps that rule: there is no flag to write the bitstream anyway.
  The final nextpnr-xilinx run passes `--timing-allow-fail` only because that check has
  already happened. A design that misses timing gets a slower clock, or a manual flow
  from a `--no_synth` build.
- **The build prints `Bitstream: <path>`.** Each backend keeps its own path:
  `<out_dir>/top/top.bit` (OpenXC7, Vivado), `<out_dir>/top/top.bin` (iCE40), Gowin's
  `impl/pnr/top.fs`.
- **`--comb --bit_gen`** implements the design twice today: the timing run, then the
  final implementation. Taking the timing report from the final implementation alone
  would save one place-and-route; price it when the flows exist.

### Where pins come from

The final tool run needs each top-level port's pin, and pypelinec already knows each
clock's rate. Three sources can give the pins:

| Source | What the user writes | The build | Exists |
|---|---|---|---|
| `--pins FILE` | A constraint file in the tool's format (XDC, CST), with the design's port names as the tool spells them | Passes the file to the final run unchanged, beside its own clock file | OpenXC7 and Gowin |
| Generated | Pins declared in Pypeline board modules ([Pins in board modules](#pins-in-board-modules)) | Renders them, with the clocks, into the tool's format | No |
| Imported | Nothing per design: a board module names the vendor's master file (Digilent's XDC, the pico-ice's `ice40.pcf`) | Keeps the file's lines, commented out or not, whose port names the design's top-level ports, and writes them uncommented with the clocks | No |

- **`--pins` is the escape hatch, not the plan.** It keeps working for any design and
  tool it serves today, and it adds to or overrides the other two
  ([Command line](#command-line)). The user keeps its names in step with the design by
  hand, which is what M5's manual flows do.
- **Generated and imported pins both live in board modules.** A design imports the
  modules for the devices it uses, and the build writes the constraint file; neither
  needs a hand-written file per design. They differ in where the locations are written:
  - Generated: each port declaration carries its pin, copied once from the master file.
    Port names are free (one `ja: Output[uint8_t, Pins(...)]` in place of `ja_0` to
    `ja_7`), and the renderer can write any tool's format from the same records. It needs
    the pin syntax decided ([open question 2](#open-questions)) and a change to port
    discovery.
  - Imported: the vendor's file stays the board data, and no Pypeline syntax changes.
    Ports must be named as the file names them: Digilent's `led[0]` to `led[3]` are the
    bits of a `uint4_t` port `led`, and M5's `ja_0` would become a vector `ja`. It needs a
    reader per format (`set_property` lines for XDC, `set_io` for PCF, `IO_LOC` and
    `IO_PORT` for CST), and a board can only target the tools its file's format serves.
- **The clocks come from the design in all three:** one `create_clock` (or nextpnr
  `ctx.addClock`) per clock at its `make_clock` rate, as for internal runs.

Phase 1 decides between generated and imported pins; the rest of this plan sketches the
generated form.

### Pins in board modules

A port declaration carries its pin:

```python
# include/pypeline/board/arty/leds.py (sketch)
from pypeline import *

LVCMOS33 = dict(IOSTANDARD="LVCMOS33")

led0_r: Output[uint1_t, Pin("G6", **LVCMOS33)]
led: Output[uint4_t, Pins("H5 J5 T9 T10", **LVCMOS33)]  # bit 0 first

# include/pypeline/board/arty/clocks.py
clk100 = make_clock(100.0)
CLK100MHZ: Input[uint1_t, Pin("E3", **LVCMOS33)] = clk100
```

- `Pin` is for a one-bit port and `Pins` for a vector, one location per bit, bit 0 first
  (as LiteX and Amaranth list them).
- Keyword attributes are the vendor's own (`IOSTANDARD`, `PULLUP`, `DRIVE`, `SLEW` in an
  XDC; `-pullup` in a PCF). A board module serves one board, so one vendor; the renderer
  checks that the target's format can express each attribute.
- Only top-level `Input` and `Output` ports take a pin. The elaborator records pins in a
  `ParserState` table (declared in its `__init__`), and the constraint renderer reads
  that table.
- Constraint files are generated, so port names no longer have to match a vendor file,
  and how a tool spells a one-bit port is the renderer's concern. The generator writes
  the unindexed name for a one-bit port (accepted by all three tools here) and
  `name[i]` per bit for a vector. A board module can
  declare the VGA PMOD as one `uint8_t` port instead of `ja_0` to `ja_7`.
- Active-low pins stay in Pypeline code: the board module documents the polarity, as
  `board.pico_ice.rgb_led` does, or inverts in its connect function.
- `--pins` files keep working, and the two sources combine.

The alternative is a registry call beside `PART()`: `PIN("led0_r", "G6", IOSTANDARD=...)`.
It needs no change to port discovery but repeats the port name as a string. The
annotation keeps the pin on its port; the registry is the fallback if the annotation
turns out awkward in `PY_TO_LOGIC`'s port discovery.

### Clocks, PLLs and resets

**Pin clocks first.** A board's clock module binds the oscillator's pin to a clock, as
`board.arty.clocks` does for `clk100`, and the design writes `@MAIN(clk100)`. The
constraints are the pin and one `create_clock` at that rate. With no PLL there is no lock
to make a reset from ([open question 3](#open-questions)).

**One PLL later.** The PLL is Pypeline code, as the request proposed: per-family library
factories in `include/pypeline/` return a `@hw_func` whose body is `vhdl()` text for the
primitive. Board modules use them to offer named clocks, each with its reset. The
hardware needs no compiler change; only the bugs above need fixing.

```python
# include/pypeline/board/pico_ice/clk16.py (sketch)
from pypeline import *
from clocking.ice40 import make_pll             # SB_PLL40_CORE
from board.pico_ice.clocks import clk12         # 12 MHz on ICE_35

# icepll -i 12 -o 16: achieves 15.9375 MHz
pll = make_pll(divr=0, divf=84, divq=6, filter_range=1)
pll_mhz = 15.9375
pll_locked: Wire[uint1_t, ASYNC]
rst16: Wire[uint1_t] = make_reset()
clk16 = make_clock(pll_mhz, reset=rst16)
clk16_net: Wire[uint1_t] = clk16

@MAIN(clk12)
def clk16_pll():
    o = pll()
    clk16_net = o.clk_out
    pll_locked = o.locked

@MAIN(clk16, reset=None)
def clk16_reset():
    s0: Reg[uint1_t]
    s1: Reg[uint1_t]
    rst16 = ~s1
    s1 = s0
    s0 = pll_locked
```

A design then imports the module and writes `@MAIN(clk16)`. The board module, not the
library factory, declares the wires: library blocks compose through arguments and
returns. How many PLLs, which clocks and which resets is then explicit code in the board
module (or the design): one factory call per PLL, one `make_clock` per output, one
synchronizer per reset. A board can offer several clock modules (`clk16`, `clk25`) and
the design imports the ones it uses.

| Family | Primitive | Why |
|---|---|---|
| iCE40 | `SB_PLL40_CORE` | `SB_PLL40_PAD` needs its pin placed in internal timing runs ([Spikes](#spikes)) |
| Xilinx 7-series | `PLLE2_BASE` and a `BUFG` | Integer generics survive the open flow; `MMCME2_BASE`'s `real` ones do not. A later MMCM factory (fractional divide, phase shift) would declare `real` for Vivado and `string` for the open tools, so it needs to know the tool |
| ECP5 | `EHXPLLL` | Later; `ecppll` in the OSS CAD Suite gives reference settings |
| Gowin | `rPLL` | Later; `gowin_pll` likewise |

- **Settings:** each board clock module states its PLL's divider settings and achieved
  rate, copied from the vendor's tool (`icepll`, Vivado's Clocking Wizard), as the
  sketch does; `make_clock` gets the achieved rate, so the constraint is the real
  frequency. Each board module serves one family, so it imports that family's factory
  and no `if` chooses the primitive. Solvers that compute the settings from the rates
  (icepll's search over DIVR, DIVF, DIVQ and FILTER_RANGE; LiteX's 7-series search over
  DIVCLK_DIVIDE, CLKFBOUT_MULT and CLKOUTn_DIVIDE within the speed grade's VCO range,
  highest VCO first) come later, when a design needs rates no board module offers.
- **Resets:** two registers on the PLL clock, from the lock, in a `@MAIN` with
  `reset=None`, as the spikes and the examples' `lock_sync` do. A reset button is ORed in
  the same module when a board wants one. A compiler-made synchronizer would hide
  hardware that already reads well as code.
- **Constraints:** a PLL output is constrained as clocks on wires are today, with
  `create_clock` on the clock wire's net at the achieved rate and every clock
  asynchronous; the spikes show all three toolchains timing the PLL domain at its rate
  this way. Vivado would otherwise derive the clock from the input pin's clock through
  the PLL; the explicit `create_clock` makes it a primary clock instead, which loses
  nothing while all clocks are asynchronous.

### Constraint files

- **Records, then syntax.** After elaboration, one table holds the clocks (name, MHz,
  port or net), the pins (port, bit, location, attributes) and the asynchronous groups.
  Renderers write XDC (Vivado, nextpnr-xilinx), PCF plus a nextpnr clocks file (iCE40)
  and CST (Gowin). The internal per-run clock files come from the same records, as the
  [SYN review](code_reviews/complexity_review/SYN_COMPLEXITY_REVIEW.md#duplication-and-simplification)
  recommends; that removes the Quartus separator bug by construction.
- **Files for users.** Every build that writes final files writes the constraint files
  for the design's pins and clocks, `--no_synth` included, beside `vhdl_files.txt`
  (names to settle: `top.xdc`, or `top.pcf` with `top_clocks.py`). A manual flow uses
  them too: the current examples, a user's Vivado project.
- **Their content:** each pin; one `create_clock` per clock, on its port or net; and
  explicit asynchronous groups, one `-group` per clock. Internal runs list every clock in
  both groups instead (`-group [get_clocks *] -group [get_clocks *]`), which Vivado
  accepts with a warning that a clock is in more than one group.
- **Not generated:** IO delays (Pypeline has no IO timing model), and synchronizer
  constraints (`ASYNC_REG`, `set_max_delay -datapath_only` for async FIFO pointers). The
  asynchronous groups cut those paths, as in internal runs. `--pins` files can add them.

### Vendor flows

`SYN.GENERATE_FINAL_BITSTREAM` is the one hook every backend shares, and it stays the
only call site. The steps differ per tool, so each backend implements its own
`GENERATE_BITSTREAM`; the shared work (the records, the files, removing stale outputs, the
report line) is in `SYN.py`.

| Backend | Steps | New work |
|---|---|---|
| OpenXC7 (`OPEN_TOOLS`) | Yosys, nextpnr-xilinx `--xdc`, `fasm2frames`, `frames2bit` | Read the generated XDC and the `--pins` files |
| iCE40 (`OPEN_TOOLS`) | Yosys `synth_ice40` with GHDL, nextpnr-ice40 `--pcf`, `--pre-pack` clocks file, `--timing-allow-fail`, `--asc`; `icepack` to `top.bin` | All of it; the spike ran these steps by hand |
| Vivado (`VIVADO`) | Non-project Tcl: read the final VHDL, the generated XDC and the `--pins` files; `synth_design -top`, `opt_design`, `place_design`, `route_design`, a timing summary, `write_bitstream` | All of it; `examples/pypeline/arty/build.tcl` is the model |
| Gowin EDA (`GOWIN`) | `.cst`, `run all` | Accept a generated CST; untested here |
| ECP5 (`nextpnr-ecp5`, `ecppack`); Gowin open flow (`nextpnr-himbaechel`, `gowin_pack`) | — | Later; the tools are in the OSS CAD Suite here |

Each script is a string in its backend module, like the other backend scripts.

### Simulation

Native simulation runs one clock, and a design that contains its PLL names two (the
oscillator and the PLL output), so native simulation refuses it. GHDL has no models of
the vendor primitives either. Simulating a design with an internally produced clock is
not supported. So:

- **Simulated tops leave out the board's clocking.** The logic lives in a module whose
  `@MAIN`s run on a named clock; the board top imports it with the board's clock module,
  and the simulation top binds the same clock to a pin. The CPU plan already splits its
  simulation top from its board tops.
- **Not planned:** native simulation skipping a `@MAIN` that only drives clock wires, and
  a board clock module that binds its clock to a pin for simulation. A board top is
  checked by its build and on the bench.

### Later: programming and IO primitives

- **Programming:** an opt-in step after the bitstream, through openFPGALoader for JTAG
  boards (`-b arty_a7_100t`) and dfu-util for the pico-ice (as its Makefile does); the
  board module names the programmer.
- **DDR, differential and SERDES pins** are one-directional at the pad: library
  functions with raw `vhdl()` (`ODDR`, `IBUFDS`, `ISERDESE2`, ...) can sit inside the
  design next to their ports and present parallel data in one clock domain. No wrapper
  is needed.
- **Tristate pins** need an `inout` top-level port, and Pypeline ports are one-directional.
  Either a generated wrapper around `top` instantiates the buffer (`IOBUF`, `SB_IO`) for
  each tristate pin and gives `top` separate in, out and enable ports, or a new port kind
  renders as `inout` with its buffer in `top.vhd`. The wrapper keeps `top.vhd` as it is
  and matches the request's "generating some of board.vhd". The first user is the
  StreamSoC port's camera, whose SIO_D pin the C board header drives as an `_o`, `_i`,
  `_t` triple ([StreamSoC gaps](pypeline_stream_soc_gaps.md#10-board-support-and-vendor-ip));
  neither the examples nor the CPU plan needs tristate pins.
- **Transceivers** need dedicated reference-clock pins and vendor wizards: out of scope.
- **More families and boards:** ECP5 and the Gowin open flow, the MMCM factory, and
  board modules for more boards.

## Phases

Each phase passes its own tests and updates its own docs (the guide's board and clock
sections, the README's `--pins` section and command-line table, `SYN_DESIGN.md`,
`PY_TO_LOGIC_DESIGN.md` for pin annotations if phase 1 chooses them, and
`pypeline_TESTS.md`). Hardware checks are the user's, on the bench boards: the Arty
A7-100T and the pico-ice ([open question 1](#open-questions)).

Phases 1 to 3 are the pin-clock stage ([Goal and scope](#goal-and-scope)), each tested on
a blink build. Phases 2 and 3 are what the CPU plan's
[M7](cpu_planning.md#m7-one-command-board-bitstreams) builds its board tops with.

| Phase | Delivers | Before it starts | Tests | Done when |
|---|---|---|---|---|
| 1. Pins, constraints and OpenXC7 | Pins from board modules, generated or imported ([open question 2](#open-questions)); constraint records and renderers; constraint files with the final files; `--bit_gen`; OpenXC7 reads the generated XDC; a Basys 3 clock module for its 100 MHz oscillator | Check for a newer OpenXC7 release and make sure it supports the A7-100T ([open question 1](#open-questions)); this phase's Basys 3 work does not wait on it | Rendering of each format and port-name form (one bit, vector bits); errors that name what the user wrote (a pin on a non-top port, a pin count that does not match the width, a port the imported file does not name); `openxc7_bitstream_test` on a Basys 3 board module with no XDC; the added final-file time on a large design (expected negligible) | The Basys 3 blink bitstream builds from one command on the board's 100 MHz clock, and its placed pins match today's |
| 2. iCE40 flow | The iCE40 `GENERATE_BITSTREAM`; pico-ice board modules with pins, and a clock module for 12 MHz on `ICE_35` | Phase 1 | A `synth_open_tools` test: pico-ice blink on the 12 MHz pin clock to `top.bin` | The bitstream blinks the pico-ice LED |
| 3. Vivado flow | `VIVADO.GENERATE_BITSTREAM`, which checks the routed timing before `write_bitstream`; Arty board modules with pins | Phase 1 | A Vivado bitstream test on `xc7a100tcsg324-1`, which has a committed cache | The Arty blinks on its 100 MHz pin clock from a one-command bitstream |
| 4. One PLL | `clocking.ice40` (`SB_PLL40_CORE`) and `clocking.xc7` (`PLLE2_BASE`) factories; board clock modules with fixed settings for the 25 MHz the examples' blink and VGA use | [#420](issues_inventory.md#issue-420) fixed, since Vivado stops on the PLL's `@MAIN`. [#421](issues_inventory.md#issue-421) only if a module picks the primitive under `if` | PLL bitstream builds on iCE40, OpenXC7 and Vivado | The Arty and pico-ice examples' blink and VGA run from one-command bitstreams |
| 5. Examples and guides | The Arty and pico-ice examples without `board.vhd`, `top.sv`, `.xdc` or `.pcf`; README's Getting Started on a Dev Board leads with `--bit_gen`; manual wrappers stay documented for designs with several clocks, IP or tristate pins | Phases 1 to 4 | The examples' own tests | Each example's Makefile is the one command plus programming |

[Later](#later-programming-and-io-primitives) items, PLL solvers and designs with several
clocks get phases when a design needs them.

## Open questions

1. **Hardware for OpenXC7:** the bench Arty is an A7-100T, and this machine's OpenXC7
   database covers only `xc7a35tcpg236` (Basys 3, Cmod A7-35T). Decided: check for a
   newer OpenXC7 release (or its chip-database tooling) and make sure the A7-100T
   (`xc7a100tcsg324-1`) is supported, so the Arty builds one-command bitstreams through
   OpenXC7 as well as Vivado. Until then, OpenXC7 bitstreams can only be tested on a
   35T board. What remains to find out: which release supports the 100T, and whether
   adding it needs more than updating the bundle.
2. **Pin source and syntax (to be decided):** pins generated from Pypeline declarations,
   either the annotation (`Output[uint1_t, Pin("G6")]`) or the registry call
   (`PIN("led0_r", "G6")`), or imported from the vendor's master file by port name
   ([Where pins come from](#where-pins-come-from))?
3. **Reset on a pin clock:** with no PLL lock, where does a design whose clock has
   `reset=` get its reset? A button pin through a two-register synchronizer (the Arty's
   master XDC has `ck_rst` on C2; the pico-ice's `ice40.pcf` names no button), or a
   power-on reset: a counter whose registers start from their configuration values and
   holds the reset for its first cycles. The CPU's board tops need one in
   [M7](cpu_planning.md#m7-one-command-board-bitstreams).
