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
  instruction. `MAX_CYCLES` and the native test times grow with it, unless the idle
  cycles simulate faster.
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
  - No distributed RAM. Its block RAMs (EBR, 30 × 4 Kbit) and SPRAM read on a clock
    edge.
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
  (`make_ram(read_latency=1)`) can put them in EBR or SPRAM.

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
| [M6](#m6-multi-cycle-core-at-the-boards-pin-clocks) | A multi-cycle RV32I core whose timing estimate meets each bench board's pin clock: 100 MHz on Arty, 12 MHz on pico-ice | To be planned | Its estimates meet both pin clocks, and the ISA tests pass in native simulation and GHDL. The rest is to be planned |
| [M7](#m7-one-command-board-bitstreams) | RISC-V board tops on M6's core and the boards' pin clocks, built to bitstreams by one command with the pin-clock phases of [bitstream planning](bitstream_planning.md#phases) | M6 done, and bitstream planning's pin-clock phases for iCE40 and Vivado | One command per board builds the bitstream for the same firmware on Arty and on pico-ice, with no hand-written wrapper or constraint file |

## M6: Multi-cycle core at the boards' pin clocks

**Goal:** a multi-cycle RV32I core whose timing estimate meets each bench board's pin
clock. It runs the same firmware, memory map and devices as the single-cycle core, and
the ISA tests pass in native simulation and GHDL.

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

The rest of M6 is to be planned. Known inputs:

- **Starting points from the C front end:**
  - the multi-cycle FSM core in `include/risc-v/fsm_riscv_decl.h`, which runs the
    pico-ice demo `examples/pico-ice/ice_makefile_pipelinec/risc-v/risc-v_top.c`;
  - the `valid` and `ready` signals of the legacy mem map module
    (`RISCV_MEM_MAP_MOD_INPUTS` in `include/risc-v/mem_map.h`), which the single-cycle
    port left out;
  - the registered-read and handshake memories of `include/risc-v/mem_decl.h`.
- **What it reuses:** see [The single-cycle system](#the-single-cycle-system).
  - The stateless `rv32i` functions, without rewriting them.
  - The trap unit, which takes its inputs through `Feedback` values.
  - The memory map and devices, the firmware build, the ISA test registrations, and the
    example's devices and pin files.
  - The new core goes in `include/pypeline/riscv/`, beside `single_cycle.py`.
- **Memories that read on a clock edge** suit a multi-cycle core.
  - They are what the UP5K has, and they would lift the pico-ice's image sizes
    ([Memories on iCE40](#memories-on-ice40)).
  - On Arty they can be block RAM in place of LUT RAM.
- **The memory port has to wait.** Today it answers in the same cycle. A memory or
  device that answers later needs a way to wait ([open question 1](#open-questions)).
- **The run report** counts the cycles that execute an instruction and folds their PC
  into its signature. A multi-cycle core spends several cycles per instruction
  ([open question 2](#open-questions)).
- **Simulation time and measurement:**
  - native test times and `MAX_CYCLES` grow with the cycles per instruction
    ([Simulation and test cost](#simulation-and-test-cost));
  - comparisons with the single-cycle core follow
    [Measuring the hardware](#measuring-the-hardware).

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
  ([open question 3](#open-questions)).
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
   needs a wait. Options:
   - `valid` and `ready` as in the legacy mem map module;
   - a stall on the device's window, which keeps the port's fields.
2. **What the run report counts on a multi-cycle core (M6):** retired instructions or
   clock cycles.
   - A single-cycle core is deterministic from reset. So a board report that equals the
     native simulation's shows the same branches in the same number of cycles, up to a
     2<sup>-32</sup> chance of signature aliasing.
   - Counting clock cycles keeps that cycle-for-cycle check.
3. **VGA on the Arty's 100 MHz pin clock (M7):** the display either advances one pixel
   every fourth cycle or waits for the PLL phase.

The boards' own questions for M7 are in
[bitstream planning](bitstream_planning.md#open-questions): reset on a pin clock, pin
syntax, and OpenXC7 for the A7-100T.
