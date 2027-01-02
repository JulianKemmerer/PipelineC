# Arty A7 Pypeline example

Builds a Pypeline design into a bitstream for the
[Digilent Arty A7](https://digilent.com/reference/programmable-logic/arty-a7/start)
(Xilinx Artix-7 FPGA). [top.py](top.py) blinks RGB LED 0 and draws a 640x480 VGA test
pattern on a 12-bit VGA PMOD plugged into PMOD headers JA and JB. It runs on the board's
100 MHz pin clock, so `pypelinec` builds its Arty A7-100T bitstream by itself, through
OpenXC7. [pll_top.py](pll_top.py) is the same demo on a 25 MHz PLL clock, built with
Vivado, and it also covers the A7-35T. They are the Pypeline version of the
[PipelineC Arty examples](../../arty).
[riscv/](riscv/README.md) runs the single-cycle RISC-V CPU on the Arty A7-100T, with its
results on the LEDs and a VGA monitor.

For the bigger picture see
[Getting Started on a Dev Board](../../../docs/README.md#getting-started-on-a-dev-board).

## Build and program

Linux only for now. [Install](../../../docs/README.md#synthesis-tools) the OSS CAD Suite and
OpenXC7, with the chip database of the A7-100T's part, `xc7a100tcsg324`. From the repository
root:

```
./src/pypelinec examples/pypeline/arty/top.py --comb --syn_tool open_tools --pins examples/pypeline/arty/arty.xdc --out_dir /path/to/output
openFPGALoader -b arty_a7_100t /path/to/output/top/top.bit
```

The first command ends with `Bitstream: <path>`
([`--pins`](../../../docs/README.md#full-bitstream-builds---pins)). `openFPGALoader` comes
with the OSS CAD Suite and loads the FPGA over the board's USB cable (volatile: it is lost
at power off).

## Vivado and a PLL

[pll_top.py](pll_top.py) needs the [board.vhd](board.vhd) wrapper, which makes its 25 MHz
clock with a PLL. With `vivado` on the `PATH` (or `VIVADO=/path/to/vivado`), from this
directory:

```
make clean all && make prog
```

`make prog` loads `board.bit` into the FPGA over the board's USB cable (volatile too). For
an Arty A7-100T, switch [pll_top.py](pll_top.py) to `import board.arty.part100t` and build
with `make clean all PART=xc7a100tcsg324-1`. `PIPELINEC_REPO` is only needed if this
directory is copied out of the PipelineC repo.

The Makefile:

1. Runs `pypelinec` on the design, writing the VHDL and a `read_vhdl.tcl` script that
   adds it to Vivado into `pypeline_output/`. The `--comb --no_synth` flags skip
   Pypeline's own timing-driven synthesis runs, which this design doesn't need.
2. Runs Vivado in batch mode on [build.tcl](build.tcl): reads the generated VHDL, the
   [board.vhd](board.vhd) wrapper, and the [arty.xdc](arty.xdc) pin constraints, then
   synthesizes, places, routes and writes `board.bit`, plus `utilization.rpt` and
   `timing_summary.rpt` reports.

Prefer the Vivado GUI? Make a new project for your part, add `board.vhd` and
`arty.xdc`, then in the Tcl console run `source pypeline_output/read_vhdl.tcl` and click
Generate Bitstream. Program the board from the
[Hardware Manager](https://digilent.com/reference/programmable-logic/guides/vivado-hardware-manager).

## Top level IO

[arty.xdc](arty.xdc) says which FPGA pin each port uses, copied from Digilent's master
`.xdc` files. Uncomment more lines from
[Arty-A7-100-Master.xdc](../../arty/Arty-A7-100-Master.xdc) or
[Arty-A7-35-Master.xdc](../../arty/Arty-A7-35-Master.xdc) to add pins.

For [top.py](top.py), each `Input[T]`/`Output[T]` name is its port's name in that file: for
example `led0_b: Output[uint1_t]`, `CLK100MHZ` from
[board.arty.clocks](../../../include/pypeline/board/arty/clocks.py), and `ja` and `jb` from
`board.arty.vga_pmod_ja_jb`, which declares them as `Output[uint1_t[8]]`, so `jb[0]` is the
file's `jb[0]`. With `--pins`, a port that the file leaves out is an error. That is why the
file also constrains `jb[6]` and `jb[7]`, which the VGA PMOD leaves unconnected.

Different `@MAIN`s can drive different bits of an array port, and the bits that none drives
are 0. An array port has one direction. For a connector with pins of both directions, or
with a pin to leave alone, declare one port for each pin, such as `ja_0: Output[uint1_t]`
and `ja_1: Input[uint1_t]`, and rename those lines in your copy of the pin file.

For [pll_top.py](pll_top.py), the top-level IO has to match across three files:

1. [pll_top.py](pll_top.py): `Input[T]`/`Output[T]` names become top-level port names.
2. [board.vhd](board.vhd): the top-level entity named `board`, with one port per board
   pin. It instantiates the PLL and the Pypeline generated `top` entity, and its
   `top_inst` port map connects them.
3. [arty.xdc](arty.xdc): which FPGA pin each `board` port uses.

A 1-bit Pypeline port is a VHDL `unsigned(0 downto 0)`, so the port map connects its
single element, as in `led0_b(0) => led0_b`. An array port is connected element by element,
as in `ja(0)(0) => ja(0)`.

## Clocks

Every `@MAIN` in [top.py](top.py) runs on the 100 MHz pin clock of
[board.arty.clocks](../../../include/pypeline/board/arty/clocks.py), with that module's
power-on reset, which holds for the first two cycles after the FPGA is configured. The VGA
pixel rate is 25 MHz: the VGA timing advances every fourth cycle, through an `if` that
acts as a clock enable, and the pixel is held between.

Every `@MAIN` in [pll_top.py](pll_top.py) runs at 25 MHz, so the generated top level has one
clock input named after that rate, `clk_25p0`. [board.vhd](board.vhd) makes the 25 MHz
clock from the board's 100 MHz `CLK100MHZ` with an `MMCME2_BASE` PLL primitive and passes
its `LOCKED` output in as `pll_locked`. [pll_top.py](pll_top.py) passes it through two
registers into a reset `Wire`, `pll_rst`, the clock's reset, which holds the blinking and
VGA logic in [reset](../../../docs/pypeline_guide.md#resets) until the clock is stable.
Changing the rate of a `@MAIN` changes the clock port name, so the PLL settings and the
port map need updating too. To pick a fixed clock port name instead, see
[`make_clock`](../../../docs/pypeline_guide.md#naming-a-clock-with-make_clock), as used by
the [pico-ice example](../pico_ice).

Vivado derives the 25 MHz clock's timing constraint from the 100 MHz `create_clock` in
`arty.xdc`. `pypeline_output/clocks.xdc` constrains `clk_25p0` as a top-level input pin,
which only applies when the generated `top` is itself the top level, so `build.tcl` does
not read it.
