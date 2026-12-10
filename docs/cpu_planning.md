# Pypeline CPU Planning

This is the plan for the RISC-V CPU and SoC library written in Pypeline
([pypeline_guide.md](pypeline_guide.md)). Milestones M0 to M5 built a single-cycle RV32I
core and its SoC, and brought them up on two boards. How to use them is documented
elsewhere:

- the [RISC-V library guide](../include/pypeline/riscv/pypeline_riscv_guide.md) covers
  the core, traps and CSRs, the memory map, the C header, the console, the firmware
  build, the ISA tests and the library's future work;
- the [example SoC's README](../examples/pypeline/riscv/README.md) covers commands,
  programs, devices and how to add a device;
- the [Arty](../examples/pypeline/arty/riscv/README.md) and
  [pico-ice](../examples/pypeline/pico_ice/riscv/README.md) board tops' READMEs cover
  bench builds, the run report and the hardware checklists.

This plan holds what comes next, starting with multi-cycle cores, and what the
single-cycle work showed that bears on it. The wider StreamSoC port is surveyed in
[pypeline_stream_soc_gaps.md](pypeline_stream_soc_gaps.md), and one-command bitstreams
are planned in [bitstream_planning.md](bitstream_planning.md).

Keep the plan current. When a milestone lands:

- move what users need into the guide and READMEs;
- keep here only what later milestones use;
- remove its answered [open questions](#open-questions).

Delete this file when its milestones are done.

## Table of Contents

- [Principles](#principles)
- [The single-cycle system](#the-single-cycle-system)
- [What the single-cycle work showed](#what-the-single-cycle-work-showed)
  - [Simulation and test cost](#simulation-and-test-cost)
  - [Measuring the hardware](#measuring-the-hardware)
  - [Memories on iCE40](#memories-on-ice40)
  - [Known issues on the CPU's path](#known-issues-on-the-cpus-path)
  - [Single-cycle baselines](#single-cycle-baselines)
- [The bench](#the-bench)
- [Milestones](#milestones)
- [M6: Multi-cycle core at the boards' pin clocks](#m6-multi-cycle-core-at-the-boards-pin-clocks)
  - [StreamSoC's core](#streamsocs-core)
  - [Where the clock edges fall](#where-the-clock-edges-fall)
  - [Configurations](#configurations)
  - [Coding style](#coding-style)
  - [Handshakes](#handshakes)
  - [Memories](#memories)
  - [What it reuses](#what-it-reuses)
  - [Measuring and testing](#measuring-and-testing)
- [M7: One-command board bitstreams](#m7-one-command-board-bitstreams)
- [Deferred](#deferred)
- [Open questions](#open-questions)

## Principles

These held through M0 to M5 and carry forward:

- **Library first.**
  - Cores, decoders, the memory map and the firmware build are library code in
    `include/pypeline/`. RISC-V parts go in `riscv/`. Parts no ISA owns go in `cpu/`:
    the memory port, the map, the console and the run report.
  - A compiler change enters the plan only when a milestone needs it and no clean
    library workaround exists. It then goes through the
    [issues inventory](issues_inventory.md).
  - Library code has no `*_DESIGN.md`. Each user-visible feature gets a guide section
    when it lands.
- **Fix blocking bugs first.** A milestone lists the known bugs on its path under
  "Before it starts", and they are fixed before it begins.
- **One firmware binary everywhere.** The same ELF runs in native simulation, in GHDL
  and on each board. The simulation hooks (the tohost mailbox's `sim_print`,
  `sim_assert` and `sim_finish()`) sit behind an MMIO address that the hardware
  implements too.
- **One command per run.**
  - Every `pypelinec` run on a CPU top compiles the firmware while it imports the
    design. The firmware uses the same description as the hardware: the address
    layout, the trap option and the built memory map give the linker script,
    `-march` and `mem_map.h`. A run that imports the design twice compiles the firmware
    twice.
  - Firmware inputs are fixed at import: parameters, constants, types and the built
    map. They never include results of elaboration, pipelining or synthesis.
  - So a device whose result takes cycles gives the firmware a status bit to poll, not
    a cycle count. The same ELF then runs whatever latency a build picks.
- **Simulate before the bench.** Each new board top, and each new block in one, runs
  once in native simulation before its first bitstream. A bitstream build is a slow way
  to find a bug. Bench checks compare the board's run report with the one the board
  top's native simulation prints.
- **Standard tools.** The RISC-V GCC toolchain and the
  [pinned riscv-tests](../include/pypeline/riscv/riscv-tests/README.md). No custom
  assembler or ISA model.
- **Each milestone passes its own tests and updates its docs** before the next one
  starts. A later milestone can then be deferred without reworking an earlier one.

## The single-cycle system

M0 to M5 delivered these parts, which later cores reuse:

| Part | Code | Documented in |
|---|---|---|
| The single-cycle RV32I core, with one function per textbook stage. Its `decode`, `imm_gen`, `execute` and muxes hold no state | `riscv/single_cycle.py`, `riscv/rv32i.py` | [The datapath](../include/pypeline/riscv/pypeline_riscv_guide.md#the-datapath) |
| Optional machine-mode traps and CSRs, enough for the unmodified riscv-tests `p` environment. The trap unit takes the core's default register write, next PC and halt request through `Feedback` values | `riscv/traps.py` | [Traps and CSRs](../include/pypeline/riscv/pypeline_riscv_guide.md#traps-and-csrs) |
| The fixed memory port (`mem_map_req_t`, `mem_map_rsp_t`), the memory map with register banks and handshake registers, and `mem_map.h` | `cpu/mem_map_port.py`, `cpu/mem_map.py` | [Core and device port](../include/pypeline/riscv/pypeline_riscv_guide.md#core-and-device-port), [Memory map](../include/pypeline/riscv/pypeline_riscv_guide.md#memory-map), [C header](../include/pypeline/riscv/pypeline_riscv_guide.md#c-header) |
| The firmware build during import, exported as a Makefile project | `riscv/firmware.py` | [Building firmware](../include/pypeline/riscv/pypeline_riscv_guide.md#building-firmware) |
| rv32ui and the supported rv32mi tests, in native simulation and GHDL, with traces compared cycle by cycle | `riscv/isa_tests.py`, `riscv/test_env/` | [ISA tests and traces](../include/pypeline/riscv/pypeline_riscv_guide.md#isa-tests-and-traces), [RISC-V CPU coverage](pypeline_TESTS.md#risc-v-cpu-coverage) |
| The console device, the UART MAC and the firmware console library | `cpu/console.py`, `uart/uart_mac.py` | [Console](../include/pypeline/riscv/pypeline_riscv_guide.md#console) |
| The run report: exit code, cycle count, PC signature and halt PC, shown on VGA and an LED or sent over UART | `cpu/run_report*.py` | The board READMEs |
| The example SoC, with one directory per device and one pin file per board | `examples/pypeline/riscv/` | [Example README](../examples/pypeline/riscv/README.md) |
| The Arty and pico-ice board tops, checked on [the bench](#the-bench) | `examples/pypeline/arty/riscv/`, `examples/pypeline/pico_ice/riscv/` | The board READMEs |

The constraints below hold until a milestone lifts them:

| Topic | Today |
|---|---|
| Clocks | One clock domain |
| Execution | One instruction per clock. [M6](#m6-multi-cycle-core-at-the-boards-pin-clocks) adds a multi-cycle core. Pipelined cores are [deferred](#deferred) |
| Memory | On-chip, separate instruction and data memories (Harvard), with combinational reads. They become LUT RAM on Arty, and flip-flops and logic on iCE40 |
| Memory port | It answers in the same cycle, with no `valid` or `ready` and no stall |
| ISA | RV32I, little-endian, machine mode only, no interrupts. FENCE is a no-op. Traps are optional, and on by default in the example |
| MMIO structs | Naturally aligned fields of 1, 2, 4 or 8 bytes ([C header](../include/pypeline/riscv/pypeline_riscv_guide.md#c-header)) |
| Targets | Native simulation and cocotb + GHDL. The Arty A7-100T (Vivado), and the pico-ice (UP5K, open tools) with small images only |

## What the single-cycle work showed

### Simulation and test cost

- **Native simulation speed:** the example top, with its full device map and traps
  enabled, runs `rv32ui/ld_st` (1,005 cycles) in about 300 s, about 3.4 cycles per
  second (Intel Core i5-750, Python 3.14, run alone, tracing off).
  - The memory map and the example's devices more than double the time. With only the
    tohost mailbox, the core ran the same program in 118 s, against 254 s with the full
    map (both with Python 3.8, run one after the other).
  - Native simulation has not been profiled.
- **Program lengths:** the ISA programs run 6 to 928 cycles in the trap-free
  environment. In the `p` environment they run 83 to 1,005 cycles for rv32ui and 99 to
  291 for rv32mi.
- **The cycle limit:** `MAX_CYCLES` defaults to 4,020, four times the longest program
  (trap-enabled `ld_st`).
- **What this means for M6:** a multi-cycle core multiplies each count by its cycles per
  instruction. `MAX_CYCLES` and the native test times grow with it, unless each cycle
  simulates faster, as it can when it runs only its own blocks
  ([M6's coding style](#coding-style)).
- **GHDL comparisons:** the 97 RISC-V `native_vs_vhdl_sim` comparisons took 1,965 s on
  three workers, or 7,378 CPU-seconds. Each took 28 to 177 s, with a median of 52 s.
  - Conditions: GHDL 4.0.0-dev (mcode), Python 3.8, on the same machine.
  - The core had traps but no memory map yet, so today's comparisons probably take
    longer.

### Measuring the hardware

- **The firmware decides what synthesis keeps.**
  - Synthesis specializes the core to its ROM. With trap-free `rv32ui/lui`, Vivado
    removed every register of the trap unit: 66 registers with traps and without.
  - So measure a feature with firmware that uses it, and check that the register count
    moves.
  - The fit builds use `rv32ui/lui` for its short ROM.
- **pico-ice cell counts are noisy.** They move by several percent with changes that
  keep the logic.
  - Example: the fit build went from 1,722 to 1,841 cells when the shared code moved
    into `soc.py`. The firmware and the flip-flops were the same, and 18,142 against
    18,145 AND gates entered ABC.
  - So compare cell counts only for differences well beyond that.
- **nextpnr's iCE40 estimate is pessimistic.**
  - The pico-ice bench builds estimate 9.7 to 10.4 MHz, but blink, echo and
    `rv32ui/lui` all run correctly at 15.938 MHz.
  - A `--bit_gen` build still stops on a failed estimate
    ([bitstream planning](bitstream_planning.md#command-line)), so M6 targets the
    estimate.
- **Compare on one tree.** The [baselines](#single-cycle-baselines) come from different
  points of M1 to M5. Compare a new core with the single-cycle core rebuilt on the same
  tree, with the same firmware, memory sizes and tool settings.

### Memories on iCE40

- **What the UP5K offers:**
  - 5,280 LUT4s and as many flip-flops.
  - No distributed RAM. Its block RAMs (EBR, 30 × 4 Kbit, 15 KiB in all) and SPRAM
    (4 × 256 Kbit, 128 KiB) read on a clock edge.
  - Only EBR takes initial contents from the bitstream; SPRAM starts undefined.
- **What the single-cycle core's memories become:** they read combinationally, so they
  turn into flip-flops or logic.
  - The constant IMEM is a ROM that synthesis reduces to logic, so its zero words cost
    nothing.
  - DMEM and the register file (31 × 32 bits) become flip-flops.
- **What fits:** programs of up to about 256 bytes of IMEM and 16 of DMEM.
  - `blinky` (128 bytes), `echo_loop` (176) and `rv32ui/lui` (152) fit.
  - `hello` needs 616 bytes of IMEM and 96 of DMEM, and uses 137% of the logic cells.
  - Every C program links with `--gc-sections`, so it keeps only the console functions
    it calls.
- **How M6 can lift the limit:** a core whose memories read on a clock edge
  (`make_ram(read_latency=1)`) can put the IMEM and the DMEM in EBR
  ([M6's memories](#memories)).

### Known issues on the CPU's path

| Issue | Effect | Workaround or plan |
|---|---|---|
| [#71](issues_inventory.md#issue-71) | Reading a field of a call's result, `f(x).y`, stops elaboration | Bind the result to a local first |
| [#362](issues_inventory.md#issue-362) | A bit index from a hardware value, and a bit store into a struct field or array element, are not supported | Byte lanes index a `uint_to_array_le` array. A store goes into a local, which is then written back |
| [#411](issues_inventory.md#issue-411) | A local first assigned inside a runtime `if` or a ternary is unknown after it | Declare the local before the `if` |
| [#402](issues_inventory.md#issue-402) | A struct constant from a module-level table does not elaborate | Fix it before the table decoder in the [guide's future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work). Until then, a typed local works: `k: ctrl_t = ctrl` |
| [#406](issues_inventory.md#issue-406) | `--verilator --run all` crashes. The Verilator and CXXRTL conversion drops `sim_print` and `sim_finish()` ([Other HDL simulators](README.md#other-hdl-simulators)) | CPU tests run only in native simulation and cocotb + GHDL |
| [#318](issues_inventory.md#issue-318) | Vivado can remove logic that it treats as a timing loop | Check each Vivado log for `TIMING LOOPS!`. The Arty board top reports none |

### Single-cycle baselines

All builds below are without traps unless marked. Sizes are IMEM and DMEM bytes.

| Build | Tool and part | Result |
|---|---|---|
| Arty board top `riscv_board_arty`: checksum with traps, the run report, VGA digits and USB-UART pins | Vivado 2019.2 out-of-context synthesis, A7-100T `xc7a100tcsg324-1` | 44.82 MHz, 3,385 slice LUTs (344 of them distributed RAM), 847 registers, no block RAM or DSP |
| pico-ice board top `riscv_board_pico_ice`: `rv32ui/lui` with the run report, 256/16, unconstrained pins, seed 1 | Yosys 0.48+51, nextpnr-ice40 0.7-142, UP5K SG48 | 10.56 MHz, 2,384 of 5,280 logic cells, one block RAM |
| pico-ice bench builds, with the `ice40.pcf` pins and seed 0: blink (128/4), UART echo (`echo_loop.c`, 256/16) and the `rv32ui/lui` report (256/16) | The same tools and part | 9.80, 9.69 and 10.36 MHz; 3,969, 4,156 and 2,287 logic cells; 2, 2 and 1 block RAMs. All three run correctly on the bench at 15.938 MHz |
| Fit build: the example top with `rv32ui/lui`, 256/16 | The same tools and part, unconstrained pins, seed 1 | 11.40 MHz, 1,841 logic cells |
| Fit build: the same | Vivado 2019.2 synthesis, A7-35T `xc7a35ticsg324-1l` | 55.21 MHz, 1,214 slice LUTs, 176 registers |
| `hello`, 616/96 | nextpnr-ice40, UP5K | 7,255 of 5,280 logic cells (137%); does not place |
| Example top `example_riscv_top`: checksum, 1,024/2,048 | `device_models`, sky130 `sky130_fd_sc_hvl` TT 25 °C, 3.30 V (v4) | 1,119.579 ns, 91,565 cells, 18,317 of them sequential |
| Trap cost: a C program built with traps that takes an ECALL and returns with MRET, 1,024/2,048, core without and with traps | Vivado 2019.2 synthesis, A7-35T | From 51.44 to 51.37 MHz, from 2,260 to 2,579 slice LUTs, and from 66 to 192 registers |

## The bench

The CPU's hardware checks run on two boards as they are wired for StreamSoC, without
rewiring them. The user runs the checks.

| Board | Programmed through | Results come back through | Connected, but unused by the CPU tests |
|---|---|---|---|
| Arty A7-100T | JTAG over the board's USB cable, from Vivado's Hardware Manager (volatile) | The four green LEDs, RGB LED 0, and a monitor on the 12-bit VGA PMOD in JA and JB | The camera PMOD in JC and JD; the Ethernet port, cabled to the pico-ice |
| pico-ice | USB DFU (`make prog_pico`) | The RGB LED. The USB serial port, which the RP2040 bridges to the iCE40 UART pins `ICE_25` (TX) and `ICE_27` (RX) at 115,200 baud | The I2S PMOD on PMOD1, and the LAN8720 RMII board on PMOD0 |

- **Arty USB-UART:** the bench Arty's USB-UART does not work. The board top still
  connects the console to it, but no Arty check uses a serial port.
- **pico-ice audio design:** the pico-ice normally runs the audio design. A CPU
  bitstream replaces it, so program it again after the tests
  ([pico-ice README](../examples/pypeline/pico_ice/riscv/README.md#afterwards-the-audio-design)).
- **Unused pins:** the board tops leave the unused devices' pins undriven.

## Milestones

| Milestone | Delivers | Before it starts | Done when |
|---|---|---|---|
| [M6](#m6-multi-cycle-core-at-the-boards-pin-clocks) | A multi-cycle RV32I core whose timing estimate meets each bench board's pin clock: 100 MHz on Arty, 12 MHz on pico-ice. Where its clock edges fall is configurable, and each board uses the configuration with the most instructions per second | To be planned | Each board's chosen configuration meets its pin clock, the ISA tests pass in native simulation and GHDL, and the configurations tried are recorded here with their estimates and instructions per second. The rest is to be planned |
| [M7](#m7-one-command-board-bitstreams) | RISC-V board tops on M6's core and the boards' pin clocks, built to bitstreams by one command with the pin-clock phases of [bitstream planning](bitstream_planning.md#phases) | M6 done, and bitstream planning's pin-clock phases for iCE40 and Vivado | One command per board builds the bitstream for the same firmware on Arty and on pico-ice, with no hand-written wrapper or constraint file |

## M6: Multi-cycle core at the boards' pin clocks

**Goals:**

1. **Meet the pin clocks.** A multi-cycle RV32I core whose timing estimate meets each
   bench board's pin clock. It runs the same firmware, memory map and devices as the
   single-cycle core, and the ISA tests pass in native simulation and GHDL.
2. **Then run the most instructions per second.** Where the core's clock edges fall is
   configurable ([Configurations](#configurations)), and each board uses the
   configuration with the most instructions per second at its pin clock. With no PLL the
   clock rate is fixed, so that is the configuration with the fewest cycles per
   instruction whose estimate still meets the clock: slack beyond the pin clock buys
   nothing. Area and power are not goals, as long as the design fits.
3. **Cover StreamSoC's CPU** ([StreamSoC's core](#streamsocs-core)): firmware memories in
   block RAM, 64 KiB of IMEM and 32 KiB of DMEM on the Arty, and memory-mapped devices
   that take several cycles to answer. StreamSoC's FSM core, which runs on both boards,
   is the starting point.

**Why it comes first:** the single-cycle core does fetch, decode, execute, memory and
write-back in one clock, and that critical path keeps it below each board's pin clock:

| Board | Pin clock | Single-cycle board top's estimate |
|---|---|---|
| Arty A7-100T | 100 MHz, `CLK100MHZ` on E3 (`board.arty.clocks`) | 44.82 MHz, Vivado |
| pico-ice | 12 MHz from the RP2040, on `ICE_35` | 10.56 MHz, nextpnr-ice40 |

- **Why not a PLL:** the M5 board tops run from a PLL in a hand-written wrapper, at 25 MHz
  on Arty and 15.938 MHz on pico-ice. The pico-ice build writes its bitstream with
  `--timing-allow-fail`.
- **Why the pin clock:** a `--bit_gen` build writes no bitstream when timing fails.
  Bitstream planning starts with designs on a pin clock, with no PLL.
- **No lower pico-ice rate:** the iCE40 PLL's lowest output is 16 MHz, so 12 MHz means
  the pin clock itself.

**Before it starts:** M5 is done. M6's plan lists any known bugs on its path.

The rest of M6 is to be planned. The sections below collect what it starts from, and
[open questions](#open-questions) 1 to 4 hold its decisions.

### StreamSoC's core

StreamSoC's management CPU is the FSM core of
[`fsm_riscv_decl.h`](../include/risc-v/fsm_riscv_decl.h), configured in
[`stream_soc/cpu/hardware/top.c`](../examples/stream_soc/cpu/hardware/top.c). The
[StreamSoC wiki page](https://github.com/JulianKemmerer/PipelineC/wiki/Example:-StreamSoC)
calls it "a finite state machine with one instruction in flight at a time".

- **Clock rates:** 62.5 MHz on the Arty (`CPU_CLK_MHZ` in
  [`stream_soc/clock/mem_map.h`](../examples/stream_soc/clock/mem_map.h), a rate the wiki
  calls "sorta arbitrary"). The pico-ice StreamSoC and RISC-V demos run the FSM, or a copy
  of it, at 16 MHz from the PLL
  ([Makefile](../examples/pico-ice/ice_makefile_pipelinec/Makefile)).
- **Block RAM for all three memories:** the IMEM, the DMEM and the register file read on
  a clock edge (`RISCV_IMEM_1_CYCLE`, `RISCV_DMEM_1_CYCLE`, `RISCV_REGFILE_1_CYCLE`). The
  Arty's IMEM holds 64 KiB and its DMEM 32 KiB
  ([`stream_soc/cpu/mem_map.h`](../examples/stream_soc/cpu/mem_map.h)); the pico-ice
  StreamSoC's hold 4 KiB and 2 KiB.
- **One function:** `riscv_name()` holds a state register and every block of the
  datapath, each under `if(state==...)`. It calls `risc-v.h`'s decode, execute and
  write-back helpers.
- **Execute** is an autopipelined instance with an input and an output register
  (`GLOBAL_PIPELINE_INST_W_VALID_ID`). The FSM sets its input `valid` and waits for its
  output `valid`.
- **Same-cycle transitions:** a block sets `state = X; next_state = state;`, so the
  blocks below it in the source run in the same cycle. That is how an instruction skips
  states: after execute, an instruction without a memory access goes straight to
  `WRITE_BACK_NEXT_PC`.
- **Registers between cycles:** each value that crosses a cycle is a `static` register
  with a wire copy, such as `decoded_reg` and `decoded`. A block reads the value written
  earlier in the same cycle if there is one, and the register's value otherwise.
- **Data memory and devices:** `riscv_dmem()`
  ([`mem_decl.h`](../include/risc-v/mem_decl.h)) and the memory map module are two-state
  FSMs of their own. A request carries `valid` and gets `ready_for_inputs` back; a
  response carries `valid` and gets `ready_for_outputs` back (`RISCV_MEM_MAP_MOD_INPUTS`
  in [`mem_map.h`](../include/risc-v/mem_map.h)). Registers and block RAM answer one cycle
  after the request, and the AXI windows to the DDR3 when the bus does.
- **Errors:** an out-of-range PC or data address, or an unknown instruction, sends the
  FSM to its `WTF` state, which stops it.

| State | The cycle's path |
|---|---|
| `FETCH_START` | The PC register to the IMEM's address |
| `FETCH_END_DECODE_REG_RD_START` | The instruction out of the IMEM into decode, and its `rs1` and `rs2` to the register file's read addresses |
| `REG_RD_END_EXE_START` | The register values out of the register file, into execute's input register |
| `EXE_END` | Waits for execute's output `valid`, then goes on in the same cycle: to `MEM_START`, or for an instruction without a memory access to `WRITE_BACK_NEXT_PC` |
| `MEM_START` | The address and store data into the data memory or the memory map |
| `MEM_END` | Waits for the memory's `valid`, then goes on to `WRITE_BACK_NEXT_PC` in the same cycle |
| `WRITE_BACK_NEXT_PC` | The result to the register file's write port, and the next PC to the PC register |

- **Cycles per instruction:** counted from the source, an instruction takes 5 + N cycles,
  where N is the number of registers the tool adds inside execute, and a load or store
  one more. The wiki's "~3-N clocks per instruction" matches the commented-out
  `GLOBAL_FUNC_INST_W_VALID_ID` execute, which adds no registers: 3 cycles, and 4 with a
  memory access.
- **Tuned by transition:** the copy of the FSM in the pico-ice RISC-V demo
  ([`risc-v_top.c`](../examples/pico-ice/ice_makefile_pipelinec/risc-v/risc-v_top.c))
  differs in which transitions take a cycle. Its `REG_RD_END_EXE_START` goes on to
  `EXE_END` a cycle later, and its `MEM_START` goes on to `MEM_END` in the same cycle.
- **Its limits, from the wiki:** the memory map's address decode is "currently CPU
  critical path". The wiki's future work lists a multi-cycle address decode, larger and
  off-chip memories, loading the memories at run time, and interrupts.

### Where the clock edges fall

The idea of writing the stages with a bar at each register, `PC IF ID | EX MEM WB TRP`
for a 2-cycle core, works once each memory is split around its edge, as StreamSoC's
state names split it:

- **A memory that reads on a clock edge holds an edge.** Its request goes in before the
  edge and its data comes out after, so it ends one cycle and starts the next. Its two
  halves take StreamSoC's names: `FETCH_START` and `FETCH_END` for the IMEM,
  `REG_RD_START` and `REG_RD_END` for the register file, and `MEM_START` and `MEM_END`
  for the data memory or a device.
- **Blocks are named after components, not stages.** With the register file in block
  RAM, ID's register read ends in EX's cycle, so the textbook stages no longer stay
  whole. The logic between the memories keeps StreamSoC's names, which follow the
  stages: `DECODE` (the control unit and the immediate generator), `EXE`, `WRITE_BACK`,
  `TRAP` (the trap unit, when traps are on) and `NEXT_PC`.
- **Each instruction's blocks are written in order, with `|` at each edge.** The blocks
  between two edges, joined with `_`, name that cycle, as StreamSoC's long state names
  do. With the register file in block RAM and the next PC going straight to the IMEM's
  address, for example:

  ```text
  add, jal:  FETCH_END DECODE REG_RD_START | REG_RD_END EXE WRITE_BACK NEXT_PC FETCH_START |
  beq:       FETCH_END DECODE REG_RD_START | REG_RD_END EXE NEXT_PC FETCH_START |
  sw:        FETCH_END DECODE REG_RD_START | REG_RD_END EXE MEM_START NEXT_PC FETCH_START |
  lw:        FETCH_END DECODE REG_RD_START | REG_RD_END EXE MEM_START | MEM_END WRITE_BACK NEXT_PC FETCH_START |
  ```

  Each instruction's fetch starts in the last cycle of the one before it.
- **Skipping falls out of it:** an instruction lists only the blocks it uses. An `add`
  has no `MEM_START` or `MEM_END`, so the data memory's edge drops out with them.
- **One line can't describe a core.** A register added at a block's input or output costs
  a cycle only for the instructions that use the block: one in front of `MEM_START`
  costs loads and stores a cycle, but not an `add`. So a configuration names its added
  registers by block, and the build writes out each instruction class's line.
- **Not every block is in series.** `DECODE` and `REG_RD_START` run side by side: `rs1`
  and `rs2` sit at fixed bit positions, so the register file's addresses come straight
  from the instruction.
- **The register file sets the minimum.** In block RAM, it puts an edge between fetch and
  execute: at least 2 cycles, and 3 for a load. A register file that reads
  combinationally (LUT RAM on the Arty, flip-flops on iCE40) removes that edge, so 1
  cycle is possible, and 2 for a load. That cycle's path runs from the IMEM's output back
  to its address input: about the single-cycle core's path, without the data memory's
  read.

### Configurations

The registers a configuration can add, and who pays for each:

| Register | Costs a cycle for | Takes off the path it splits |
|---|---|---|
| The PC register between `NEXT_PC` and `FETCH_START`, as in StreamSoC | Every instruction | The next-PC mux, from the path into the IMEM's address |
| The register file in block RAM | Every instruction | The register read, from the path between the IMEM and execute |
| A memory's output register (`make_ram(out_regs=1)`) | The instructions that use that memory | The block RAM's clock-to-output delay. Xilinx block RAMs have this register built in |
| Registers in execute: one at its output, or as many as [`AUTO_PIPELINE`](pypeline_guide.md#auto_pipeline) picks for the clock | Every instruction, a cycle per register | The ALU and the branch compare |
| A register in front of `MEM_START` | Loads and stores | The address add, from the path into the data memory's and the memory map's address decode |

Some configurations, in cycles per instruction:

| Configuration | ALU, branch, jump | Store | Load |
|---|---|---|---|
| A combinational register file, and the next PC straight to the IMEM | 1 | 1 | 2 |
| The register file in block RAM, and the next PC still straight to the IMEM | 2 | 2 | 3 |
| The same, with a register at execute's output | 3 | 3 | 4 |
| StreamSoC with a combinational execute (the wiki's "~3-N") | 3 | 4 | 4 |
| StreamSoC as built in the repo | 5 + N | 6 + N | 6 + N |

- **What it is worth:** if a quarter of the instructions are loads, the first three
  configurations average 1.25, 2.25 and 3.25 cycles per instruction. At the pico-ice's
  12 MHz that is 9.6, 5.3 and 3.7 million instructions per second, and at the Arty's
  100 MHz, 80, 44 and 31 million, for the configurations that meet it.
- **Devices:** a store to a device that answers later waits like a load.
- **Where to spend a register:** the third configuration and StreamSoC's combinational
  one both take 3 cycles, and 4 for a load, but spend their extra register in different
  places. Add each register where the critical path of the configuration before it says
  to.
- **Where to start, to be measured:** a pico-ice cycle at 12 MHz is 83 ns, and its
  single-cycle builds estimate 88 to 103 ns for a path that includes the data memory's
  read ([baselines](#single-cycle-baselines)). So the 1-cycle configuration may meet it.
  An Arty cycle at 100 MHz is 10 ns, under half of the single-cycle board top's 22.3 ns,
  so it likely needs 3 cycles or more.
- **Named configurations:** a few configurations get names and a `-D` parameter in the
  example, so each board's top picks its own. The build log prints each instruction
  class's line in the notation above.

### Coding style

Two choices are separate here: how the control is encoded (a state register, or a
`valid` bit per block), and how the source is laid out (one function, or a chain of stage
functions).

**One function with a state register, as StreamSoC is written.** It is also the
textbook's multicycle processor: a controller FSM over the datapath's blocks, whose
states depend on the instruction (Harris & Harris, *Digital Design and Computer
Architecture, RISC-V Edition*, section 7.4).

- **It ports `fsm_riscv_decl.h` nearly line for line.** A Pypeline `Reg[T]` reads back a
  value written earlier in the same call, as StreamSoC's `static` and wire pairs do, so
  each pair becomes one `Reg`. A same-cycle transition is the same assignment to `state`.
- **Each added register is one transition,** taken in the same cycle or the next by a
  Python constant of the configuration. The datapath code stays the same either way,
  because each block reads a `Reg` that holds the newest value:

  ```python
  if state == cpu_state_t.EXE_END:
      ...
      next_state = cpu_state_t.MEM_START
      if not cfg.mem_start_register:  # a Python constant, elaborated away
          state = next_state          # MEM_START's block, below, runs in this cycle
  ...
  state = next_state                  # the last line: the next cycle's state
  ```

- **Skipping a block is one assignment,** as in StreamSoC.
- **Signals between stages are plain locals:** the register file's read and write, the
  trap unit's inputs from every stage, and in a later pipelined core its stalls, flushes
  and forwarding, with a `valid` bit per stage in place of the state register.
- **Native simulation runs only the branch an `if` takes,** so each cycle runs only its
  own blocks' code. That may offset the extra cycles per instruction
  ([Simulation and test cost](#simulation-and-test-cost)).
- **Costs:**
  - Transitions only run forward in the source. For the next PC to reach the IMEM in the
    same cycle, the IMEM's call goes after write-back, and its output reaches the blocks
    above through a `Feedback`.
  - Every block sits in an `if`, so [#411](issues_inventory.md#issue-411)'s workaround
    applies throughout: declare each local before the `if`s.
  - The state is binary-encoded. StreamSoC's notes list one-hot states as a timing idea
    to try.
  - With StreamSoC's fixed state enum, a cycle can pass through several states, and the
    trace prints their names joined. A
    [parameterizable enum](pypeline_guide.md#parameterizable-enums) could instead give
    each configuration its own states, named after whole cycles.

**A chain of stage functions with `valid` bits.** Today's stage functions each take their
input with a `valid` and return their output with one, wired in a line as
`single_cycle_core` wires them. Write-back's next PC goes back to the PC stage, which
starts the next fetch only when it arrives, so one instruction is in flight.

- **Skipping needs no odd control** if each stage decides only how long it holds an
  instruction: MEM passes an `add` through in the same cycle and holds a load for the
  block RAM's cycle. Odd control appears only when a register sits between two stages,
  where every instruction passes it, so added registers belong inside the stage whose
  path they cut.
- **With one instruction in flight, the stages' `valid` bits are a one-hot state
  register:** the same FSM as above, encoded one-hot.
- **An [interface function](pypeline_guide.md#interface-functions-write-feedforward-get-the-reverse-wired)
  can wire the chain:** its body is straight-line calls, and the loop back to the PC
  becomes a generated `Feedback`. Its limits matter here: no `if` in the wiring, and one
  consumer per interface. The stages are not independent dataflow nodes, either: the
  register file is read in one stage and written in another, and the trap unit reads
  every stage. Those signals travel as plain fields or `Feedback` wires.
- **Every stage runs every cycle in native simulation,** unless its call sits in an `if`
  on its `valid`.

**Not suited:**

- **The single-cycle core under [`MULTI_CYCLE[N]`](pypeline_guide.md#multi-cycle-paths-multi_cycle),**
  advancing every N cycles. `MULTI_CYCLE` needs Vivado, so it does nothing for the
  pico-ice, and the core's memories would still read combinationally, which the UP5K's
  can't.
- **`AUTO_FSM`** saves area by sharing units across states, which is not a goal here, and
  it takes only a pure function.
- **`make_stream_auto_pipeline` for execute** adds four cycles at its boundary. A plain
  `AUTO_PIPELINE` call with a `valid` bit carried through it, as StreamSoC's execute
  instance does, adds only the registers the tool picks.

**Recommended:** one function with a state register. It ports the FSM that already runs
on both boards, follows the textbook's multicycle processor, gives each cycle its
descriptive name, and makes each added register a flag that leaves the datapath code
alone. The stage logic stays in functions that both cores call
([What it reuses](#what-it-reuses)).

### Handshakes

- **Where variable latency enters:** devices behind the memory map (the AXI windows of
  [StreamSoC gap 2](pypeline_stream_soc_gaps.md#2-shared-resource-bus-and-axi-memory-mapped-library)),
  and later the M extension's divider or a custom instruction. Each is a unit the core
  starts and then waits on: a `valid` in, and the unit's own `valid` out when it is done.
  `ready` matters only where a unit can be busy and refuse a start.
- **None between stages yet:** with one instruction in flight, no stage ever holds back a
  second instruction, so `ready` between stages costs logic and changes nothing. It comes
  with a pipelined core.
- **The device port:** with StreamSoC's handshake ([open question 1](#open-questions)),
  `mem_map_req_t` gains `valid` and `ready_for_outputs` from the core, and
  `mem_map_rsp_t` gains `ready_for_inputs` and `valid` from the map, under their legacy
  names.
  - The map then has a cycle between a request and its answer, as StreamSoC's has. Its
    address decode, which the wiki names as StreamSoC's critical path, can sit on either
    side of that edge.
  - The single-cycle core keeps a map that answers in the same cycle.
- **Execute:** an `AUTO_PIPELINE` call with a `valid` bit carried through it, like
  StreamSoC's `_in_valid` and `_out_valid`. The core waits for the `valid`, so it stays
  correct at whatever depth a build picks.

### Memories

- **All three on a clock edge:** `make_ram(read_latency=1)` for the IMEM and the DMEM.
  The register file's `read_latency` is part of the configuration: 1 for block RAM, 0
  for LUT RAM on the Arty or flip-flops on iCE40.
- **On the Arty,** the A7-100T's block RAM holds StreamSoC's 64 KiB of IMEM and 32 KiB of
  DMEM with room to spare.
- **On the pico-ice,** the IMEM and the DMEM go in EBR, 15 KiB in all
  ([Memories on iCE40](#memories-on-ice40)).
  - A register file in EBR takes four of the 30. An EBR has one read port and is at most
    16 bits wide, so two 32-bit read ports need two pairs.
  - In flip-flops it takes about 1,000 of them, as in the single-cycle core, which fits.
- **Check what each build infers:** each memory's block RAM count in the synthesis
  report.

### What it reuses

See [The single-cycle system](#the-single-cycle-system).

- **The datapath's functions:**
  - The stateless `rv32i` functions, unchanged.
  - Today's stage functions each call a memory in their middle: `if_stage` the IMEM,
    `id_stage` the register file, and `mem_stage` the data memory and the device port.
    Split at the memory into the logic before it and the logic after, they serve both
    cores. The single-cycle core's stages then call the two halves with a combinational
    memory between them, and its wiring stays as it is.
- **The trap unit,** called in an instruction's last cycle with its inputs from the
  registers between cycles. A fault found early, such as a fetch fault or an illegal
  instruction, can go straight to it.
- **Everything around the core:** the memory map and devices, the firmware build, the ISA
  test registrations, and the example's devices and pin files.
- **Starting points from the C front end:** the FSM core above; `mem_decl.h`'s
  registered-read memories and `riscv_dmem()`; and the legacy mem map module's `valid`
  and `ready` signals, which the single-cycle port left out.
- **Location:** the new core goes in `include/pypeline/riscv/`, beside `single_cycle.py`.

### Measuring and testing

- **A first spike:** one configuration, the register file in block RAM (2 cycles, 3 for a
  load), written in the recommended style. It runs one ISA program natively and gets each
  board's estimate. That shows the native cost per cycle, and which path sets each
  board's clock, before more configurations are written.
- **The numbers to record, per board and configuration:** the timing estimate, and the
  cycles per instruction on one reference program, such as the example's default
  `checksum.c`. Millions of instructions per second at the pin clock follow from them.
  The configurations tried go in a table here, like the
  [baselines](#single-cycle-baselines).
- **The run report counts retired instructions** as well as cycles, so the board reports
  its own cycles per instruction ([open question 2](#open-questions)).
- **Arty margin:** pypelinec's Vivado estimate comes from synthesis, and M7's bitstream
  build checks routed timing, which can be worse. Check the chosen Arty configuration
  once through place and route before M7.
- **Traces stay per instruction:** with `RISCV_TRACE`, the core prints one line per
  retired instruction, in the single-cycle core's format. For a program that doesn't read
  the cycle counter, a configuration's trace then matches the single-cycle core's,
  whatever the cycle counts. That checks every configuration against a known-good core.
- **Test cost:** native test times and `MAX_CYCLES` grow with the cycles per instruction
  ([Simulation and test cost](#simulation-and-test-cost)). Run the full ISA set in native
  simulation and GHDL for each board's chosen configuration, and a few programs for the
  others: each load and store width, branches, jumps, and a trap.
- **Comparisons with the single-cycle core** follow
  [Measuring the hardware](#measuring-the-hardware): the same tree, firmware, memory
  sizes and tool settings.
- **Risk:** the elaboration and synthesis time of a CPU-sized FSM in Pypeline is untried
  ([StreamSoC gap 4](pypeline_stream_soc_gaps.md#4-risc-v-cpu-memory-map-and-firmware-memories)).
- **Once there is a PLL** ([bitstream planning's later phases](bitstream_planning.md#phases)),
  the clock is no longer fixed. The best configuration is then the one whose own top
  clock rate, divided by its cycles per instruction, is highest, which may favor more
  cycles on the Arty.

## M7: One-command board bitstreams

**Before it starts:**

- M6 is done.
- [Bitstream planning](bitstream_planning.md#phases)'s pin-clock phases for iCE40 and
  Vivado have landed: pins in board modules, generated constraint files and `--bit_gen`.
  Those phases are tested on blink builds first.
- The Arty builds through Vivado until OpenXC7 supports the A7-100T
  ([bitstream planning's open question 1](bitstream_planning.md#open-questions)).

What M7 adds for the CPU:

- **Board tops on the pin clocks:** each RISC-V board top imports the SoC module, the
  board's clock module and the pin files of the devices it maps. It declares no pins
  itself.
  - The Arty runs on `board.arty.clocks`' `clk100`, and the pico-ice on 12 MHz from
    `ICE_35`, with no PLL wrapper.
  - The pico-ice top derives the UART divisor from the clock rate, as it now does from
    `PLL_CLK_MHZ`.
- **Reset:** with no PLL lock, the reset comes from the source that bitstream planning
  chooses for pin clocks ([its open question 3](bitstream_planning.md#open-questions)).
- **VGA on Arty:** the run report's display needs a 25 MHz pixel rate. M5 runs the CPU
  and the screen on one 25 MHz clock. On the 100 MHz pin clock, the display either
  advances one pixel every fourth cycle or waits for the PLL phase
  ([open question 5](#open-questions)).
- **Devices to pins:** the example's device pin files (`gpio/hardware/gpio_arty_pins.py`
  and the like) already connect devices to board pin modules. The run report's pins are
  still wired in the board tops, and move to pin files too.
  - `board.arty.vga_pmod_ja_jb` names its ports `ja_0` to `jb_5`, where the `.xdc` has
    `ja[0]` to `jb[5]`, and M5's `board.vhd` port map bridges the two.
  - Generated constraints place the module's own ports, so no names need to match.
- **Firmware rebuilds:** a firmware edit needs the one command again, because the
  firmware is in the IMEM and DMEM contents. The up-to-date check already declares the
  firmware files.
- **Timing:** a build that fails timing writes no bitstream
  ([bitstream planning](bitstream_planning.md#command-line)). M6's core is what lets
  these builds pass. M5's manual flows keep their PLL clocks and the pico-ice's
  `--timing-allow-fail`.
- **Native simulation:** a board top on a pin clock has one clock, so it simulates
  natively as M5's board tops do.

M7 is done when:

- one `pypelinec` command per board turns the firmware of M5's bench checks into a
  bitstream for Arty and for pico-ice, and the checks pass;
- no wrapper or constraint file for those boards is written by hand;
- each RISC-V board top has a registered synthesis test;
- the board READMEs give the one command beside the manual steps.

## Deferred

- **Cores and devices:**
  - pipelined cores;
  - multi-cycle devices with stalls, beyond what M6 needs.
- **Privileged architecture:**
  - interrupts, timers and counters (`mtime`, `mcycle`, Zicntr);
  - privilege modes below machine mode.
- **Memory contents:**
  - restoring `.data` on reset, which needs a copy from a readable image;
  - writable IMEM (`fence.i`, a bootloader);
  - loading firmware at run time.
- **Register map:**
  - packing several sub-byte fields into one byte;
  - per-field access modes (write one to clear, read to clear), write pulses and
    pop-on-load handshakes;
  - JSON or SVD register-map export, and sub-maps as windows.
  - The map follows register-bank designs that are separate from the bus interface:
    Rocket Chip's regmap, SpinalHDL's BusSlaveFactory and RegIf, and PeakRDL-regblock,
    whose hardware interface structs the map's port records resemble.
- **Other ISAs:** other ISAs and switchable endianness, through an adapter from their
  native port.
- **A host bridge:** a UART or JTAG bridge, so that host Python reads and writes
  registers by memory-map name.
- **The guide's [future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work):**
  the table-driven decoder, the extension plugins (M first), a custom-instruction
  plugin, the optimized decoder netlist and the single-cycle datapath review.
  - A manual trial of the optimized netlist on a radix-2 divider step (sky130,
    `abc -fast`) cut cells from 1,249 to 754 and delay from 10.7 ns to 5.8 ns.
    Hand-written flat VHDL gave 449 cells and 5.3 ns.
  - The 32-step divider met its goal in 77 pipeline stages with the netlist, against 81
    without it.
  - `--coarse` under-measured the trial badly, so judge fine-grained gate netlists with
    the planned sweep.
- **On the same bench, without rewiring:**
  - **Arty results over JTAG:** a `BSCANE2` primitive in `board.vhd` holds the run
    report in a user JTAG register. Vivado's `scan_ir_hw_jtag` and `scan_dr_hw_jtag`
    read it, so a script can build, program and check every ISA program unattended.
  - **A VGA text console on Arty:** the console's TX stream drawn with a font ROM and a
    character RAM in block RAM.
  - **A console over the Ethernet cable:** the pico-ice forwards the Arty's frames to
    its USB serial port. It needs an Ethernet MAC on the Arty and an RMII receiver on
    the pico-ice.
  - **A working Arty console:** a 3.3 V USB-UART adapter on two free pins of the Arty's
    shield header would bring it back. That needs a board module for those pins and a
    console pin file using it.
- **StreamSoC-scale work:** the
  [StreamSoC gaps](pypeline_stream_soc_gaps.md) cover it:
  - bus fabrics and AXI windows;
  - library-made wires and instance arrays;
  - multiple clock domains and vendor IP;
  - whole-SoC simulation;
  - code shared by hardware and software;
  - MicroPython.

## Open questions

1. **The memory port's wait (M6):** a memory or device that answers on a later cycle
   needs a wait ([Handshakes](#handshakes)). Options:
   - `valid` and `ready` as in the legacy mem map module, which StreamSoC uses.
     Recommended, since gap 2's AXI windows need waits of any length;
   - a stall on the device's window, which keeps the port's fields.

   Separately, `ready` between the core's stages buys nothing while one instruction is
   in flight. It can come now, or with a pipelined core (recommended).
2. **What the run report counts on a multi-cycle core (M6):** retired instructions or
   clock cycles.
   - A single-cycle core is deterministic from reset. So a board report that equals the
     native simulation's shows the same branches in the same number of cycles, up to a
     2<sup>-32</sup> chance of signature aliasing.
   - Counting clock cycles keeps that cycle-for-cycle check.
   - Counting retired instructions as well gives the cycles per instruction that M6's
     second goal measures. And with the PC folded into the signature once per retired
     instruction, a program that doesn't read the cycle counter gets the same signature
     in every configuration and on the single-cycle core.
3. **Coding style (M6):** one function with a state register (recommended), or a chain of
   stage functions with `valid` bits, perhaps wired by an interface function
   ([Coding style](#coding-style)). If the chain is preferred, a spike can write the
   2-cycle configuration both ways and compare the source, one ISA program's native time,
   and each board's estimate.
4. **How a configuration is given (M6):** named configurations built from one option per
   added register (recommended), with the build printing each instruction class's line;
   or the `|` notation itself, parsed from a string, which then needs a way to say which
   block each added register belongs to
   ([Where the clock edges fall](#where-the-clock-edges-fall)).
5. **VGA on the Arty's 100 MHz pin clock (M7):** the display either advances one pixel
   every fourth cycle or waits for the PLL phase.

The boards' own questions for M7 are in
[bitstream planning](bitstream_planning.md#open-questions): reset on a pin clock, pin
syntax, and OpenXC7 for the A7-100T.
