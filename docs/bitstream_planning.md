# Pypeline Bitstream Planning

This is the plan for building an FPGA bitstream from a Pypeline design with one
`pypelinec` command. `--pins FILE` is how a build asks for a bitstream, and it supports
**designs on one clock from a pin, with no PLL**. Everything more is
[future work](#future-work).

When a phase lands, move what users need into the guide and READMEs and delete its text
here. Delete this file when the phases are done, after moving the future work that is
still wanted.

## Table of Contents

- [Goal and scope](#goal-and-scope)
- [What exists today](#what-exists-today)
- [Design](#design)
  - [Command line](#command-line)
  - [Pin files and board modules](#pin-files-and-board-modules)
  - [Clock constraints](#clock-constraints)
  - [Power-on reset](#power-on-reset)
  - [Synthesis goal](#synthesis-goal)
  - [Tool flows](#tool-flows)
- [Phases](#phases)
- [Examples to convert](#examples-to-convert)
- [Future work](#future-work)
  - [Vivado and Quartus](#vivado-and-quartus)
  - [Pins named in Pypeline](#pins-named-in-pypeline)
  - [One PLL](#one-pll)
  - [Programming and IO primitives](#programming-and-io-primitives)
  - [More tools and clocks](#more-tools-and-clocks)
- [Open question](#open-question)

## Goal and scope

```
pypelinec examples/pypeline/pico_ice/top.py --comb --syn_tool open_tools \
    --pins examples/pypeline/pico_ice/ice40.pcf
```

- **The design** imports its board's modules, which give the part, the clock pin with its
  power-on reset, and the other pins as top-level ports.
- **The pin file** comes from the board's maker and says where each port goes. The ports
  have the file's names.
- **pypelinec** writes the clock constraint, since the design states the clock's rate.

No wrapper HDL is needed. Two boards are supported, the ones on the bench:

| Board | Clock pin | Tools |
|---|---|---|
| pico-ice (`ICE40UP5K-SG48`) | 12 MHz on `ICE_35` | OSS CAD Suite: Yosys, nextpnr-ice40, icepack |
| Arty A7-100T (`xc7a100tcsg324-1`) | 100 MHz on `CLK100MHZ` | OpenXC7, with the part's chip database, a separate download |

Gowin's `--pins` flow keeps working as it is. Vivado and Quartus bitstreams are
[future work](#vivado-and-quartus).

The CPU plan's [M7](cpu_planning.md#m7-one-command-board-bitstreams) builds the RISC-V
board tops this way, with the
[register stages for each pin clock](cpu_planning.md#the-configuration-for-each-pin-clock).

## What exists today

| Piece | Today |
|---|---|
| `--pins FILE` | After the timing build, `SYN.GENERATE_FINAL_BITSTREAM` uses the backend's `GENERATE_BITSTREAM`, or one more `SYN_AND_REPORT_TIMING` for a backend without one. From the code, that fails with Vivado, and with Quartus it repeats the timing run and writes no bitstream. `--no_synth` ignores `--pins` without a message |
| OpenXC7 | Supported: writes `<out_dir>/top/top.bit`. `openxc7_bitstream_test` builds a Basys 3 blink |
| Gowin EDA | Supported: the final run adds the `.cst` beside the generated `.sdc` and writes `top.fs` |
| iCE40 with open tools | `GENERATE_BITSTREAM` repeats the timing run: no pin file, no `icepack` |
| Vivado, Quartus | Timing runs only. Vivado synthesizes out of context, and Quartus makes every pin virtual |
| Board modules | `include/pypeline/board/<board>/`: the Arty's part, clock pin and device pins, and the pico-ice's device pins, named mostly as in the makers' files ([exceptions](#pin-files-and-board-modules)). No clock module for the pico-ice, and no resets |

Checked on `057a48e7` with small blink designs, Yosys 0.48+51, nextpnr-ice40 0.7-142 and
nextpnr-xilinx `a9ceeec`; no bitstream was loaded onto a board:

- **The iCE40 steps work by hand:** a pico-ice blink on the 12 MHz pin clock, with the
  reset below and the unchanged `ice40.pcf`, gives a `top.bin`.
- **A pin file can cover the whole board.** nextpnr-ice40 warns about pins the design
  doesn't have (not at all with `-nowarn`), and nextpnr-xilinx ignores them. It also
  ignores `[current_design]` settings with a warning.
- **The design's clock rate wins over the file's:** with a 100 MHz `create_clock` left in
  the XDC, nextpnr-xilinx still timed a 25 MHz design at 25 MHz.
- **OpenXC7 builds for the Arty A7-100T,** given its chip database: small designs with the
  unchanged `arty.xdc` give a `top.bit` with that part's IDCODE and their ports on the
  file's pins.
- **A one-bit port's plain name matches** in both, although the port is a vector of width
  1 in the VHDL.

## Design

### Command line

- **`--pins FILE` asks for a bitstream.** There is no separate flag.
- **A combination that can't give one is an error, before any synthesis:** `--pins` with
  `--no_synth`, or with a backend that has no bitstream flow. The error names the
  backends that have one for the part. This matters on the pico-ice, where a machine with
  Lattice Diamond installed selects Diamond unless the command says
  `--syn_tool open_tools`.
- **A build that misses timing writes no bitstream.** Today only the timing runs are
  checked, and they place the design without the board's pins. The final run is checked
  too, after routing and before the bitstream is written.
- **The build prints `Bitstream: <path>`.**

### Pin files and board modules

- **The pin file is the board maker's:** Digilent's master XDC, or the pico-ice SDK's
  `ice40.pcf`. The makers comment out some or all lines, so each board's example keeps a
  copy with the lines for its board modules' pins uncommented.
- **Board modules declare the ports under the file's names,** so a design that imports
  them needs no port names of its own. A pin with no module is one `Input` or `Output`
  with the file's name.
- **PMOD pins stay separate.** `board.arty.vga_pmod_ja_jb` and `vga_pmod_jc_jd` name
  their ports `ja_0`, `jb_0` and so on, where Digilent's file has `ja[0]`. They become
  arrays of single bits, `ja: Output[uint1_t[8]]`, which match the file. Different
  `@MAIN`s can drive different bits. As a `uint8_t` they couldn't: elaboration allows one
  writer for the whole number.
- **A connector with pins of both directions uses one port for each pin.** An array has one
  direction, and drives the bits nobody writes to 0. So a design that needs `ja[0]` out
  and `ja[1]` in, or a pin left alone, declares `ja_0: Output[uint1_t]` and
  `ja_1: Input[uint1_t]`. It renames those lines in its copy of the pin file, as the header
  of Digilent's file says to. Both forms were built for the A7-100T and their pins placed.
- **The renamed ports change wrappers that map them,** `ja_0(0) => ja(0)` to
  `ja(0)(0) => ja(0)`. In the repo those are `examples/pypeline/arty/board.vhd`, and
  `examples/arty/board.vhd` with its copy in the
  [Arty RISC-V README](../examples/pypeline/arty/riscv/README.md#vivado).
  `vga_pmod_jc_jd` leaves out `jc_0`, red's lowest bit, and gains it.
- **The pin file holds locations and IO settings, not timing.** A `create_clock` in it is
  redundant, and harmless: nextpnr-xilinx keeps the design's rate. `arty.xdc` keeps its
  own, since the [Vivado wrapper flow](#examples-to-convert) gets its clock from it.

### Clock constraints

pypelinec writes one `create_clock`, or nextpnr's `ctx.addClock`, for each build, in its
own file. The user's file and this one go to the tool as two files, as they do for Gowin.

### Power-on reset

Importing a board's clock brings its reset, made from a few registers that start at their
configuration values. No button or reset pin is involved, not even the Arty's `ck_rst`.
On the pico-ice they are a small counter:

```python
# include/pypeline/board/pico_ice/clocks.py (sketch)
clk12_rst: Wire[uint1_t] = make_reset()
clk12 = make_clock(12.0, reset=clk12_rst)
ICE_35: Input[uint1_t] = clk12

@MAIN(clk12, reset=None)
def clk12_power_on_reset():
    count: Reg[uint6_t]
    done = count == 63
    clk12_rst = ~done
    if ~done:
        count += 1
```

- **It is optional.** A `@MAIN(clk12)` resets nothing unless it asks to, with
  `reset_registers="all"` or a `Reg[T, RESET]`.
- **It needs no constraints or vendor blocks.** The reset is an ordinary synchronous
  signal on the board's clock: no crossing, false path, `ASYNC_REG` or XPM.
- **How long it holds:**
  - pico-ice: 63 cycles, about 5 µs. iCE40 block RAM reads zero for the first
    microseconds after configuration: about 36 cycles on a 12 MHz board in
    [icestorm issue 76](https://github.com/YosysHQ/icestorm/issues/76). A CPU released
    sooner could fetch zeros. The pico-ice measurement top's own two-cycle reset is that
    short, so the board module's replaces it.
  - Arty: a few cycles are enough. The two registers of the
    [Arty measurement top](../examples/pypeline/arty/riscv/measure_top.py) move into
    `board.arty.clocks`.
- **A design can add a button.** `board.arty.buttons` already brings the buttons in
  through two registers:

  ```python
  rst: Wire[uint1_t] = make_reset()

  @MAIN(arty_clocks.clk100, reset=None)
  def reset_button():
      rst = arty_clocks.clk100_rst | arty_buttons.buttons[0]

  @MAIN(arty_clocks.clk100, reset=rst, reset_registers="all")
  def app(): ...
  ```

  Global instances and FIFOs still take the clock's own reset, not this one
  ([Resets and global instances](pypeline_guide.md#resets-and-global-instances)).
- **A clock has one primary reset.** A top that imports the board's clock and gives the
  same rate its own `make_clock(..., reset=)` stops with an error, so the
  measurement tops use the board's reset instead of their own.

The scheme was checked on `057a48e7`: with and without a reset user, and with the button,
it elaborates, and native simulation releases the button version after 63 cycles.

### Synthesis goal

**The final build synthesizes at the clock's real rate,** or at the clock's `syn_mhz=`
when the design asks for [margin](#margin-for-auto-blocks), then places and routes at the
real rate.

pypelinec's internal runs can't be continued into a bitstream, except on iCE40. Only its
runs on single functions use a 1 GHz goal; its runs on the whole design already use the
clock's rate or `syn_mhz=`. What stops their reuse is how they treat the pins:

| Tool | Timing run of the whole design | Final build |
|---|---|---|
| iCE40 open tools | Normal I/O buffers | **Reuses the timing run's Yosys netlist** and only repeats place and route, with the pin file. For the blink this gave the same bitstream, byte for byte. It applies when no `@MAIN` has arguments or a return value, since the timing run adds registers for those, and when the netlist is in the output directory, which a cached timing result doesn't bring. Otherwise Yosys runs again |
| OpenXC7 | No I/O buffers, ports removed | Synthesizes again. Yosys takes no clock goal |

#### Margin for AUTO blocks

`AUTO_PIPELINE` and `AUTO_FSM` add the least hardware that meets the timing run's goal, and
the final run then places the design again with the board's pins. Margin between the two
is what `syn_mhz=` is for: `clk = make_clock(100.0, syn_mhz=110.0)` in the design names the
board's own clock and raises its goal.

Today only tools that stop at synthesis aim at `syn_mhz`. nextpnr places and routes, so it
aims at `mhz`: on the pico-ice, a 12 MHz clock with `syn_mhz=20` was timed at 12 MHz. The
change is in `SYN.GET_TARGET_MHZ`: in a `--pins` build, a clock's `syn_mhz` is the timing
runs' goal with every tool, and the final run is checked at `mhz`. Native simulation
chooses its goal the same way (`goal_mode` in `pypeline_sim.py`) and changes with it.
Builds without `--pins`, and clocks without `syn_mhz`, stay as they are. Logic written
without AUTO blocks has to meet the higher goal too, so a design gives only the margin it
can meet.

### Tool flows

`SYN.GENERATE_FINAL_BITSTREAM` stays the one place that starts a final build. Each backend
has its own `GENERATE_BITSTREAM`. What they share goes in `SYN.py`: the early errors,
removing old outputs, the timing check and the `Bitstream:` line. Scripts are strings in
the backend modules.

| Backend | Steps | New work |
|---|---|---|
| iCE40 (`OPEN_TOOLS`) | nextpnr-ice40 with `--pcf`, `icepack` to `top.bin` | All of it |
| OpenXC7 (`OPEN_TOOLS`) | As today, to `top.bit` | The shared checks |
| Gowin (`GOWIN`) | As today, to `top.fs` | A `GENERATE_BITSTREAM` around today's run, so the early check accepts it. The tool isn't on this machine, so check the generated Tcl |

## Phases

Each phase passes its own tests and updates its docs: the README's
[`--pins` section](README.md#full-bitstream-builds---pins) and command-line table, the
guide's [board clocks](pypeline_guide.md#clock-pins-and-board-clocks), `SYN_DESIGN.md` and
`pypeline_TESTS.md`. Loading bitstreams onto the boards is the user's check.

| Phase | Delivers | Before it starts | Done when |
|---|---|---|---|
| 1. pico-ice | The shared checks; the iCE40 flow; `board.pico_ice.clocks` with its reset; the [pico-ice blink](#examples-to-convert) | — | A registered test builds the blink's `top.bin` with `ice40.pcf` and checks that its pins were placed; tests cover each early error and a final run that misses timing; the bitstream blinks the LED |
| 2. Arty | The shared checks for OpenXC7; the reset in `board.arty.clocks`; the JA to JD port names; the [Arty example](#examples-to-convert); the 100T's chip database in the README's OpenXC7 install steps | — | A registered test builds the example for the A7-100T, it runs on the board, and the Vivado wrapper flow still builds |
| 3. Remaining examples and docs | The other [examples](#examples-to-convert); [margin for AUTO blocks](#margin-for-auto-blocks), first needed by the donuts; README's [Getting Started on a Dev Board](README.md#getting-started-on-a-dev-board) leads with `--pins`, and keeps wrappers for designs with a PLL, several clocks, vendor IP or tristate pins | Phases 1 and 2 | Each converted example's README gives its one command |

Phases 1 and 2 are independent apart from the shared checks, which the first to run adds.
The CPU's M7 follows them.

**When a design misses its pin clock,** the design changes, not the tool. For the CPU that
means other register stages ([the search](cpu_planning.md#100-mhz-through-openxc7)). For
the other examples, try small fixes, such as a register on the limiting path. One that
still misses isn't converted, and the clock it reached is noted here.

## Examples to convert

An example converts when it can run on its board's pin clock:

| Example | Converts? | How |
|---|---|---|
| `pico_ice/top.py`, blink | Phase 1 | On `clk12`, with the board's reset in place of the PLL lock |
| `arty/top.py`, blink and VGA test pattern | Phase 2 | On `clk100`. The 25 MHz pixel rate is one pixel every fourth cycle: the VGA timing advances under an `if`, a clock enable, and its outputs are held in registers between pixels |
| `pico_ice/riscv/riscv_top.py`, `arty/riscv/riscv_top.py` | [M7](cpu_planning.md#m7-one-command-board-bitstreams) | On the pin clocks, with the [pin-clock configurations](cpu_planning.md#the-configuration-for-each-pin-clock) |
| `pico_ice/riscv/measure_top.py`, `arty/riscv/measure_top.py` | Phases 1 and 2 | Already on the pin clocks: use the board's clock and reset, and add the `--pins` command to their READMEs. The pico-ice's keeps its own clock for a `GOAL_MHZ` other than 12, which stands for a PLL's rate |
| `vga_donut.py`, `vga_donut_auto_fsm_next_state.py`, Arty | Phase 3, if they meet 100 MHz without much work | The timing and the donut's state advance every fourth cycle. The pixel pipeline runs every cycle on held inputs, so it needs no clock enable |
| `vga_test_pattern.py`, Arty | No | It is the guide's worked example, one pixel per cycle. `arty/top.py` builds the same picture |
| `pico_ice/vga_top.py` | No | VGA needs 25 MHz, above the 12 MHz pin clock: needs a PLL |
| `pico_ice/i2s_rx_eth_tx/` | No | Two clocks, one from a PLL |
| `blink.py`, `counter.py`, `fsm.py` and the other examples in the top folder, `dsp/` | No | No board pins. `blink.py` stays the Basys 3 test's design |

- **The pico-ice Makefile keeps its PLL flow** (`top.sv`, `icepll`) for the designs that
  need it. Its default becomes the `--pins` command. `make prog_pico` stays.
- **The Arty's Vivado flow stays:** `board.vhd`, `build.tcl`, `program.tcl` and the
  Makefile target that uses them, as the example of a wrapper with a PLL. `board.vhd`
  makes 25 MHz for today's `top.py`, so that version is kept as `arty/pll_top.py` when
  `top.py` moves to the pin clock. `pll_top.py` also covers the A7-35T: OpenXC7's part list
  has `xc7a35tcsg324-1`, not the `xc7a35ticsg324-1L` that `board.arty.part35t` names.

## Future work

None of this is started until the phases above are done and a design needs it.

### Vivado and Quartus

OpenXC7 builds the Arty's bitstreams, so neither is needed yet. If one is added, add both,
so that vendor tool support isn't one vendor's.

- **Vivado:** read the final VHDL, the clock file and the pin file, then run synthesis,
  placement, routing and `write_bitstream`. Internal runs turn "no ports matched" messages
  into errors: the pin file must be read without that, since it covers the whole board.
  Its result depends on the synthesis goal: one CPU core met 100 MHz after routing only
  when synthesized at 1 GHz ([goal 1's result](cpu_planning.md#goal-1s-result)).
- **Quartus:** a project with the final VHDL, the clock file and real pins, compiled to
  `top.sof`. The pin file is the maker's `.qsf` assignments, which are Tcl.
- **Both:** their timing runs synthesize without real pins, so the final build synthesizes
  again. `SYN.WRITE_CLK_CONSTRAINTS_FILE` constrains a clock bound to a pin through the
  internal net (`get_nets clk_100p0`), which Quartus can't match
  ([#137](issues_inventory.md#issue-137)), and an unmatched clock isn't timed: name the
  port instead (`get_ports CLK100MHZ`). Check how each names the bits of an array port and
  a one-bit port.

### Pins named in Pypeline

Pins written in the design or its board modules instead of a pin file, with pypelinec
generating the constraints for each tool. A bitstream build would then need no pin file,
so it would need its own flag, such as `--bit_gen`. Two forms were considered:

- an annotation on the port: `led0_r: Output[uint1_t, Pin("G6", IOSTANDARD="LVCMOS33")]`;
- a call beside `PART()`: `PIN("led0_r", "G6", IOSTANDARD="LVCMOS33")`.

A third form adds no syntax: a board module names its maker's pin file, so a design that
imports the board needs no `--pins`.

### One PLL

A PLL can live in the design as Pypeline code, and `--pins` could then build it: a
`@hw_func` whose body is [raw VHDL](pypeline_guide.md#raw-vhdl-passthrough-vhdl) for the
vendor's PLL, in a `@MAIN` on the pin clock, drives a
[clock wire](pypeline_guide.md#clocks-made-by-logic) and an `ASYNC` lock wire. Two
registers on the new clock turn the lock into its reset. Small designs (on `ce350cd6`)
showed that today's compiler builds this, and which primitive to use:

| Family | Primitive | Result |
|---|---|---|
| iCE40 | `SB_PLL40_CORE` | Works. `SB_PLL40_PAD` fails in timing runs, which have no pin file to place its input |
| Xilinx 7-series, OpenXC7 | `PLLE2_BASE` and a `BUFG` | Works. `MMCME2_BASE` fails with its generics declared `real`, as Vivado's library has them, and works with `string` |
| Xilinx 7-series, Vivado | `MMCME2_BASE` | Timed at the right rate |

Each board module would state its PLL's settings and the rate they achieve, copied from
`icepll` or the Clocking Wizard. This would convert `pico_ice/vga_top.py`, and let the
CPU run at [goal 2's clocks](cpu_planning.md#goal-2s-result). Native simulation runs one
clock, so a design holding its PLL isn't simulated natively: its logic goes in a module
that a simulation top runs on a pin clock.

### Programming and IO primitives

- **Programming the board** from `pypelinec`, through openFPGALoader or dfu-util.
- **Tristate pins** need an `inout` port, and Pypeline's ports have one direction. Either
  a generated wrapper around `top` holds the buffers, or a new port kind does. The first
  user is the StreamSoC camera
  ([StreamSoC gaps](pypeline_stream_soc_gaps.md#8-board-support-and-vendor-ip)).
- **DDR, differential and SERDES pins** have one direction at the pad, so raw VHDL inside
  the design can hold their primitives.

### More tools and clocks

- **`--pins` for the remaining tools:** Lattice (Diamond, and ECP5 through `ecppack`),
  Efinix, Cologne Chip, and Gowin's open flow. Until then `--pins` with them is an error.
- **Several clocks:** designs such as `i2s_rx_eth_tx` keep a manual flow. They would need
  constraints for each clock pin and asynchronous clock groups in the final build.
- **Building through another project** was considered and rejected. LiteX and Amaranth need
  a top in their own HDL, and write a bitstream when timing fails; FuseSoC, Edalize, apio
  and PyFPGA run the same tools on pin files the user writes. LiteX's board files and PLL
  settings search are worth borrowing from for the items above.

## Open question

**Does the CPU meet 100 MHz on the Arty through OpenXC7?** Only Vivado has timed it there.
Another session is timing it. If it misses, its register stages change
([100 MHz through OpenXC7](cpu_planning.md#100-mhz-through-openxc7)), and the Arty stays
on OpenXC7.
