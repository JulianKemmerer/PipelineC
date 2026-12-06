# Run a single-cycle RV32I CPU

Run these commands from the repository root. Set `OUT` to a scratch directory
outside the source tree. Install a bare-metal RISC-V GCC toolchain with an
RV32I/ILP32 libgcc. For a source build, configure the Newlib toolchain with
`--with-arch=rv32i --with-abi=ilp32` and your installation prefix, then build
the default target. See the [upstream installation instructions](https://github.com/riscv-collab/riscv-gnu-toolchain#installation).

The helper checks `RISCV_GCC`, PATH, then the conventional
`/opt/riscv/bin/riscv32-unknown-elf-gcc`. A multilib toolchain can be selected
with `export RISCV_GCC=/path/to/riscv64-unknown-elf-gcc`. GHDL simulation also
needs cocotb. See the repository's [tool setup](../../../docs/README.md#set-up-your-tools).

| Run | Command |
|---|---|
| Checksum demo in native simulation | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all --out_dir "$OUT/native"` |
| Checksum demo in GHDL | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --cocotb --ghdl --run all --out_dir "$OUT/ghdl"` |
| Checksum demo on a core without traps (ECALL and EBREAK halt) | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D WITH_TRAPS=0 --out_dir "$OUT/no-traps"` |
| ECALL through a C trap handler | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D DEMO=traps --out_dir "$OUT/traps"` |
| LED blinky in native simulation | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D DEMO=blinky -D BLINK_CYCLES=32 --out_dir "$OUT/blinky"` |
| MMIO population count | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D DEMO=compute --out_dir "$OUT/compute"` |
| FIFO loopback | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D DEMO=loopback --out_dir "$OUT/loopback"` |
| UART hello in native simulation | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D DEMO=hello --out_dir "$OUT/hello"` |
| Build the UART echo design | `./src/pypelinec examples/pypeline/riscv/top.py --comb --no_synth -D DEMO=echo --out_dir "$OUT/echo"` |
| Synthesize with sky130 timing | `./src/pypelinec examples/pypeline/riscv/top.py --comb --syn_tool device_models --out_dir "$OUT/synth"` |
| Synthesize the checksum demo for Arty A7-35T | `./src/pypelinec examples/pypeline/riscv/top.py --comb --part xc7a35ticsg324-1l --syn_tool vivado --out_dir "$OUT/arty-demo"` |
| Run one ISA test in the upstream `p` environment | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D ISA_TEST=rv32ui/add --out_dir "$OUT/isa"` |
| Run an ISA test in the trap-free environment, without traps | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D WITH_TRAPS=0 -D ISA_TEST=rv32ui/add --out_dir "$OUT/isa-no-traps"` |
| Run a machine-mode CSR test | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D ISA_TEST=rv32mi/csr --out_dir "$OUT/isa-csr"` |
| Run an exported ELF | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D FIRMWARE="$OUT/firmware/fw.elf" --out_dir "$OUT/elf"` |

## Files

- [`soc.py`](soc.py): the build parameters, the memory map, the firmware
  selection and the core's `core_main`, shared by every top. The `cpu_status`
  wire carries halt, PC and exit code to the tops. The core
  factory takes the built map, so `core_main` passes device status and
  incoming stream signals as `core(mem_map_inputs=...)` and connects the
  controls and outgoing stream signals from `cpu.mem_map_outputs`.
- [`top.py`](top.py): the simulation top. It adds the `rst`, gpio and UART
  pins, the `passed` output and the simulation checkers.
- One file per device beside the core. Each holds its registers, hardware
  and global wires that `core_main` connects to the memory map.
  The device's pins are wires too, which each top connects to its own pins:
  - [`clock.py`](clock.py): the `rst` reset wire and the `cpu_clock` cycle
    counter;
  - [`gpio.py`](gpio.py): the `leds`, `buttons` and `switches` wires;
  - [`compute.py`](compute.py): a population count;
  - [`fifo_loopback.py`](fifo_loopback.py): a FIFO between the `fifo_in` and
    `fifo_out` handshake registers;
  - [`console.py`](console.py): the UART console on `uart_txd` and `uart_rxd`.
    Each top sets the bit period and calls the console device from its own
    `@MAIN`. The other devices declare their `@MAIN`s in their own modules.
- The board tops' run report: [`run_report.py`](run_report.py) counts the
  executed cycles and folds their PCs into a signature,
  [`report_vga.py`](report_vga.py) shows it on a VGA monitor and
  [`report_uart.py`](report_uart.py) sends it as a line on a UART.
- [`software/`](software/): the C programs `DEMO` selects.

The board tops run the same core on an FPGA board:
[Arty A7-100T](../arty/riscv/README.md) and [pico-ice](../pico_ice/riscv/README.md).

## Programs

The default C program, `checksum.c`, computes and checks a checksum using a
table, string and libgcc division. `traps.c` takes an ECALL and checks that
the handler ran once and returned with MRET; it needs the default
`WITH_TRAPS=1`. Success prints `TOHOST code=1 return_value=0`. For a
per-instruction trace add `-D RISCV_TRACE=1`. For longer firmware set
`-D MAX_CYCLES=...`.

Select one of `DEMO`, `ISA_TEST` and `FIRMWARE`. Blinky polls the cycle
counter and toggles the four `leds` outputs every `BLINK_CYCLES` cycles. A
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

The [library guide](../../../include/pypeline/riscv/pypeline_riscv_guide.md)
describes the port, address map, reset behavior and custom firmware.
