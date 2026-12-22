# RV32I SoC example

A RISC-V CPU with instruction and data memories, memory-mapped devices and
firmware written in C. The default core runs one RV32I instruction per clock cycle.
Set `-D CORE=fsm` for the [FSM core](../../../include/pypeline/riscv/pypeline_riscv_guide.md#the-fsm-core)
or `-D CORE=staged` for the [staged core](../../../include/pypeline/riscv/pypeline_riscv_guide.md#the-staged-core).
A multi-cycle core takes a configuration, where its register stages fall, with
`-D CORE_CONFIG=NAME`. The default is `REGFILE_BRAM`, and the
[guide lists them all](../../../include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations).
Build
[`top.py`](top.py) to run this design. It exposes reset, GPIO, UART and a
`passed` pin for simulation or synthesis. [`hardware/soc.py`](hardware/soc.py)
is the module it imports to assemble the CPU, memory map and firmware. The
[Arty A7-100T](../arty/riscv/README.md) and [pico-ice](../pico_ice/riscv/README.md)
each have their own entry point for the same SoC with physical pins and a board clock.
[Reading the source](#reading-the-source) maps the textbook's datapath to the code.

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

## Reading the source

Read the design from the outside in:

1. [`top.py`](top.py): the simulated board, with its clock, reset and pins.
2. [`hardware/soc.py`](hardware/soc.py): the address map, the memory map with its
   devices, the firmware build, and `soc()`, the hardware function that connects the
   CPU to the devices, which `top.py` instantiates.
3. [`single_cycle.py`](../../../include/pypeline/riscv/single_cycle.py): the default CPU, with one function per
   datapath stage. [`stage_logic.py`](../../../include/pypeline/riscv/stage_logic.py)
   holds the logic around the instruction and data memories, which every core uses.
4. [`rv32i.py`](../../../include/pypeline/riscv/rv32i.py): the decoder, the immediate generator, the ALU
   and the datapath's two muxes.
5. The multi-cycle cores, which take several clock cycles per instruction.
   [`configurations.py`](../../../include/pypeline/riscv/configurations.py) writes each
   named configuration as instruction lines with a `|` at each register stage.
   [`fsm_core.py`](../../../include/pypeline/riscv/fsm_core.py) is the textbook
   multi-cycle core, one function with a state register.
   [`staged_core.py`](../../../include/pypeline/riscv/staged_core.py) is the same core
   as five stage functions joined by streams.
   [`multi_cycle.py`](../../../include/pypeline/riscv/multi_cycle.py) builds the
   units both use: the memories, the register file and execute.
6. A device and the program that uses it, such as the
   [byte swap](compute/hardware/compute_device.py) and
   [`compute.c`](compute/software/compute.c).

The [CPU guide](../../../include/pypeline/riscv/pypeline_riscv_guide.md#the-datapath) draws the datapath
and compares it with the textbook figures (Patterson & Hennessy, *Computer
Organization and Design, RISC-V Edition*, chapter 4; Harris & Harris, *Digital Design
and Computer Architecture, RISC-V Edition*, chapter 7). The code uses the books'
signal names, such as `reg_write`, `result_src` and `pc_src`.

| Textbook block | Where it is |
|---|---|
| Program counter (PC) | `pc_register` in [`single_cycle.py`](../../../include/pypeline/riscv/single_cycle.py) |
| Multi-cycle control unit (the main FSM) | `fsm_core` and its state register in [`fsm_core.py`](../../../include/pypeline/riscv/fsm_core.py) |
| Instruction memory, PC + 4 adder | `imem` and `fetch_stage` in `single_cycle.py`, `check_fetch_address` in `stage_logic.py` |
| Instruction formats (R, I, S, B, U, J) | the docstring of [`rv32i.py`](../../../include/pypeline/riscv/rv32i.py) |
| Control unit (main decoder) | `decode` in `rv32i.py`, which sets the control signals of `decoded_t` |
| Opcode, funct3 and funct7 values | `opcode_t` and the `FUNCT3_*` and `FUNCT7_*` constants in [`encoding.py`](../../../include/pypeline/riscv/encoding.py) |
| Immediate generator | `imm_gen` in `rv32i.py` |
| Register file | `register_file` in `single_cycle.py`, and `make_register_file` in `multi_cycle.py` for the multi-cycle cores |
| ALU and branch comparison | `execute_shared_units` in `rv32i.py` |
| PCSrc mux (next PC) | `next_pc_mux` in `rv32i.py` |
| Data memory, with byte and halfword lanes | `dmem` and `memory_stage` in `single_cycle.py`, `route_load_store`, `extend_load` and `check_mem_access` in `stage_logic.py` |
| ResultSrc mux (write-back) | `result_mux` in `rv32i.py`, instantiated in `write_back_stage` |
| Memory-mapped I/O: the device address decoder | the function `MemoryMap.build` returns, in [`mem_map.py`](../../../include/pypeline/cpu/mem_map.py) |
| Exceptions and CSRs | `trap_unit` in [`traps.py`](../../../include/pypeline/riscv/traps.py) |
| Program exit (`tohost`) | `make_tohost_device` in [`tohost.py`](../../../include/pypeline/riscv/tohost.py) |

These Pypeline constructs appear throughout; the
[language guide](../../../docs/pypeline_guide.md) explains each:

| Construct | What it is in hardware |
|---|---|
| [`@hw_func`](../../../docs/pypeline_guide.md#hw_func) | A block of logic. Each use instantiates its own copy |
| [`Reg[T]`](../../../docs/pypeline_guide.md#registers-regt) | A register. A read before any assignment gives the value stored at the last clock edge; the last value assigned is stored at the next |
| [`Feedback[T]`](../../../docs/pypeline_guide.md#feedback-wires-feedbackt) | A value that a later block computes in the same cycle, such as the next PC |
| [`@MAIN`](../../../docs/pypeline_guide.md#main) | A top-level block that runs every clock cycle |
| [`Wire[T]`](../../../docs/pypeline_guide.md#wiret--shared-combinational-signal) | A signal shared between MAINs, also across files |
| [`param()`](../../../docs/pypeline_guide.md#build-parameters-param-and--d) | A build parameter, set with `-D NAME=value` |
| [`make_*` functions](../../../docs/pypeline_guide.md#parametric-hardware-with-factory-functions) | Python functions that build hardware for their arguments, such as a RAM of a given size |
| [`sim_print`](../../../docs/pypeline_guide.md#sim_print--printf-style-console-output), [`sim_assert`](../../../docs/pypeline_guide.md#sim_assert--sim_finish--simulation-control) | Output and checks in both native and VHDL simulation |

## How a load or store reaches memory or a device

Blinky turns the LEDs on and off with `mm_gpio->ctrl.led = pattern;`. `mm_gpio`
comes from `mem_map.h`, which the build generates from soc.py's memory map: a
pointer to the gpio device's registers at `MM_GPIO_ADDR`, `0x8000000C` with the
default map. The compiler turns the assignment into a byte store, `sb`, to that
address, and the single-cycle core runs it in one clock cycle:

1. **DECODE:** `decode` sets `mem_write` and the byte mask of a byte store.
2. **EXE:** `execute_shared_units` adds the base register and the immediate, giving the
   address.
3. **MEM:** `route_load_store` finds the address in the MMIO region and leaves the RAM's
   write enables clear. `memory_stage` sends the map a `mem_map_req` with the word
   address, the store data moved to its byte lane, and that lane's write enable.
4. **Memory map:** the map compares the address with each device's range
   (`address_in_range`) and passes the request on only to the gpio device. Its
   control registers write the byte at the clock edge.
5. **Out to the pins:** the CPU returns the map's control registers as
   `mem_map_outputs`. `soc()` in soc.py drives `gpio.control` with them,
   `gpio_main` drives the `leds` wire, and the top's pin file,
   [`gpio_pins.py`](gpio/hardware/gpio_pins.py), drives the `leds` port.

A load such as blinky's `mm_clock->cpu_clock` takes the same path to the map. The
device responds in the same cycle with `mem_map_rsp`, whose read data `memory_stage`
uses in place of the RAM's, and `result_mux` writes the value to `rd`. An address in
the data RAM's region reads or writes the RAM instead. Both multi-cycle cores use the same
address and lane logic, send a stream request to the RAM or the map, and wait for its
response. The example's registered map request adds one cycle to a multi-cycle MMIO
access. The CPU guide describes the
[register kinds](../../../include/pypeline/riscv/pypeline_riscv_guide.md#memory-map)
and the [generated header](../../../include/pypeline/riscv/pypeline_riscv_guide.md#c-header).

## The example's files

| File in your copy | What to change |
|---|---|
| [`top.py`](top.py) | Clock (`-D CLK_MHZ=25.0` by default, port `clk_25p0`), reset, simulation pin imports, the `passed` pin and the simulation deadline. |
| [`hardware/soc.py`](hardware/soc.py) | Core selection, memory regions, peripheral registration and firmware selection. Its `soc()` wires device status and incoming streams to the CPU, then routes controls and outgoing streams back. Each top instantiates `soc()` and reads halt, PC and exit code from its result. |
| Device directories | [Cycle counter](clock/), [GPIO](gpio/), [byte swap](compute/), [FIFO loopback](fifo_loopback/) and [UART console](console/). Shared register types live at each device's root, beside its `hardware/` and any `software/` programs. |
| [`software/`](software/) | CPU-only programs, including the default checksum, the ECALL test and the [capacity program](software/capacity.c). |

## Adding a device

1. Give the device its own directory. Keep shared structs, enums and constants
   at its root, hardware and board-specific `*_pins.py` files in `hardware/`,
   and firmware programs or drivers in `software/`.
2. In `hardware/soc.py`, import the device's hardware module, call its
   `add_to_mem_map(mm)` and connect its control and status wires in `soc()`.
   The build generates `mem_map.h` from the same devices. Use `mm.add_constant`
   for integer constants the firmware needs.
3. In each top that gives the device pins, import the device's pin file for
   that board: `gpio_pins.py` in `top.py`, `gpio_arty_pins.py` in the Arty top,
   and so on. A pin file connects the device's wires to the board's pin modules
   in `include/pypeline/board/`. Bare device `@MAIN`s inherit the clock and
   primary reset through the wires they share with the top. The console owns a
   bare `@MAIN` and derives its UART divisor from the inferred clock domain.

For a small peripheral you can follow end to end, compare the
[byte-swap hardware](compute/hardware/compute_device.py) with the
[firmware that writes an operand and checks the result](compute/software/compute.c).
The [standalone compute testbench](compute/compute_tb.py) drives those wires
directly and needs no RISC-V GCC:

```sh
./src/pypelinec examples/pypeline/riscv/compute/compute_tb.py --sim --comb --run all --out_dir "$OUT/compute-tb"
```

The [RV32I cores](../../../include/pypeline/riscv/pypeline_riscv_guide.md) and reusable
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
| ECALL on the multi-cycle FSM core | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D CORE=fsm -D PROGRAM=software/traps.c --out_dir "$OUT/traps-fsm"`. Use `-D CORE=staged` and a separate output directory for the same demo on the staged core, and `-D CORE_CONFIG=MOST_REGISTERS` or another [configuration](../../../include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations) for other register stages |
| LED blinky in native simulation | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run 160 -D PROGRAM=gpio/software/blinky.c -D BLINK_CYCLES=32 --out_dir "$OUT/blinky"` |
| MMIO byte swap | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D PROGRAM=compute/software/compute.c --out_dir "$OUT/compute"` |
| FIFO loopback | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D PROGRAM=fifo_loopback/software/loopback.c --out_dir "$OUT/loopback"` |
| UART hello in native simulation | `./src/pypelinec examples/pypeline/riscv/top.py --sim --comb --run all -D PROGRAM=console/software/hello.c -D CLK_MHZ=0.2304 --out_dir "$OUT/hello"` |
| Build the UART echo design | `./src/pypelinec examples/pypeline/riscv/top.py --comb --no_synth -D PROGRAM=console/software/echo.c --out_dir "$OUT/echo"` |
| Synthesize with sky130 timing | `./src/pypelinec examples/pypeline/riscv/top.py --comb --syn_tool device_models --out_dir "$OUT/synth"` |
| Synthesize the checksum demo for Arty A7-35T | `./src/pypelinec examples/pypeline/riscv/top.py --comb --part xc7a35ticsg324-1l --syn_tool vivado --out_dir "$OUT/arty-demo"` |

## Programs

The default C program, `checksum.c`, computes and checks a checksum using a
table, string and libgcc division. `traps.c` takes an ECALL and checks that
the handler ran once and returned with MRET; it needs the default
`WITH_TRAPS=1`. Success prints `TOHOST code=1 return_value=0`. For a
per-instruction trace add `-D RISCV_TRACE=1`. For longer firmware set
`-D MAX_CYCLES=...`. The default scales with the selected configuration's
cycles per instruction.

[`capacity.c`](software/capacity.c) fetches IMEM's last word, stores to and loads
from DMEM's last word and the word half a memory below it, and checks every load
and store width. It builds with or without traps and is the firmware for the
[Arty](../arty/riscv/README.md#measurement-top) and
[pico-ice](../pico_ice/riscv/README.md#measurement-top) measurement tops.

Select one of `PROGRAM`, `ISA_TEST` and `FIRMWARE`. `-D PROGRAM=<path>` takes
a `.c` path relative to the example root, including for board tops and copied
projects. Blinky polls the cycle counter and toggles the four `leds` outputs
every `BLINK_CYCLES` cycles. It loops forever, so run it for a set number of
cycles: in simulation the gpio device prints each change of the LEDs, LED 3
first, as in `LEDs 1111`. The gpio status registers also expose the four
`buttons` and `switches` inputs, which `switches.c` shows on the LEDs as
`switches ^ buttons`, forever. Compute stores to `mm_compute->ctrl.operand`
and reads `mm_compute->status.swapped` on the next instruction. Loopback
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

The console uses the `uart_txd` and `uart_rxd` pins. Its UART MACs use the
clock domain's rate to choose a divisor for 115,200 baud. The RISC-V example
keeps its 25 MHz default; set `-D CLK_MHZ=0.2304` for two clocks per bit in a
fast simulation. For compatibility, `-D UART_CLKS_PER_BIT=...` on the console
device overrides the inferred divisor when a specific frame length is needed.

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

Both board tops can report the exit code, cycle count, PC signature, halt PC
and retired instruction count for comparison with simulation. The Arty always
builds it and shows the run state on RGB LED 0 and the values on VGA. The pico-ice
builds it for ISA tests only (`-D RUN_REPORT=0` or `1` overrides that) and sends the
values over UART.
The portable `top.py` runs independently of this hardware. See the [Arty port map](../arty/riscv/README.md#vivado)
and the [pico-ice commands](../pico_ice/riscv/README.md#commands) for the bench builds.
