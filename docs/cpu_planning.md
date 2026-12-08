# Pypeline CPU Planning

This is the plan for a RISC-V CPU and SoC library written in Pypeline
([pypeline_guide.md](pypeline_guide.md)). It covers the scope, what Pypeline provides
today and what it lacks, the design decisions that hold across the work, and the
milestones in order. Each milestone names the issues that must be fixed before it
starts. M0 to M5 build a single-cycle core and bring it up on two boards;
[Part 2](#part-2-multi-cycle-cores) plans multi-cycle cores, starting with one that meets
each board's pin clock so its board tops can use one-command bitstreams. Keep the plan
current: when a milestone lands, change its section to say what was built and where, and
remove answered questions from [Open questions](#open-questions). The wider StreamSoC port
this work feeds into is surveyed in [pypeline_stream_soc_gaps.md](pypeline_stream_soc_gaps.md).

Statements about current Pypeline behavior say how they were checked. Unless a row says
otherwise, the checks ran against commit `b88f7600`, and [M0](#m0-audit)'s against
`dbfab002`. They used small designs built with `pypelinec --comb --no_synth`, plus
`--sim`, `--sim --cocotb --ghdl` or `pypeline_sim_debug.py` (the native-versus-GHDL
cycle diff) where a row says so, and the GCC toolchain described under
[What Pypeline provides today](#what-pypeline-provides-today).

## Table of Contents 

- [Goal and scope](#goal-and-scope)
- [What Pypeline provides today](#what-pypeline-provides-today)
- [Gaps and how the plan handles them](#gaps-and-how-the-plan-handles-them)
- [Architecture](#architecture)
  - [Layers](#layers)
  - [Address map](#address-map)
  - [One command and the build order](#one-command-and-the-build-order)
  - [Where the code goes](#where-the-code-goes)
- [Milestones](#milestones)
- [M0: Audit](#m0-audit)
  - [Bugs](#bugs)
  - [Legacy sources](#legacy-sources)
  - [Spikes](#spikes)
- [M1: Single-cycle RV32I core, firmware build and ISA tests](#m1-single-cycle-rv32i-core-firmware-build-and-isa-tests)
  - [Core](#core)
  - [Exit mailbox device](#exit-mailbox-device)
  - [Firmware build and RAM contents](#firmware-build-and-ram-contents)
  - [ISA tests](#isa-tests)
  - [M1 exit criteria](#m1-exit-criteria)
- [M2: Machine-mode traps and CSRs](#m2-machine-mode-traps-and-csrs)
- [M3: Memory-mapped control and status registers](#m3-memory-mapped-control-and-status-registers)
  - [Memory map](#memory-map)
  - [Struct layout shared with C](#struct-layout-shared-with-c)
  - [C header](#c-header)
  - [Demos and native simulation](#demos-and-native-simulation)
  - [Synthesis and fit](#synthesis-and-fit)
  - [M3 exit criteria](#m3-exit-criteria)
- [M4: Console and UART](#m4-console-and-uart)
- [M5: Hardware bring-up](#m5-hardware-bring-up)
  - [The bench](#the-bench)
  - [Building and programming](#building-and-programming)
  - [Clocks, reset and pins](#clocks-reset-and-pins)
  - [Run report](#run-report)
  - [Arty tests](#arty-tests)
  - [pico-ice tests](#pico-ice-tests)
  - [Later, on the same bench](#later-on-the-same-bench)
  - [M5 exit criteria](#m5-exit-criteria)
- [Part 2: Multi-cycle cores](#part-2-multi-cycle-cores)
- [M6: Multi-cycle core at the boards' pin clocks](#m6-multi-cycle-core-at-the-boards-pin-clocks)
- [M7: One-command board bitstreams](#m7-one-command-board-bitstreams)
- [Deferred](#deferred)
- [Open questions](#open-questions)

## Goal and scope

The goal is a CPU generator and SoC bring-up library in Pypeline. The core, the memory
map, the firmware build, the C header the firmware compiles against, the tests and the
board top levels all live in one Python flow. That flow replaces what the C front end's
CPUs needed:

- the preprocessor-macro cores in `include/risc-v/`;
- `bin2vhdl.py` and the generated `*_mem_init.h` files;
- a `link.ld` and a `mem_map.h` kept in step by hand (both carry
  "TODO how to share variables?");
- a separate `make hex` run before every hardware build.

The first milestones build a small but complete system. Their abstractions are chosen to
extend later to multi-cycle and pipelined cores, bus fabrics, and a port of StreamSoC
(`examples/stream_soc/`).

Principles:

- **Library first.** The core, decoder, memory map and firmware build are library code in
  `include/pypeline/`: Pypeline hardware plus host Python. A compiler change enters the
  plan only when a milestone's design needs it and no clean library workaround exists. It
  then goes through the [issues inventory](issues_inventory.md) like any other change.
  The memory map selects struct fields and hardware functions at elaboration
  ([Memory map](#memory-map)).
- **Fix blocking bugs first.** Where a known bug sits on a milestone's path, the
  milestone lists it under "Before it starts", and the bug is fixed before the
  milestone begins rather than worked around in library code.
- **One firmware binary everywhere.** The same ELF runs in native simulation, in GHDL and
  on each board. Simulation hooks sit behind MMIO addresses that the hardware implements
  too.
- **One command per run.** Every `pypelinec` run on a CPU top compiles the firmware
  during the design import, so one command builds the software and builds, simulates or
  synthesizes the hardware. For a board, that command ends at the final VHDL, and the
  user runs the vendor flow by hand until [M7](#m7-one-command-board-bitstreams) adds
  `--bit_gen` ([bitstream planning](bitstream_planning.md)). Each milestone keeps this
  as more of the firmware's
  inputs come from the hardware
  ([One command and the build order](#one-command-and-the-build-order)).
- **Standard tools.** The RISC-V GCC toolchain and the official
  [riscv-tests](https://github.com/riscv-software-src/riscv-tests) suite. No custom
  assembler or ISA model.
- **Each milestone passes its own tests and updates its docs** before the next one starts.
  A later milestone can then be deferred without reworking an earlier one.

Constraints until a milestone lifts them:

| Topic | Choice |
|---|---|
| Clocks | One clock domain |
| Execution | Single-cycle: one instruction per clock. Multi-cycle cores start in [M6](#m6-multi-cycle-core-at-the-boards-pin-clocks); pipelined cores are [deferred](#deferred) |
| Memory | On-chip, separate instruction and data memories (Harvard), combinational read |
| ISA | RV32I, little-endian, machine mode only. FENCE is a no-op. The example top enables [machine-mode traps and CSRs](#m2-machine-mode-traps-and-csrs) by default: ECALL and EBREAK enter the handler, and the core provides the CSRs the riscv-tests `p` environment uses. With `-D WITH_TRAPS=0`, and in the core factory's default, ECALL and EBREAK halt. The [RISC-V guide's future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work) lists extensions. No interrupts |
| MMIO structs | Fields of 1, 2, 4 or 8 bytes at naturally aligned offsets ([Struct layout shared with C](#struct-layout-shared-with-c)) |
| Targets | Native Python simulation and cocotb + GHDL. Arty A7 (Artix-7, Vivado) is the first board. pico-ice (iCE40 UP5K, GHDL + Yosys + nextpnr) runs small images only: blink, a UART echo and the shortest ISA programs ([M5](#pico-ice-tests)) |

## What Pypeline provides today

| CPU need | Pypeline today | Checked by |
|---|---|---|
| PC and control state | `Reg[T]`: blocking read-after-write within a cycle | guide |
| Register file with two combinational reads and one write | `make_ram(uint32_t, 32, ports=("r", "r", "w"), read_latency=0)`. Write-back is computed after the reads, so the write port is driven through a [`Feedback[T]`](pypeline_guide.md#feedback-wires-feedbackt) of `ram.p2_in_t` | A design reads `x[k]` and `x[k-1]` each cycle, where `x[k-1]` was written the cycle before. Native simulation and cocotb + GHDL printed the same values |
| IMEM ROM, DMEM with byte lanes | `make_ram(..., ports=("r",), init=...)`; `make_ram(..., ports=("rw",), byte_write_enables=True)`, whose `wr_en` is then a `uint1_t[4]` | guide ([RAMs](pypeline_guide.md#rams-make_ram--make_stream_ram)) |
| All three memories in one `@MAIN` | An IMEM ROM, a byte-enable DMEM and the register file, each with its own contents, called from one `@MAIN` | `pypeline_sim_debug.py`: native simulation and GHDL print the same values on all 21 cycles, the `sim_finish()` cycle included |
| RAM contents from Python | `init=` takes a list or a dict. `make_ram` checks and converts it when called. The contents are part of the RAM's identity: different contents make a different entity | `include/pypeline/ram.py` |
| Resets | `make_reset()`, `make_clock(..., reset=)`, and `reset_registers="all"` or `Reg[T, RESET]`. Through a reset, a RAM keeps its contents, its in-flight requests are cancelled, and the write at the reset edge does not happen | guide ([Resets](pypeline_guide.md#resets)) |
| Per-build choices (firmware, memory sizes, tracing) | `param()` and `-D` | guide ([Build Parameters](pypeline_guide.md#build-parameters-param-and--d)) |
| `@MAIN`s made by factories | `MAIN(fn, name=)` | guide ([MAINs made in code](pypeline_guide.md#mains-made-in-code-mainfn-name)) |
| Shared instances and FIFOs | `Inst[f]`, `Fifo[T]`, declared at module level | guide ([`Inst[f]`](pypeline_guide.md#instf--global-instances)) |
| Byte views of structs | `make_type_to_bytes`/`make_type_from_bytes`, `byte_length`, arrays indexed by a hardware value | guide |
| Structs built from field lists | `struct(NamedTuple(name, fields))` | `ram.py`, `interface.py` |
| Type export for host software | `host_export`. `src/pypeline_host.py`'s `generate()` is pure and can run during import | source |
| Simulation control from hardware | `sim_print`, `sim_assert`, `sim_finish`, in both native simulation and generated VHDL | guide |
| Testbench processes in Python | Simulation-only `@MAIN`s over `@sim_input`/`@sim_output` | guide |
| Board starting points | `examples/pypeline/pico_ice`: an icepll PLL in `top.sv`, and `pll_locked` through two registers into the clock's reset. `examples/pypeline/arty`: an MMCM in `board.vhd`, with the same reset pattern. Board modules `board.arty.clocks`, `part35t`, `part100t` and the VGA PMOD modules | examples |
| Waveforms | `--wave` | guide |

**Toolchain.** riscv-gnu-toolchain configured with `--with-arch=rv32i --with-abi=ilp32`
builds an RV32I libgcc, which rv32i firmware needs: `*`, `/` and `%` call `__mulsi3`,
`__divsi3` and their relatives. GCC 12.1 configured that way links them with
`-nostdlib ... -lgcc`. The toolchain's default install prefix, `/opt/riscv`, is often not
on `PATH`; the legacy Makefiles say `export PATH=$PATH:/opt/riscv/bin`.

## Gaps and how the plan handles them

| Gap | Status | Plan |
|---|---|---|
| Preparing RAM contents | Module-level Python runs on every design import | M1 compiles firmware in a private temporary directory and passes its words to the RAM factories ([Firmware build and RAM contents](#firmware-build-and-ram-contents)) |
| Selecting a hardware struct field by string, or a hardware function by a Python value | Available for elaboration-time field names and callables | The map unrolls calls to its devices and connects their records by name ([Memory map](#memory-map)) |
| C header export | `pypeline_host.py` emits C typedefs alongside the Python host module support | The map generates `mem_map.h` during import, before GCC builds the RAM contents |
| Packed C structs for MMIO | Pypeline's byte layout matches `-fpack-struct=1`, but packing changes how GCC accesses fields. With GCC 12.1 (`-march=rv32i -O2`, with or without `-mstrict-align`), a `uint32_t` field write through a pointer to a packed struct becomes four `lbu` + `sb` pairs. A write through a constant address stays one `sw`. A register with side effects, such as a UART TX, would see four byte writes and four reads | Mapped structs keep natural alignment, so the plain C layout equals Pypeline's. The header uses no packing and checks every offset with `_Static_assert` ([Struct layout shared with C](#struct-layout-shared-with-c)) |
| Struct constants from a Python table | A `for` loop over a module-level list of `(mask, match, ctrl_t(...))` rows fails at `c = ctrl` with "Cannot emit non-int Python value as hardware". It is one of the forms of [#402](https://github.com/JulianKemmerer/PipelineC/issues/402), whose inventory entry and reproducer include it. A typed local in the loop, `k: ctrl_t = ctrl`, elaborates | Fix #402 before the table decoder in the [RISC-V guide's future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work) |
| Board-specific wires and ports | [#404](https://github.com/JulianKemmerer/PipelineC/issues/404) is fixed. Module-level `if` blocks can declare the selected pins | [M5](#m5-hardware-bring-up) takes pins from board modules. [M7](#m7-one-command-board-bitstreams) generates the constraints from them |
| Reversed bit slice `x[0:7]` | Bug, [#405](https://github.com/JulianKemmerer/PipelineC/issues/405): built as `x[7:0]`; native simulation raises | The CPU needs no reversed slice |
| Bit index from a hardware value, `x[i]` | Not supported ([#362](https://github.com/JulianKemmerer/PipelineC/issues/362)) | Load and store byte lanes index a `uint_to_array_le` array instead |
| Bit store into a struct field or array element, `s.f[0] = v` | Not supported ([#362](https://github.com/JulianKemmerer/PipelineC/issues/362)): elaboration stops with an internal error, native simulation with a `TypeError`. Bit stores into a local, a parameter, a `Reg` or a wire work in both | Store into a local and write the field back. JALR clears bit 0 of a local: `result[0] = 0` |
| Reading a field of a call's result, `f(x).y` | Elaboration stops with an internal error ([#71](https://github.com/JulianKemmerer/PipelineC/issues/71)) | Bind the result to a local first: `o = ram(...)`, then `o.p0.rd_data` |
| Memories on iCE40 | The UP5K has no distributed RAM: its block RAMs (EBR) and SPRAM read on a clock edge. It has 5,280 LUT4s and 5,280 flip-flops. Combinational-read memories therefore become flip-flops or logic: a 2 KiB DMEM alone is 16,384 bits. A constant IMEM is a ROM that synthesis reduces to logic, so a short program whose memory is mostly zeros may fit | Arty is the first board. [M5](#pico-ice-tests) runs blink, a UART echo and the shortest ISA programs on pico-ice, each with the smallest memories that hold it. A core whose memories read on a clock edge is a candidate for [M6](#m6-multi-cycle-core-at-the-boards-pin-clocks) |
| Wires, ports, instances and FIFOs made by library code | Not supported. A `@MAIN` that a library factory makes cannot reach the design's wires | The design module owns the pins and wires the devices to the core's map input and output structs |
| Native simulation speed | On the M2 tree based on `e30c7dd2`, with Python 3.8 on an Intel Core i5-750, run alone with tracing off, `pypelinec top.py --sim --comb --run all` simulates `rv32ui/ld_st` at 9.0 cycles per second: 928 cycles in 103.0 s with traps off, 1,005 cycles in 112.1 s with traps enabled. At `69be5ff8`, the M1 core ran `ld_st` at 77 cycles per second (928 cycles in 12.1 s). M0's decode spike ran at 499. M3's shared top, with every demo device in its memory map, runs the same trap-enabled `ld_st` 1,005 cycles in 254.33 s, about 4.0 cycles per second ([M3's native timing table](#demos-and-native-simulation)). [M4](#m4-console-and-uart) runs it in 250.85 s with the idle console | Enough for the ISA tests, whose longest program, `ld_st` with traps enabled, runs 1,005 cycles. At M3's speed 10,000 cycles take about 42 minutes. Each M4 console test runs natively in under six minutes, so native simulation has not been profiled |
| Verilator and CXXRTL simulation | The conversion they run drops `sim_print` and `sim_finish()` ([Other HDL simulators](README.md#other-hdl-simulators)), and `--verilator --run all` crashes ([#406](https://github.com/JulianKemmerer/PipelineC/issues/406)) | Not used by these milestones: tests run in native simulation and cocotb + GHDL, and the console is an MMIO device ([M4](#m4-console-and-uart)) |

## Architecture

### Layers

1. **The core** executes one instruction per clock. It talks to memory through the
   **ISA-native port**, the inputs and outputs of the legacy mem map module
   (`RISCV_MEM_MAP_MOD_INPUTS` in `include/risc-v/mem_map.h`):
   - `addr`, 32 bits;
   - `wr_data`, 32 bits, and `wr_byte_ens[4]`;
   - `rd_byte_ens[4]`;
   - `rd_data`, combinational, and `addr_is_mapped`.

   The request is `mem_map_req_t` and the response `mem_map_rsp_t`, in
   `cpu/mem_map_port.py`: the legacy `riscv_mem_map_mod_in_t` and
   `riscv_mem_map_mod_out_t` without the `riscv_` prefix, since the port is
   not specific to RISC-V. Given the built map, the core joins it to this port
   with `Feedback`, so the map answers in the same cycle and the OR of the
   devices' halt requests reaches the PC. The top drives the map's device inputs
   and reads its outputs, including the mailbox's exit code, through the core,
   as the legacy core's `mem_map_inputs` and `mem_map_outputs` do. Each call
   site has its own map and device registers, so several cores coexist without
   global wires between hierarchy levels. A core built without a map exposes
   the port and a separate `device_halt` input for a device the caller
   connects. No building block of the CPU library depends on a global wire; the
   top level may use them to compose a SoC.

   Every memory and device sees this port. The legacy module's `valid` and `ready`
   signals belong to the multi-cycle cores, which start in
   [M6](#m6-multi-cycle-core-at-the-boards-pin-clocks).
2. **Address decode** splits the port into windows. Instruction fetch has its own IMEM
   port. Data accesses go to DMEM or to the MMIO window.
3. **Devices** in the MMIO window each own their registers: a hardware function plus the
   structs it maps. The [memory map](#memory-map) places devices and builds the decode.
4. **Later layers**, outside these milestones:
   - AXI-Lite, Pypeline's shared resource bus and multi-cycle devices attach as windows,
     through adapters on the native port.
   - A device that cannot answer within the cycle adds a stall to its window; the core's
     port keeps its shape.
   - Another ISA reuses the devices through an adapter from its own native port.

### Address map

The default comes from the legacy cores, whose `include/risc-v/mem_decl.h` decodes single
address bits:

| Window | Base | Selected by | Holds |
|---|---|---|---|
| IMEM | `0x0000_0000` | instruction fetch only | `.text` |
| DMEM | `0x4000_0000` | address inside the configured DMEM range | `.rodata`, `.data`, `.bss`, stack |
| MMIO | `0x8000_0000` | address inside the configured MMIO range | devices, starting with M1's exit mailbox |

- An instance’s AddressMap sets the base and byte capacity of each region and the address of its mailbox. Any region order is valid. Gaps remain unmapped. Firmware uses the same layout for the linker and ELF loader.
- `.rodata` lives in DMEM because, in a Harvard design, loads cannot read IMEM. GCC puts
  string literals, `const` tables and switch jump tables there and reads them with loads.
  The legacy `link.ld` already places `.rodata` in its RAM section.
- An unmapped or misaligned data access sets `mem_out_of_range` and enters the
  exception handler when traps are enabled. A fetch outside IMEM also traps
  in that configuration.

### One command and the build order

Run these commands from the example directory with `pypelinec` on PATH.

| Run | Command |
|---|---|
| Native simulation | `pypelinec top.py --sim --comb --run all` |
| cocotb + GHDL | `pypelinec top.py --sim --comb --cocotb --ghdl --run all` |
| Synthesis | `pypelinec top.py --comb --syn_tool device_models` |
| One ISA test | `pypelinec top.py --sim --comb --run all -D ISA_TEST=rv32ui/add` |
| LED blinky | `pypelinec top.py --sim --comb --run all -D PROGRAM=gpio/software/blinky.c -D BLINK_CYCLES=32` |
| Population count | `pypelinec top.py --sim --comb --run all -D PROGRAM=compute/software/compute.c` |
| FIFO loopback | `pypelinec top.py --sim --comb --run all -D PROGRAM=fifo_loopback/software/loopback.c` |
| UART hello | `pypelinec top.py --sim --comb --run all -D PROGRAM=console/software/hello.c` |
| M1's core, without traps | `pypelinec top.py --sim --comb --run all -D WITH_TRAPS=0` |
| Prebuilt ELF | `pypelinec top.py --sim --comb --run all -D FIRMWARE=app.elf` |
| Board VHDL, from M5 | `pypelinec board_top.py`; the vendor flow after it is manual ([M5](#m5-hardware-bring-up)), until [M7](#m7-one-command-board-bitstreams) runs it with `--bit_gen` ([bitstream planning](bitstream_planning.md#command-line)) |

Each of these compiles the firmware while it imports the design, and a run that imports
the design twice compiles it twice ([Spikes](#spikes)). Only a project with its own
firmware build runs a second command: it builds its ELF and passes it with
`-D FIRMWARE=` ([Firmware build and RAM contents](#firmware-build-and-ram-contents)).

More of the firmware's inputs come from the hardware definitions as the milestones
add them:

| Configuration | Firmware input | Made from |
|---|---|---|
| All single-cycle builds | Linker script, including `.tohost` placement, and optional `bootstrap.S` | The address map constants and `TOHOST` |
| `WITH_TRAPS=1` | `-march=rv32i_zicsr -DWITH_TRAPS=1` | The core's trap and CSR option |
| M3 | `mem_map.h`, with the handshake registers' polling helpers | The built memory map |
| C demos | `BLINK_CYCLES` and `FIFO_CAPACITY` in `mem_map.h`, registered by their devices with `MemoryMap.add_constant` | The GPIO device's `BLINK_CYCLES` parameter, and the loopback FIFO's `capacity_beats` plus the two handshake registers |
| M4 | The console's registers in `mem_map.h` and its C library in `libdevices.a` | `add_console` and the built memory map |

Four rules keep each run one command:

- **One description, two consumers.** The firmware helper and the core factory share
  the address layout and the `with_traps` option. The top passes the built
  map to the core factory and the corresponding builder to the firmware helper.
  It derives the linker script, the header and `-march` from them, so the firmware and
  the hardware cannot disagree, and the top states each choice once.
- **The top's module-level code sets the order.** The hardware definitions come
  first, then the helper, then the core factory, which receives the helper's words:

  ```python
  mm = MemoryMap(layout=layout)
  mm.add("tohost", make_tohost_device(tohost=layout.tohost))
  mm.add("gpio", ctrl_regs_t=gpio_ctrl_regs_t, status_regs_t=gpio_status_regs_t)
  mem_map = mm.build()
  fw = firmware.build(sources=("checksum.c",), layout=layout, mem_map=mm)
  core = make_rv32i_single_cycle_core(
      imem_init=fw.imem_init, dmem_init=fw.dmem_init, layout=layout, mem_map=mem_map,
  )
  ```

- **Firmware inputs are fixed during import.** Parameters, Python constants, struct
  types, the built map and the plugin list are all known before the RAMs exist. Results
  of elaboration, pipelining or synthesis are not, and no milestone's firmware uses
  them. A device whose result takes cycles gives the firmware a status bit to poll, not
  a cycle count, so the same ELF runs whatever pipeline depth a build picks. Such
  devices are [deferred](#deferred) anyway.
- **Generated project files.** The linker script, startup, header, Makefile
  and ELF are build outputs. GCC's dependency scan declares the original C
  and assembly sources and their headers through `depends_on`. The build
  exports the generated files alongside a copy of the project's inputs in
  `software/firmware/`.

### Where the code goes

- `include/pypeline/riscv/`: everything RISC-V:
  - the core factory, the decoders and the extension plugins;
  - the firmware build: GCC discovery, ELF loading, the GCC driver, and the generators of the linker script,
    `bootstrap.S` and the firmware Makefile;
  - the [pinned riscv-tests sources](../include/pypeline/riscv/riscv-tests/README.md):
    the rv32ui and rv32mi wrappers, the rv64 files they include, the scalar macros
    and upstream license. The `p` header, `encoding.h` and their license come
    from the pinned environment.
  - the replacement test environment and its tohost exit mailbox.
- `include/pypeline/cpu/`: the parts no ISA owns:
  - the address layout and fixed memory-mapped request and response;
  - `cpu/mem_map.py`: the map builder, register devices and C header.
  - `cpu/console.py` connects the byte handshakes, FIFOs and UART lanes.
    `cpu/console.h` and `cpu/console.c` expose the firmware console.
  - `cpu/run_report.py`: the [run report](#run-report) of a core's halt, PC and exit
    code for board bring-up, with its UART line (`cpu/run_report_uart.py`) and VGA
    display (`cpu/run_report_vga.py`).
- `include/pypeline/uart/uart_mac.py` provides reusable TX and RX MACs,
  alongside the other interface libraries.
- `examples/pypeline/riscv/`: the top level `top.py`, `hardware/` with `soc.py` and one
  file per device beside the core, and the demo firmware in `software/`; from M5, the
  board wrappers and Makefiles; from M7, board tops that import the board modules of
  `include/pypeline/board/` instead ([bitstream planning](bitstream_planning.md#where-pins-come-from)).
- Tests: fixtures in `src/tests/pypeline_tests/inst/`, registered as
  [RISC-V CPU coverage](pypeline_TESTS.md#risc-v-cpu-coverage) describes.
  Firmware tests use a callable `Test.requires` check that shares gcc discovery
  with the library. A missing toolchain reports a skip.
- Docs:
  - Library code has no `*_DESIGN.md`. Each user-visible feature gets a guide section
    when it lands.
  - The example gets a README, and the [README](../README.md) feature table gets a row.
  - The C header generator extends `src/pypeline_host.py`, using the same layout as
    [One walk, four consumers](pypeline_DESIGN.md#one-walk-four-consumers).

## Milestones

| Milestone | Delivers | Before it starts | Done when |
|---|---|---|---|
| [M0](#m0-audit) | Audit of the legacy CPUs and of Pypeline; decisions; bugs filed | — | Done |
| [M1](#m1-single-cycle-rv32i-core-firmware-build-and-isa-tests) | Single-cycle RV32I core ported from the legacy core; firmware built during import; resets; `rv32ui` with a replacement test environment | Library workarounds for #71, #362 and a local first assigned inside an `if` | Done. All 40 programs pass in native simulation and GHDL. The C demo builds and runs from one command |
| [M2](#m2-machine-mode-traps-and-csrs) | Optional machine-mode CSRs, ECALL, EBREAK, MRET and exception traps | Diagram layout for a two-way pair with Feedback | Done. The unmodified riscv-tests `p` environment passes with `rv32ui` and the supported `rv32mi` set in native simulation and GHDL |
| [M3](#m3-memory-mapped-control-and-status-registers) | Memory map with struct registers for LEDs, buttons and a cycle counter; handshake registers (`MM_STREAM`) for FIFOs; C header export with the polling helpers | Nothing: [#382](https://github.com/JulianKemmerer/PipelineC/issues/382), which it needed, is fixed | Done. Firmware reads and writes every field of the mapped structs, checked field by field, and the FIFO loopback through handshake registers passes, in native simulation and GHDL |
| [M4](#m4-console-and-uart) | Console MMIO device, UART and firmware library | Nothing (#382 is fixed) | Done. Hello prints in native simulation, and the hello and echo UART tests agree with GHDL cycle by cycle |
| [M5](#m5-hardware-bring-up) | Arty bring-up with results on LEDs and a VGA monitor, then pico-ice blink and UART echo | Nothing ([#404](https://github.com/JulianKemmerer/PipelineC/issues/404) is fixed) | Done. On the bench, the Arty programs show the cycle count and control-flow signature of their native simulation, and blink, echo and the `rv32ui/lui` report run on pico-ice at 15.938 MHz ([M5 exit criteria](#m5-exit-criteria)) |
| [M6](#m6-multi-cycle-core-at-the-boards-pin-clocks) | A multi-cycle RV32I core whose timing estimate meets each bench board's pin clock: 100 MHz on Arty, 12 MHz on pico-ice | M5 done | Its estimates meet both pin clocks, and the ISA tests pass in native simulation and GHDL. The rest is to be planned |
| [M7](#m7-one-command-board-bitstreams) | RISC-V board tops on M6's core and the boards' pin clocks, built to bitstreams by one command with the pin-clock phases of [bitstream planning](bitstream_planning.md#phases) | M6 done, and bitstream planning's pin-clock phases for iCE40 and Vivado | One command per board builds the bitstream for the same firmware on Arty and on pico-ice, with no hand-written wrapper or constraint file |

## M0: Audit

M0 is done. It ran on commit `dbfab002` with the toolchain described under
[What Pypeline provides today](#what-pypeline-provides-today), riscv-tests `3df703cd`
and riscv-test-env `6de71edb`; M1 copies the tests from those commits. Its spikes ran
outside the repository, and M1 rebuilds in the library what it keeps from them. The
findings that change the plan are folded into the sections they change: the
[gaps table](#gaps-and-how-the-plan-handles-them),
[Firmware build and RAM contents](#firmware-build-and-ram-contents) and
[M2](#m2-machine-mode-traps-and-csrs)'s CSR list.

### Bugs

Every open bug has an entry in the [issues inventory](issues_inventory.md) and a
`known_issues_tests.py` reproducer, unless the row says otherwise.

| Bug | Found by | Issue |
|---|---|---|
| A wire or port declared inside a module-level `if` is dropped | The [StreamSoC survey](pypeline_stream_soc_gaps.md) | [#404](https://github.com/JulianKemmerer/PipelineC/issues/404), fixed |
| A reversed bit slice `x[0:7]` is built as `x[7:0]` | The StreamSoC survey | [#405](https://github.com/JulianKemmerer/PipelineC/issues/405) |
| `--verilator --run all` crashes | Rechecking the survey | [#406](https://github.com/JulianKemmerer/PipelineC/issues/406) |
| A struct constant from a module-level table does not elaborate | The decoder-table check | Part of [#402](https://github.com/JulianKemmerer/PipelineC/issues/402), whose reproducer has the table form |
| Bit-slice assignment raises in native simulation | The `decode()` port | [#408](https://github.com/JulianKemmerer/PipelineC/issues/408) |
| `hex()` of a negative signed value prints differently in native and VHDL simulation | The `decode()` port | [#409](https://github.com/JulianKemmerer/PipelineC/issues/409) |
| A single-bit store, `x[i] = v`, stops elaboration with an internal error | The `decode()` port | A new form of [#362](https://github.com/JulianKemmerer/PipelineC/issues/362), added to the issue; fixed with #408 |
| Reading a field of a call's result, `f(x).y`, stops elaboration | The `decode()` testbench | Already [#71](https://github.com/JulianKemmerer/PipelineC/issues/71) |

Each open one has a workaround in the gaps table. #404, #408, #409 and the single-bit
store are fixed. #402 is a prerequisite for the table decoder in the
[RISC-V guide's future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work).

### Legacy sources

| Source | Decision | Notes |
|---|---|---|
| `include/risc-v/risc-v.h`: opcode and funct constants | Port, renamed | The opcode patterns use `opcode_t` members. The funct3 and funct7 names lose their M-extension halves (`FUNCT3_ADD_SUB_MUL` becomes `FUNCT3_ADD_SUB`), and OP and OP-IMM share one name per ALU code, so the core reads like the RV32I tables |
| `risc-v.h`: `decode()` | Port, renamed | A `match` on the raw opcode selects the family. Nested `funct3` matches select its operations. The per-instruction `printf`s become M1's `RISCV_TRACE` prints. Dropped: `print_rs1_read`/`print_rs2_read`, which only steer those prints, and `is_rv32i`/`is_rv32_mul`/`is_rv32_div`, autopipeline split flags that the plugins in the [RISC-V guide's future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work) replace. The immediate moves to its own `imm_gen`, where each chain of `int13_uint1_12(...)` helpers becomes one `concat`. The fields and control signals take the textbook names (`src1` becomes `rs1`, `reg_wr` becomes `reg_write`, `mem_to_reg` and `pc_plus4_to_reg` become `result_src`). Added for M1: FENCE as a no-op, ECALL and EBREAK as halt |
| `risc-v.h`: `execute()` | Port | JALR's `int32_uint1_0(result, 0)` becomes the single-bit store `result[0] = 0`. The M extension's `execute_rv32_mul` and `execute_rv32_div` move to the M plugin in the [RISC-V guide's future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work) |
| `risc-v.h`: `select_reg_wr_data()`, `select_next_pc()` | Port as `result_mux` and `next_pc_mux` | Legacy load handling is split three ways: `decode()` sets byte enables, the DMEM wrapper shifts and truncates, and `select_reg_wr_data()` sign-extends. M1 joins them in the memory stage, `data_memory` |
| `examples/risc-v/risc-v_decl.h` | Redesigned as M1's core factory | Same datapath. The macro instance (`riscv_name` and `#define`d sizes and contents) becomes factory arguments, and `#pragma FEEDBACK` becomes `Feedback[T]`. Its `halt` and `return_value` outputs are declared but never assigned; M1's halt comes from ECALL, EBREAK and the `TOHOST` write |
| `include/risc-v/reg_file.h` | Port | The same three-port RAM and `x0` write gate. M1 adds the `x0` read mux, so `x0` does not depend on the RAM's initial contents |
| `include/risc-v/mem_decl.h`, 0-cycle IMEM and DMEM | Redesigned | The raw-VHDL RAMs become `make_ram(read_latency=0)`, with `byte_write_enables=True` for DMEM. A store outside DMEM and MMIO, or to an unmapped MMIO address, sets `mem_out_of_range` but still drives the DMEM write at `addr >> 2` (from the code). M1 enables the write only in the DMEM window. The legacy check flags a misaligned access only when it spills past its word; M1 flags any misaligned access |
| `mem_decl.h`, 1-cycle and handshake variants | Deferred | They belong to the registered-read and FSM cores |
| `include/risc-v/mem_map.h`: `STRUCT_MM_ENTRY_NEW` | Redesigned in M3 | Each device's structs are mapped whole through bytes, instead of one `mm_regs_t` for every device |
| `mem_map.h`: `MM_STREAM`, `HANDSHAKE_MM_READ`/`_WRITE` and the C `mm_handshake_*` macros | Kept in M3 | They become M3's [handshake registers](#memory-map), and the generated header keeps the C macros. `MM_STREAM` is a data field plus a `uint32_t` valid flag that both sides write. `HANDSHAKE_MM_READ` captures a stream into the registers while the flag is clear and sets it; `HANDSHAKE_MM_WRITE` drives a stream from them while the flag is set and clears it on a transfer. The firmware's `mm_handshake_read`/`_try_read`/`_write` wait on the flag, copy the data and flip the flag. The pico-ice firmware's `mem_map.h` has the same handshake as functions, `try_read_handshake` and `try_write_handshake`, used for its `uart_rx` and `uart_tx` registers. StreamSoC's mem-map module (`examples/stream_soc/cpu/hardware/devices.c`) applies the CPU's store after the handshake logic, so a store in the same cycle wins |
| `mem_map.h`: `STRUCT_MM_ENTRY_NEWEST`, `BYTES4_MM_WRITE_LOGIC`, `MM_SHARED_AXI_TO_FROM_HOST` | Dropped or deferred | `NEWEST` is a word-indexed form of the same mapping, which M3 builds its own way. The AXI windows are deferred |
| `include/uart/uart_mac.h` and `uart_mac.c` | Ported in M4 | Each TX bit lasts the full divisor. RX has a two-flop pin synchronizer. Shift registers replace the serializer and deserializer macros |
| `examples/risc-v/risc-v.c`, `examples/pico-ice/ice_makefile_pipelinec/risc-v/single_cycle_risc-v_top.c` | Redesigned in M3 and M5 | Their memory-map modules write fields (`o.outputs`, `mem_map_outputs`) that the current headers do not declare, so they probably do not build. From the code; not built |
| Firmware: the `Makefile`, `link.ld`, `bootstrap.S` and `bin2vhdl.py` in `examples/pico-ice/.../firmware/` and `examples/risc-v/gcc_test/` | Dropped | The firmware helper replaces them. The legacy build uses `-O3 -mstrict-align -lm` without `-nostdlib`. `bootstrap.S` sets `sp`, calls `main` and has nothing after the call. `.bss` sits inside `.data`, so objcopy writes its zeros, and `.data` has a load address in ROM that nothing uses |
| Demo programs | The pico-ice `main.c` is ported | M1 ports the core demo. M4 ports its UART case swap to `echo.c` and provides console formatting in `hello.c`. The `gcc_test` demos (FFT, frame buffer, I2S, game of life) use StreamSoC devices and are not ported |
| `examples/risc-v/cocotb/test_top.py` | Dropped | The exit mailbox device's `sim_assert` and `sim_finish()` replace its checks. It reads `halt` and `main_return`, which the single-cycle core does not drive |
| `examples/stream_soc/cpu/` | Input to M3 | Its FSM core is deferred. Its single `mm_regs_t` and its `MM_ENTRIES` table of `REGS` and `SHARED_AXI` windows become M3's per-device builder, without the AXI windows. It compiles with `-fpack-struct=1`, which M3's natural alignment replaces |

`include/risc-v/fsm_riscv_decl.h`, the multi-cycle FSM core of the pico-ice demo
`examples/pico-ice/ice_makefile_pipelinec/risc-v/risc-v_top.c`, is not ported in these
milestones ([Deferred](#deferred)).

The C idioms map to Pypeline like this:

| C front end | Pypeline |
|---|---|
| `#pragma FEEDBACK` | `Feedback[T]` |
| `printf` traces | `sim_print` behind a parameter |
| the `riscv_name` macro instance | a factory call |
| `*_mem_init.h` | `init=` |
| `int13_uint1_12(x, b)`-style bit assembly | `concat` |
| `x(hi, lo)` | `x[hi:lo]` |

### Spikes

**Firmware build.**

- **ISA tests:** all 42 `rv32ui` tests build with the replacement environment and a
  generated linker script. The largest, `ld_st`, takes 936 words of IMEM (3,744 bytes), so
  the ISA tests need 4 KiB of IMEM. Their data is at most 20 words, except `ma_data`
  (96 words), which is excluded anyway.
- **Pass and fail stores:** the store to `tohost` assembles to an `auipc` that wraps from
  IMEM at `0x0` to the MMIO window at `0x8000_0000`. The RV32 linker accepts this.
- **ELF loader:** a loader using only `struct` matched objcopy's bytes for every loaded
  section of the 42 ELFs, and left nothing else non-zero.
- **Compile time:** 17 to 33 ms per ISA test, except 132 ms for the first. A C demo (a
  counter, libgcc division, a `const` table and a string; 132 words of IMEM, 15 of DMEM)
  takes 59 ms (median of 10).
- **Compiles per run:** an elaboration-only, native or cocotb run imports the design
  once, and a pipelined build whose design reads `.latency` imports it twice. M1's core
  is combinational, so a run compiles its firmware once or twice, at that cost.

**`decode()` and `execute()`.**

- **Elaboration:** the ported `decode()` elaborates in 1 s with `--comb --no_synth` (2.9 s
  for the whole command). `decode()` with `execute()` takes 2 s (5.2 s).
- **Against objdump:** in native simulation, `decode()` gave objdump's fields for all
  10,425 instruction words of the 42 ELFs, the C demo and one `p`-environment test (45
  mnemonics, CSR instructions, ECALL and MRET among them).
- **Native against GHDL:** `pypeline_sim_debug.py` fed 2,289 distinct instruction words,
  with pseudo-random register values, through both functions. Every decoded field and
  every result agreed. The cycle diff reported mismatches only on negative immediates,
  until they were printed as unsigned values (the `hex()` bug).

**CSRs and traps.** M2 lists what riscv-test-env's `env/p/riscv_test.h` uses.

## M1: Single-cycle RV32I core, firmware build and ISA tests

The [library](../include/pypeline/riscv/pypeline_riscv_guide.md) ports the
legacy single-cycle core, supplies its exit mailbox device and builds the
firmware during import. The [example](../examples/pypeline/riscv/README.md)
runs the C demo, a selected ISA test or a prebuilt ELF. The core works around:

- [#362](https://github.com/JulianKemmerer/PipelineC/issues/362): byte lanes through an
  array;
- [#71](https://github.com/JulianKemmerer/PipelineC/issues/71): bind a call's result to a
  local before reading its fields;
- [a local first assigned inside an `if` (#411)](issues_inventory.md#issue-411):
  declare it before the `if` or ternary that assigns it.

### Core

`riscv.single_cycle.make_rv32i_single_cycle_core` returns the core as a hardware function. It takes:

- the address layout, including region capacities;
- the IMEM and DMEM contents;
- the optional built memory map and the `with_traps` selection.

With a built map, the hardware function takes the map's `mem_map_inputs` and
returns its `mem_map_outputs` alongside the CPU status, omitting each direction
that has no fields. It joins the map to the bus port of the datapath,
`single_cycle_core`, whose stages follow. Without a map, the hardware function
is that datapath: it takes `mem_map_rsp` and `device_halt` and returns
`mem_map_req` for a device the caller connects.

The core is one function per stage of the textbook datapath, plus the PC:

- `pc_register`, the PC and the halt flag;
- `if_stage`, which reads IMEM and adds 4 to the PC;
- `id_stage`: `decode` (the control unit), `imm_gen` and `register_file`;
- `ex_stage`: `execute` and `next_pc_mux`;
- `mem_stage`, with load and store alignment, DMEM and the MMIO port;
- `wb_stage` and its `result_mux`.

`decode`, `imm_gen`, `execute` and the two muxes live in `riscv.rv32i` and hold no
state, so a multi-cycle or pipelined core can recombine them without rewriting them.
The factory defines the stages around its own memories. Each stage's output struct
holds roughly what a pipelined core keeps in the register after that stage.

- **PC:** a `Reg[uint32_t]`, reset to the IMEM base (zero by default).
- **IMEM:** a ROM, `make_ram(uint32_t, IMEM_SIZE // 4, ports=("r",), read_latency=0, init=imem)`.
- **Decode:** the legacy `decode()` if/elif tree, plus FENCE as a no-op and ECALL/EBREAK
  as halt. An unknown encoding sets `illegal_instruction`.
- **Register file:** the two-read, one-write RAM from
  [What Pypeline provides today](#what-pypeline-provides-today), with its write port driven
  through `Feedback`. `x0` reads as zero through a mux and is never written. It
  therefore does not depend on RAM contents, which have no reset.
- **DMEM:** `make_ram(uint32_t, DMEM_SIZE // 4, ports=("rw",), read_latency=0,
  byte_write_enables=True, init=dmem)`. Loads select and sign-extend lanes from a
  `uint_to_array_le` array.
- **Reset:** the core's `@MAIN` uses `reset_registers="all"`. The PC, the status flags and
  the device registers reset; IMEM, DMEM and the register file keep their contents.
  - After a reset during a run, the startup code zeroes `.bss` again, but `.data` keeps
    the values the program last wrote. Only reloading the FPGA restores it.
  - M1 documents this behavior. Restoring `.data` needs a copy from a readable image
    ([Deferred](#deferred)).
- **Halt:** the PC returns to the reset vector at the edge. A sticky halted bit disables subsequent register writes and RAM/MMIO transfers. The device continues clocking. A testbench can sample the stopping PC on the first halt cycle.
- **Debug outputs:** the current `pc`, `illegal_instruction`, `mem_out_of_range` and
  `halt`. The exit mailbox device separately reports its latched `exit_code`.
  The tops use the default clock with an input reset and no clock goal.
  Per-instruction trace prints sit behind `param("RISCV_TRACE", False)` and print with
  `hex()`.

### Exit mailbox device

`riscv.tohost.make_tohost_device` is a mailbox at the configurable `tohost` address (the MMIO base by default). It follows the `riscv-tests`
convention: writing 1 means pass, and writing `(n << 1) | 1` means test `n` failed. The
startup code writes `(main's return value << 1) | 1`, so a return of 0 passes. A write to
`TOHOST + 4`, the upper half of the `p` environment's 64-bit `tohost`, is accepted and
ignored. The upstream `p` environment uses this second word.

On a write, the device:

- prints the result with `sim_print`;
- fails a `sim_assert` on a partial store, an even code or an odd failure code;
- calls `sim_finish()`.

These are hardware statements, so the same pass/fail check works in native simulation and
in GHDL, and they build no logic. The device pulses `halt` on a low-word write and holds the full-word exit code. The board success pin tests that code for equality to 1.

### Firmware build and RAM contents

Call an ordinary Python helper on each import, before constructing either RAM.
Repeated calls with the same inputs produce identical IMEM and DMEM words. See
[Code that runs during design import](pypeline_guide.md#code-that-runs-during-design-import).

```python
fw = firmware.build(sources=("checksum.c",), layout=layout)  # compile, link, load
core = make_rv32i_single_cycle_core(layout=layout, imem_init=fw.imem_init, dmem_init=fw.dmem_init)
```

- **Compile:** the helper scans each translation unit with GCC's `-M`, copies
  the project inputs to a temporary tree and compiles with
  `-march=rv32i -mabi=ilp32 -O2 -ffunction-sections -fdata-sections`. The link uses
  the generated `link.ld` and libgcc. A program started by the bootstrap also links
  with `-Wl,--gc-sections`, which drops the device libraries' unused functions and
  constants ([pico-ice tests](#pico-ice-tests)); the ISA tests link whole. An
  explicit `RISCV_GCC` parameter or environment value selects the executable.
  Otherwise it searches PATH, then the conventional install
  under `/opt/riscv/bin`. With traps, the compile and dependency scan use
  `-march=rv32i_zicsr -DWITH_TRAPS=1`. The explicit macro identifies the
  configuration independently of GCC's ISA-spec default.
- **Generated linker script and `bootstrap.S`:** both come from the address map constants.
  - The linker script puts `.text`, with `.text.init` first, in IMEM. It puts `.rodata`,
    `.data`, `.bss` and the stack in DMEM. It exports `__stacktop`, `__bss_start` and
    `_end`.
  - It provides `tohost` at `TOHOST` and places an input `.tohost` section
    there as `NOLOAD` in its own segment. The ELF loader skips that segment
    because it has no file bytes and is outside both RAM windows. The `p`
    environment aligns the mailbox and entry to 64 bytes. The linker asserts
    the mailbox address, and the loader checks the entry against the IMEM base.
  - `bootstrap.S` sets `sp`, zeroes `.bss`, calls `main`, and writes the result to `TOHOST`.
- **Generated project:** the import and the exported Makefile use the same
  relative commands. Copy `software/firmware/` and run `make` to rebuild or
  disassemble the ELF. Separate firmware projects use distinct `name=`
  arguments. The compiler preserves timestamps for unchanged files.
- **Load:** the [ELF loader](#where-the-code-goes) reads the loadable segments with
  Python's `struct` module (no objcopy or `pyelftools` step). It places them by virtual
  address into the IMEM and DMEM word lists. A segment with no file bytes outside both
  windows, such as `.tohost`, is skipped. Any other segment outside both windows, or one
  that does not fit, is an error that names the segment.
- **Choosing the firmware per run:** the top passes its `FIRMWARE` parameter to
  `firmware.load` when it names an ELF to load
  instead of building the default sources, so one design runs any program:
  `pypelinec top.py --sim --comb --run all -D FIRMWARE=app.elf`. A project with its own
  build passes its ELF this way. Running an existing Makefile from the helper is not
  supported.
- **Hardware identity:** the contents are part of each RAM's entity name. To the build
  cache, new firmware is a new design. The helper declares what it reads with
  `depends_on`: the C and assembly sources, the headers GCC lists in its dependency scan, and an ELF named by `-D FIRMWARE`. So a repeat build and a testbench
  on built hardware notice edited firmware without `--rebuild`
  ([Code that runs during design import](pypeline_guide.md#code-that-runs-during-design-import)).
  The dependency scan also lists the toolchain's own headers (`stdint.h` and newlib's), so a
  toolchain change that changes them builds again too. Any other toolchain change needs
  `--rebuild`. The files the helper generates, the linker script and `bootstrap.S` among
  them, are not declared
  ([One command and the build order](#one-command-and-the-build-order)).

### ISA tests

- **Sources:** with traps off, the `rv32ui` tests use a replacement
  `riscv_test.h` that defines:
  - `RVTEST_CODE_BEGIN` and `RVTEST_CODE_END` without trap setup;
  - `RVTEST_PASS` and `RVTEST_FAIL` as stores to `TOHOST`;
  - the data-section macros.

  See [PicoRV32’s trap-free test environment](https://github.com/YosysHQ/picorv32/blob/main/tests/riscv_test.h).
  With traps enabled, the `rv32ui` and `rv32mi` suites use the unmodified
  `p` environment. The top selects an 8,192-byte IMEM by default for this
  configuration, to fit the longer prologue and trap vector. With GCC 12.1,
  `rv32ui/ld_st` uses 4,156 bytes of IMEM in the `p` environment.
- **Excluded tests:**
  - `fence_i`, which writes instructions through data stores. A Harvard IMEM cannot take
    those writes.
  - `ma_data`, which requires misaligned accesses to complete. The physical
    environment has no handler that emulates them.
  - The `rv32mi` exclusions are listed under [M2](#m2-machine-mode-traps-and-csrs).
- **ISA test selection:** The shared top’s `ISA_TEST` parameter names one test, such as `rv32ui/add`. The
  top builds it with the firmware helper during import, against the test environment's
  include directories. Each test is then one command:
  `pypelinec top.py --sim --comb --run all -D ISA_TEST=rv32ui/add`, in the `p`
  environment by default or the replacement one with `-D WITH_TRAPS=0`. The
  top asserts `cycle < MAX_CYCLES`. The default is four times the longest
  passing program across the two configurations. A hung test fails in native
  simulation and GHDL.
- **Native run:** a registered test runs that command for each ISA test, in parallel,
  and reports pass or fail per test.
- **GHDL run:** all runnable programs in both configurations are registered
  in `native_vs_vhdl_sim` with `RISCV_TRACE=1`.
  [Coverage](pypeline_TESTS.md#risc-v-cpu-coverage).

On M1, with GHDL 4.0.0-dev and three workers on a four-core machine, each ISA
comparison takes 28–58 s. The 43 RISC-V comparisons, including the demo, reset
and halt, take 11 minutes and 1,735 CPU-seconds. The replacement ISA programs
range from 6 cycles (`simple`) to 928 cycles (`ld_st`). At `69be5ff8`, the C
demo took 1,190 cycles.

On the M2 tree based on `719d19f5`, with GCC 12.1 and Python 3.8, the
replacement ISA runs still range from 6 to 928 cycles. The `p` environment
runs range from 83 to 1,005 cycles for rv32ui and 99 to 291 for rv32mi.
The C demo takes 688 cycles with traps off and 726 with traps enabled.
The longest program is `rv32ui/ld_st` with traps enabled, so the default
`MAX_CYCLES` is 4,020.

On the same M2 tree, the complete RISC-V comparison set passes 97 tests
with three workers on an Intel Core i5-750 and GHDL 4.0.0-dev
(`2245a7fd1`, mcode). The run takes 1,964.93 wall seconds and 7,377.79
CPU-seconds. Individual comparisons take 27.7–177.0 seconds, with a median of
52.0 seconds. The 54 M2 comparisons take 32.6–177.0 seconds each, with a
median of 54.85 seconds and 3,318.0 summed test-seconds under concurrency.

### M1 exit criteria

- **ISA tests:** every `rv32ui` test except the exclusions passes in native simulation,
  and in cocotb + GHDL. All 40 are registered in both categories.
- **C demo:** the checksum demo builds during
  import with no manual step. It exercises libgcc arithmetic and data
  sections, then returns zero when its checksum equals the host reference. It passes
  in native simulation and in GHDL, and `native_vs_vhdl_sim` compares its trace cycle
  by cycle.
- **Firmware reproducibility:** compiling the same inputs on a second import yields the
  same IMEM and DMEM words.
- **Edited firmware:** after a build, editing `checksum.c` or a header it includes makes the
  next build of the same top build again, naming the file.
- **Reset:** a generator MAIN pulses a reset Wire mid-run. The PC returns to the relocated IMEM base on
  the following cycle and the C demo completes after reboot.
- **Synthesis and docs:** a synthesis test of the core top passes with `device_models`,
  the default tool for tests. The guide sections, the example README and the README
  feature table describe the core and firmware workflow. The example README gives each
  run as one command.

On the original single-cycle implementation (69be5ff8), with GCC 12.1 and Python 3.8, the firmware build (compile, link and load) takes
28 ms per ISA program and 50 ms for the C demo, on each import. A `--comb
--no_synth` build of the C demo top, which elaborates it and writes its VHDL,
takes 9 s. With a 1,024-byte IMEM and a 2,048-byte DMEM, the sky130
`sky130_fd_sc_hvl` TT 25 °C, 3.3 V model (v4) reports a 590.714 ns period
(586.558 ns combinational), 82,437 cells including 17,607 sequential, and one
unpriced cell. Seven critical-path arcs exceed the model's capacitance limit.
The synthesis test takes 4.6 minutes, as does the edited-firmware test's three
builds. The [coverage table](pypeline_TESTS.md#risc-v-cpu-coverage) lists the
tests.

At `2c4539da`, with the same C demo, capacities and sky130 model, the single-cycle core with
per-write enables and a continuously driven DMEM read address reports 670.100 ns,
83,368 cells and 17,574 sequential cells. Its modeled period is 13.4% longer
than the original 590.714 ns. Eight critical-path arcs exceed the library's
capacitance limit and one cell is unpriced.

At `3354a757`, with `rv32ui/lui`, 256 bytes of IMEM, 16 bytes of DMEM and the success pin,
nextpnr-ice40 (UP5K SG48, seed 1, unconstrained pins) routes 1,659 of 5,280
logic cells and reports 12.71 MHz. Vivado 2019.2 synthesis for the Arty
A7-35T estimates 63.25 MHz with 1,300 slice LUTs and 97 registers. The checksum
demo with full status outputs and default RAM sizes on the same Arty part
estimates 49.92 MHz with 2,516 slice LUTs and 164 registers. M1 records the
achieved timing under the driver’s default constraint. Its FPGA exit criteria
are synthesis for Arty and successful placement and routing for pico-ice.
See the [FPGA build commands](../examples/pypeline/riscv/README.md#fpga-fit-example).

At `2702c84b`, the same `rv32ui/lui` builds report 1,583 pico-ice logic cells at
12.08 MHz, and 1,159 Arty slice LUTs and 66 registers at 57.37 MHz. The C demo on
sky130 reports 667.638 ns and 83,547 cells, 17,474 of them sequential. The core with
one function per stage (`pc_register`, `if_stage` to `wb_stage`) and textbook names
reports 1,666 logic cells at 12.45 MHz on pico-ice, 991 slice LUTs and 66 registers
at 60.99 MHz on Arty, and 747.844 ns with 87,127 cells, 17,474 of them sequential,
on sky130. Each pair was built from the same tools and settings.

## M2: Machine-mode traps and CSRs

The existing single-cycle core and firmware helper take `with_traps=False` by
default. The shared top's `WITH_TRAPS` parameter passes the same value to both.
It defaults to 1, so the example builds the trap core unless `-D WITH_TRAPS=0`
selects M1's.
It selects the unmodified riscv-tests `p` environment for ISA tests and
requires traps for rv32mi. The traps demo, `software/traps.c`, installs a
machine handler, takes one ECALL and checks that the handler returns with
MRET. It needs `WITH_TRAPS`. The M2 to M4 measurements of the trap-enabled
checksum (726 cycles) ran an earlier `main.c` that took this ECALL before the
checksum.

`riscv/traps.py` owns the SYSTEM decoder, the CSR registers and exception
priority. The single-cycle body supplies the default WB register write, next
PC and halt request through three named Feedback values. With traps enabled,
the trap unit supplies the final register write and PC, and the device alone
supplies the halt request. The stage-local fault assertions apply to traps-off
builds. The diagram viewer lets the Feedback rule orient the pair between the
PC register and the trap unit. The trap unit becomes the second plugin in the [RISC-V guide's future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work).

What the `p` environment needs, from riscv-test-env `6de71edb`'s `env/p/riscv_test.h`
and M0's disassembly of `rv32ui` `add` built with it:

- **Instructions:** the environment uses `csrrs` (as `csrr`), `csrrw` (`csrw`), `csrrwi`
  (`csrwi`), ECALL, MRET and FENCE. The core also implements `csrrc` and the other
  immediate forms, which the `rv32mi` tests use.
- **What must not trap,** from the order of the accesses:
  1. `mhartid` is read before `mtvec` is first written, so it reads 0 without trapping.
  2. Each probe then points `mtvec` past itself, so these may trap as illegal
     instructions: `mnstatus` (CSR `0x744`, from Smrnmi), `satp`, `pmpaddr0` and
     `pmpcfg0`, `medeleg` and `mideleg`.
  3. `mie` is written while `mtvec` still points at the write, so a trap there would
     loop. `mie` reads as zero and ignores writes: there are no interrupts.
  4. Once `mtvec` points at the trap vector, the writes to `mstatus` and `mepc`, a second
     `mhartid` read and MRET must not trap.
- **CSRs:** the environment needs `mstatus`, `mtvec` (direct mode),
  `mepc`, `mcause`, `mhartid` and `mie`. The rv32mi set also uses
  `mscratch`, the constant `misa`, zero-valued `mtval` and the machine ID
  registers. `mip` and `mstatush` read zero and ignore writes. The
  environment writes 0 to `mstatus` before MRET. MPP always reads as machine
  mode, so MRET stays in machine mode and the test's ECALLs are cause 11.
- **Traps:** ECALL (cause 11) and EBREAK (cause 3) save the PC in `mepc`, set `mcause`
  and jump to `mtvec`. An unknown encoding or CSR traps as an illegal instruction
  (cause 2). Out-of-range instruction fetches and unmapped or misaligned
  data accesses also trap. `illegal_instruction` and `mem_out_of_range`
  report the corresponding faults. Writes to read-only CSRs trap, and WFI
  completes as a no-op.
- **Trap vector:** it reads `mcause`. Causes 8, 9 and 11, ECALL from each privilege
  mode, write the result to `tohost`. Any other cause writes a fail code
  (`TESTNUM | 1337`).
- **MRET:** jumps to `mepc` and restores MIE from MPIE. The environment enters
  the test through it.
- **`tohost`:** the trap handler writes the pass or fail code that the test left in
  `TESTNUM` (`gp`) to `tohost`, then 0 to `tohost + 4`, and repeats. The generated linker
  script places the `.tohost` section at M1's `TOHOST`. Pass and fail codes are M1's.

The supported rv32mi set is `csr`, `mcsr`, `illegal`, `ma_fetch`, `ma_addr`,
`scall`, `sbreak`, `shamt`, `lw-misaligned`, `lh-misaligned`, `sh-misaligned`
and `sw-misaligned`. The `illegal` test detects the lack of supervisor mode,
`ma_fetch` detects the lack of compressed instructions, and `scall` uses
the environment's ECALL path. The same 40 rv32ui tests run in both
environments. Tests in the `p` environment use the `_p_` infix in the
native test names and add `_comb` for GHDL comparisons.

| Excluded rv32mi test | Why |
|---|---|
| `breakpoint` | Needs the debug trigger CSRs `tselect`, `tdata1` and `tdata2` |
| `zicntr` | Needs `cycle` and `instret` |
| `instret_overflow` | Needs `minstret` |
| `pmpaddr` | Needs physical memory protection CSRs |

Interrupts, timers and counters stay deferred. [Deferred features](#deferred).

The sky130 test synthesizes the demo with traps enabled. The cost comparison
loads the same prebuilt firmware in both configurations. Synthesis removes CSR
state that nothing in the ROM reads, so the firmware decides what a row
measures. With the trap-free C demo, Yosys keeps the trap unit's registers on
sky130. With the trap-free `rv32ui/lui`, Vivado removes all of them: both Arty
builds report 66 registers. The Arty row therefore loads the C demo built with
`with_traps=True`. It writes `mtvec` and `mepc`, reads `mcause` and `mepc`, and
executes ECALL and MRET. The pico-ice row loads trap-free `rv32ui/lui`, so it
measures the trap logic without the CSR registers. The FPGA comparisons with
traps enabled are manual.

The M2 tree based on `719d19f5` uses GCC 12.1 for the three exported ELFs. The
sky130 model is `sky130_fd_sc_hvl` TT 25 °C, 3.3 V (v4). Sky130 and
pico-ice use Yosys 0.48+51 (`17a53b838`). The pico-ice runs use
nextpnr-ice40 0.7-142 (`55bd7608`), seed 1 and unconstrained pins. The Arty
runs use Vivado 2019.2 synthesis.

| Tool and part | Firmware and IMEM/DMEM bytes | Traps off | Traps on |
|---|---|---|---|
| `device_models`, sky130 | C demo, 1,024/2,048 | 747.844 ns, 87,127 cells, 17,474 sequential | 773.683 ns, 87,606 cells, 17,632 sequential |
| `open_tools`, pico-ice UP5K SG48 | `rv32ui/lui`, 256/16 | 12.71 MHz, 1,675 logic cells | 11.47 MHz, 1,646 logic cells |
| `vivado`, Arty A7-35T `xc7a35ticsg324-1l` | C demo with traps, 1,024/2,048 | 51.44 MHz, 2,260 slice LUTs, 66 registers | 51.37 MHz, 2,579 slice LUTs, 192 registers |

The traps-off sky130 run and a traps-off Arty `rv32ui/lui` run (60.99 MHz,
991 slice LUTs, 66 registers) reproduce the stage-function core's `2702c84b`
figures. The pico-ice traps-off build uses 9 more logic cells and
routes 0.26 MHz faster.

M2 is done when:

- `rv32ui` passes with the unmodified `p` environment in native simulation and GHDL, and
  still passes with M1's replacement environment;
- the `rv32mi` tests that need only the CSRs above pass, and the plan lists the others
  with the reason each is excluded;
- a C demo installs a trap handler, takes an ECALL and returns from it with `mret`;
- the core's synthesis result is recorded against M1's, since the CSR read mux and the
  trap path can lengthen the critical path;
- the guide section describes the CSRs and trap causes the core implements.

## M3: Memory-mapped control and status registers

**Before it starts:** nothing. The memory map calls several devices of one kind from
library code, and the loopback demo puts a `make_stream_fifo` beside them. Native
simulation gives each of them its own state, even when only a stateless caller tells
two apart ([#382](https://github.com/JulianKemmerer/PipelineC/issues/382),
checked against GHDL by
[stateless_caller_sim_state_test.py](../src/tests/pypeline_tests/inst/stateless_caller_sim_state_test.py)).

### Memory map

A builder collects devices and places them in the MMIO window. It checks alignment and
overlaps, then builds address constants and a hardware function the core calls
beside its datapath every cycle.

```python
mm = MemoryMap(layout=layout)
mm.add("tohost", make_tohost_device(tohost=layout.tohost))  # M1's TOHOST keeps its address
mm.add("leds", ctrl_regs_t=leds_ctrl_regs_t)        # the CPU writes, the design reads
mm.add("board", status_regs_t=board_status_regs_t)  # the design drives, the CPU reads
mm.add("compute", ctrl_regs_t=compute_ctrl_regs_t, status_regs_t=compute_status_regs_t)  # both
mm.add("cmd", handshake_mm_write=cmd_t)            # CPU to design, into a FIFO's write side
mm.add("result", handshake_mm_read=result_t)       # design to CPU, from a FIFO's read side
mem_map = mm.build()
```

- **Control registers** (the legacy `mm_ctrl_regs_t`): a struct that the CPU writes
  with byte enables and the design reads. It starts at `reset=T(...)` or zero.
- **Status registers** (the legacy `mm_status_regs_t`): a struct that the design
  drives and the CPU reads.
- **Both in one device:** `ctrl_regs_t=` with `status_regs_t=` puts the control
  struct, then the status struct, in one window. C reaches them as
  `mm_<name>->ctrl` and `mm_<name>->status`.
- **Handshake registers** (the legacy `MM_STREAM`): the legacy valid/ready handshake,
  so a FIFO's write or read side connects to the CPU without glue logic. Each is a
  data field `<name>`, padded to whole words, then a `uint32_t` `<name>_valid`. Both
  sides write `<name>_valid`, each only in the state the other side waits for:
  - **`handshake_mm_write=`** (the legacy `HANDSHAKE_MM_WRITE`): the firmware waits for
    `<name>_valid` to clear, writes the data and sets the flag. The device drives the
    data and the flag to the design as a `make_stream_interface(T).fwd_t` and takes back
    its `fb_t`, which is the shape of `make_stream_fifo`'s `in_stream_if`. It clears
    the flag in the cycle the design accepts the data.
  - **`handshake_mm_read=`** (the legacy `HANDSHAKE_MM_READ`): the device's `ready` to
    the design is the flag's inverse. On a transfer it captures the data and sets the
    flag. The firmware waits for the flag, reads the data and clears the flag. A FIFO's
    `out_stream_if` connects directly.

  Neither side touches the data while the other side owns it, so a `T` wider than a
  word is safe across several accesses. If misused firmware stores to the flag in the
  cycle the device changes it, the store wins, as in the legacy module. The device's
  outputs to the design come straight from its registers, so a FIFO whose `ready` is
  combinational makes no loop. Each register holds one transfer, and the FIFO behind
  it does the buffering.
- **Mapping:** each struct maps whole, through `make_type_to_bytes`/`make_type_from_bytes`
  and constant word indices, as the legacy `STRUCT_MM_ENTRY_NEW` does. No generic code names a
  field.
- **Per-device structs:** the legacy cores use one `mm_regs_t` holding every device's
  registers. Each Pypeline device has its own structs and can bring its own hardware.
  The map connects the device to the corresponding fields in its port records.
- **Map ports:** the built map and its core take `mem_map_inputs` and return
  `mem_map_outputs`. Each record has one field per device with signals in that
  direction. A hardware map requires at least one device with design inputs and
  one with design outputs. Firmware headers only require valid windows.

The fixed bus follows the CPU-side pattern in VexRiscv's dBus adapters,
LiteX CPU wrappers and Rocket Chip's TileLink nodes. Rocket's regmap,
SpinalHDL's BusSlaveFactory and RegIf, and PeakRDL-regblock keep register banks
separate from the bus interface. The port structs follow PeakRDL's
hardware interface structs. LiteX also keeps
its exported software beside the gateware.

### Struct layout shared with C

Pypeline's struct-to-bytes layout is packed. The plain `ilp32` C layout equals it exactly
when all of the following hold:

- Each leaf takes 1, 2, 4 or 8 bytes in Pypeline. A `uint4_t` takes 1 byte and is a
  `uint8_t` in C; a `uint24_t` does not qualify.
- Each leaf's offset is a multiple of its size.
- Each struct's size, nested structs included, is a multiple of its largest leaf.
- A mapped struct's size is a multiple of 4.

`mm.add` checks these rules. On a violation it names the field and suggests an explicit
padding field. The header then needs no packing, so GCC accesses each field at its full
width.

### C header

`MemoryMap.c_header()` in `cpu/mem_map.py` writes `mem_map.h`. Its typedefs and
layout checks come from `c_typedefs` and `check_c_layout`, next to `generate()` in
`src/pypeline_host.py`, which walk the same leaves. The header contains:

- typedefs that use `stdint.h` types;
- the window and device base addresses;
- the integer constants devices register with `MemoryMap.add_constant`;
- `volatile` struct pointers;
- `_Static_assert`s on `sizeof` and on every `offsetof`;
- for the handshake registers, the legacy polling helpers with their names and
  arguments: `mm_handshake_write(hs_name, in_ptr)`, `mm_handshake_read(out_ptr,
  hs_name)` and `mm_handshake_try_read(success_ptr, out_ptr, hs_name)` from
  `include/risc-v/mem_map.h`, and `try_write_handshake()` and `try_read_handshake()`
  from the pico-ice firmware's `mem_map.h`, plus `mm_handshake_try_write(success_ptr,
  hs_name, in_ptr)` to complete the macro set. They wait on (or test) `<name>_valid`,
  move the data and flip the flag. The data is written before the flag is set and read
  before it is cleared, and `volatile` keeps those accesses in order.

The firmware helper takes the map builder (`mem_map=mm`), generates the
header during import and compiles against it. The project export includes
the header alongside its source files and ELF under `software/firmware/`.

### Demos and native simulation

- Blinky polls the clock device's cycle count, waits `BLINK_CYCLES` cycles (a C
  definition) and toggles the LED control register. The same ELF loops on the board.
  A native-only checker finishes after observing four LED transitions.
- The gpio device's status registers hold the buttons and switches, and its control
  registers the LEDs. The clock device's status register holds the cycle counter.
- A combinational compute block between control registers (the operands) and status
  registers (the result). This shows the first accelerator pattern: the firmware writes
  operands, and the next instruction reads the result.
- A loopback through a `make_stream_fifo`: a `handshake_mm_write` register feeds the
  FIFO's write side, and its read side feeds a `handshake_mm_read` register. The
  firmware writes values and reads them back through the polling helpers.

The shared example uses a 32-bit population count with the operand in the
`compute` device's control registers and the result in its status registers.
With a variable operand and registers on both sides, the standalone block's
critical path is 5.017 ns (199.335 MHz) in a `--comb` build using the sky130
`device_models` HVL TT 25 °C, 3.30 V, v4 model.

The native timing comparison uses serial command wall times on an Intel Core
i5-750 with Python 3.8.10 and RISC-V GCC 12.1. Each command uses
`--sim --comb --run all` and a fresh output directory. The baseline is
`990ce05a`. The two M3 arrangements include the full device map and use the
same pre-demo firmware. Each row executes the same number of cycles in all
three runs.

| Firmware | Traps | Cycles | Baseline (s) | One MAIN (s) | Separate compute and FIFO MAINs (s) |
|---|---|---:|---:|---:|---:|
| `rv32ui/ld_st` | Off | 928 | 107.90 | 234.47 | 232.82 |
| Checksum | Off | 688 | 82.17 | 174.06 | 172.54 |
| `rv32ui/ld_st` | On | 1,005 | 117.92 | 257.62 | 254.33 |
| Checksum | On | 726 | 86.75 | 192.89 | 194.06 |

The shared example uses separate compute and FIFO MAINs. That arrangement
has the lower total time across the four samples, and the ISA runs take
about 2.16 times the baseline time.

The native demos take 159 cycles for blinky with `BLINK_CYCLES=32`, 324 for
compute, and 139 for loopback. The 1,005-cycle trap-enabled `ld_st` run sets
the default `MAX_CYCLES` to four times that count, or 4,020.

### Synthesis and fit

The `--comb` synthesis wrapper registers the standalone `mem_map_synth_top`
inputs and outputs. The sky130 HVL TT 25 °C, 3.30 V, v4 model reports
31.881 ns and 2,365 cells, including 397 sequential cells. The
`example_riscv_top` registration uses the trap-free checksum with 1,024 bytes
of IMEM and 2,048 bytes of DMEM. The same model reports 1,129.277 ns and
88,713 cells, including 17,861 sequential cells.

The device-active comparison uses the same GCC 12.1 loopback ELF at M2
baseline `990ce05a` and in M3. Each build disables traps and uses 512 bytes
of IMEM and 16 bytes of DMEM. The M2 hardware exposes the simulation mailbox
in its MMIO region. The loopback's FIFO accesses exercise the registers in
M3. The pico-ice figures are routed with Yosys 0.48+51 and nextpnr-ice40
0.7-142, using seed 1 and unconstrained pins. The Arty figures are synthesis
estimates from Vivado 2019.2.

| Tool and part | M2 with loopback ELF | M3 with loopback ELF |
|---|---|---|
| `device_models`, sky130 HVL | 158.192 ns, 16,923 cells, 1,218 sequential | 124.180 ns, 18,057 cells, 1,605 sequential |
| `open_tools`, pico-ice UP5K SG48 | 11.04 MHz, 3,115 of 5,280 logic cells | 9.44 MHz, 4,194 of 5,280 logic cells |
| `vivado`, Arty A7-35T `xc7a35ticsg324-1l` | 53.97 MHz, 1,687 slice LUTs, 66 registers | 47.52 MHz, 2,189 slice LUTs, 325 registers |

The fit registrations use the trap-free `rv32ui/lui` program with 256 bytes
of IMEM and 16 bytes of DMEM. Pico-ice routes at 12.17 MHz with 1,575 logic
cells. Arty synthesis reports 56.68 MHz with 1,025 slice LUTs and 70
registers. The README's default checksum builds enable traps and use 1,024
bytes of IMEM and 2,048 bytes of DMEM. They report 816.235 ns and 90,988
cells, including 18,019 sequential cells, on sky130, and 44.66 MHz with
3,146 slice LUTs and 451 registers on Arty. For historical results with LUI
and the checksum program, see [M2's fit measurements](#m2-machine-mode-traps-and-csrs).

The memory map is an ordinary hardware function that connects each device's
records by string subscripts. The standalone `mem_map_synth_top` comparison uses
the sky130 HVL TT 25 °C, 3.30 V, v4 device model, on `787c89bc` (hardware
closures) and on the function. Both synthesize to 2,832 cells, including 493
sequential cells, and report 37.617 ns. The critical path ends in the receive
handshake's register bank in both builds. Mapped area is 51,733.3 µm² for the
baseline and 51,735.2 µm² for the function.

For native simulation, `rv32ui/ld_st` takes 316.79 s wall time on `787c89bc` and
298.96 s with the hardware-function map. Each build runs alone once from a fresh
output directory, with Python 3.14 on a Core i5-750, and reaches TOHOST after
1,005 cycles.

### M3 exit criteria

- **Field coverage:** firmware writes and reads every field of a test set of structs with
  byte, halfword and word accesses. The set covers 8-, 16-, 32- and 64-bit fields, an array
  and a nested struct. Native simulation checks the hardware values against Python's.
- **Header unit test:** the header's offsets match Pypeline's leaf offsets, and `mm.add`
  rejects a misaligned struct with an error that names the field.
- **Handshake registers:** in the loopback demo, the firmware writes as many values as
  the two registers and the FIFO's `capacity_beats` hold, checks that one more
  `mm_handshake_try_write` fails, then reads every value back in order and checks that
  `mm_handshake_try_read` then fails. It passes in native simulation and GHDL, and
  `native_vs_vhdl_sim` compares it cycle by cycle.
- **Blinky:** the blinky firmware drives the LED register in simulation.
- **Docs:** a guide section, and [One walk, four consumers](pypeline_DESIGN.md#one-walk-four-consumers)
  updated for the fourth consumer of the leaf walk.

On the M3 tree based on `990ce05a`, `run_all.py --category native_sim -k riscv` passes
all 99 of its tests and `--category native_vs_vhdl_sim -k riscv` all 100.

## M4: Console and UART

**Before it starts:** nothing. The console's two `make_stream_fifo` instances keep
independent native-simulation state in one `@MAIN`
([#382](https://github.com/JulianKemmerer/PipelineC/issues/382)), and its native line
buffer is a character array that keeps its declared length.

- **UART MAC:** [`uart_mac.py`](../include/pypeline/uart/uart_mac.py) ports TX and
  RX from `include/uart/uart_mac.h` to byte streams. The divisor comes from the
  clock rate and baud. The loopback verifies divisors 2 and 5 in both simulators.
  At the 100 MHz and 115200 baud divisor (868), the `--comb` synthesis fixture
  reports a 5.230 ns critical path (191.201 MHz), 456 cells and 75 sequential cells
  with the sky130 `device_models` HVL TT 25 °C, 3.30 V, v4 model.
- **Console device:** the pico-ice firmware's two handshake registers, `uart_tx` and
  `uart_rx`, both of `uint8_t`. `uart_tx` is a `handshake_mm_write` register that
  feeds the TX FIFO's write side, and `uart_rx` is a `handshake_mm_read` register fed
  by the RX FIFO's read side. A load has no side effect: the firmware clears
  `uart_rx_valid` after taking the byte. A single-cycle core drives an address every
  cycle, so a pop-on-read register would need `rd_byte_ens`, and this design avoids
  that. The four stream halves connect the map to a separate console MAIN in
  the shared top, including when ISA firmware leaves the console idle.
- **Simulation console:** a native `@sim_output` callback collects bytes in a
  `char_t[N]` line buffer as the TX FIFO accepts them. It prints at a newline or
  before appending past capacity, and skips carriage returns. Only native simulation
  prints the text. A line buffer that GHDL could print from would be hardware in the
  design, and synthesis results would count it; a synthesizable testbench around the
  shared top would avoid that but is more than the console needs. Both simulators
  check the serial bytes through the pin-level fixtures.
- **Firmware library:** `putchar`, `puts`, `getchar`, and decimal and hex number output,
  without `printf`. `putchar` and `getchar` call the pico-ice firmware's
  `try_write_uart` and `try_read_uart`, which use the polling helpers. The console
  registers its C source through `MemoryMap.add_c_sources`. The firmware helper
  builds device sources into `libdevices.a` and the linker loads referenced
  members. The top lists its own sources.
- **Stimulus:** A ROM-fed UART transmitter drives the console RX pin in the echo
  fixture. Both simulators run that stimulus and a second UART checks TX output.
  The hello fixture lets the mailbox halt the CPU and waits for the TX FIFO to
  drain through the pin before ending the test.
- **Firmware demos:** [`hello.c`](../examples/pypeline/riscv/console/software/hello.c) prints the
  banner and number line, then exits. [`echo.c`](../examples/pypeline/riscv/console/software/echo.c)
  prints the same banner and swaps the case of received ASCII letters.

The idle-console timing comparison uses Python 3.8.10 and RISC-V GCC 12.1 on an
Intel Core i5-750, with fresh output directories and tracing off. Each pair
uses serial A/B/B/A runs of the same native command. A is `3556d10e`, and B is
the M4 tree based on `fc2fd4d5` with the native console callback. Both runs in
each group execute the same number of cycles.

| Firmware | Traps | Cycles | M3 median (s) | M4 median (s) | Change |
|---|---|---:|---:|---:|---:|
| `rv32ui/ld_st` | Off | 928 | 222.12 | 228.16 | +2.7% |
| Checksum | Off | 688 | 166.77 | 173.10 | +3.8% |
| `rv32ui/ld_st` | On | 1,005 | 245.85 | 250.85 | +2.0% |
| Checksum | On | 726 | 179.51 | 184.17 | +2.6% |

The firmware build compiles one additional translation unit, `console.c`,
with an additional dependency scan and archive step. Even an ISA build
rebuilds when `console.c` changes. The sampled `ld_st`, checksum, blinky,
compute and loopback ELFs are byte-identical to the M3 builds.

The trap-free `rv32ui/lui` fit build uses 256 bytes of IMEM and 16 bytes of DMEM.
The pico-ice builds use Yosys 0.48+51 and nextpnr-ice40 0.7-142 with seed 1
and unconstrained pins. The Arty figures are synthesis estimates from Vivado
2019.2.

| Tool and part | [M3 fit build](#synthesis-and-fit) | M4 fit build |
|---|---|---|
| `open_tools`, pico-ice UP5K SG48 | 12.17 MHz, 1,575 of 5,280 logic cells | 11.77 MHz, 1,817 of 5,280 logic cells |
| `vivado`, Arty A7-35T `xc7a35ticsg324-1l` | 56.68 MHz, 1,025 slice LUTs, 70 registers | 55.21 MHz, 1,214 slice LUTs, 176 registers |

The shared top's trap-free checksum synthesis uses 1,024 bytes of IMEM and
2,048 bytes of DMEM. The sky130 `device_models` HVL TT 25 °C, 3.30 V, v4 model
reports 1,119.579 ns, 91,565 cells and 18,317 sequential cells.

The new native tests run one at a time on the same Python and GCC setup as
the idle measurements. The traced rows run the native commands with
`RISCV_TRACE=1`, as used by the GHDL comparisons.

| Native run | Cycles | Wall time (s) |
|---|---:|---:|
| UART loopback | 403 | 1.3 |
| Shared top hello | 944 | 323.5 |
| Hello pin fixture | 1,263 | 350.0 |
| Echo pin fixture | 698 | 240.8 |
| Hello pin fixture with CPU trace | 1,263 | 343.78 |
| Echo pin fixture with CPU trace | 698 | 239.31 |

The shared-top watchdog defaults to 4,020 cycles, four times the longest
passing shared-top run of 1,005 cycles in trap-enabled `rv32ui/ld_st`.

The registered hello and echo comparisons match the native and GHDL UART
bytes and CPU traces cycle by cycle. Both simulators reject a broken
`INT32_MIN` conversion, swapped TX FIFO bytes, and a dropped RX byte.
With the demos integrated, `run_all.py --category native_sim -k riscv`
and `run_all.py --category native_vs_vhdl_sim -k riscv` each pass all
102 tests. The two standalone UART loopback registrations also pass.

The device-active synthesis comparison loads one GCC 12.1 hello ELF into
`3556d10e` and M4. Both tops use traps off, 616 bytes of IMEM and 96 bytes of
DMEM. The image has 68 bytes of read-only data and a 16-byte stack frame.
The chosen DMEM size fits both and keeps the stack aligned to 16 bytes.
M4 uses the shared top's default UART divisor. The FPGA comparisons use
the same tool versions, parts and pin settings as the idle-console runs.

| Tool and part | M3 with hello ELF | M4 with hello ELF |
|---|---|---|
| `device_models`, sky130 HVL TT 25 °C, 3.30 V, v4 | 150.385 ns, 23,511 cells, 2,245 sequential | 150.177 ns, 26,512 cells, 2,701 sequential |
| `open_tools`, pico-ice UP5K SG48 | 6,885 of 5,280 logic cells (130%). Placement fails | 7,255 of 5,280 logic cells (137%). Placement fails |
| `vivado`, Arty A7-35T `xc7a35ticsg324-1l` | 46.04 MHz, 2,343 slice LUTs, 325 registers | 44.70 MHz, 2,704 slice LUTs, 525 registers |

The hello image exceeds pico-ice capacity in both builds. M5 runs smaller
images on pico-ice ([pico-ice tests](#pico-ice-tests)).

M4 meets all four exit criteria.

- "Hello from Pypeline CPU!" prints in native simulation and the UART transmits
  the expected bytes in native simulation and GHDL.
- The echo test passes with RX stimulus, and `native_vs_vhdl_sim` compares it
  cycle by cycle.
- The UART TX-to-RX loopback passes at small baud divisors in both simulators.
- The standalone UART meets its synthesis test.

## M5: Hardware bring-up

M5's board tops take every pin from the board modules in `include/pypeline/board/`.
The modules can choose pins under a module-level `if`, as
[M7](#m7-one-command-board-bitstreams)'s board modules will. Watch Vivado's log for `TIMING LOOPS!`
([#318](https://github.com/JulianKemmerer/PipelineC/issues/318): Vivado removes logic it
treats as a timing loop, cause unknown).

- **Only RISC-V tests:** every M5 test runs firmware on the single-cycle core. The board
  examples' own designs (blinky, the VGA test pattern) are not M5 tests.
- **Arty first:** the single-cycle core, with memories in LUT RAM. The bench's Arty is an
  A7-100T, with 1,188 Kbit of distributed RAM. Its board top goes in
  `examples/pypeline/arty/riscv/` and runs in the Vivado project
  `examples/arty/arty_100t.xpr`, whose `examples/arty/board.vhd` makes the clocks with
  Clocking Wizard IP.
- **pico-ice second, small images:** the same single-cycle core with traps off and the
  smallest IMEM and DMEM that hold each image. IMEM is a constant ROM that synthesis
  reduces to logic, so its zero words cost nothing. DMEM and the register file
  (31 × 32 bits) become flip-flops. The board top goes in
  `examples/pypeline/pico_ice/riscv/`, as `i2s_rx_eth_tx/` does, and builds with that
  example's Makefile and `top.sv`, at the PLL's lowest rate, 16 MHz
  ([Clocks, reset and pins](#clocks-reset-and-pins)). An image that does not fit gets its
  utilization recorded; a core whose memories read on a clock edge is an
  [M6](#m6-multi-cycle-core-at-the-boards-pin-clocks) candidate.
- **Shared code:** [`examples/pypeline/riscv/top.py`](../examples/pypeline/riscv/top.py)
  is the portable design entry point. It and both board tops import
  [`hardware/soc.py`](../examples/pypeline/riscv/hardware/soc.py), which assembles the
  memory map and devices and selects the firmware. The core's halt, PC and exit code
  reach the tops through `soc.cpu_status`. Each board top that uses the run report
  passes those fields and the board reset to it.
  Each board top adds `examples/pypeline/riscv` to `sys.path`. The `clock`, `gpio`,
  `compute`, `fifo_loopback` and `console` directories own their shared definitions,
  `hardware/` modules and any `software/` programs. The CPU-only programs live in the
  example's `software/`. Each top imports the device pin files for its own pins. The
  top declares the clock and its primary reset, which bare device MAINs inherit
  through their wires. M5 keeps the clock and the reset as the board examples have
  them, the reset coming from the PLL's lock: no new PLL, divider or wrapper, and no
  reset button. [M7](#m7-one-command-board-bitstreams) moves the board tops to the
  boards' pin clocks; PLLs written in Pypeline are a later phase of
  [bitstream planning](bitstream_planning.md#phases).
- **Board pins from the board library:** every pin a board top uses comes from a module
  in `include/pypeline/board/`, which the top imports or one of its device pin files
  does. The top declares only the clock inputs, below. The ports keep the
  names of the board's constraint file (Digilent's master `.xdc`, `ice40.pcf`), which
  M5's wrappers and constraint files connect by name. [M7](#m7-one-command-board-bitstreams)
  generates the constraints from pins the modules declare
  ([bitstream planning](bitstream_planning.md#where-pins-come-from)). M5 uses the existing
  `board.arty.part100t`, `board.arty.vga_pmod_ja_jb` and `board.pico_ice.rgb_led`, and
  adds the modules that are missing, in the same style:
  - Arty: the green LEDs (`led`), RGB LED 0 (`led0_r`, `led0_g`, `led0_b`), the
    switches (`sw`) and the buttons (`btn`). The switches and buttons are asynchronous
    inputs, synchronized through two registers in their module. The USB-UART bridge
    connects through `board.arty.usb_uart` on `uart_rxd_out` and `uart_txd_in`;
  - pico-ice: the UART on `ICE_25` (TX) and `ICE_27` (RX).

  The clock inputs stay the wrappers' names, as in the board examples: `clk_25p0` and
  `pll_locked` from `board.vhd`, `pll_clk` and `pll_locked` from `top.sv`.

  `board.arty.vga_pmod_ja_jb` names its ports `ja_0` to `jb_5`, where the `.xdc` has
  `ja[0]` to `jb[5]`. `board.vhd`'s port map bridges the two in M5; in M7 the generated
  constraints place the module's own ports, so no names need to match.
- **Final VHDL, then by hand:** the `pypelinec` command builds the firmware and writes
  the final VHDL. The vendor flow and programming then run as in the board examples
  ([Building and programming](#building-and-programming)). Rebuild the bitstream after
  every firmware edit, because the firmware is in the IMEM and DMEM contents.
  [M7](#m7-one-command-board-bitstreams) runs the vendor flow from the build, with no
  wrapper ([bitstream planning](bitstream_planning.md)).
- **Simulation:** the bench checks need no simulation. The M5 session runs each
  checklist program's board top once in native simulation and records its
  [run report](#run-report) in the README, which the board's report must equal. Each new
  block (the run report, the VGA digits, the new firmware, the board tops' pin wiring)
  has that native run before its first bitstream. M1 to M4 simulated the core and the
  devices, not these, and a bitstream build is a slow way to find a bug.

### The bench

M5 tests on the two boards as they are wired for StreamSoC, without rewiring them:

| Board | Programmed through | Results come back through | Connected, unused by M5 |
|---|---|---|---|
| Arty A7-100T | JTAG over the board's USB cable, from Vivado's Hardware Manager (volatile) | The four green LEDs, RGB LED 0, and a monitor on the 12-bit VGA PMOD in JA and JB. The board's USB-UART does not work, so no Arty test uses a serial port, although the top connects the console to it | The camera PMOD in JC and JD; the Ethernet port, cabled to the pico-ice |
| pico-ice | USB DFU (`make prog_pico`). A CPU bitstream replaces the audio design, which is programmed again after the tests | The RGB LED, and the USB serial port: the RP2040 bridges it to the iCE40 UART pins `ICE_25` (TX) and `ICE_27` (RX), which the C examples use at 115200 baud (`include/board/pico_ice.h`) | The I2S PMOD on PMOD1 and the LAN8720 RMII board on PMOD0 |

The board tops leave the unused devices' pins undriven.

### Building and programming

`-D PROGRAM=<path>` or `-D ISA_TEST=...` selects the program, as for the simulation top. The
board READMEs give the command for each test. The Arty top always builds the
[run report](#run-report). The pico-ice top builds it for ISA tests only, and
`-D RUN_REPORT=0` or `1` overrides that.

**Arty.** From the repository root:

```
./src/pypelinec examples/pypeline/arty/riscv/riscv_top.py --comb --no_synth --out_dir <dir> -D PROGRAM=gpio/software/blinky.c
```

The top imports `board.arty.part100t`, so the build writes `<dir>/read_vhdl.tcl`. Then, in
`examples/arty/arty_100t.xpr`:

1. Once: replace `top_inst`'s port map in `examples/arty/board.vhd` with the one the
   README gives. Its formals, the generated `top`'s ports, carry the `board` entity's
   pin names, apart from the clock inputs:

   ```vhdl
   top_inst : entity work.top port map (
     clk_25p0 => clk_25,
     pll_locked(0) => clks_ready,
     std_logic_vector(led) => led,
     sw => unsigned(sw),
     btn => unsigned(btn),
     uart_rxd_out(0) => uart_rxd_out,
     uart_txd_in(0) => uart_txd_in,
     led0_r(0) => led0_r,
     led0_g(0) => led0_g,
     led0_b(0) => led0_b,
     ja_0(0) => ja(0),  -- through ja_7, then jb_0 to jb_5: the VGA PMOD
     ...
   );
   ```

   Also uncomment the `led0_b`, `led0_g` and `led0_r` lines of
   `examples/arty/Arty-A7-100-Master.xdc`: Vivado stops at the bitstream on
   unconstrained outputs.

2. Per program: remove the previous program's generated VHDL from the project
   (`remove_files`), then `source <dir>/read_vhdl.tcl`.
3. Per program: generate the bitstream and program the board from the Hardware Manager.

**pico-ice.** From `examples/pypeline/pico_ice/`:

```
make clean all PYPELINE_TOP_FILE=riscv/riscv_top.py PLL_CLK_MHZ=16.0 NEXTPNR_ARGS="--freq 16 --timing-allow-fail" PYPELINEC_ARGS="-D PROGRAM=gpio/software/blinky.c -D WITH_TRAPS=0 -D IMEM_SIZE=128 -D DMEM_SIZE=4"
make prog_pico
```

`top.sv`, `ice40.pcf` and the PLL step are the example's own. M5 adds one Makefile
variable, `PYPELINEC_ARGS`, appended to the `pypelinec` command. It carries the
program, `WITH_TRAPS=0` and the image sizes ([pico-ice tests](#pico-ice-tests)).
The top derives the UART divisor for 115,200 baud from `PLL_CLK_MHZ`.
`--timing-allow-fail` lets `nextpnr` write a bitstream although its estimate for the
core is below 16 MHz
([Clocks, reset and pins](#clocks-reset-and-pins)). After the tests, the audio design is
rebuilt and programmed with the command in the pico-ice README.

### Clocks, reset and pins

- **Arty clock and reset:** 25 MHz, the `clk_25` output of `board.vhd`'s Clocking
  Wizard (`clks_sys_clk_100`). The VGA pixel clock needs the same rate, so the CPU, its
  devices and the screen share one clock. The wizard's lock, `clks_ready`, comes in as
  `pll_locked` and becomes the reset through two registers, as `lock_sync` does in
  `examples/pypeline/arty/top.py`. No button resets the CPU.
  - **Timing:** M4's Vivado estimates for the core, on the A7-35T's `-1L` part, are
    55.21 MHz (fit build) and 44.70 MHz (hello ELF). The board top's own synthesis test,
    `riscv_board_arty` (the checksum demo with traps, the run report and its VGA
    digits), estimates 44.82 MHz on the A7-100T, `xc7a100tcsg324-1`, in 3,294 LUTs (336
    of them distributed RAM), 789 registers and no block RAM or DSPs, with no
    `TIMING LOOPS!` message (Vivado 2019.2 out-of-context synthesis, working tree based
    on `953a493a`). The `787c89bc` baseline and the hardware-function map reproduce those
    figures. The same test estimates 44.82 MHz with 3,306 LUTs (336 distributed RAM),
    796 registers, no block RAM or DSPs and no timing-loop diagnostic on the working
    tree based on `2efc69b4`, and 44.82 MHz with 3,321 LUTs (336 distributed RAM) and
    796 registers on the working tree based on `178b383d`. With the USB-UART pins
    connected, `riscv_board_arty` estimates 44.815 MHz in 3,385 slice LUTs (344
    distributed RAM) and 847 registers, with zero block RAM and DSPs (Vivado 2019.2
    out-of-context synthesis on the A7-100T, `xc7a100tcsg324-1`, working tree based on
    `388669a9`).
- **pico-ice clock and reset:** the example's PLL in `top.sv` at its lowest output,
  `PLL_CLK_MHZ=16.0`: `icepll -i 12 -o 12` stops with "PLL output frequency 12.000 MHz
  is outside range 16 MHz - 275 MHz", and for 16 MHz it achieves 15.938 MHz. The reset
  is the PLL's lock, `pll_locked`, through two registers, as `lock_sync` does in the
  example's `top.py`. No button resets the CPU.
  - **Timing:** `nextpnr` estimates the core below 16 MHz on the UP5K: 11.77 MHz in the
    [M4 fit build](#m4-console-and-uart), 9.63 MHz with the shared-top UART echo
    below, and 9.69 to 10.36 MHz for M5's pin-constrained builds
    ([pico-ice tests](#pico-ice-tests)). The `riscv_board_pico_ice` test routes
    `rv32ui/lui` with the run report at 10.56 MHz in 2,384 logic cells and one
    block RAM on the UP5K SG48 (unconstrained pins, seed 1, Yosys 0.48+51,
    nextpnr-ice40 0.7-142, working tree based on `388669a9`). The build passes
    `--timing-allow-fail`. On the bench the chip runs blink, echo and `rv32ui/lui`
    correctly at 15.938 MHz, faster than the estimate. A clock too fast for the core shows as a hang, garbled
    serial text or a report that differs from simulation. Then a slower clock is the
    next step: the RP2040's 12 MHz on `ICE_35` without the PLL, or that clock halved.
  - **UART:** `uart_clks_per_bit(16.0)` truncates to a divisor of 138, which at
    15.938 MHz is 115,489 baud, 0.25% fast.
- **Arty pins,** named after the `board` entity's ports:
  - `led`, the green LEDs, from M3's `gpio` control register;
  - `sw` and `btn` into its status registers;
  - `led0_r`, `led0_g`, `led0_b` and the VGA PMOD from the [run report](#run-report).
    The VGA pins are `ja_0` to `ja_7` and `jb_0` to `jb_5`, from
    `board.arty.vga_pmod_ja_jb`, as in the Arty example;
  - `clk_25p0` and `pll_locked` from the Clocking Wizard;
  - `uart_rxd_out` (FPGA TX) and `uart_txd_in` (FPGA RX) for the console on USB-UART.
- **pico-ice pins,** named after `ice40.pcf`'s:
  - the RGB LED, `ICE_39` to `ICE_41` (active low), from the `gpio` control register,
    or from the [run report](#run-report) when enabled;
  - the console's UART on `ICE_25` (TX) and `ICE_27` (RX). In report builds the run
    report takes the TX pin after a halt;
  - `pll_clk` and `pll_locked` from the PLL in `top.sv`.

  The `gpio` status inputs read zero.

### Run report

Both board tops can call the shared [run report](../include/pypeline/cpu/run_report.py)
to bring results back. A program is then checked the same way in simulation and on both
boards. From the reset release, the report holds:

- the halt flag and the tohost exit code;
- the cycle count: the cycles that execute an instruction, the halt cycle (the store
  to tohost) included;
- a 32-bit signature of the control flow: a multiple-input signature register (MISR,
  the LFSR signature of built-in self-test) that starts at 0 and folds in the PC of each
  of those cycles, with the CRC-32 polynomial in Galois form:
  `sig = ((sig << 1) ^ (0x04C11DB7 if sig[31] else 0)) ^ pc`;
- the PC of the halt cycle.

The report keeps these values from the first halt until reset.

A single-cycle core is deterministic from reset. Suppose a board's report equals the
report its native simulation prints at the halt. Then the board ran the same branches
in the same number of cycles, up to a 2<sup>-32</sup> chance of signature aliasing.
"The same firmware runs in simulation and on the board" becomes a comparison, not a
pass/fail light.

The report reads the active-high reset, the core's `halt` and `pc` outputs and the
mailbox's exit code, so the core does not change. It is a debug block of the board tops: the core's fit and
synthesis tests leave it out
([Measure the design, not its testbench](../AGENTS.md#writing-pypeline-designs-and-libraries)).

- **Arty:** RGB LED 0 is blue while the CPU runs, green after a pass (exit code 1) and
  red after any other halt. The monitor shows the PC, the cycle count, the exit code and
  the signature as eight hex digits each. The digits come from a 16-glyph font ROM with
  no frame buffer, on a background in the LED's colors. A program that hangs shows the
  PCs of its loop.
- **pico-ice:** ISA test builds enable the report by default. Blink and echo use GPIO
  and the console by default. With the report enabled the RGB LED shows its colors in
  place of `gpio`'s LED bits, which the ISA programs don't use. After the halt, the report
  sends one text line with the same four values on the UART TX pin, which the console
  no longer uses, and repeats it about once a second, because a terminal is usually
  opened after `make prog_pico`.
- **Simulation:** the board top's native simulation prints the same line with
  `sim_print`, in the halt cycle. The tohost device calls
  [`sim_finish`](pypeline_guide.md#sim_assert--sim_finish--simulation-control) and
  the board top's report logic runs in the same cycle before simulation ends.

### Arty tests

Each program is its own bitstream, because the firmware is in the IMEM and DMEM
contents. Traps stay on, the example top's default.

| Test | Firmware | Exercises | Passes when |
|---|---|---|---|
| Blinky | `PROGRAM=gpio/software/blinky.c` | Clock, reset, fetch, MMIO control writes, the cycle counter | The green LEDs toggle every 0.2 s (`BLINK_CYCLES`, 5,000,000 cycles at 25 MHz) |
| Programs with an exit code | The checksum (default), `loopback` and `traps` demos and `rv32ui/ld_st`, one per part of the hardware: the others pass in simulation and repeat what these cover (`compute`'s status read is blinky's and the switches', JALR is every C return, and `rv32mi/ma_addr` and `rv32mi/illegal` take the trap unit `traps` takes) | The datapath, libgcc division, `.data`, `.rodata` and `.bss`, handshake FIFOs, the trap unit, and byte and halfword loads and stores in every byte lane | The report shows exit code 1, and the cycle count and signature of the board top's native simulation |
| Switches and buttons | `PROGRAM=gpio/software/switches.c`: the green LEDs show the switches XOR the buttons | M3's status registers | Each switch and button flips its LED |

### pico-ice tests

M4's hello build, with 616 bytes of IMEM and 96 of DMEM, needs 137% of the pico-ice's
logic cells ([M4](#m4-console-and-uart)). The pico-ice tests use smaller images.

| Test | Firmware | Passes when |
|---|---|---|
| Blink | `PROGRAM=gpio/software/blinky.c`, in 128 bytes of IMEM and 4 of DMEM | The RGB LED blinks white, toggling every 0.31 s (5,000,000 cycles at 15.938 MHz) |
| UART echo | `PROGRAM=console/software/echo_loop.c`: `echo.c`'s loop without its banner, so the image has no read-only data; 256 bytes of IMEM and 16 of DMEM, which holds its stack frame | `examples/pypeline/pico_ice/riscv/echo_check.py` sends a line over the USB serial port and reads it back with the letter case swapped. Typing in a terminal checks the same by hand |
| Run report | The ISA programs whose builds place, starting with `rv32ui/lui`, the fit tests' program, in the fit tests' 256 and 16 bytes | The RGB LED is green, and the report line on the serial port shows exit code 1, and the cycle count and signature of its native simulation |

**Firmware size.** The console library is one object, so the echo loop through its
`getchar` and `putchar` would link all of `console.c`: 564 bytes of code and 40 of
read-only data (`print_dec`'s powers table), which overflows a 256-byte IMEM. M5
compiles every program with `-ffunction-sections -fdata-sections`, and links the C
programs, which the bootstrap starts, with `-Wl,--gc-sections`
([Firmware build and RAM contents](#firmware-build-and-ram-contents)). The ISA programs
link whole: `--gc-sections` drops data their code never names, such as 16 bytes of
`rv32mi/csr`'s `.data`. Their 92 ELFs, 40 without traps and 52 with, are byte-identical
to those built before the flags. `riscv32-unknown-elf-size` (GCC 12.1.0) gives these
sizes in bytes, before the flags where they differ:

| Program | text | data | bss |
|---|---|---|---|
| `blinky` | 128 | 0 | 0 |
| `switches` | 92 | 0 | 0 |
| `echo_loop` | 176 | 0 | 0 |
| `echo` | 293 (644) | 0 | 0 |
| `hello` | 564 (684) | 0 | 0 |
| `checksum` | 548 (556) | 4 | 4 |
| `compute` | 180 | 0 | 0 |
| `loopback` | 248 | 0 | 0 |
| `traps` | 192 | 0 | 8 |
| `rv32ui/lui` | 152 | 0 | 0 |

`text` includes the read-only data. A loop that polls the `uart_rx` and `uart_tx`
handshake registers directly needs no library: 148 bytes of code and no data.

**Echo fit.** That register-polling loop builds as the shared top with
`-D WITH_TRAPS=0 -D IMEM_SIZE=256 -D DMEM_SIZE=16 -D UART_CLKS_PER_BIT=104`. It places
in 3,961 of 5,280 logic cells (75%) and 2 of 30 block RAMs, at 9.63 MHz. The run used
`open_tools` on the UP5K SG48 at commit `6d86de7b`, with Yosys 0.48+51, nextpnr-ice40
0.7-142, seed 1 and unconstrained pins, as in M4. The `lui` fit build uses 1,817
cells. Where the extra cells go is not analyzed yet; one difference is that the echo's
code writes ten registers. The measured echo build carries no run report.

**Fits.** Each pico-ice program, built with the commands of
[Building and programming](#building-and-programming) to `gateware.bin`, places on the
UP5K. None meets 16 MHz in `nextpnr`'s estimate, but all three run correctly on the bench's chip at 15.938 MHz.
The builds use Yosys 0.48+51 and nextpnr-ice40 0.7-142 from the OSS CAD Suite, seed 0,
the pins of `ice40.pcf` and the PLL at 15.938 MHz. The
current figures are as follows (working tree
based on `2efc69b4`).

| Program | Logic cells | Block RAMs | Estimate |
|---|---|---|---|
| Blink | 3,969 of 5,280 (75%) | 2 of 30 | 9.80 MHz |
| UART echo | 4,156 of 5,280 (79%) | 2 of 30 | 9.69 MHz |
| Run report, `rv32ui/lui` | 2,287 of 5,280 (43%) | 1 of 30 | 10.36 MHz |

The original fits below use the same tool, placement and pin settings. The blink
and UART echo builds use the working tree based on `953a493a`. The run report build
uses the working tree based on `13ecc13c`.

| Program | Logic cells | Block RAMs | Estimate |
|---|---|---|---|
| Blink | 3,907 of 5,280 (74%) | 2 of 30 | 9.95 MHz |
| UART echo | 4,153 (79%) | 2 | 9.67 MHz |
| Run report, `rv32ui/lui` | 2,315 (44%) | 1 | 11.01 MHz |

With the standalone report MAIN on the working tree based on `953a493a`,
the pin-constrained `lui` build used 2,354 cells at 10.88 MHz.

The registered `riscv_board_pico_ice` test places the same `lui` build with
unconstrained pins and seed 1. With the report called by the board top
(working tree based on `13ecc13c`, same Yosys and nextpnr versions), it places in
2,387 cells at 10.67 MHz. The standalone report MAIN build on `953a493a` used
2,334 cells at 10.37 MHz. Both netlists use 667 flip-flops and one block RAM
after Yosys optimization. The networks entering ABC have the same input and
output counts and differ by one AND gate. The mapped netlist grows from 1,787
to 1,839 LUTs.

With the same toolchain and unconstrained-pin registration, the
`787c89bc` baseline reproduces 2,387 cells at 10.67 MHz. The hardware-function
map places in 2,378 cells at 10.56 MHz. Both netlists have 667 flip-flops (19
`SB_DFF`, 329 `SB_DFFE`, 95 `SB_DFFESR` and 224 `SB_DFFSR`) and one block
RAM. The networks entering ABC have 2,054 inputs and 2,928 outputs, with
19,566 AND gates in the baseline and 19,570 in the hardware-function map.
Mapped LUTs fall from 1,839 to 1,813. The same unconstrained `rv32ui/lui`
registration uses one block RAM and places in 2,362 cells at 10.48 MHz on
the working tree based on `2efc69b4`, and in 2,412 cells at 10.88 MHz on the
working tree based on `178b383d`.

These cell counts move by several percent with changes that keep the logic. M4's
`riscv_fit_pico_ice` build gives 1,722 cells (12.27 MHz) before M5 moved the shared
code into `soc.py` and 1,841 (11.40 MHz) after, with the same firmware ELF. The two
netlists have the same flip-flops and reach ABC as 18,142 and 18,145 AND gates with the
same inputs and outputs; the 126 extra LUTs are ABC's mapping of the reordered netlist.
The drop from M4's 1,817 cells to 1,722 comes from the changes between M4's
`6d86de7b` and the working tree M5 started from, based on `953a493a`, which include
the core's move to `match` statements; it is not analyzed further.

### Later, on the same bench

These need more than M5 builds, and none needs rewiring:

- **Arty results over JTAG:** a `BSCANE2` primitive in `board.vhd` holds the run report
  in a user JTAG register. Vivado's low-level JTAG commands (`scan_ir_hw_jtag`,
  `scan_dr_hw_jtag`) read it through the programming cable. A script can then build,
  program and check every ISA program on the Arty unattended. It is a first step
  towards the deferred JTAG bridge.
- **A VGA text console on Arty:** the console's TX stream drawn as text, with a font ROM
  and a character RAM in block RAM, so `hello` prints on the monitor.
- **A console over the Ethernet cable:** the pico-ice forwards frames from the Arty to
  its USB serial port. The Arty side needs the Ethernet MAC IP that the plan
  [defers](#deferred), and the pico-ice needs an RMII receiver.

A 3.3 V USB-UART adapter on two free pins of the Arty's shield header would restore the
Arty console with one small rewiring step: a board module for those pins, and a console
pin file using it in place of `console_arty_pins.py`. The tests above do not assume one.

### M5 exit criteria

- On Arty, blinky blinks, and the switches and buttons reach the LEDs. Each program with an exit code shows exit code 1, with the cycle count and
  signature of its native simulation.
- On pico-ice, blink blinks, the echo answers the host check, and `rv32ui/lui`'s report
  line matches its native simulation. A program that does not place has its
  utilization, and what would make it fit, recorded here.
- Each RISC-V board top has a registered synthesis test: Vivado on the A7-100T part
  `xc7a100tcsg324-1`, which has a committed cache, for Arty, and open tools for
  pico-ice.
- The READMEs of `examples/pypeline/arty/riscv/` and `examples/pypeline/pico_ice/riscv/`
  give the steps of [Building and programming](#building-and-programming), the whole
  `board.vhd` port map, the hardware checklist, and the report each checklist program
  shows.

## Part 2: Multi-cycle cores

M0 to M5 build a single-cycle core. Its critical path, fetch through decode, execute,
memory and write-back in one clock, sets its rate below each bench board's oscillator,
the clock that arrives on a pin:

| Board | Pin clock | Single-cycle board top's estimate |
|---|---|---|
| Arty A7-100T | 100 MHz, `CLK100MHZ` on E3 (`board.arty.clocks`) | 44.82 MHz, Vivado ([Clocks, reset and pins](#clocks-reset-and-pins)) |
| pico-ice | 12 MHz from the RP2040, `ICE_35` | 10.56 MHz, nextpnr-ice40 ([Clocks, reset and pins](#clocks-reset-and-pins)) |

So M5's board tops take a slower clock from a PLL in a hand-written wrapper, and the
pico-ice build writes its bitstream with `--timing-allow-fail`. A `--bit_gen` build
writes no bitstream when timing fails, and
[bitstream planning](bitstream_planning.md#phases) starts with designs that run on a pin
clock, without a PLL. Part 2 therefore starts with a multi-cycle core that meets both pin
clocks ([M6](#m6-multi-cycle-core-at-the-boards-pin-clocks)), then builds the RISC-V board
tops as the first CPU users of one-command bitstreams
([M7](#m7-one-command-board-bitstreams)). Later Part 2 milestones are not planned yet.

## M6: Multi-cycle core at the boards' pin clocks

**Before it starts:** M5 is done.

**Goal:** a multi-cycle RV32I core whose timing estimate meets 100 MHz on the Arty
A7-100T (`xc7a100tcsg324-1`, Vivado) and 12 MHz on the pico-ice (UP5K, nextpnr-ice40),
running the same firmware, memory map and devices as the single-cycle core, with the ISA
tests passing in native simulation and GHDL.

The rest of M6 is to be planned. Known inputs:

- **Starting points:** the legacy FSM core (`include/risc-v/fsm_riscv_decl.h`), and the
  `valid` and `ready` signals of the legacy mem map module
  ([Layers](#layers)), which belong to the multi-cycle cores.
- **Memories that read on a clock edge** fit a multi-cycle core, and they are what the
  UP5K has: block RAM in place of M5's flip-flop and logic memories
  ([Gaps](#gaps-and-how-the-plan-handles-them)), which would also lift the pico-ice's
  image sizes.
- **The run report** counts the cycles that execute an instruction and folds their PC
  into its signature ([Run report](#run-report)). A multi-cycle core spends several
  cycles per instruction, so the report counts retired instructions or clock cycles;
  M6 chooses which.

## M7: One-command board bitstreams

**Before it starts:** M6 is done, and [bitstream planning](bitstream_planning.md#phases)'s
pin-clock phases for iCE40 and Vivado have landed: pins in board modules, generated
constraint files and `--bit_gen`. Those phases are tested on blink builds first. The Arty
builds through Vivado until OpenXC7 supports the A7-100T
([bitstream planning's open question 1](bitstream_planning.md#open-questions)).

What M7 adds for the CPU:

- **Board tops on the pin clocks:** each RISC-V board top imports the shared CPU
  module, the board's clock module and the pin modules of the devices it maps, and
  declares no pins itself. The Arty runs on `board.arty.clocks`' `clk100`, the pico-ice
  on 12 MHz from `ICE_35`, and there is no PLL wrapper. The pico-ice top derives the UART
  divisor from the clock rate, as it does from `PLL_CLK_MHZ` today.
- **Reset:** with no PLL lock, the reset comes from the source bitstream planning
  chooses for pin clocks ([open question 3](bitstream_planning.md#open-questions)).
- **VGA on Arty:** the run report's display needs a 25 MHz pixel rate, and M5 runs the
  CPU and the screen on one 25 MHz clock. On the 100 MHz pin clock the display either
  advances one pixel every fourth cycle or waits for the PLL phase; M7 chooses.
- **Devices to pins:** the CPU top names the devices it maps (LEDs, switches, buttons,
  the VGA PMOD, the UART), and the board's pin modules back them. M5's device pin files
  already do this for the example's devices (`gpio/hardware/gpio_arty_pins.py` and the
  like); the run report's pins are still wired in the board tops. The top then holds no
  pin names.
- **Firmware rebuilds:** an edit to the firmware reruns the one command, because the
  firmware is in the IMEM and DMEM contents. The up-to-date check already declares the
  firmware files.
- **Timing:** a build that fails timing writes no bitstream
  ([bitstream planning](bitstream_planning.md#command-line)); M6's core is what lets
  these builds pass. M5's manual flows keep their PLL clocks and the pico-ice's
  `--timing-allow-fail`.
- **Native simulation:** a board top on a pin clock has one clock, so it simulates
  natively as M5's board tops do.

M7 is done when:

- one `pypelinec` command per board turns the firmware of M5's hardware tests into a
  bitstream for Arty and for pico-ice, and the bench checks pass as in M5;
- no wrapper or constraint file for those boards is written by hand;
- each RISC-V board top has a registered synthesis test;
- the READMEs of `examples/pypeline/arty/riscv/` and `examples/pypeline/pico_ice/riscv/`
  give the one command beside M5's manual steps.

## Deferred

- Pipelined cores and multi-cycle devices with stalls. Multi-cycle cores, the legacy FSM
  core and memories that read on a clock edge among their candidates, start in
  [M6](#m6-multi-cycle-core-at-the-boards-pin-clocks).
- Interrupts, timers and counters (`mtime`, `mcycle`, Zicntr), and privilege modes
  below machine mode.
- Restoring `.data` on reset, writable IMEM (`fence.i`, a bootloader), and loading firmware
  at run time.
- AXI-Lite and the shared resource bus as windows on the native port. Per-writer port
  allocation (`INST_ARRAY`) and library-made wires, instances and FIFOs, scoped by what
  the bus needs.
- Packing multiple sub-byte register fields into one byte.
- Per-field access modes (write one to clear, read to clear), write pulses and pop-on-load handshakes.
- JSON or SVD register-map export, and sub-maps as windows.
- Multiple clock domains, and the vendor IP the StreamSoC port needs (DDR3, Ethernet).
- Whole-SoC verification at scale: `@sim_model`s of vendor IP, and Verilator or CXXRTL
  drivers.
- Other ISAs and switchable endianness, through an adapter from their native port.
- C generated from combinational Pypeline functions, so firmware and hardware share code.
- MicroPython. It needs much more memory and ideally RV32IMC; `uctypes` layouts could
  come from the same leaf walk.
- A UART or JTAG bridge, so host Python reads and writes registers by memory-map name.
- The table-driven decoder, extension plugins (M first), a custom-instruction plugin, the optimized decoder netlist and the single-cycle datapath review, in the [RISC-V guide's future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work). A manual trial of the optimized netlist on a radix-2 divider step (sky130, `abc -fast`) measured cells and delay falling from 1,249 and 10.7 ns to 754 and 5.8 ns, against 449 and 5.3 ns for hand-written flat VHDL; the 32-step divider met its goal in 77 pipeline stages against 81 without the netlist. `--coarse` under-measured the trial badly, so judge fine-grained gate netlists with the planned sweep.

## Open questions

There are no outstanding design questions for M1 to M5. M6 is to be planned. M7's board
questions are in [bitstream planning](bitstream_planning.md#open-questions).
