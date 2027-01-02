# pico-ice Pypeline example

A [Makefile](https://en.wikipedia.org/wiki/Make_%28software%29) project that builds a
Pypeline design into a bitstream for the [pico-ice](https://pico-ice.tinyvision.ai/) and
pico2-ice boards (Lattice iCE40 UltraPlus 5K FPGA). It is the Pypeline version of
[ice_makefile_pipelinec](../../pico-ice/ice_makefile_pipelinec), which in turn is based on
the pico-ice SDK's
[ice_makefile_blinky](https://github.com/tinyvision-ai-inc/pico-ice-sdk/tree/main/examples/ice_makefile_blinky).

For the bigger picture see
[Getting Started on a Dev Board](../../../docs/README.md#getting-started-on-a-dev-board).

## Build and program

Linux only for now. Install the [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build)
and point `OSS_CAD_SUITE` at it (see the pico-ice docs on
[programming the FPGA](https://pico-ice.tinyvision.ai/md_programming__the__fpga.html)).
From this directory:

```
make clean all OSS_CAD_SUITE=/path/to/oss-cad-suite && make prog_pico OSS_CAD_SUITE=/path/to/oss-cad-suite
```

For a design on the board's 12 MHz pin clock, such as the default [top.py](top.py),
`make all` runs one `pypelinec` command, which writes the bitstream itself
([`--pins`](../../../docs/README.md#full-bitstream-builds---pins)). From the repository root,
with the OSS CAD Suite's `bin/` on the `PATH`:

```
./src/pypelinec examples/pypeline/pico_ice/top.py --comb --syn_tool open_tools --pins examples/pypeline/pico_ice/ice40.pcf --out_dir /path/to/output
```

A design that needs another clock rate goes through [a PLL and a wrapper](#what-the-makefile-does).

`make prog_pico` uploads `gateware.bin` with `dfu-util` (using `sudo`). For the
pico2-ice use `make prog_pico2`, which copies the bitstream over with `mpremote`
(`pip3 install mpremote`). After a build, `make gateware.uf2` makes a UF2 image to
[program by drag-and-drop](https://pico-ice.tinyvision.ai/md_programming__the__fpga.html)
(needs `bin2uf2` on the `PATH`). `PIPELINEC_REPO` is only needed if this directory is copied out of the
PipelineC repo.

| Design | Command | What it does |
|---|---|---|
| [top.py](top.py) | `make clean all` | Blinks the red channel of the RGB LED once a second |
| [vga_top.py](vga_top.py) | `make clean all PYPELINE_TOP_FILE=vga_top.py` | 640x480 VGA test pattern on a 12-bit VGA PMOD plugged into PMOD0+PMOD1 |
| [i2s_rx_eth_tx/i2s_rx_eth_tx_top.py](i2s_rx_eth_tx/i2s_rx_eth_tx_top.py) | `make clean all PYPELINE_TOP_FILE=i2s_rx_eth_tx/i2s_rx_eth_tx_top.py PLL_CLK_MHZ=22.579 NEXTPNR_ARGS="--pre-pack i2s_rx_eth_tx/i2s_rx_eth_tx_clocks.py"` | Audio from an I2S PMOD on PMOD1 sent as Ethernet frames through an RMII PHY on PMOD0, see [I2S audio to Ethernet](#i2s-audio-to-ethernet) |
| [riscv/riscv_top.py](riscv/riscv_top.py) | `make clean all PYPELINE_TOP_FILE=riscv/riscv_top.py PLL_CLK_MHZ=16.0 NEXTPNR_ARGS="--freq 16 --timing-allow-fail" PYPELINEC_ARGS="..."`, with each program's arguments in [riscv/README.md](riscv/README.md) | The single-cycle RISC-V CPU running a blinky, a UART echo or a short ISA test, which reports its result on the RGB LED and the USB serial port |

## What the Makefile does

For the designs on the pin clock (`PIN_CLOCK_TOP_FILES`: `top.py` and
`riscv/measure_top.py`), the `pypelinec --pins` command
[above](#build-and-program), then a copy of its bitstream to `gateware.bin`. Any other
design is built around a PLL:

1. `pypelinec` turns the `.py` design into VHDL, listed in
   `pypeline_output/vhdl_files.txt`. The generated top-level module is named
   `pypeline_top` (`--top pypeline_top`). The `--comb --no_synth` flags skip
   Pypeline's own timing-driven synthesis runs, which these designs don't need.
   `PYPELINEC_ARGS` adds more `pypelinec` arguments, such as `-D NAME=VALUE` design
   parameters.
2. `icepll` writes `pll.v`, a PLL that makes `PLL_CLK_MHZ` from the board's 12 MHz clock.
3. GHDL (as a Yosys plugin) reads the VHDL, Yosys reads the [top.sv](top.sv) wrapper and
   `pll.v`, and `synth_ice40` writes a `.json` netlist.
4. `nextpnr-ice40` places and routes the netlist using the [ice40.pcf](ice40.pcf) pin
   constraints, writing an `.asc` file.
5. `icepack` converts the `.asc` file into the `gateware.bin` bitstream.

## Top level IO

The top-level IO has to match across these files, of which a design on the pin clock has
no `top.sv`:

1. The `.py` design: `Input[T]`/`Output[T]` names become top-level port names, for
   example `ICE_41: Output[uint1_t]` for the red LED.
2. [top.sv](top.sv): instantiates the PLL and the Pypeline generated `pypeline_top`,
   connecting ports to the same-named wires with the `.*` wildcard.
3. [ice40.pcf](ice40.pcf): which FPGA pin each top.sv port uses (for nextpnr).

`top.sv` and `ice40.pcf` already list every pin used by the pico-ice examples, so
using another of those pins is usually just one `Input`/`Output` declaration named after
the pin in the `.py` design. Pins not in that list need adding to all three files. The
`board.pico_ice.vga_pmod01` module that [vga_top.py](vga_top.py) imports declares its
PMOD pins this way, as `board.pico_ice.rgb_led` does for the RGB LED and
`board.pico_ice.uart` for the UART on `ICE_25` (TX) and `ICE_27` (RX), which the RP2040
bridges to a USB serial port.

## Clocks

A design on the pin clock imports
[`board.pico_ice.clocks`](../../../include/pypeline/board/pico_ice/clocks.py), as
[top.py](top.py) does: the 12 MHz clock on `ICE_35`, with a power-on
[reset](../../../docs/pypeline_guide.md#clock-pins-and-board-clocks). It needs no PLL.

Any other design runs on one clock, from a PLL, at `PLL_CLK_MHZ` (default `25.0`):

```
make clean all PYPELINE_TOP_FILE=riscv/riscv_top.py PLL_CLK_MHZ=16.0
```

The Makefile uses that one variable to:

1. Generate `pll.v` with `icepll`. `icepll` picks the closest rate it can make; the
   "Achieved output frequency" comment at the top of `pll.v` shows it.
2. Pass it to `pypelinec` as `-D PLL_CLK_MHZ=...`. The design declares the parameter with
   `PLL_CLK_MHZ = param("PLL_CLK_MHZ", 25.0)` and uses it in `make_clock(PLL_CLK_MHZ)` and
   `@MAIN(PLL_CLK_MHZ)`. `make_clock` names the clock port `pll_clk` to match the wrapper,
   rather than the default rate-derived name such as `clk_25p0`.
3. Tell `nextpnr-ice40` the target clock rate (`--freq $(PLL_CLK_MHZ)`).

The PLL's `locked` output is the `pll_locked` input.
[riscv/riscv_top.py](riscv/riscv_top.py) passes it through two registers into a
reset `Wire`, the reset of `pll_clk`, so its logic is held in
[reset](../../../docs/pypeline_guide.md#resets) until the lock is stable.
[vga_top.py](vga_top.py) needs the 25 MHz VGA pixel clock and
stops with an error for any other `PLL_CLK_MHZ`.

If a PLL design does not meet timing at `PLL_CLK_MHZ`, `nextpnr` fails with an error like
the one below. A design on the pin clock stops with `TIMING NOT MET` instead, and no
bitstream.

```
ERROR: Max frequency for clock 'pll_clk_$glb_clk': 59.73 MHz (FAIL at 100.00 MHz)
```

## I2S audio to Ethernet

[i2s_rx_eth_tx/i2s_rx_eth_tx_top.py](i2s_rx_eth_tx/i2s_rx_eth_tx_top.py) receives stereo audio
from a Digilent [Pmod I2S2](https://reference.digilentinc.com/pmod/pmodi2s2/reference-manual) on PMOD1 and
sends each sample pair as one Ethernet frame through a LAN8720 RMII PHY board on PMOD0. It is
the Pypeline version of the old PipelineC design
[i2s_rx_eth_tx_top.c](../../pico-ice/ice_makefile_pipelinec/i2s_rx_eth_tx/i2s_rx_eth_tx_top.c),
converted function by function, so the two read side by side. The old design is described in
the PipelineC wiki's
[pico-ice Audio -> Ethernet](https://github.com/JulianKemmerer/PipelineC/wiki/Example:-StreamSoC#pico-ice-audio---ethernet)
section of the StreamSoC page, with its receiving side, and the wiki also has
[I2S Audio](https://github.com/JulianKemmerer/PipelineC/wiki/Example:-I2S-Audio) and
[Ethernet](https://github.com/JulianKemmerer/PipelineC/wiki/Example:-Ethernet) pages. The
receiving device is the old
[eth_to_i2s](../../stream_soc/eth_to_i2s/hardware/device.c) design, which reads these frames
and cannot change.

```
make clean all PYPELINE_TOP_FILE=i2s_rx_eth_tx/i2s_rx_eth_tx_top.py PLL_CLK_MHZ=22.579 \
    NEXTPNR_ARGS="--pre-pack i2s_rx_eth_tx/i2s_rx_eth_tx_clocks.py" OSS_CAD_SUITE=/path/to/oss-cad-suite
```

**Pins.** The names are the `ICE_XX` pins of [ice40.pcf](ice40.pcf), from the pin maps of the
old C board headers. The I2S PMOD, in
[board/pico_ice/i2s_pmod1.py](../../../include/pypeline/board/pico_ice/i2s_pmod1.py):
MCLK `ICE_43` (tx) and `ICE_42` (rx), LRCK `ICE_38` and `ICE_36`, SCLK `ICE_34` and `ICE_32`,
data out `ICE_31` and data in `ICE_28`. The RMII PHY, in
[board/pico_ice/rmii_pmod0.py](../../../include/pypeline/board/pico_ice/rmii_pmod0.py):
50 MHz clock `ICE_4`, rx0 `ICE_2`, rx1 `ICE_48`, crs_dv `ICE_3`, tx0 `ICE_46`, tx_en `ICE_47`
and tx1 `ICE_45`. The LAN8720 board is not a real standard PMOD: it is inserted offset in the
PMOD connector, with only the RMII signals connected and VCC and GND jumpered. The on-board
RGB LED blinks blue from the 50 MHz clock, a check that the PHY's clock is there.

**Boards.** `make ... BOARD=PICO2` builds for the pico2-ice, whose PMOD0 pins differ: tx_en is
`ICE_45`, tx1 is `ICE_47` and rx1 is `ICE_44`
([board/pico2_ice/rmii_pmod0.py](../../../include/pypeline/board/pico2_ice/rmii_pmod0.py)).
Those pins are from the old `pico2_ice.h` and have not been tried on hardware. The PMOD1 pins
are the pico-ice's on both boards; the old `pico2_ice.h` declares no input on PMOD1 b, so
`ICE_28` as the I2S data input is untested on the pico2-ice.

**Clocks.** There are two. The PLL makes the 22.579 MHz I2S master clock, `PLL_CLK_MHZ`
(`pll_clk`, as for the other designs, but this one stops with an error for any other value,
since the Pmod I2S2 needs that master clock for 44.1 kHz audio). The PHY makes the 50 MHz RMII
clock, which comes in on `ICE_4`. Samples cross from the I2S clock to the RMII clock in an
async FIFO, with skid buffers, as in the C design. [i2s_rx_eth_tx_clocks.py](i2s_rx_eth_tx/i2s_rx_eth_tx_clocks.py)
tells `nextpnr-ice40` both rates (`--pre-pack`); the build's
[clock_crossings.log](../../../docs/README.md#generated-files-and-reports) lists the FIFOs.

**Reset.** As in the C design, there is no Pypeline reset: the PLL's `pll_locked` input is the
I2S MAC's `reset_n` signal, an ordinary signal that holds its state machines in their start
state while it is 0.

**Frames.** Each frame holds one `i2s_sample_in_mem_t`, 8 bytes: the left then the right
sample, each a signed 24-bit sample sign extended to an int32 and sent least significant byte
first (see [i2s/i2s_32b.py](../../../include/pypeline/i2s/i2s_32b.py)). The destination MAC
address is `A0:B1:C2:D3:E4:F5`, the source is zero and the ethertype is `FFFF`. Frames are
padded to the 60 byte minimum and end with the CRC32, as for any Ethernet frame. The MAC
adds no inter-packet gap of its own.
A build also writes `software/pypeline_host_types.py`, a stand-alone Python module that packs
and unpacks those 8 bytes for software on the receiving host.

**Timing.** The 50 MHz clock has little margin on the iCE40UP5K, and whether a build meets it
depends on both the placement seed and the generated netlist, so a compiler change can move the
result either way. With nextpnr-ice40 0.7-142 from the OSS CAD Suite (Yosys 0.48+51, `icepll`
clock 22.579 MHz) and the compiler at commit `656e3491`, seeds 0, 2, 3 and 5 met 50 MHz (50.6
to 54.5 MHz) and seeds 1 and 4 failed (48.5 and 49.0 MHz); the 22.579 MHz clock met timing with
every seed. When `nextpnr` stops with `ERROR: Max frequency for clock ... FAIL at 50.00 MHz`,
`make ... NEXTPNR_SEED=3` builds the same netlist with another placement seed. The critical path
is in `rmii_tx_mac`'s bit counter and state logic (`net/rmii_eth_mac.py`), where routing is about
two thirds of the delay.

A very complete `Makefile` example is provided for the UPduino v3 by Xark:
<https://github.com/XarkLabs/upduino-example/>
