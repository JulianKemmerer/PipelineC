# pico-ice RISC-V board top

[riscv_top.py](riscv_top.py) runs the [RISC-V SoC](../../riscv/README.md)
on the pico-ice, built with the [pico-ice example](../README.md)'s
[Makefile](../Makefile), [top.sv](../top.sv) and [ice40.pcf](../ice40.pcf). The PLL in
`top.sv` runs the core at its lowest rate, 16 MHz (`icepll` achieves 15.938 MHz), and
the PLL's lock releases the reset. No button resets the CPU: reprogram the board to run
the program again.

Each program is its own bitstream, because the firmware is in the memories' contents.
The iCE40 UP5K holds only small programs, so each build turns traps off
(`WITH_TRAPS=0`) and sizes the instruction and data memories (`IMEM_SIZE`, `DMEM_SIZE`,
in bytes) to the program.

- **The RGB LED** shows bits 0 to 2 of the `gpio` LED register: red, green and blue.
- **The console's UART** is on `ICE_25` (TX) and `ICE_27` (RX). The pico-ice's RP2040
  bridges them to its second USB serial port, "iCE40 UART", at 115,200 baud. On Linux,
  with no other USB serial device plugged in, that is `/dev/ttyACM1` (`/dev/ttyACM0` is
  the RP2040's own). `ls -l /dev/serial/by-id/` shows both. The top derives the
  bit period from `PLL_CLK_MHZ`, giving 138 clocks per bit at 16 MHz.
- **Board bring-up** (`-D RUN_REPORT=1`) adds the
  [run report](../../../../include/pypeline/cpu/run_report.py) and gives it the RGB
  LED. The LED is blue while the CPU runs, green after a pass (exit code 1) and red
  after any other halt. After the halt, the TX pin sends the report as one text line,
  repeated about once a second
  ([UART formatter](../../../../include/pypeline/cpu/run_report.py)):

  ```
  exit=00000001 cycles=0000001D sig=047C7E0C pc=0000008C retired=0000001D
  ```

  The fields are the exit code, cycle count, signature, halt PC and retired count,
  eight hex digits each. The retired count includes every finished instruction with
  traps disabled, including the exit store. The cycle count is the number of executed
  cycles, the halt cycle included. The signature folds in the PC of each completed
  instruction:
  `sig = ((sig << 1) ^ (0x04C11DB7 if sig[31] else 0)) ^ pc`, starting from 0.
  C programs and prebuilt ELFs default to GPIO and console. ISA tests enable
  the report by default. Use `-D RUN_REPORT=0` for an ISA test with GPIO and console.

## Table of Contents

- [Memories](#memories)
- [Commands](#commands)
  - [Native simulation](#native-simulation)
  - [The multi-cycle cores](#the-multi-cycle-cores)
- [Measurement top](#measurement-top)
- [Checklist](#checklist)
- [Afterwards: the audio design](#afterwards-the-audio-design)

## Memories

The UP5K has 5,280 LUT4s and as many flip-flops, no distributed RAM, 30 block RAMs
of 4 Kbit (EBR, 15 KiB in all) and four SPRAMs. Block RAM and SPRAM read on a clock edge,
and only EBR takes initial contents from the bitstream.

- **The single-cycle core** reads its memories combinationally, so they become logic: the
  ROM is reduced to LUTs, and the DMEM and register file become flip-flops. Only small
  programs fit, such as the three below.
- **The multi-cycle cores** read on a clock edge, so the IMEM, DMEM and register file go
  in EBR, the register file taking four of them.

## Commands

From `examples/pypeline/pico_ice/`, with `OSS_CAD_SUITE` set as the
[pico-ice example](../README.md#build-and-program) describes and the RISC-V GCC
installed as the [RISC-V example](../../riscv/README.md) describes. Build one program,
then program the board:

```sh
# Blink
make clean all PYPELINE_TOP_FILE=riscv/riscv_top.py PLL_CLK_MHZ=16.0 NEXTPNR_ARGS="--freq 16 --timing-allow-fail" PYPELINEC_ARGS="-D PROGRAM=gpio/software/blinky.c -D WITH_TRAPS=0 -D IMEM_SIZE=128 -D DMEM_SIZE=4"
# UART echo
make clean all PYPELINE_TOP_FILE=riscv/riscv_top.py PLL_CLK_MHZ=16.0 NEXTPNR_ARGS="--freq 16 --timing-allow-fail" PYPELINEC_ARGS="-D PROGRAM=console/software/echo_loop.c -D WITH_TRAPS=0 -D IMEM_SIZE=256 -D DMEM_SIZE=16"
# Run report of the rv32ui/lui ISA test
make clean all PYPELINE_TOP_FILE=riscv/riscv_top.py PLL_CLK_MHZ=16.0 NEXTPNR_ARGS="--freq 16 --timing-allow-fail" PYPELINEC_ARGS="-D ISA_TEST=rv32ui/lui -D WITH_TRAPS=0 -D IMEM_SIZE=256 -D DMEM_SIZE=16"

make prog_pico
```

`--timing-allow-fail` lets `nextpnr` write the bitstream although its timing estimate
for the core is below 16 MHz. On the bench,
the chip ran these three programs correctly at 15.938 MHz with the four-field report
on the `rv32ui/lui` build. A clock too fast for the core shows as a hang, garbled serial
text or a report line that differs from the one above.

Each `make clean all` replaces the previous design's build in this directory,
`gateware.bin` included.

### Native simulation

From the repository root, with `OUT` a scratch directory outside the source tree, the
same build runs in native simulation:

```sh
./src/pypelinec examples/pypeline/pico_ice/riscv/riscv_top.py --sim --comb --run all --out_dir "$OUT/pico_lui" -D PLL_CLK_MHZ=16.0 -D ISA_TEST=rv32ui/lui -D WITH_TRAPS=0 -D IMEM_SIZE=256 -D DMEM_SIZE=16
```

A report build prints its run report one cycle after the halt, which the board must send:

```
exit=00000001 cycles=0000001D sig=047C7E0C pc=0000008C retired=0000001D
```

Blink and the echo never halt. Run them for a set number of cycles, such as
`--run 500` with `-D BLINK_CYCLES=100` for blink; the gpio device prints each change of
its LED register as `LEDs <3><2><1><0>`, 1 for a lit LED. The RGB LED shows bits 0 to 2:
red, green and blue. The simulated RX pin stays idle, so the echo receives nothing.

### The multi-cycle cores

`-D CORE=fsm` selects the FSM core and `-D CORE=staged` selects the staged core.
With `REGFILE_BRAM`, an instruction takes two cycles in either style, or three for a load or store
when the memory or device responds in one cycle. Yosys maps the FSM core's
instruction and data memories and register file to EBR. Use the larger
memory sizes below for the first bench check of booting firmware from EBR.
Both styles fit the UP5K in the open-tools fit check of the
[measurement top](#measurement-top), and so does the FSM board build of the `rv32ui/lui` image below.
The manual flow for that check runs
from `examples/pypeline/pico_ice/`, programming each image before moving on to the
next checklist item.

```sh
# Blink
make clean all PYPELINE_TOP_FILE=riscv/riscv_top.py PLL_CLK_MHZ=16.0 NEXTPNR_ARGS="--freq 16 --timing-allow-fail" PYPELINEC_ARGS="-D CORE=fsm -D PROGRAM=gpio/software/blinky.c -D WITH_TRAPS=0 -D IMEM_SIZE=4096 -D DMEM_SIZE=2048"
# UART echo
make clean all PYPELINE_TOP_FILE=riscv/riscv_top.py PLL_CLK_MHZ=16.0 NEXTPNR_ARGS="--freq 16 --timing-allow-fail" PYPELINEC_ARGS="-D CORE=fsm -D PROGRAM=console/software/echo_loop.c -D WITH_TRAPS=0 -D IMEM_SIZE=4096 -D DMEM_SIZE=2048"
# Run report of the rv32ui/lui ISA test
make clean all PYPELINE_TOP_FILE=riscv/riscv_top.py PLL_CLK_MHZ=16.0 NEXTPNR_ARGS="--freq 16 --timing-allow-fail" PYPELINEC_ARGS="-D CORE=fsm -D ISA_TEST=rv32ui/lui -D WITH_TRAPS=0 -D IMEM_SIZE=4096 -D DMEM_SIZE=2048"

make prog_pico
```

For the report in native simulation, run from the repo root.

```sh
./src/pypelinec examples/pypeline/pico_ice/riscv/riscv_top.py --sim --comb --run all \
  -D CORE=fsm -D PLL_CLK_MHZ=16.0 -D ISA_TEST=rv32ui/lui -D WITH_TRAPS=0 \
  -D IMEM_SIZE=4096 -D DMEM_SIZE=2048 --out_dir "$OUT/pico_lui_fsm"
```

Run the same firmware on the staged core with:

```sh
./src/pypelinec examples/pypeline/pico_ice/riscv/riscv_top.py --sim --comb --run all \
  -D CORE=staged -D PLL_CLK_MHZ=16.0 -D ISA_TEST=rv32ui/lui -D WITH_TRAPS=0 \
  -D IMEM_SIZE=4096 -D DMEM_SIZE=2048 --out_dir "$OUT/pico_lui_staged"
```

Both native simulations print this line at the exit store.

```
exit=00000001 cycles=0000003C sig=047C7E0C pc=0000008C retired=0000001D
```

## Measurement top

[`measure_top.py`](measure_top.py) builds each core under one set of conditions, for
comparing cores and configurations. The RP2040 clocks the SoC directly at
12 MHz on `ICE_35` by default, and a two-register power-on reset holds it in
reset for the first two cycles. `GOAL_MHZ` defaults to 12; changing it changes
the generated clock rate to stand for a PLL output. The top builds
`software/capacity.c` without traps, with 4 KiB
of IMEM and 2 KiB of DMEM. Other values for the program, traps or sizes stop the
build with an error. Select a multi-cycle core with `-D CORE=fsm` or `-D CORE=staged`.
Select its [configuration](../../../../include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations)
with `-D CORE_CONFIG=NAME`.
The multi-cycle SoC registers map requests, adding one cycle to an MMIO access.

The shortest configuration found that meets the 12 MHz pin clock is
`REGFILE_BRAM_OTHER_EXE_REG`, for both cores, placed and routed with the board PCF.
The staged `STREAMSOC` configuration meets it too. Its RAM loads and stores take six
cycles.

The top always builds the run report. The active-low RGB LED shows the run
state. `ICE_25` carries console TX until halt, then sends the report about once
a second. `ICE_27` carries console RX. A `--pins` build with the
[board PCF](../ice40.pcf) writes a bitstream of a multi-cycle configuration that meets the
pin clock.

```sh
./src/pypelinec examples/pypeline/pico_ice/riscv/measure_top.py --sim --comb --run all \
  -D PROGRAM=software/capacity.c -D WITH_TRAPS=0 -D IMEM_SIZE=4096 -D DMEM_SIZE=2048 \
  --out_dir "$OUT/pico_measure_sim"
```

```
exit=00000001 cycles=0000009B sig=95D1723E pc=00000038 retired=0000009B
```

With `-D CORE=fsm` or `-D CORE=staged`, the same capacity program prints this report.

```
exit=00000001 cycles=00000159 sig=95D1723E pc=00000038 retired=0000009B
```

Select the open-tools backend for the Yosys and nextpnr fit check:

```sh
./src/pypelinec examples/pypeline/pico_ice/riscv/measure_top.py --comb --syn_tool open_tools \
  -D PROGRAM=software/capacity.c -D WITH_TRAPS=0 -D IMEM_SIZE=4096 -D DMEM_SIZE=2048 \
  --out_dir "$OUT/pico_measure_synth"
```

At these memory sizes the single-cycle core exceeds the UP5K's capacity in the
intermediate Yosys mapping. Both multi-cycle cores map the memories to EBR
and place, at `REGFILE_BRAM` and at `MOST_REGISTERS_COMB_EXE`. Two cuts in the shared
library make them fit: execute's
[shared adder, subtractor and shifter](../../../../include/pypeline/riscv/pypeline_riscv_guide.md#two-versions-of-execute)
and the memory map's
[one-bit handshake flags](../../../../include/pypeline/riscv/pypeline_riscv_guide.md#memory-map).

Build the FSM core's bitstream, `top/top.bin` under the output directory, with
[`--pins`](../../../../docs/README.md#full-bitstream-builds---pins):

```sh
./src/pypelinec examples/pypeline/pico_ice/riscv/measure_top.py --comb --syn_tool open_tools \
  --pins examples/pypeline/pico_ice/ice40.pcf -D CORE=fsm -D CORE_CONFIG=REGFILE_BRAM_OTHER_EXE_REG \
  -D PROGRAM=software/capacity.c -D WITH_TRAPS=0 -D IMEM_SIZE=4096 -D DMEM_SIZE=2048 \
  --out_dir "$OUT/pico_measure_pins"
```

## Checklist

| Program | Passes when |
|---|---|
| Blink | The RGB LED blinks white, toggling every 0.31 s (`BLINK_CYCLES`, 5,000,000 cycles at 15.938 MHz) |
| UART echo | `python3 riscv/echo_check.py` prints `PASS`. It sends `Hello World` and a newline to `/dev/ttyACM1` (another port as its argument) and expects `hELLO wORLD` back; it needs pyserial (`pip3 install pyserial`). Typing in a serial terminal, such as `picocom -b 115200 /dev/ttyACM1`, checks the same by hand: each letter comes back with its case swapped |
| Run report (`rv32ui/lui`) | The RGB LED is green, and a serial terminal on `/dev/ttyACM1` shows the native report for the selected core about once a second |

The line is the board top's native simulation's, with the firmware built by
riscv32-unknown-elf-gcc 12.1.0. Another toolchain can produce other code, and so
another cycle count and signature: then the board must match the line its own native
simulation prints.

## Afterwards: the audio design

The bench's pico-ice normally runs the
[I2S audio to Ethernet](../README.md#i2s-audio-to-ethernet) design. To put it back,
rebuild and program it from `examples/pypeline/pico_ice/`:

```sh
make clean all PYPELINE_TOP_FILE=i2s_rx_eth_tx/i2s_rx_eth_tx_top.py PLL_CLK_MHZ=22.579 NEXTPNR_ARGS="--pre-pack i2s_rx_eth_tx/i2s_rx_eth_tx_clocks.py"
make prog_pico
```

If `nextpnr` stops with `FAIL at 50.00 MHz`, another placement seed may meet timing
([Timing](../README.md#i2s-audio-to-ethernet)). To skip the rebuild, copy the audio
design's `gateware.bin` out of this directory before the first RISC-V build
(`cp gateware.bin ~/pico_ice_audio.bin`) and program the copy afterwards with the
`prog_pico` rule's command:

```sh
sudo $OSS_CAD_SUITE/bin/dfu-util -d 1209:b1c0 -a 1 -D ~/pico_ice_audio.bin -R
```
