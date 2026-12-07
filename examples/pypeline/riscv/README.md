# Single-cycle RV32I SoC example

Build [`top.py`](top.py) to run this design. It exposes reset, GPIO, UART and a
`passed` pin for simulation or synthesis. [`hardware/soc.py`](hardware/soc.py)
is the module it imports to assemble the CPU, memory map and firmware. The
[Arty A7-100T](../arty/riscv/README.md) and [pico-ice](../pico_ice/riscv/README.md)
each have their own entry point for the same SoC with physical pins and a board clock.

## Copy and run

Run these commands from the repository root. Set `OUT` to a scratch directory
outside the source tree. Install a bare-metal RISC-V GCC toolchain with an
RV32I/ILP32 libgcc. For a source build, configure the Newlib toolchain with
`--with-arch=rv32i --with-abi=ilp32` and your installation prefix, then build
the default target. See the [upstream installation instructions](https://github.com/riscv-collab/riscv-gnu-toolchain#installation).

The helper checks `RISCV_GCC`, PATH, then the conventional
`/opt/riscv/bin/riscv32-unknown-elf-gcc`. A multilib toolchain can be selected
with `export RISCV_GCC=/path/to/riscv64-unknown-elf-gcc`. GHDL simulation also
needs cocotb. See the repository's [tool setup](../../../docs/README.md#set-up-your-tools).

Copy this directory to a new project location. For example, with `OUT` set
as above, this builds the copy's [checksum firmware](software/checksum.c)
and runs it until it writes its exit code. A successful run prints
`TOHOST code=1 return_value=0`.

```sh
mkdir -p "$OUT"
cp -R examples/pypeline/riscv "$OUT/my_soc"
./src/pypelinec "$OUT/my_soc/top.py" --sim --comb --run all --out_dir "$OUT/native"
```

## Where to make changes

| File in your copy | What to change |
|---|---|
| [`top.py`](top.py) | Clock (`-D CLK_MHZ=25.0` by default, port `clk_25p0`), reset, simulation pin imports, UART bit period and checkers. |
| [`hardware/soc.py`](hardware/soc.py) | Memory regions, peripheral registration and firmware selection. Its `core_main` wires device status and incoming streams to the CPU, then routes controls and outgoing streams back. Board wrappers read halt, PC and exit code on `cpu_status`. |
| Device directories | [Cycle counter](clock/), [GPIO](gpio/), [population count](compute/), [FIFO loopback](fifo_loopback/) and [UART console](console/). Shared register types live at each device's root, beside its `hardware/` and any `software/` programs. |
| [`software/`](software/) | CPU-only programs, including the default checksum and the ECALL test. |

## Adding a device

1. Give the device its own directory. Keep shared structs, enums and constants
   at its root, hardware and board-specific `*_pins.py` files in `hardware/`,
   and firmware programs or drivers in `software/`.
2. In `hardware/soc.py`, import the device's hardware module, call its
   `add_to_mem_map(mm=mm)` and connect its control and status wires in `core_main`.
   The build generates `mem_map.h` from the same devices. Use `mm.add_constant`
   for integer constants the firmware needs.
3. In each top that gives the device pins, import the device's pin file for
   that board: `gpio_pins.py` in `top.py`, `gpio_arty_pins.py` in the Arty top,
   and so on. A pin file connects the device's wires to the board's pin modules
   in `include/pypeline/board/`. Bare device `@MAIN`s inherit the clock and
   primary reset through the wires they share with the top. The console's top
   supplies the UART bit period and calls the console from its own `@MAIN`.

For a small peripheral you can follow end to end, compare the
[population-count hardware](compute/hardware/compute_device.py) with the
[firmware that writes an operand and checks the result](compute/software/compute.c).
The [standalone compute testbench](compute/compute_tb.py) drives those wires
directly and needs no RISC-V GCC:

```sh
./src/pypelinec examples/pypeline/riscv/compute/compute_tb.py --sim --comb --run all --out_dir "$OUT/compute-tb"
```

The [RV32I core](../../../include/pypeline/riscv/single_cycle.py) and reusable
drivers such as the [console driver](../../../include/pypeline/cpu/console.h)
come from the Pypeline installation. The [library guide](../../../include/pypeline/riscv/pypeline_riscv_guide.md)
describes the core port, address map, reset behavior and custom firmware.

## Example commands

These commands use the repository copy. Substitute the path to your own
`top.py` when working on a copy.

| Run | Command |
|---|---|
| Checksum demo in native simulation | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all --out_dir "$OUT/native"` |
| Checksum demo in GHDL | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --cocotb --ghdl --run all --out_dir "$OUT/ghdl"` |
| Checksum demo on a core without traps (ECALL and EBREAK halt) | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D WITH_TRAPS=0 --out_dir "$OUT/no-traps"` |
| ECALL through a C trap handler | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D PROGRAM=software/traps.c --out_dir "$OUT/traps"` |
| LED blinky in native simulation | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D PROGRAM=gpio/software/blinky.c -D BLINK_CYCLES=32 --out_dir "$OUT/blinky"` |
| MMIO population count | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D PROGRAM=compute/software/compute.c --out_dir "$OUT/compute"` |
| FIFO loopback | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D PROGRAM=fifo_loopback/software/loopback.c --out_dir "$OUT/loopback"` |
| UART hello in native simulation | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D PROGRAM=console/software/hello.c --out_dir "$OUT/hello"` |
| Build the UART echo design | `./src/pypelinec examples/pypeline/riscv/top.py --comb --no_synth -D PROGRAM=console/software/echo.c --out_dir "$OUT/echo"` |
| Synthesize with sky130 timing | `./src/pypelinec examples/pypeline/riscv/top.py --comb --syn_tool device_models --out_dir "$OUT/synth"` |
| Synthesize the checksum demo for Arty A7-35T | `./src/pypelinec examples/pypeline/riscv/top.py --comb --part xc7a35ticsg324-1l --syn_tool vivado --out_dir "$OUT/arty-demo"` |

## Programs

The default C program, `checksum.c`, computes and checks a checksum using a
table, string and libgcc division. `traps.c` takes an ECALL and checks that
the handler ran once and returned with MRET; it needs the default
`WITH_TRAPS=1`. Success prints `TOHOST code=1 return_value=0`. For a
per-instruction trace add `-D RISCV_TRACE=1`. For longer firmware set
`-D MAX_CYCLES=...`.

Select one of `PROGRAM`, `ISA_TEST` and `FIRMWARE`. `-D PROGRAM=<path>` takes
a `.c` path relative to the example root, including for board tops and copied
projects. Blinky polls the cycle counter and toggles the four `leds` outputs
every `BLINK_CYCLES` cycles. A
native checker ends the run after four LED transitions, while the firmware
itself loops continuously. The gpio status registers also expose the four
`buttons` and `switches` inputs, which `switches.c` shows on the LEDs as
`switches ^ buttons`, forever. Compute stores to `mm_compute->ctrl.operand`
and reads `mm_compute->status.popcount` on the next instruction. Loopback
fills the FIFO and its two handshake registers, checks that an extra write
fails, and verifies the read order and the empty read. Compute and loopback
report success through `TOHOST`.

Hello prints a banner and a line with decimal and hexadecimal values before
reporting success through `TOHOST`. Echo prints the banner and continuously
echoes incoming UART bytes with ASCII letter case swapped. `echo_loop.c` is
the same loop without the banner, for small memories. With no traffic on
`uart_rxd`, the shared echo simulation waits for input until `MAX_CYCLES`.
The [pin-level test](../../../src/tests/pypeline_tests/inst/riscv_console_test.py)
drives input and checks the resulting UART bytes in both simulators.

The console uses the `uart_txd` and `uart_rxd` pins. The simulation top's
default `UART_CLKS_PER_BIT=2` keeps serial frames short. Set
`-D UART_CLKS_PER_BIT=...` on that top to choose another bit period. The
board tops derive their divisors from their clock rates for 115,200 baud.

To rebuild or disassemble the firmware, copy the exported project and run
its Makefile. Put the cross compiler on PATH or set `RISCV_GCC` for `make`.

```sh
./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run 1 --out_dir "$OUT/export"
cp -a "$OUT/export/software/firmware" "$OUT/firmware"
make -C "$OUT/firmware" dump-code
```

## ISA tests and prebuilt firmware

| Run | Command |
|---|---|
| Run one ISA test in the upstream `p` environment | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D ISA_TEST=rv32ui/add --out_dir "$OUT/isa"` |
| Run an ISA test in the trap-free environment, without traps | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D WITH_TRAPS=0 -D ISA_TEST=rv32ui/add --out_dir "$OUT/isa-no-traps"` |
| Run a machine-mode CSR test | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D ISA_TEST=rv32mi/csr --out_dir "$OUT/isa-csr"` |
| Run an exported ELF | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D FIRMWARE="$OUT/firmware/fw.elf" --out_dir "$OUT/elf"` |

## FPGA fit example

The example exposes a `passed` output for every firmware selection. It goes
high when the program writes a full word of 1 to its exit mailbox and stays high
until reset. A separate simulation deadline checks for a timeout. The upstream
LUI test, built without traps in the trap-free environment, has a short ROM that
lets synthesis specialize the single-cycle datapath.

```sh
./src/pypelinec examples/pypeline/riscv/top.py --comb --part ICE40UP5K-SG48 --syn_tool open_tools -D WITH_TRAPS=0 -D ISA_TEST=rv32ui/lui -D IMEM_SIZE=256 -D DMEM_SIZE=16 --out_dir "$OUT/pico_ice"
./src/pypelinec examples/pypeline/riscv/top.py --comb --part xc7a35ticsg324-1l --syn_tool vivado -D WITH_TRAPS=0 -D ISA_TEST=rv32ui/lui -D IMEM_SIZE=256 -D DMEM_SIZE=16 --out_dir "$OUT/arty"
```

Read utilization and timing in the tool log under the output directory's
`top/` folder. The open-tools flow reports routed timing and the Vivado
command reports synthesis timing. These part builds use unconstrained pins.
To program a board, use a board top, which connects the board's pins.

## Board bring-up

Both board tops can add a run report: a cycle count, a PC signature, and the
exit code and halt PC, to compare with simulation. The Arty always builds it
and shows the values on RGB LED 0 and VGA. The pico-ice builds it for ISA tests
only (`-D RUN_REPORT=0` or `1` overrides that) and sends the values over UART.
The portable `top.py` runs independently of this hardware. See the [Arty port map](../arty/riscv/README.md#vivado)
and the [pico-ice commands](../pico_ice/riscv/README.md#commands) for the bench builds.
