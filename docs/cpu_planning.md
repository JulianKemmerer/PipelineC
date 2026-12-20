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
- [M6: Multi-cycle cores at the boards' pin clocks](#m6-multi-cycle-cores-at-the-boards-pin-clocks)
  - [StreamSoC's core](#streamsocs-core)
  - [Where the clock edges fall](#where-the-clock-edges-fall)
  - [Configurations](#configurations)
  - [Register stages on only some lines](#register-stages-on-only-some-lines)
  - [A latency the build picks](#a-latency-the-build-picks)
  - [A latency for any block](#a-latency-for-any-block)
  - [Two coding styles](#two-coding-styles)
  - [Handshakes](#handshakes)
  - [When an instruction finishes](#when-an-instruction-finishes)
  - [Memories](#memories)
  - [What it reuses](#what-it-reuses)
  - [Measuring and testing](#measuring-and-testing)
  - [Configurations tried](#configurations-tried)
  - [Phases](#phases)
- [M7: One-command board bitstreams](#m7-one-command-board-bitstreams)
- [M8: Final review and what was put off](#m8-final-review-and-what-was-put-off)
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
| The single-cycle RV32I core, with one function per textbook stage. Its `decode`, `imm_gen`, `execute_shared_units` and muxes hold no state. Its fetch and memory stages use shared stage logic | `riscv/single_cycle.py`, `riscv/rv32i.py`, `riscv/stage_logic.py` | [The datapath](../include/pypeline/riscv/pypeline_riscv_guide.md#the-datapath) |
| Optional machine-mode traps and CSRs, enough for the unmodified riscv-tests `p` environment. The trap unit takes the core's default register write, next PC and halt request through `Feedback` values | `riscv/traps.py` | [Traps and CSRs](../include/pypeline/riscv/pypeline_riscv_guide.md#traps-and-csrs) |
| The fixed memory port (`mem_map_req_t`, `mem_map_rsp_t`), the memory map with register banks and handshake registers, and `mem_map.h` | `cpu/mem_map.py` | [Core and device port](../include/pypeline/riscv/pypeline_riscv_guide.md#core-and-device-port), [Memory map](../include/pypeline/riscv/pypeline_riscv_guide.md#memory-map), [C header](../include/pypeline/riscv/pypeline_riscv_guide.md#c-header) |
| The firmware build during import, exported as a Makefile project | `riscv/firmware.py` | [Building firmware](../include/pypeline/riscv/pypeline_riscv_guide.md#building-firmware) |
| rv32ui and the supported rv32mi tests, in native simulation and GHDL, with traces compared cycle by cycle | `riscv/isa_tests.py`, `riscv/test_env/` | [ISA tests and traces](../include/pypeline/riscv/pypeline_riscv_guide.md#isa-tests-and-traces), [RISC-V CPU coverage](pypeline_TESTS.md#risc-v-cpu-coverage) |
| The console device, the UART MAC and the firmware console library | `cpu/console.py`, `uart/uart_mac.py` | [Console](../include/pypeline/riscv/pypeline_riscv_guide.md#console) |
| The run report gives the exit code, cycle count, PC signature, halt PC and retired instruction count. VGA and UART show the values, and an LED shows the run state | `cpu/run_report.py` | The board READMEs |
| The example SoC, with one directory per device and one pin file per board | `examples/pypeline/riscv/` | [Example README](../examples/pypeline/riscv/README.md) |
| The Arty and pico-ice board tops, checked on [the bench](#the-bench) | `examples/pypeline/arty/riscv/`, `examples/pypeline/pico_ice/riscv/` | The board READMEs |

The constraints below hold until a milestone lifts them:

| Topic | Today |
|---|---|
| Clocks | One clock domain |
| Execution | One instruction per clock. [M6](#m6-multi-cycle-cores-at-the-boards-pin-clocks) adds two multi-cycle cores. Pipelined cores are [deferred](#deferred) |
| Memory | On-chip, separate instruction and data memories (Harvard), with combinational reads. They become LUT RAM on Arty, and flip-flops and logic on iCE40 |
| Memory port | It responds in the same cycle, with no `valid` or `ready` and no stall |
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
  - Profiled on the two multi-cycle cores, whose ungated address checks run soft
    comparators in every `Feedback` convergence pass of every nested stage: a new type
    per bit select and at least three passes per `Feedback` level, each starting from
    zero, dominated. With one type per width and passes that start from the last
    settled values
    ([Feedback convergence](pypeline_sim_DESIGN.md#feedbackt-simulation--combinatorial-convergence)),
    the example top (`-D CORE_CONFIG=STREAMSOC`, `--comb`) simulates 60 cycles of the
    FSM core in 4.6 s, against 70.7 s, and 20 cycles of the staged core in 3.1 s,
    against 132.2 s, with the same output (working tree based on `31c7e088`, same
    machine, run alone, one run each).
- **`REGFILE_BRAM` native simulation:** on `rv32ui/ld_st` with traps off, tracing on,
  the full example map, 4 KiB IMEM and 1 KiB DMEM, all three cores complete 927
  instructions. The working tree based on `e02b624e` runs the single-cycle reference for
  928 simulated cycles at 577 ms/cycle and 577 ms per completed instruction. The staged
  core takes 2,243 cycles at 1,498 ms/cycle and 3,625 ms per completed instruction.
  The FSM takes the same 2,243 cycles at 364 ms/cycle and 881 ms per instruction
  on that tree. On the working tree based on `4e285e27`, the FSM takes those cycles at
  344 ms/cycle and 833 ms per completed instruction. The reference in that wrapper
  takes 543.604 s, against 299.299 s in the saved base-tree run. Their simulation
  output matches, and the time difference is unprofiled.
  The staged comparison runs alone, with its native and GHDL runs overlapping
  briefly. The current FSM native run shares the machine with board builds. The
  earlier FSM wrapper also overlaps its native and GHDL runs. The timing
  comparison is rough. Both trees use an Intel Core i5-750, Python 3.14.4,
  RISC-V GCC 12.1.0 (`g1ea978e3066`) and ELF SHA-256
  `1f94585fd2cb6e80fb8d28e4fa353b78ae394bfb25e96eb8a4f4953379f9a8db`.
  See [Comparing the styles](#comparing-the-styles).
- **Program lengths:** the ISA programs run 6 to 928 cycles in the trap-free
  environment. In the `p` environment they run 83 to 1,005 cycles for rv32ui and 99 to
  291 for rv32mi.
- **The cycle limit:** `MAX_CYCLES` defaults to 4,020, four times the longest program
  (trap-enabled `ld_st`), scaled by the configuration's cycles per instruction.
- **What this means for M6:** a multi-cycle core multiplies each count by its cycles per
  instruction. `MAX_CYCLES` and the native test times grow with it, unless each cycle
  simulates faster, as it can when it runs only its own blocks
  ([M6's coding styles](#two-coding-styles)).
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
  - Of the two, only EBR takes initial contents from the bitstream; SPRAM starts
    undefined.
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
| [#425](issues_inventory.md#issue-425) | Reusing a local for a value of another struct type is not reliably rejected | The pipelined-unit fixture keeps each factory result in a field of its own type |
| [#412](issues_inventory.md#issue-412) | A Python boolean used as a hardware constant breaks VHDL generation | The stalled-load reset selector converts its enable to an integer before hardware uses it |
| [#441](issues_inventory.md#issue-441) | A top-level `CORE` binding shadows a generated stream RAM callable | The fixtures bind `CORE_STYLE = param("CORE", ...)` |
| [#402](issues_inventory.md#issue-402) | A struct constant from a module-level table does not elaborate | Fix it before the table decoder in the [guide's future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work). Until then, a typed local works: `k: ctrl_t = ctrl` |
| [#406](issues_inventory.md#issue-406) | `--verilator --run all` crashes. The Verilator and CXXRTL conversion drops `sim_print` and `sim_finish()` ([Other HDL simulators](README.md#other-hdl-simulators)) | CPU tests run only in native simulation and cocotb + GHDL |
| [#318](issues_inventory.md#issue-318) | Vivado can remove logic that it treats as a timing loop | Check each Vivado log for `TIMING LOOPS!`. The Arty board top reports none |
| [#457](issues_inventory.md#issue-457) | Vivado can keep registers whose only use is simulation control | Keep observer state out of synthesized hardware and verify the matching simulation model or testbench ([workaround](issues_inventory.md#issue-457)) |
| [#192](issues_inventory.md#issue-192) | A `Feedback` assigned on only one arm of a runtime `if` is undriven on the other in the VHDL. Native simulation keeps the value it had the cycle before there, so only GHDL fails | Give each handwritten `Feedback` its idle-cycle value before the `if`s that override it |
| [#146](issues_inventory.md#issue-146) | A `Feedback` declaration inside a compile-time `if` is missed by native simulation | Declare it in the function body before the `if`, as `soc()` does for the mailbox's completion event |
| [#122](issues_inventory.md#issue-122) | In an `AUTO_PIPELINE`d function, a clock enable or a `ready` is sampled in the first stage and delayed with the data, so it can't stall a result already in the pipeline | `make_pipelined_unit` holds one request at a time and buffers a result its consumer doesn't take. The cores check that they take each result in its cycle ([Handshakes](#handshakes)) |
| [#381](issues_inventory.md#issue-381) | After the sweep meets timing, it can keep a failed trim trial instead of the passing build | With [a latency the build picks](#a-latency-the-build-picks), check the verdict against `sweep_history.json` |
| [#446](issues_inventory.md#issue-446) | On the pico-ice, timing an `AUTO_PIPELINE`'s operators needs a package pin for each port bit, more than the SG48 has, so a configuration with register stages between `EXE$start` and `EXE$end` doesn't build there | The pico-ice's execute stays combinational, with registers only right before and right after it. Its measurement top rejects other configurations, and `MOST_REGISTERS_COMB_EXE`, `MOST_REGISTERS` without the register stages inside execute, takes `MOST_REGISTERS`'s place there. Until the fix, the pico-ice's searches leave out execute's latencies, and [a latency the build picks](#a-latency-the-build-picks) |
| [#379](issues_inventory.md#issue-379) | After a build, native simulation runs a `@pipeline_latency` function unpipelined, with no warning, when a `@MAIN` of an imported module reaches it | Matters only if the SoC's `soc()` reaches such a function. `make_stream_ram` is not one |

### Single-cycle baselines

All builds below are without traps unless marked. Sizes are IMEM and DMEM bytes.

| Build | Tool and part | Result |
|---|---|---|
| Arty board top `riscv_board_arty`: checksum with traps, the five-field run report, VGA digits and USB-UART pins | Vivado 2019.2 out-of-context synthesis, A7-100T `xc7a100tcsg324-1` | 39.014 MHz, 3,420 slice LUTs (344 of them distributed RAM), 883 registers, no block RAM or DSP |
| pico-ice board top `riscv_board_pico_ice`: `rv32ui/lui` with the five-field run report, 256/16, unconstrained pins, seed 1 | Yosys 0.48+51, nextpnr-ice40 0.7-142, UP5K SG48 | 10.76 MHz, 2,464 of 5,280 logic cells, one block RAM |
| pico-ice bench builds, with the `ice40.pcf` pins and seed 0: blink (128/4), UART echo (`echo_loop.c`, 256/16) and the four-field `rv32ui/lui` report (256/16) | The same tools and part | 9.80, 9.69 and 10.36 MHz; 3,969, 4,156 and 2,287 logic cells; 2, 2 and 1 block RAMs. All three run correctly on the bench at 15.938 MHz |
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
| [M6](#m6-multi-cycle-cores-at-the-boards-pin-clocks) | Two multi-cycle RV32I cores, examples of two coding styles, whose clock edges fall where a configuration puts them. A configuration can also leave execute's latency to the build, or give any block a latency. M6 searches the configurations for the most instructions per second at each bench board's pin clock, 100 MHz on Arty and 12 MHz on pico-ice, and then, in a second, larger search, on each FPGA at its own clock estimate | M5 is done | For each board, both styles meet its pin clock, each with the configuration of the most instructions per second that does (goal 1), and the second search has found the configuration with the highest ratio at its own estimate (goal 2). Both searches include configurations with a latency the build picks and with a latency for any block. The configurations chosen pass the ISA tests in both styles, in native simulation and GHDL, and a test device that responds late. The configurations tried are recorded here with their estimates, cycles per instruction and instructions per second |
| [M7](#m7-one-command-board-bitstreams) | RISC-V board tops on an M6 core and the boards' pin clocks, built to bitstreams by one command with the pin-clock phases of [bitstream planning](bitstream_planning.md#phases) | M6 done, and bitstream planning's pin-clock phases for iCE40 and Vivado | One command per board builds the bitstream for the same firmware on Arty and on pico-ice, with no hand-written wrapper or constraint file |
| [M8](#m8-final-review-and-what-was-put-off) | The user's final review of the whole CPU, then a decision on each item put off for later | M7 done | The review's notes are acted on, and every item put off is pursued, kept deferred or dropped |

## M6: Multi-cycle cores at the boards' pin clocks

**Goals:**

1. **Run the most instructions per second at the pin clocks.** Where the core's clock
   edges fall is configurable ([Configurations](#configurations)), and for each bench
   board and each coding style, M6 searches the configurations for the one that runs the
   most instructions per second at the board's pin clock. Both styles must meet each
   board's pin clock. With the clock fixed, that is the configuration with the fewest
   cycles per instruction whose timing estimate meets it. Both cores run the same
   firmware, memory map and devices as the single-cycle core, at each board's memory
   sizes ([Memories](#memories)), and pass the ISA tests in native simulation and
   GHDL.
2. **Then find the most instructions per second each FPGA can run,** in a second, larger
   search, secondary to goal 1. With a PLL, a core can run at its own clock estimate, so
   a configuration's instructions per second are its estimate divided by the cycles its
   slowest instruction takes, whatever the program. This search also tries
   configurations with more cycles than goal 1's, whose higher estimates may pay for
   them, and finds the one with the highest ratio on the Arty's A7-100T and on the
   pico-ice's UP5K, at whatever clock rate that takes. Goal 1's pin clocks serve bring-up
   and M7, and don't limit this goal. M6 finishes it before M7 starts. Area and power are
   not goals, as long as the design fits.
3. **Cover StreamSoC's CPU** ([StreamSoC's core](#streamsocs-core)): firmware memories in
   block RAM, 64 KiB of IMEM and 32 KiB of DMEM on the Arty and StreamSoC's 4 KiB and
   2 KiB on the pico-ice, and memory-mapped devices that take several cycles to respond.
   StreamSoC's FSM core, which runs on both boards, is the reference: its valid/ready
   handshakes, its descriptive state names and its skipped states carry over, and where
   this plan leaves a detail open, the cores do as StreamSoC does.
4. **Show two coding styles** ([Two coding styles](#two-coding-styles)): an FSM core, one
   function with an explicit state register as StreamSoC's is, and a staged core, a chain
   of stage functions with no state register of its own. Both call the same reusable
   units and stage logic. Unlike the single-cycle core, which follows the textbook,
   neither is *the* multi-cycle core: each is one of many ways to build one.

**Why it comes first:** the single-cycle core does fetch, decode, execute, memory and
write-back in one clock, and that critical path keeps it below each board's pin clock:

| Board | Pin clock | [Single-cycle board top's estimate](#single-cycle-baselines) |
|---|---|---|
| Arty A7-100T | 100 MHz, `CLK100MHZ` on E3 (`board.arty.clocks`) | 39.014 MHz, Vivado |
| pico-ice | 12 MHz from the RP2040, on `ICE_35` | 10.76 MHz, nextpnr-ice40 |

- **Why not a PLL:** the M5 board tops run from a PLL in a hand-written wrapper, at 25 MHz
  on Arty and 15.938 MHz on pico-ice. The pico-ice build writes its bitstream with
  `--timing-allow-fail`.
- **Why the pin clock:** a `--bit_gen` build writes no bitstream when timing fails.
  Bitstream planning starts with designs on a pin clock, with no PLL.
- **No lower pico-ice rate:** the iCE40 PLL's lowest output is 16 MHz, so 12 MHz means
  the pin clock itself.

**Before it starts:** M5 is done. Each of the
[known issues on its path](#known-issues-on-the-cpus-path) has a workaround, so none is
fixed first.

The sections below give M6's design, and [Phases](#phases) splits the work into sessions,
in order. The first cores fix execute's latency in the lines, and give only the units a
`$start` and an `$end`. Two later phases add configurations that build on them:
[a latency the build picks](#a-latency-the-build-picks) for execute, and
[a latency for any block](#a-latency-for-any-block). Both are part of M6, and their
configurations join both searches. They add to the fixed-latency configurations and
replace none: a configuration has a picked latency, or a block with a latency, only where
its lines write one.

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
- **Every unit is called every cycle,** at its place in the source: the IMEM above
  decode, with the PC register's value as its address; the register file below decode,
  its write port's inputs coming up from write-back through `#pragma FEEDBACK`; and the
  data memory between `MEM_START` and `MEM_END` ("DMEM always in use regardless of
  stage"). The IMEM's request `valid` is always 1 and the register file reads every
  cycle, while the data memory's `valid` is 0 in the cycles that don't use it.
- **Execute** is an autopipelined instance with an input and an output register
  (`GLOBAL_PIPELINE_INST_W_VALID_ID`). The FSM sets its input `valid` and waits for its
  output `valid`, with no `ready`: the FSM is always waiting when a result comes. With
  `RV32_M`, multiply and divide have pipelines of their own, which the FSM starts and
  waits on the same way.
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
  in [`mem_map.h`](../include/risc-v/mem_map.h)). Registers and block RAM respond one cycle
  after the request, and the AXI windows to the DDR3 when the bus does. The FSM passes 1
  as the data memory's `ready_for_outputs`, since it is always waiting for the response.
- **Errors:** an out-of-range PC or data address, or an unknown instruction, sends the
  FSM to its `WTF` state, which stops it. M6's cores keep the single-cycle core's traps
  and halt rules instead ([When an instruction finishes](#when-an-instruction-finishes)).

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

The idea of writing the stages with a `|` at each register stage,
`PC IF ID | EX MEM WB TRP` for a 2-cycle core, works once each unit is split at its clock
edges, as StreamSoC's state names split them. Each line then says what every cycle of an
instruction does, and a configuration is a set of such lines
([Configurations](#configurations)).

- **A line lists the blocks its instructions go through,** in this order:

  ```text
  PC FETCH$start FETCH$end DECODE REG_RD$start REG_RD$end EXE$start EXE$end MEM$start MEM$end WRITE_BACK TRAP NEXT_PC
  ```

  - **`PC` starts a line and `NEXT_PC` ends it.** `PC` is the PC register, which holds
    the address of the instruction in flight. The previous instruction's `NEXT_PC` loads
    it with this one's address, and this one's `NEXT_PC` loads the next one's.
  - **A unit with a latency of its own is written twice, its name with `$start` and with
    `$end`:** the IMEM (`FETCH`), the register file (`REG_RD`), execute (`EXE`), and the
    data memory or a device (`MEM`). `$start` sends the unit a request and `$end` takes
    its response, each with a valid/ready handshake ([Handshakes](#handshakes)). The `$`
    sets the suffix apart from names with underscores of their own, such as `REG_RD`. A
    unit without a latency of its own, a register file in LUTs or a combinational
    execute, is written by its bare name: `REG_RD` or `EXE`.
  - **The other blocks keep StreamSoC's names,** and do their work in the order the data
    needs ([When an instruction finishes](#when-an-instruction-finishes)):
    - `DECODE`: the control unit and the immediate generator.
    - `WRITE_BACK`: the result mux and the next-PC mux, which give the instruction's
      candidate register write and next PC.
    - `TRAP`: the trap unit, which picks the final register write and next PC from the
      candidates. With traps off, it applies the single-cycle core's halt rules.
    - `NEXT_PC`: where that one decision takes effect. The final register write goes to
      the register file's write port, and the final next PC to the PC register.

    They are combinational at first. A later phase lets a block become a unit, with its
    own `$start`, `$end` and latency ([A latency for any block](#a-latency-for-any-block)).
  - **Which blocks a line lists:** every instruction goes through the PC, fetch, decode,
    the register read, execute, write-back, the trap unit and the next PC. Only loads and
    stores use the data memory, so only their lines list `MEM$start` and `MEM$end`.
  - **Blocks are named after components, not stages.** With the register file in block
    RAM, ID's register read ends in EX's cycle, so the textbook stages no longer stay
    whole.
- **A `|` is a register stage: a clock edge the instruction waits for.** The blocks
  between two register stages run in one cycle, as the blocks in one of StreamSoC's long
  state names do.
  - Between a unit's `$start` and `$end`, a register stage is a cycle of the unit's own
    latency: a memory's registered read, the register file's block RAM read, or a
    pipeline register inside execute's `AUTO_PIPELINE`.
  - After a unit, a register stage is a register on what the unit gives the next block:
    an output register of a memory or the register file, or execute's output register,
    which StreamSoC's execute has ([Handshakes](#handshakes)). The register file's
    output register can occupy the same clock edge as StreamSoC's execute input
    register. `EXE$input |` explicitly registers the whole execute request at that
    boundary, including the instruction and its operands.
  - `PC$start | PC$end` counts the clock edge between writing the next PC and the
    IMEM reading the current PC from the register, as StreamSoC's does. With bare
    `PC`, the next PC goes straight to the IMEM's address and the next instruction's
    `FETCH$start` runs in this one's last cycle. The PC register still tracks the
    instruction in flight.
  - On the load and store lines only, a register stage between execute and `MEM$start`
    is the memory stage's input register. Every other place has the same register stages
    on every line, as in StreamSoC
    ([Register stages on only some lines](#register-stages-on-only-some-lines)).
  - An instruction takes as many cycles as its line has register stages when its
    units respond at the listed fixed latencies. The example SoC's registered map
    request adds one cycle to an MMIO access, independently of the RAM's registers.
- **A line leaves out the units its instructions don't use, and they skip them.** An `add`
  sends the data memory no request and doesn't wait for it, as StreamSoC's `add` goes
  from `EXE_END` straight to `WRITE_BACK_NEXT_PC`. Both coding styles skip that way: the
  FSM core with a same-cycle transition, the staged core with a stage that passes the
  instruction on in the same cycle ([Two coding styles](#two-coding-styles)). Neither
  puts the memory's read on the `add`'s path.
  - A unit written by its bare name responds in the cycle it is asked, as the
    single-cycle core's combinational memories do. Every line that uses a unit has its
    latency's register stages, a store's line included ([Handshakes](#handshakes)).
- **One line per instruction class,** since a register stage can cost one class a cycle
  and not another. The first cores' classes come from decode's flags, so each instruction
  has exactly one: `load` (`mem_read`), `store` (`mem_write`) and `other`, which covers
  ALU instructions, branches, jumps, FENCE and SYSTEM. Classes with the same line share
  it. With the register file and the data memory in block RAM, and the next PC straight
  to the IMEM:

  ```text
  other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC
  load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC
  ```

  That is 2 cycles, and 3 for a load or store. StreamSoC as built, with N = 0, has no
  trap unit, registers before and after execute, and an IMEM that reads the PC register:

  ```text
  other:       PC$start | PC$end FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end | EXE | WRITE_BACK NEXT_PC
  load, store: PC$start | PC$end FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end | EXE | MEM$start | MEM$end WRITE_BACK NEXT_PC
  ```

  That is 5 cycles, and 6 for a load or store. StreamSoC's state names count the
  registers before and after execute as part of execute (`REG_RD_END_EXE_START` loads
  the one before), where these lines draw them as the register file's output register
  and execute's output register.
- **Decode is where the class becomes known,** so every line has the same register
  stages up to `DECODE`, the PC register's included.
- **A unit that is busy or responds late adds cycles.** The register stages count the
  cycles when each unit takes its request at once and responds in its fixed latency. A
  unit that isn't ready holds the instruction at its `$start`, and one that takes longer,
  such as a slow device or later a divider, holds it at its `$end` until its `valid`
  comes.
  - The register stages between `MEM$start` and `MEM$end`, and after `MEM$end`, count
    the data memory's latency. The memory map responds at its own
    ([Handshakes](#handshakes)): sooner takes fewer cycles, and later adds them.
- **Not every block is in series.** `DECODE` and the register file's read request run
  side by side: `rs1` and `rs2` sit at fixed bit positions, so the register file's
  addresses come straight from the instruction.
- **The register file sets the minimum.** In block RAM, it puts an edge between fetch and
  execute: at least 2 cycles, and 3 for a load or store. A register file that reads
  combinationally (LUT RAM on the Arty, flip-flops on iCE40) removes that edge, so 1
  cycle is possible, and 2 for a load or store. That cycle's path runs from the IMEM's
  output back to its address input: about the single-cycle core's path, without the data
  memory's read.

### Configurations

The registers a configuration can add, where their register stages go, and who pays for
each:

| Register | Its register stage | Costs a cycle for | Takes off the path it splits |
|---|---|---|---|
| The PC register, read by the IMEM, as in StreamSoC | `PC$start \| PC$end`, on every line | Every instruction | The next-PC mux and the trap unit, from the path into the IMEM's address |
| A memory's output registers (`out_regs`) | After the memory's `$end` | The instructions that use that memory | The block RAM's clock-to-output delay. Xilinx block RAMs have one such register built in |
| The register file in block RAM | Between `REG_RD$start` and `REG_RD$end` | Every instruction | The register read, from the path between the IMEM and execute |
| The register file's output registers, the first at the clock edge of StreamSoC's execute input register | After `REG_RD$end`, or `REG_RD` in LUTs, on every line | Every instruction | The register read, from the path through execute |
| Execute's input register | `EXE$input \|` immediately before `EXE$start` or `EXE`, on every line | Every instruction | Register-file output, decode and request control, from execute's first timing interval |
| Execute's pipeline registers, [`AUTO_PIPELINE(latency=N)`](pypeline_guide.md#auto_pipeline) | N between `EXE$start` and `EXE$end` | Every instruction, a cycle per register | The ALU and the branch compare |
| Execute's output register, as StreamSoC's execute has | Right after `EXE$end`, or `EXE`, on every line | Every instruction | The paths out of execute: to write-back, the next PC and the data memory's address |
| The memory stage's input register | Right after `EXE$end`, or `EXE`, on the load and store lines only | Loads and stores | The address add, from the path into the data memory's and the memory map's address decode |
| The write-back register | After `WRITE_BACK` on every line | Every instruction | The default register write, next PC and memory faults, from the path through trap selection to the register-file write or PC register |

- **Any block can become a unit** in a later phase, when the critical paths run through
  it ([A latency for any block](#a-latency-for-any-block)). Its register stages then go
  between its `$start` and its `$end`, as execute's do.

Some configurations, in cycles per instruction. The [guide](../include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations)
lists all named configurations.

| Name | Configuration | Other | Load, store |
|---|---|---|---|
| `REGFILE_COMB` | A combinational register file, and the next PC straight to the IMEM | 1 | 2 |
| `REGFILE_BRAM` | The register file in block RAM, and the next PC still straight to the IMEM | 2 | 3 |
| `EXE_LATENCY_1` | The same, with execute at `AUTO_PIPELINE(latency=1)` | 3 | 4 |
| `STREAMSOC_COMB_EXE` | StreamSoC with a combinational execute (the wiki's "~3-N") | 3 | 4 |
| `STREAMSOC` | StreamSoC as built in the repo, with N = 0 | 5 | 6 |

StreamSoC with N execute pipeline registers takes 5 + N and 6 + N cycles.

- **A configuration's cycles per instruction are its longest line's:** the register
  stages on the line with the most, which is how many cycles its slowest instruction
  takes when each unit responds in its fixed latency. The measure depends on no program,
  and needs no instruction mix and no averaging. Its instructions per second are its
  clock estimate divided by that count.
  - It is the steady rate when every unit is ready and responds in its latency. A device
    can stall without bound, so no configuration guarantees a program a minimum rate.
  - A program's own rate is recorded apart from it
    ([Measuring and testing](#measuring-and-testing)).
- **So a cycle added to the longest line pays** only if the clock rate grows by a larger
  factor than the count does. In the first three configurations, the load and store
  line is the longest, at 2, 3 and 4 cycles. The second then beats the first only at
  more than 1.5 times its clock rate, and the third beats the second only at more than
  1.33 times. Whether pipelining execute, or any other block, raises the clock that much
  is what M6 measures.
- **At the pin clocks** (goal 1), the clock is fixed, so the configuration with the
  fewest cycles per instruction whose estimate meets it runs the most instructions per
  second.
  - Goal 1's search tries the configurations in order of their cycles per instruction,
    all with one count before any with the next, and stops after the first count at
    which one meets the clock. So it covers every legal configuration with fewer cycles
    than its winner, which proves the winner has the fewest. It runs for each style, and
    both styles must meet the clock.
  - Configurations of the winning count that all meet the clock tie on instructions per
    second. The tie goes to the larger routed timing margin, then to fewer cycles on one
    fixed program, the same for every candidate.
  - Goal 2's search goes on past it, since a configuration with more cycles may run more
    instructions per second at its own estimate. It adds each register where the last
    critical path says to, so its result is the best it measured, not a proven best. It
    records each configuration it measured, and keeps the comparison with
    [a latency the build picks](#a-latency-the-build-picks) apart.

  To be measured:
  - A pico-ice cycle at 12 MHz is 83 ns, and its single-cycle builds estimate 88 to
    103 ns for a path that includes the data memory's read
    ([baselines](#single-cycle-baselines)). So the configuration with a combinational
    register file, at 2 cycles for a load or store, may meet it.
  - An Arty cycle at 100 MHz is 10 ns, under half of the single-cycle board top's
    22.3 ns, so its longest line likely needs 3 cycles or more.
- **Where to spend a register:** the third configuration and StreamSoC's combinational
  one both take 4 cycles for a load or store, their longest line, but spend their extra
  register in different places. Add each register where the critical path of the
  configuration before it says to. The next timing report then shows whether it cut that
  path, the control and bypass paths beside it included.

**A configuration is given as its lines,** one per class, and the build derives the
registers from them. Writing a line takes only the block names and where each cycle ends,
while each register stage stands for specific hardware: a register, or a cycle of a unit's
latency. Setting those registers one by one would take knowing the design, and keeping
them consistent by hand.

- **The parser fills one table from the lines.** `parse_configuration` in
  [`configurations.py`](../include/pypeline/riscv/configurations.py) fills a `CoreTable`,
  which is all a core reads: each register place and each unit's latency. Each multi-cycle
  core build prints the [normalized lines and their hardware](../include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations).
- **Execute's boundary registers come from the lines too.** Execute's wrapper uses an
  input register with `EXE$input |` and an output register when every line has a
  register stage right after execute. With
  [boundary registers](pypeline_guide.md#boundary-registers-around-an-auto_pipelined-call)
  around the `AUTO_PIPELINE` call, each boundary register is a knob of its own in the
  search for the most instructions per second, beside execute's internal latency.
- **The checks,** with an error quoting the relevant lines or naming a missing class:
  - every class has exactly one line;
  - each line lists the blocks of the classes it names, in order, from `PC` to
    `NEXT_PC`, each unit by its bare name or by its `$start` and `$end`;
  - each memory's own latency, one register stage, lies between its `$start` and `$end`
    on every line that uses it, a store's included; the register file's is one or none;
  - register stages go only where a register in the table above goes: at most one
    inside the PC stage and after `EXE$input`, execute or `WRITE_BACK`, and none after
    `DECODE`, `TRAP` or `NEXT_PC`;
  - a unit's latency is the same on every line that uses it;
  - every line has the same register stages after each block but execute, where the
    load and store lines may add the memory stage's input register; when the `other`
    line has execute's output register, every line has it
    ([Register stages on only some lines](#register-stages-on-only-some-lines));
  - load and store have the same register stages.
- **Each configuration has a name:** `CONFIGURATIONS` holds the lines, `TABLES`
  holds the parsed tables, and
  `-D CORE_CONFIG=NAME` picks one for each board top.

### Register stages on only some lines

**Every line has the same register stages, except after execute,** as StreamSoC's lines
do. There, a line with a memory access goes through the data memory's blocks and their
register stages, after the memory stage's input register when the configuration has one.
A line without one has a register stage there only as execute's output register, which
every line then has. The build stops with an error that quotes the lines otherwise
([Configurations](#configurations)).

The reason is static timing. A register stage on only some lines, at a place every line
passes, would build a register that those lines' classes wait at and the other classes
bypass. Such a register can cost its classes a cycle and still not raise the clock.
Making it raise the clock takes a split of the logic by class, which M6 adds only if a
measured critical path is one such a register would cut. An example: the 2-cycle
configuration of [Where the clock edges fall](#where-the-clock-edges-fall), with the IMEM
reading the PC register only after a branch or jump. The lines can't even write it:
`PC$start | PC$end` comes before `DECODE` knows the class, and the class that would decide
it is the previous instruction's. Branches and jumps would need a class of their own, and their
lines a register stage after `NEXT_PC`, which come only with that split. The load and
store line stays as it was.

- **The aim:** suppose the longest path of an instruction's last cycle runs from the
  register file's output, through the branch compare and the next-PC mux, to the IMEM's
  address. Only branches and jumps need the compare or a computed target for their next
  PC, so only they would wait a cycle at the PC register, and the other classes would
  keep their cycle counts.
- **What it would build:** the next-PC mux feeds the PC register, and a mux in front of
  the IMEM's address picks the PC register after a branch or jump, and the next-PC mux's
  output itself after any other class: the bypass. Three paths go through the next-PC
  mux:

  ```text
  register file -> branch compare -> next-PC mux -> PC register             branch, jump
  instruction's PC -> + 4 -> next-PC mux -> bypass -> IMEM address          the others
  register file -> branch compare -> next-PC mux -> bypass -> IMEM address  no class
  ```

- **Static timing analysis times all three.** It times every path between two
  registers, whatever a mux selects, since it can't know which instruction is in flight.
  No instruction uses the third path: branches and jumps don't take the bypass, and the
  others don't need the compare. Such a path is called a false path. This one is as long
  as the path the PC register was meant to cut, so the clock stays where it was, and
  branches and jumps pay their extra cycle for nothing.
- **What would make it work: a next-PC mux of the bypass's own.** For the classes that
  take the bypass, the next PC is PC + 4, or a trap's vector. A second next-PC mux, built
  for those classes only, feeds the bypass, and the first then feeds only the PC
  register:

  ```text
  register file -> branch compare -> next-PC mux -> PC register              branch, jump
  instruction's PC -> + 4 -> bypass's next-PC mux -> bypass -> IMEM address  the others
  ```

  The compare's path now ends at the PC register. This changes the hardware, not what
  the timing analysis sees of it: the false path is gone, not hidden. The second mux
  costs an adder and a mux.
- **In the source,** the core would call the single-cycle core's
  [`next_pc_mux`](../include/pypeline/riscv/rv32i.py) a second time, with decode's
  `pc_src` (PCSrc), which only jumps and branches set, tied to 0:

  ```python
  # Into the PC register, after a branch or jump: every class's next PC, which is
  # execute's result (a jump's target, or a branch's target or PC + 4) when pc_src is 1.
  next_pc = next_pc_mux(decoded, alu_result, pc_plus4)
  # To the IMEM's address, around the PC register, after any other class: the same
  # mux with pc_src tied to 0, which leaves PC + 4. Execute's result, and the branch
  # compare behind it, are then off this path.
  bypass_decoded: decoded_t = decoded
  bypass_decoded.pc_src = 0
  bypass_next_pc = next_pc_mux(bypass_decoded, alu_result, pc_plus4)
  ```

  The second call's result is right for every class that takes the bypass, whatever
  synthesis does with it. Synthesis then removes the mux input the constant can't
  select, and the configuration's timing report shows whether the compare's path to the
  IMEM's address is gone.
- **The trap unit splits too.** A trap's vector (`mtvec`) and MRET's `mepc` replace the
  next PC on either route, so the bypass's next PC goes through the trap unit's choice as
  well. That choice reads the full next PC, to fault a jump or branch to a misaligned
  target, so it would put the compare back on the bypass. The trap unit's pure decision
  would then get a second instance with `pc_src` tied to 0, and its CSR update stays one
  instance ([When an instruction finishes](#when-an-instruction-finishes)).
- **Not a timing constraint:** a false-path constraint would take the third path out of
  the timing report and leave it in the hardware. It is right only if no instruction ever
  takes that path, which no tool checks, and a wrong one fails only on the board. The
  build writes no such constraints.
- **Each place needs its own split** of the logic by class. At the PC register, the
  bypass's classes need only PC + 4. For a register stage right before execute on the
  load and store lines only, loads and stores would need an address adder of their own,
  fed from the register, so that the data memory's address no longer comes out of
  execute.
- **When it would be worth it:** a configuration's cycles per instruction count only its
  longest line ([Configurations](#configurations)), so a register stage on shorter lines
  costs nothing in the count. In the example, the load and store line is the longest, at
  3 cycles. Waiting at the PC register only after a branch or jump brings their lines to
  3 as well, and the count stays at 3, where `PC$start | PC$end` on every line makes it 4.
  If the compare's path to the IMEM's address is a configuration's critical path, that
  split is the change to make.
- **Around the data memory, the lines part and rejoin.** From execute, a load's or
  store's line goes through the data memory's blocks to `WRITE_BACK`, and the others' go
  straight there. When a load's line has register stages there, a value from execute
  reaches `WRITE_BACK` and `NEXT_PC` through registers on a load's line and without them
  on an add's: a register and a bypass again. No path is false there while each route
  carries only paths its own classes use: an add uses execute's path to write-back, and
  only loads and stores reach the data memory.
- **Register stages are checked by place, not only by count.** `EXE | WRITE_BACK`
  beside `EXE MEM$start | MEM$end WRITE_BACK` has one register stage between execute and
  write-back on each line. But the first is a register on execute's result, and the
  second is the data memory's latency, with the memory's address still coming out of
  execute in the same cycle. No memory line shares the first register, so it would be a
  register of the other route's own. The first cores reject that shape, and build such
  a register only if a measured path calls for it.

### A latency the build picks

The first cores fix execute's latency in the lines, as `AUTO_PIPELINE(latency=N)`. An
`AUTO_PIPELINE` without `latency=` gets the fewest registers that meet the clock goal
([Controlling the latency](pypeline_guide.md#controlling-the-latency-latency-start_latency-max_latency)).
The goal then picks execute's latency, and the lines set only the other register stages.
What that would mean:

- **The lines** write `EXE$start * EXE$end`: as many register stages as the build picks,
  on every line. The cycles per instruction are known only after the build. M6 reads the
  latency the build verified from its
  [`latency_profile.json`](SWEEP_DESIGN.md#5-latency-memory), fills in the register
  stages, and checks them against the request-to-response cycles a simulation of the
  built hardware shows, boundary registers included.
- **The cores don't change.** Both wait for execute's output `valid`, which the wrapper
  carries through the pipelined function beside the data, so the pipeline delays it by
  whatever latency it gets. Nothing reads `.latency`, so the build needs no extra
  elaboration pass ([the pass report](pypeline_guide.md#the-pass-report)). Nor does the
  firmware change: its inputs never include pipelining results ([Principles](#principles)).
- **One configuration can serve both boards:** the Arty's build at 100 MHz picks more
  registers than the pico-ice's at 12 MHz, from the same lines.
- **Goal 1 takes one build per board,** though one of several synthesis runs. At the pin
  clock, the build finds a latency that meets it, then retries with fewer registers, two
  more runs by default ([`--pipeline_min_effort`](SWEEP_DESIGN.md#6-command-line)).
  - That doesn't prove the fewest, as a scan of fixed latencies does with a build for
    each, and it varies only execute, inside the lines' other register stages.
  - If a passing trial is missing from the verdict, `sweep_history.json` shows it
    ([#381](issues_inventory.md#issue-381)).
- **Goal 2's knob becomes the clock goal.** A fixed latency takes one build, whose
  estimate gives the instructions per second. With the latency picked, each clock goal
  tried is a timing sweep of several synthesis runs, which gives the goal's latency and
  so its cycles per instruction. A scan of fixed latencies stays the cheaper way to find
  goal 2's best.
- **The input and output registers stay a knob.** With them, the pipeline's paths start
  and end at registers, and the latency the build picks covers the ALU and the branch
  compare. Without them, the paths from the register read, and out to write-back, the
  next PC and the data memory's address, run through the pipeline's first and last
  stages, and the build's timing counts them when it picks the latency.
- **The build adds registers only inside execute.** When the critical path lies
  elsewhere, such as the memory map's address decode or the path from the IMEM to the
  register file's read address, the build stops and names the function on the path, and
  a register stage elsewhere in the lines is the fix. A block made a unit
  ([A latency for any block](#a-latency-for-any-block)) can take a picked latency too.
- **Native simulation:** a plain native run reads a picked latency as 0, so execute
  responds in the cycle it is asked. The ISA tests still pass, since the cores wait for
  `valid`, but the cycle counts differ from the hardware's. The bench's comparison of a
  board's run report with native simulation then needs the built latency
  ([Simulating a testbench on built hardware](README.md#simulating-a-testbench-on-built-hardware)),
  and GHDL checks the built depth too. If the SoC's `soc()` reaches a
  `@pipeline_latency` function, [#379](issues_inventory.md#issue-379) applies.
- **Precedent:** the synthesis test `sweep_fsm_auto_pipeline_test.py` sweeps a `Reg`
  FSM with an `AUTO_PIPELINE` region inside, boundary registers around it and a `valid`
  beside the data: the FSM core's shape around execute. A CPU-sized design is still
  untried ([Measuring and testing](#measuring-and-testing)).
- **Later, pipelined cores** would read `.latency` to size their hazard checks and
  forwarding paths. Each latency the build picks then costs an elaboration pass.
- **Configurations of their own:** a configuration has a picked latency only where its
  lines write `*`, and every fixed-latency configuration stays. After the scans of fixed
  latencies, each board's chosen configuration gets a named twin with `*` in place of
  execute's register stages. M6 builds each twin and records the latency the build picks
  beside the scan's. A board top uses a twin only if it wins its goal's search.
- **How well the build picks:** at each board's pin clock, the build's pick is compared
  with the fewest registers the scan found to meet it. For goal 2, clock goals swept
  around the scan's best estimate are compared with the scan's best instructions per
  second. The aim is a build whose picks match the scan's, so that `*` finds a
  configuration's best by itself. A shortfall is recorded with its `sweep_history.json`,
  and one that comes from the sweep goes through the issues inventory
  ([Principles](#principles)).

### A latency for any block

The first cores give only the units a `$start` and an `$end`: `FETCH`, `REG_RD`, `EXE`
and `MEM`. `DECODE`, `WRITE_BACK`, `TRAP` and `NEXT_PC` are combinational blocks. A later
phase lets a configuration give a block a latency, as execute has. A line then lists the
block's `$start` and `$end`, with the register stages of its latency between them, such
as a decode with one register:

```text
PC FETCH$start | FETCH$end DECODE$start | DECODE$end REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC
```

- **The wrapper is execute's** ([Handshakes](#handshakes)): the block's logic is a pure
  function, called through `AUTO_PIPELINE(latency=N)` behind stream-interface ports,
  with the `valid` beside the data. The latency is fixed, but the core waits for the
  wrapper's `valid`, as it would for a unit whose latency varies, and never reads
  `.latency`. [A latency the build picks](#a-latency-the-build-picks) then applies to
  the block as it does to execute.
- **Only pure logic takes the wrapper.** `DECODE` and `WRITE_BACK` are pure. `TRAP`
  holds the CSRs, which change once per instruction
  ([When an instruction finishes](#when-an-instruction-finishes)). If a critical path
  runs through it, its CSR reads and pure decision logic are split from that one update
  first, and only the pure part takes a latency. `NEXT_PC` only applies the decision, to
  the register file and the next PC, and has no logic of its own to pipeline.
- **The FSM core's state already has room for it:** its `stage` enum names the block,
  and its `is_start` flag, which a combinational block leaves unused, tells the block's
  `$start` from its `$end` ([Two coding styles](#two-coding-styles)). Made a unit, the
  block's code splits around the wrapper's call: its `$start` sends the request, and its
  `$end` waits for the response. The enum and the table stay as they are.
- **The staged core moves the block into a stage of its own,** built by the stage factory
  with the wrapper as its unit. A `DECODE` with a latency, say, gets a stage before the
  one with the register file.
- **A line that lists a block without `$start` and `$end` keeps it combinational,** so
  the lines written for the first cores stay valid. A block has a latency only in the
  configurations whose lines give it one, each named apart, and the others build as
  before.
- **The register read waits for `DECODE$end`.** The lines list the blocks in a fixed
  order, so a decode with a latency puts the register read after it, at the cost of a
  cycle, though the register file's addresses come straight from the instruction
  ([Where the clock edges fall](#where-the-clock-edges-fall)). Letting a line overlap
  the two is a change of its own, made only if a measured configuration calls for it.
- **Both goals' searches then cover it:** each block's latency is one more knob beside
  execute's, tried where the critical path of the configuration before it runs
  ([Configurations](#configurations)).

### Two coding styles

M6 writes two multi-cycle cores, as examples of two coding styles that Pypeline supports.
The single-cycle core follows the textbook's single-cycle processor, but neither of these
is *the* multi-cycle core: each is one of many ways to build one. Both take the same
configurations, units and stage logic, and both use valid/ready handshakes
([Handshakes](#handshakes)). They differ in where the control lives:

- **FSM style:** one function with an explicit state register, as StreamSoC's core is
  written: an enum of the blocks' names, and a flag that tells a unit's `$start` from
  its `$end`.
- **Staged style:** a chain of stage functions wired by an interface function, each stage
  holding the instruction for its own register stages. No state register names the step:
  each stage's `holding` bit says whether it holds the instruction.

The FSM style is [`fsm_core.py`](../include/pypeline/riscv/fsm_core.py) and the staged
style [`staged_core.py`](../include/pypeline/riscv/staged_core.py). Both take every
named configuration.

**Shared by both:**

- **The units,** with stream-interface ports ([Handshakes](#handshakes)), which
  `make_core_units` in [`multi_cycle.py`](../include/pypeline/riscv/multi_cycle.py)
  builds for both cores: the IMEM (`make_stream_ram`), the register file
  (`make_register_file`), execute (`make_pipelined_unit`), and the data memory with the
  core's device port behind it (`make_data_memory`). For a core built with a map,
  `make_mapped_core` joins that port to `make_mem_map_stream`. The stalled-load fixture
  connects its test device directly to the port.
- **Each unit is instantiated once, outside any `if`,** as StreamSoC uses its units. A
  unit that a cycle doesn't use gets a request with `valid` 0. A use of a function with
  state under an `if` would clock-enable its instance for the cycles the condition holds
  ([Clock enable via `if` around a call](pypeline_guide.md#clock-enable-via-if-around-a-call)):
  that works, but it makes the hardware hard to see from the source.
- **The stage logic** in [`stage_logic.py`](../include/pypeline/riscv/stage_logic.py):
  `check_fetch_address`, `route_load_store`, `extend_load` and `check_mem_access`, which
  the single-cycle core's `fetch_stage` and `memory_stage` use around their memories too
  ([What it reuses](#what-it-reuses)).
- **A CPU's two loops:** the next PC back to the PC register, and the register write
  back to the register file. Each is a `Feedback`, written by hand in the FSM core and
  generated by the staged core's interface function, so the source keeps the textbook's
  order and the register file's instance stays where its read response is used.
  StreamSoC's write-back reaches the register file's write port that way
  (`#pragma FEEDBACK reg_wr_addr`), as do the single-cycle core's `next_pc` and
  `rd_write`.
- **When an instruction finishes:** the same order of decisions and the same rules for
  faults, halts and the exit store
  ([When an instruction finishes](#when-an-instruction-finishes)).
- **One holder per instruction at each clock edge.** With one instruction in flight,
  exactly one place holds it at each edge: a stage's register, or the FSM's state with
  the context saved for a unit's response. Several blocks can see a `valid` in one cycle,
  as a same-cycle transfer passes through them, and a unit's late `valid` belongs to the
  instruction whose context was saved with its request. Assertions count instructions at
  edges, not `valid`s.
- **Fetch sends the next PC as soon as the lines allow:** in the cycle the last
  instruction finishes, or the cycle after with `PC$start | PC$end`. With one instruction
  in flight, fetch is always waiting when the IMEM responds, so the IMEM's response `ready` stays 1,
  and with `make_stream_ram`'s clock enable its request `ready` is 1 too. Fetch keeps the
  PC and any fetch fault beside its request, and replaces them on the edge that takes the
  response and sends the next PC. Only the reset's release and an instruction's
  finish give it a new PC.
  - So no `ready` or `valid` loops around the ring combinationally, which Vivado would
    report as a timing loop ([#318](issues_inventory.md#issue-318)). Both styles' GHDL
    runs and Vivado's loop report check that
    ([Configurations tried](#configurations-tried)).
  - The shortest loop shows it: a one-cycle IMEM, a combinational register file and
    execute, and the next PC straight to the IMEM. Cycle 0 sends the reset vector, A.
    Cycle 1 takes A's instruction, finishes A and sends B's PC, and cycle 2 finishes B. A
    fetch that took a PC only when it held nothing at the start of a cycle would send B
    in cycle 2, a cycle late.
- **Reset and halt.** A synchronous reset cancels pending requests and responses,
  `valid`s and saved PCs, and the release starts exactly one fetch at `layout.imem_base`.
  - The memories and the register file keep their contents, as in the single-cycle core
    ([Address map and reset](../include/pypeline/riscv/pypeline_riscv_guide.md#address-map-and-reset)).
    A RAM write accepted before the reset survives it. None happens on the reset's edge.
  - A device that responds late shares the reset, or drops its old response before it
    takes a new request. A stale response never finishes the first instruction after a
    reset.
  - A halted core sends no request, and its devices go on running.
- **The source's known issues:** the table is built in the factory's Python, and the
  cores read it only in compile-time `if`s, which build no mux. A value chosen at run
  time is declared before the `if`s ([#411](issues_inventory.md#issue-411)), and each
  handwritten `Feedback` gets a value in every cycle, outside the `if`s
  ([#192](issues_inventory.md#issue-192)). An interface has one consumer
  ([interface functions](pypeline_guide.md#interface-functions-write-feedforward-get-the-reverse-wired)),
  and an interface function feeds back only ports, not a plain value used before the
  call that produces it ([#454](issues_inventory.md#issue-454)). So the
  register file's write port is an interface whose one field is a plain stream, and a
  stage keeps a stream's plain payload in its own registers.

**The FSM style: one function with a state register.** It is also the textbook's
multicycle processor: a controller FSM over the datapath's blocks, whose states depend on
the instruction (Harris & Harris, *Digital Design and Computer Architecture, RISC-V
Edition*, section 7.4).

- **It ports `fsm_riscv_decl.h` nearly line for line.** A Pypeline `Reg[T]` reads back a
  value written earlier in the same call, as StreamSoC's `static` and wire pairs do, so
  each pair becomes one `Reg`. A same-cycle transition is the same assignment to `state`.
- **The state register holds two fields:** `stage`, an enum of the blocks' names without
  `$start` and `$end` (`FETCH`, `DECODE`, `REG_RD`, `EXE`, `MEM`, `WRITE_BACK`, `TRAP`,
  `NEXT_PC`), and `is_start`, a flag that tells a unit's `$start` from its `$end`. A
  combinational block, such as `DECODE` in the first cores, leaves the flag unused. So
  any block can take a `$start` and an `$end` with no new state
  ([A latency for any block](#a-latency-for-any-block)).
- **Each block is a state, in source order:** `EXE$start` is `EXE` with `is_start` set.
  - A unit's `$start` presents its request until the unit accepts it (`valid` and
    `ready`), and goes on to its `$end` in the cycle it does: the same cycle, when the
    unit is ready. The `$end` waits for the response's `valid`. That `valid` counts the
    register stages between the two, and the unit's output registers
    ([Handshakes](#handshakes)).
  - At the PC, memory input and write-back registers the core builds itself, the
    transition between blocks waits for the next cycle. The other transitions take
    place in the same cycle when the unit is ready.
  - The table gives each such transition as a constant, read in a compile-time `if`
    inside the branch for the classes whose line has it. With the memory input
    register, the request logic reads the saved ALU result. Other instructions can
    still pass the live result straight to write-back.

  ```python
  if exe_taken:  # EXE$end: execute's response is valid
      alu_result = ex.resp_if.stream.data
      if decoded.mem_read | decoded.mem_write:
          next_state = cpu_state_t(cpu_stage_t.MEM, is_start=1)  # MEM$start
          if not table.mem_input_reg:  # a constant: no register stage before MEM$start
              state = next_state  # MEM$start's block, below, runs in this cycle
      ...
  ...
  state = next_state  # the last line: the next cycle's state
  ```

- **Each unit's instance sits between its `$start` and `$end` blocks,** outside their
  `if`s, as StreamSoC's memories do ([StreamSoC's core](#streamsocs-core)). In a cycle
  with no `$start` presenting a request, the instance gets `valid` 0.
- **The next PC reaches the PC register through a `Feedback`, and with bare `PC` it
  also reaches the IMEM's address,** as StreamSoC's register write reaches the register
  file. The blocks stay in the textbook's order, the PC register and `FETCH$start` first.
  Only `FETCH$start`'s move to `FETCH$end` sits last: with bare `PC`, `NEXT_PC` starts
  the next fetch in its own cycle.
- **Skipping a unit is one assignment,** as in StreamSoC.
- **Native simulation runs only the branch an `if` takes,** so each cycle runs only its
  own blocks' code. That may offset the extra cycles per instruction
  ([Simulation and test cost](#simulation-and-test-cost)).
- **Costs:**
  - The whole core is one function, with its control interleaved through the datapath.
  - Every block sits in an `if`, so [#411](issues_inventory.md#issue-411)'s workaround
    applies throughout: declare each local before the `if`s.
  - The stage enum is binary-encoded. StreamSoC's notes list one-hot states as a timing
    idea to try.
  - A cycle can pass through several state blocks. The instruction trace prints
    the completed instruction at `NEXT_PC`.

**The staged style: stage functions wired by an interface function.** Five stages, each
an interface function whose ports are stream interfaces ([Handshakes](#handshakes)):
the instruction in and out. A stage with a unit instantiates it beside the stage's
control, which `make_stage` builds:

| Stage | Blocks | Unit |
|---|---|---|
| `fetch_stage` | `PC`, `FETCH$start`, `FETCH$end` | The IMEM |
| `decode_stage` | `DECODE`, `REG_RD$start`, `REG_RD$end` | The register file |
| `execute_stage` | `EXE$start`, `EXE$end` | Execute |
| `memory_stage` | `MEM$start`, `MEM$end` | The data memory, with the device port behind it |
| `write_back_stage` | `WRITE_BACK`, `TRAP`, `NEXT_PC` | The trap unit. It sends the register write to the register file and the next PC to fetch |

- **Each stage holds an instruction for its own register stages, and passes it on
  otherwise.** An instruction whose line lists the stage's unit starts the unit, waits in
  the stage for the unit's `valid`, and leaves with the response. Any other passes
  through in the same cycle, as an `add` passes through memory. The stages the core
  builds itself hold the instruction for a clock edge where the line calls for it.
  With `PC$start | PC$end`, fetch holds the next PC before the IMEM reads it. The
  memory stage's input register holds a load or store before the data memory gets it.
  The write-back register holds the default result before trap selection.
- **That hold is all the control the chain needs.** `make_stage` builds it: a register
  for the instruction (`held`), a bit that says the stage holds one (`holding`), a bit
  that says its unit accepted the request (`sent`), and a few muxes. Its hooks are
  combinational: `arrival_logic` forms what the stage holds from the arriving
  instruction, `request_logic` the unit's request, and `response_logic` the instruction
  out from the unit's response, and `delay_request` picks the instructions that wait a
  clock edge before their request. The memory input register also selects
  `request_from_register`, so the memory request reads the held instruction. An
  instruction that skips memory can still pass through to `response_logic` in its
  arrival cycle. The `sent` bit tells an instruction waiting for its
  unit to accept the request from one waiting for the response: a unit can be busy, and
  can respond late. With one instruction in flight, the stages' `holding` bits are a
  one-hot state register: the same FSM as the FSM core's, encoded one-hot, but with no
  state register in the source.
- **No stage reaches into another.** Trap causes travel with the instruction to the trap
  unit in write-back: a fetch fault from fetch, an illegal instruction from decode, a
  misaligned or unmapped access from memory. The register file and the next PC are the
  two loops above.
- **Fetch holds the reset vector at reset.** Its instruction register gives the
  core's `pc`, including in the completion cycle and after halt. Fetch uses the
  stage factory's registered-response path. Its `$end` reads the held PC and
  the IMEM response, so the arriving next PC has no combinational path to
  fetch's output. Fetch takes the next PC in the cycle it passes the held
  instruction onward, when the shortest loop completes it in that same cycle.
- **The wiring is an [interface function](pypeline_guide.md#interface-functions-write-feedforward-get-the-reverse-wired):**
  five straight-line calls in dataflow order, one per stage. Each stage, also an
  interface function, uses its unit's response before the line that instantiates the
  unit, and fetch and decode use write-back's next PC and register write before
  write-back's line. Each of these becomes a generated `Feedback`.
- **Write-back is written by hand.** It holds no instruction: it completes each one in
  the cycle it arrives. Its trap unit's instance acts only while an instruction
  completes, and it sends the register write and the next PC. The stage factory
  implements each stage's `ready` from its hold register; fetch also uses the
  registered IMEM response to take the next PC as it passes its instruction on. The
  register write is a plain stream, which never stalls.
- **The ring needs no extra cut,** since the IMEM's request `ready` is a constant 1 and
  its response's `valid` comes from its registered read (Shared by both, above).
- **Native simulation:** a stage can put its pure logic under an `if` on holding or
  receiving an instruction, so idle stages skip their code, as the FSM core skips other
  states' blocks. Its unit's instance stays outside the `if`.
- **Costs:** an instruction register in each stage with a unit, the hold's muxes, and the
  ports between each stage's control and its unit. See the
  [measured comparison](#comparing-the-styles).

**Not suited:**

- **The single-cycle core under [`MULTI_CYCLE[N]`](pypeline_guide.md#multi-cycle-paths-multi_cycle),**
  advancing every N cycles. `MULTI_CYCLE` needs Vivado, so it does nothing for the
  pico-ice, and the core's memories would still read combinationally, which the UP5K's
  can't.
- **`AUTO_FSM`** saves area by sharing units across states, which is not a goal here, and
  it takes only a pure function.

### Handshakes

- **valid/ready at every unit and between stages,** as StreamSoC's data memory has. Every
  unit takes a request stream and gives a response stream, so a unit can be busy or
  respond late with no change to the core. With one instruction in flight, `ready`
  between stages never holds a second instruction back. It stays anyway, for units that
  can be busy and for pipelined cores later.
- **Every handshake is a Pypeline stream interface,**
  [`make_stream_interface(T)`](pypeline_guide.md#the-stream-interface-validready-handshaking):
  `data` and `valid` forward, `ready` back. Each port is the interface's two halves under
  one `_if` name, as `make_stream_ram`'s ports are. No port of a core, a unit or a stage
  carries a `valid` or a `ready` outside such an interface. A port that never stalls is
  a plain stream, with no `ready`: the register file's write port, and the response of
  the core's device port, which the core is always waiting for. A request holds its
  `valid` and its payload until it is accepted, and a response until it is taken.
- **One response per accepted request,** a store's and a miss's included.
- **The memories:** `make_stream_ram`, which uses `ready` as a clock enable, so a stalled
  port holds its read.
  - A write responds too. Its response echoes the request, write enables included, with
    the word as it was before the write. The data memory gives it as the store's
    response, and never as a load's. `make_register_file` keeps its RAM's write
    responses to itself, and its write port takes a plain stream.
  - Both multi-cycle cores keep every response's `ready` at 1: the IMEM's, the register
    file's read port's, execute's and the data memory's. StreamSoC similarly ties its
    data memory's `ready_for_outputs` to 1. The units themselves honor `ready`, so other
    designs can stall them. At zero latency a port's request `ready` follows its response
    `ready`, so a core that waited for the request to be accepted before raising the
    response's `ready` would deadlock. A unit at zero latency responds in the request's
    cycle, and the register file's two read ports take their requests together.
- **Execute:** [`make_pipelined_unit`](../include/pypeline/riscv/multi_cycle.py)
  puts stream-interface ports on an `AUTO_PIPELINE` call to
  [`ex_unit`](../include/pypeline/riscv/multi_cycle.py), as
  StreamSoC's `GLOBAL_PIPELINE_INST_W_VALID_ID` puts `_in_valid` and `_out_valid` on its
  execute. The call takes `latency=N` at first, and later perhaps
  [a latency the build picks](#a-latency-the-build-picks).
  - The wrapper carries `valid` through with the data and never reads `.latency`.
  - It keeps one request in flight: its request `ready` is 0 from the cycle it accepts a
    request until the result is taken. A `ready` passed through the pipeline couldn't
    stop a result already in it ([#122](issues_inventory.md#issue-122)), so a one-entry
    buffer holds a result its consumer isn't ready for: the place for the result,
    reserved before the request.
  - The cores keep its response `ready` at 1. With one instruction in flight, the stage,
    or the FSM, is waiting when the result comes, as StreamSoC's FSM is for its execute,
    and for its data memory, whose `ready_for_outputs` it ties to 1. The buffer then
    never loads, and synthesis removes it. An assertion checks that the result is taken
    in the cycle it comes, even when the data memory's request then waits for `ready`.
  - Execute's output register is a `Reg` after the call
    ([boundary registers](pypeline_guide.md#boundary-registers-around-an-auto_pipelined-call)),
    there when the lines have its register stage ([Configurations](#configurations)).
  - The cores count it through the wrapper's `valid`, as they count its latency: the FSM
    core doesn't wait at that register stage, and the staged core puts no register
    between its stages there.
- **The core's device port uses StreamSoC's handshake.** When a core is built
  with a map, `make_mapped_core` connects that port to
  [`make_mem_map_stream`](../include/pypeline/cpu/mem_map.py).
  The map keeps its single-cycle port, which responds in the request's cycle, and the
  single-cycle core keeps using it. The adapter gives it a request stream interface,
  `make_stream_interface(mem_map_req_t)`, and a response one, in `make_stream_ram`'s
  port shape. StreamSoC's request `valid` and `ready_for_inputs`, and its response
  `valid` and `ready_for_outputs`, are the streams' `valid` and `ready`. The core takes
  the response as a plain stream, and `make_mapped_core` ties the map's response `ready`
  to 1. The data memory puts the data RAM and the map behind one port, so the two look
  the same to the memory stage.
  - The default adapter has one cycle between request acceptance and response, as
    StreamSoC's has. The example SoC registers the request before address decode and
    responds two cycles after acceptance, adding one cycle to each MMIO access. It
    samples request-associated status at the input handshake; independent device
    streams retain their own handshakes.
  - With one access in flight, the data memory takes the response from where its
    request went, the data RAM or the map, and the core keeps what the response needs
    from its request: the address's low bits, the access's width and signedness.
  - An unclaimed access (`addr_is_mapped` 0) writes nothing.
- **Every store waits for its response,** as StreamSoC's stores do, so a store's line has
  the data memory's latency between `MEM$start` and `MEM$end`
  ([Configurations](#configurations)).
  - The response is where a store inside a device's window learns that no device claims
    it, and where the exit store's halt comes
    ([When an instruction finishes](#when-an-instruction-finishes)). A store that went on
    when accepted would have sent the next fetch before either.
  - Against a store that goes on when accepted, it costs each store in a program a
    cycle, but no configuration's count, since a load's line is as long.
  - A device that finishes a write after accepting it, such as an AXI window of
    [StreamSoC gap 2](pypeline_stream_soc_gaps.md#2-shared-resource-bus-and-axi-memory-mapped-library),
    responds when it has.

### When an instruction finishes

The two cores must agree on when an instruction is finished, even where a short program
can't tell them apart. Both settle it in the single-cycle core's order, whatever the
names on the lines:

1. **Candidates first.** `WRITE_BACK`'s result mux gives the candidate register write,
   and its [`next_pc_mux`](../include/pypeline/riscv/rv32i.py) the candidate next PC. The
   instruction keeps its PC, its word, its operands and its faults until then.
2. **One decision.** The [trap unit](../include/pypeline/riscv/traps.py) takes the
   candidates and returns the final register write and next PC, as it does in the
   single-cycle core. Called every cycle, as every unit is, it gets `running` 1 in one
   cycle only: the instruction's `TRAP`, when its result or fault is final. It updates its
   five CSRs then. A second active cycle would repeat the update: a CSRRW of 42 into an
   `mscratch` of 0 reads 0 the first time and 42 the second. With traps off, `TRAP`
   applies the single-cycle core's
   [halt rules](../include/pypeline/riscv/pypeline_riscv_guide.md#core-and-device-port)
   instead.
3. **One effect.** `NEXT_PC` applies the decision once.
   - The register file gets the final write, and none for a bubble, a trap or `rd` 0.
   - The next PC goes on. On a halt, the core keeps the PC it stopped at. If the next
     fetch can't start yet, the core keeps its PC, and doesn't run the finished
     instruction again.
   - Memory effects happen once, at the accepted access ([Handshakes](#handshakes)), and
     nothing here repeats them. A load to `x0` still makes its access, and can fault.

Writing the register file at `WRITE_BACK`, before `TRAP`, would commit a faulting JAL's
link register, and a next-PC mux after `TRAP` would overwrite a trap's or an MRET's
redirect.

**Faults:**

- **Decode's illegal-instruction flag is a candidate too.** Base `decode` marks CSRRW,
  MRET and WFI illegal, and the trap unit accepts them when traps are on. Neither core
  acts on the flag before `TRAP`.
- **A fault found before the data memory sends it no request:** a misaligned address, one
  outside both the RAM and the MMIO regions, or a fetch fault, after which the ROM word
  may read as a store. The instruction skips the unit as an `add` does, and reaches
  `TRAP` without waiting for a response to a request that never went out.
- **An access inside a device's window faults only in its response,** when no device
  claims it (`addr_is_mapped` 0). That is why stores wait for theirs
  ([Handshakes](#handshakes)). For example, a store to the hole at `tohost + 8` that
  [`riscv_trap_test`](../src/tests/pypeline_tests/inst/riscv_trap_test.py) keeps unmapped,
  with traps on, takes cause 7 with `mepc` at the store, writes no device, and the next
  instruction doesn't run before the handler. The
  [test's assembly](../src/tests/pypeline_tests/inst/riscv_trap_design.S) checks both
  a load and a store to that hole.

**The exit store:**

- **The default mailbox gives its verdict in the store's cycle.**
  [`make_tohost_device`](../include/pypeline/riscv/tohost.py) asserts `halt`, prints
  the exit line and checks it in that cycle. The single-cycle core finishes the store
  in that cycle too. Two cycles later it calls `sim_finish()`, and both simulators
  [finish that cycle](pypeline_guide.md#sim_assert--sim_finish--simulation-control).
- **An M6 core finishes it at the response.** Build the mailbox with
  `end_at_completion=True` and drive its `completed` input with the core's completed
  event so the last trace record appears with the verdict and the registered run report
  can follow it.
- **What a run ends with:** one exit line, one last instruction record at the store's PC,
  and no next fetch. A test whose mailbox doesn't end the simulation also checks several
  halted cycles. The [stalled-load fixture](../src/tests/pypeline_tests/inst/riscv_stalled_load_test.py)
  checks the port after halt. The [console fixture](../src/tests/pypeline_tests/inst/riscv_console_test.py)
  keeps its mailbox apart from the simulation's end.

### Memories

- **All three on a clock edge:** `make_stream_ram(read_latency=1)` for the IMEM and the
  DMEM. The register file's `read_latency` is part of the configuration: 1 for block RAM,
  0 for LUT RAM on the Arty or flip-flops on iCE40.
- **The sizes the searches build,** in the full SoC:
  - on the Arty, 64 KiB of IMEM and 32 KiB of DMEM with traps, at 100 MHz;
  - on the pico-ice, StreamSoC's 4 KiB and 2 KiB without traps, at 12 MHz. A build with
    traps there is a fit result, recorded apart.
- **On the Arty,** the A7-100T's block RAM holds StreamSoC's 64 KiB of IMEM and 32 KiB of
  DMEM with room to spare.
- **On the pico-ice,** the IMEM and the DMEM go in EBR, 15 KiB in all
  ([Memories on iCE40](#memories-on-ice40)).
  - A register file in EBR takes four of the 30. An EBR has one read port and is at most
    16 bits wide, so two 32-bit read ports need two pairs.
  - In flip-flops it takes about 1,000 of them, as in the single-cycle core, which fits.
- **Initial contents:** every memory M6 uses takes its initial contents from the
  bitstream: block RAM and LUT RAM on the Arty, EBR and flip-flops on the pico-ice. Only
  the UP5K's SPRAM can't, and M6 doesn't use it.
  - SPRAM would matter only past EBR's 15 KiB. A DMEM there needs startup code to fill it
    from a readable image, and an IMEM there needs loading at run time
    ([Deferred](#deferred)).
  - Yosys maps the FSM core's IMEM, DMEM, register file and console FIFOs to EBR
    on the pico-ice measurement and board tops ([Configurations tried](#regfile_bram)).
    `make_ram` writes the initial words as a VHDL signal's initial value, as the C
    front end's registered-read RAMs do for StreamSoC's pico-ice firmware. The
    [pico-ice bench run](../examples/pypeline/pico_ice/riscv/README.md#the-multi-cycle-cores)
    checks that the board boots the firmware from EBR.
- **Check what each build infers:** each memory's block RAM count in the synthesis report,
  and its byte writes. An overall count includes the console's FIFOs.
- **Bring-up images and capacity checks stay apart.**
  - The boards' checklist programs
    ([Arty](../examples/pypeline/arty/riscv/README.md#checklist),
    [pico-ice](../examples/pypeline/pico_ice/riscv/README.md#checklist)) check readiness
    for M7, `traps.c` the traps, and `checksum.c` initialized data that isn't zero.
  - [`software/capacity.c`](../examples/pypeline/riscv/software/capacity.c) builds
    the memories at the sizes above, fetches the last word of IMEM, and stores to
    and loads from the last word of DMEM and the word half a memory below it.
    A short ROM padded to size can lose most of its logic to
    [specialization](#measuring-the-hardware). The Arty's single-cycle IMEM maps
    to LUT logic as a ROM, as shown in [Configurations tried](#configurations-tried).
  - The first bench run checks the loaded contents, apart from the fit.

### What it reuses

See [The single-cycle system](#the-single-cycle-system).

- **The datapath's functions:**
  - The stateless `rv32i` functions, unchanged.
  - [`stage_logic.py`](../include/pypeline/riscv/stage_logic.py) supplies the pure logic
    around the IMEM and the data memory: `check_fetch_address`, `route_load_store`,
    `extend_load` and `check_mem_access`. Both coding styles use them, as do the
    single-cycle core's `fetch_stage` and `memory_stage` around its combinational
    memories.
- **The trap unit,** at `TRAP`, active once per instruction
  ([When an instruction finishes](#when-an-instruction-finishes)). The faults it handles
  travel with the instruction from the blocks that find them.
- **Everything around the core:** the memory map and devices, the firmware build, the ISA
  test registrations, and the example's devices and pin files. M6 calls
  `make_mem_map_stream` for the map's [stream ports](#handshakes) and
  `make_tohost_device(end_at_completion=True)` for the
  [exit store](#when-an-instruction-finishes).
- **Starting points from the C front end:** the FSM core above; `mem_decl.h`'s
  registered-read memories and `riscv_dmem()`; and the legacy mem map module's `valid`
  and `ready` signals, which the single-cycle port left out.
- **Location:** [`fsm_core.py`](../include/pypeline/riscv/fsm_core.py),
  [`staged_core.py`](../include/pypeline/riscv/staged_core.py),
  [`cores.py`](../include/pypeline/riscv/cores.py),
  [`multi_cycle.py`](../include/pypeline/riscv/multi_cycle.py),
  [`configurations.py`](../include/pypeline/riscv/configurations.py) and the common
  [`trace.py`](../include/pypeline/riscv/trace.py) live in `include/pypeline/riscv/`,
  beside `single_cycle.py`. `multi_cycle.py` also holds execute's stream ports, and
  `configurations.py` holds the configuration parser. The library guide presents the
  cores as examples of the two styles.

### Measuring and testing

**In this order:**

1. **The reference first.** For each change to the shared stage logic
   ([What it reuses](#what-it-reuses)), save the single-cycle core's `RISCV_TRACE` traces
   of fixed ELFs before the change and compare them line for line after it. Keep the
   core's own checks passing. Two cores that share a changed decoder or lane shifter can
   agree on the same error. Repeat this comparison in every phase that changes the
   shared logic.
   - `rv32ui/ld_st` with and without traps, and every `rv32mi` program in `TRAP_ISA_TESTS`.
   - The example's checksum with and without traps, `traps.c`, `compute.c`, `loopback.c`,
     `hello.c` and `blinky.c` (`BLINK_CYCLES=32`, 160 cycles).
   - `riscv_halt_test`, `riscv_reset_test`, `riscv_trap_test` and `riscv_mmio_fields_test`.
2. **Both cores on `REGFILE_BRAM`.** The IMEM, the register file
   and the data memory read on a clock edge, execute is combinational, and the next PC
   goes straight to the IMEM: 2 cycles, and 3 for a load or store, with the example's map
   responding in one cycle.
   Both styles read the same table; their estimates and comparison appear in
   [REGFILE_BRAM](#regfile_bram) and [Comparing the styles](#comparing-the-styles).
3. **The cycle boundaries, before more configurations:**
   - the shortest fetch loop ([Two coding styles](#two-coding-styles)), the IMEM reading
     the PC register, a nonzero execute latency, a memory's output register, a taken
     branch, JALR, MRET, and a faulting jump that writes no link register;
   - the exact request-to-response and fetch-to-fetch distances, with no cut, one cut and
     several cuts inside execute;
   - `addi x1, x1, 1`, then an instruction that reads `x1` and sees the new value;
   - a reset during an unaccepted request, a pending response and execute, after which a
     stale response never finishes the first instruction; the
     [stalled-load fixture](../src/tests/pypeline_tests/inst/riscv_stalled_load_test.py)
     selects the point with `RESET_AT`;
   - a load that a test device stalls, by holding back its `ready` and then its response:

     | Cycle | The device | What both cores do |
     |---|---|---|
     | T | Execute gives the address. The request's `ready` is 0 | Keep the address and the instruction. Present the request |
     | T + 1 | Execute's `valid` falls. `ready` is still 0 | Keep the same request valid. The device does nothing |
     | T + 2 | `ready` rises | The request is accepted once. Stop presenting it |
     | T + 3, T + 4 | No response yet | No register write, no redirect, no second request |
     | T + 5 | One response comes | Finish once, with the loaded value or a precise fault |

   The existing halt, reset, trap and MMIO fixtures
   ([RISC-V CPU coverage](pypeline_TESTS.md#risc-v-cpu-coverage)) give these checks
   their assertions. They select the core and its configuration with `CORE` and
   `CORE_CONFIG`.
4. **Two comparisons:**
   - Within one configuration, native simulation against GHDL, cycle by cycle, as
     [`pypeline_sim_debug.py`](../src/pypeline_sim_debug.py) compares them.
   - Across cores, the ordered instruction records of the same ELF with the same inputs.
     With `RISCV_TRACE`, a core prints one record per instruction completed, in the
     single-cycle core's format, its optional
     [second line](../include/pypeline/riscv/pypeline_riscv_guide.md#isa-tests-and-traces)
     (a trap, a CSR write or MRET) grouped with it. Register writes are compared when
     enabled, and stores when accepted, apart from decode's intent to store. Data fields
     an instruction doesn't use are ignored.
   - For a program whose control flow doesn't depend on timing, every configuration's
     records then match the single-cycle core's, whatever the cycle counts. Reading the
     clock, polling the FIFO, the UART and the switches all make control flow depend on
     timing, so those programs are checked by the bytes they move, their order, their
     exit and bounded progress.
   - A configuration beyond the chosen ones runs the `--program cycles` sample in
     [`riscv_core_records_test.py`](../src/tests/pypeline_tests/inst/riscv_core_records_test.py)
     before its numbers are trusted: each load and store width, a branch, a jump and a trap.
5. **The winners, qualified.** The full ISA set runs in native simulation and GHDL for
   each distinct configuration chosen, for either goal on either board, in both styles:
   40 programs without traps and 52 with them, so 92 native/GHDL pairs per configuration
   and style, and 368 for two configurations. Each pair includes its native run, and a
   configuration chosen twice runs once.

**What to record:**

- **One top per board,** [Arty `measure_top.py`](../examples/pypeline/arty/riscv/measure_top.py)
  and [pico-ice `measure_top.py`](../examples/pypeline/pico_ice/riscv/measure_top.py).
  Both use M7's pin clocks and fix the inputs before any ranking, as recorded in
  [Configurations tried](#configurations-tried).
  - M5's board tops don't serve. The Arty's runs its VGA display on a 25 MHz pixel clock.
    The pico-ice's takes its reset from the PLL's lock and its UART divisor from the PLL's
    rate, and `RUN_REPORT` changes its TX path.
  - M5's manual builds stay as they are.
- **Per board, configuration and style:** the clock estimate; each class's cycles, the
  longest of which is the configuration's count ([Configurations](#configurations)); and
  their ratio, the instructions per second. Record them in
  [Configurations tried](#configurations-tried). Each board's best ratio answers goal 2,
  and each style's best configuration that meets the pin clock answers goal 1.
- **With each number, what it was measured on:** the revision, the top, the style, the
  [normalized lines](../include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations), the part, the tools, the timing stage (synthesis or routed), the
  constraints, the seed, the firmware image's hash, the map, traps on or off, the memory
  sizes and the report mode. Also the limiting path and each memory's resources.
  Failures and timeouts are recorded too.
- **The single-cycle core beside them,** rebuilt where it fits with the same inputs, as
  [Measuring the hardware](#measuring-the-hardware) says: the same tree, firmware,
  memory sizes and tool settings.
- **A program's own rate,** apart from the configuration's: the clock times the retired
  instructions over the cycles, for a named ELF and inputs, from the reset's release to
  the first halt, with its wait cycles, trap entries and startup cycles.

**The [run report](../include/pypeline/cpu/run_report.py) and the trace count three
events,** following the RISC-V convention that an instruction that traps doesn't
retire. No new counter CSR is needed.

| Event | What it updates |
|---|---|
| An active cycle | The cycle count, from the reset's release through the first halt, wait cycles included. The report processes registered inputs and freezes on the delayed halt |
| An instruction completed | One trace record, with any trap, CSR or MRET detail. The signature folds in its PC once, a fault's included. A program whose control flow doesn't depend on timing then gets M5's signature in every configuration |
| An instruction retired | The retirement count: finished instructions, the exit store and MRET included, trap entries not. With traps off, an ECALL or EBREAK that stops the core counts, as the exit store does |

- **A program's cycles per retired instruction can exceed the configuration's count with
  no stall,** from its start and its halt. Take the shortest fetch loop with one-cycle
  data responses, a word holding 1 at data address 0x100 and the mailbox at 0x200, and run
  `lw x1, 0x100(x0)` then `sw x1, 0x200(x0)`. Cycle 0 fetches the load, 1 sends its
  request, 2 takes the data and fetches the store, 3 sends the store, and 4 halts on its
  response: 5 active cycles for 2 retirements, 2.5 per instruction, though both lines
  have 2 register stages.
- **The signature is a cheap bench check, not a proof.** With the cycle count, it
  compares a board's run with native simulation. But with today's `misr_step` starting
  at 0, the PC lists 0, 4, 32, 52 and 0, 12, 48, 52 both give `00000064` in native
  simulation, with the same length and final PC. Equal signatures don't locate a stall,
  nor catch wrong data on an unchanged path of PCs.
- The display needs a 25 MHz pixel rate, so the Arty's pin-clock top shows the count
  only once the [deferred](#deferred) display work lands. Until then its LEDs show
  neither the count nor the cycles nor the signature.

**Builds and their cost:**

- **Routed timing before M7:** pypelinec's Vivado estimate comes from synthesis, and M7's
  bitstream build checks routed timing, which can be worse. The Arty's goal-1 winners,
  one per style, are routed at 100 MHz, and the pico-ice's are rebuilt in nextpnr with
  their pins constrained, at 12 MHz. If one fails, the next candidate is tried. Each
  estimate is labelled with its tool and timing stage.
- **Test cost:** native test times grow with the cycles per instruction
  ([Simulation and test cost](#simulation-and-test-cost)). `MAX_CYCLES` comes from a
  program's event count on the reference core, the configuration's count, the startup
  and the test devices' bounded waits, with a timeout kept for a lost response. `top.py`
  defaults to 4,020 times the configuration count. The records wrapper uses the
  reference run's events times the count plus four cycles; the stalled-load fixture
  adds reset and its device's bounded waits to its instruction count times the count.
- **Build cost:** on the working tree based on `e02b624e`, the Arty FSM measurement
  takes 7 s to parse and elaborate and 7 min 3 s for whole-design Vivado synthesis.
  The staged measurement takes 22 s and 11 min 32 s. The pico-ice FSM measurement
  takes 10 s and 37 min 55 s through the failed placement.
  The staged pico-ice measurement takes 12 s and 47 min 7 s through its
  failed placement.
  On the earlier tree based on `4e285e27`, the FSM Arty measurement takes 8 s and
  9 min 1 s, the pico-ice measurement takes 9 s and 33 min 55 s, and the matching
  pico-ice board build takes 6 s and 33 min 49 s. Other jobs share the machine,
  so the wall times are rough. In both pico-ice FSM capacity builds, Yosys
  attributes 69% of its CPU time to `opt_clean` and 17% to `flatten`.
  The single-cycle Arty build has recorded utilization and timing; the pico-ice
  build stopped before completion. Separate build times are unavailable for these
  builds. See [Configurations tried](#configurations-tried) and
  [StreamSoC gap 4](pypeline_stream_soc_gaps.md#4-multi-cycle-risc-v-cpu-and-block-ram-memories).
- **Goal 2's numbers are estimates** until a PLL clocks a board at them
  ([bitstream planning's later phases](bitstream_planning.md#phases)). nextpnr's iCE40
  estimate is pessimistic ([Measuring the hardware](#measuring-the-hardware)), so the
  pico-ice may run faster than its numbers say. The rates a board's PLL can make, and
  bench runs, are recorded apart from the estimates.

### Configurations tried

The [Arty](../examples/pypeline/arty/riscv/measure_top.py) and
[pico-ice](../examples/pypeline/pico_ice/riscv/measure_top.py) measurement tops run
[`software/capacity.c`](../examples/pypeline/riscv/software/capacity.c) on the
example's full memory map. Both use the board's pin clock directly and a two-cycle
power-on reset. The Arty uses `CLK100MHZ` at 100 MHz, the board's USB-UART and GPIO
pin files, and RGB LED 0 for the run state. The VGA display is [deferred](#deferred).
The Arty builds 64 KiB of IMEM and 32 KiB of DMEM with traps. The pico-ice uses
`ICE_35` at 12 MHz, the active-low RGB LED for the run state, `ICE_27` for RX and
`ICE_25` for console TX until halt and the run report afterwards. It builds 4 KiB
of IMEM and 2 KiB of DMEM without traps.
The capacity program's cycles break ties between configurations of the same
count, after the timing margin from the same measurement flow.

The single-cycle comparisons use the working tree based on `55ba3f3f`, with
unconstrained pins. The pico-ice open-tools command sets placement seed 1.
Both firmware projects use `riscv32-unknown-elf-gcc` 12.1.0 (`g1ea978e3066`).
The SHA-256 of `software/firmware/fw.elf` is
`cdd0df0e594fc410d2b1369f0a7ead7942461565cfb5df30034cb69c57aeee3d`
on the Arty and `85423dadfb567a44ec21217883b42d21cd098f7ebb68b653e7ce4f9d1d1cb620`
on the pico-ice. The single-cycle core takes one cycle per instruction class, so
its estimated instructions per second equal its estimated clock frequency.

| Board, tool and stage | Core | Estimate | Instructions per second | Capacity program | Resources and memories | Limiting path |
|---|---|---|---|---|---|---|
| Arty A7-100T `xc7a100tcsg324-1`, Vivado 2019.2 (build 2708876), out-of-context synthesis | Single-cycle | 43.592 MHz | 43.592 million | 193 cycles, 192 retired. `exit=00000001 cycles=000000C1 sig=BD7D9385 pc=00000038 retired=000000C0` | 7,723 slice LUTs, including 4,184 LUT RAM, 829 registers, zero block RAM tiles and DSPs. The ROM report lists `16384x31` as `LUT`. The distributed RAM final mapping lists DMEM as `RAM256X1S x 1024` and the register file as `RAM32M x 12` | `pc_register/pc_reg[7]/C` to `register_file/regs/ram_mem_reg_r1_0_31_0_5/RAMA/WE`. The build reports no `TIMING LOOPS!` |
| pico-ice `ICE40UP5K-SG48`, Yosys 0.48+51 (`17a53b838`) and nextpnr-ice40 0.7-142 (`55bd7608`), synthesis stopped after ABC9 | Single-cycle | Over capacity at ABC9 | — | 155 cycles, 155 retired. `exit=00000001 cycles=0000009B sig=95D1723E pc=00000038 retired=0000009B` | ABC9 reports 21,369 `$lut` cells, 35 `SB_DFF`, 17,586 `SB_DFFE`, 428 `SB_DFFSR`, 272 `SB_DFFESR` and two parameterized `SB_RAM40_4K` cells. See the memory passes below | — |
| Arty A7-100T `xc7a100tcsg324-1`, Vivado 2019.2 (build 2708876), out-of-context synthesis | FSM, [`REGFILE_BRAM`](#regfile_bram) | 47.021 MHz | 15.674 million | 433 cycles, 192 retired. `exit=00000001 cycles=000001B1 sig=BD7D9385 pc=00000038 retired=000000C0` | 3,509 slice LUTs, including 40 LUT RAM, 1,246 registers, 24.5 block RAM tiles (23 RAMB36E1 and 3 RAMB18E1) and zero DSPs | IMEM `ram_p0_rd1_reg_8/CLKARDCLK` to IMEM `ram_p0_rd1_reg_0/ADDRARDADDR[10]`. Vivado reports no timing-loop warning |
| pico-ice `ICE40UP5K-SG48`, Yosys 0.48+51 (`17a53b838`) and nextpnr-ice40 0.7-142 (`55bd7608`), packed | FSM, [`REGFILE_BRAM`](#regfile_bram) | Placement fails over capacity | — | 344 cycles, 155 retired. `exit=00000001 cycles=00000158 sig=95D1723E pc=00000038 retired=0000009B` | 5,294 of 5,280 logic cells and 18 of 30 `SB_RAM40_4K` | — |
| Arty A7-100T `xc7a100tcsg324-1`, Vivado 2019.2 (build 2708876), out-of-context synthesis | Staged, [`REGFILE_BRAM`](#regfile_bram) | 44.707 MHz | 14.902 million | 433 cycles, 192 retired. `exit=00000001 cycles=000001B1 sig=BD7D9385 pc=00000038 retired=000000C0` | 3,581 slice LUTs, including 40 LUT RAM, 1,225 registers, 24.5 block RAM tiles (23 RAMB36E1 and 3 RAMB18E1) and zero DSPs | IMEM `ram_p0_rd1_reg_9/CLKARDCLK` to IMEM `ram_p0_rd1_reg_0/ADDRARDADDR[10]`. Vivado reports zero combinational loops |
| pico-ice `ICE40UP5K-SG48`, Yosys 0.48+51 (`17a53b838`) and nextpnr-ice40 0.7-142 (`55bd7608`), packed | Staged, [`REGFILE_BRAM`](#regfile_bram) | Placement fails over capacity | — | 344 cycles, 155 retired. `exit=00000001 cycles=00000158 sig=95D1723E pc=00000038 retired=0000009B` | 5,786 of 5,280 logic cells and 18 of 30 `SB_RAM40_4K` | — |
| Arty A7-100T `xc7a100tcsg324-1`, Vivado 2019.2 (build 2708876), out-of-context synthesis, working tree based on `a0b028ba` | FSM, [`REGFILE_BRAM`](#regfile_bram) | 49.611 MHz | 16.537 million | Not rerun on this tree | 2,640 slice LUTs, including 40 LUT RAM, 1,074 registers, 24.5 block RAM tiles (23 RAMB36E1 and 3 RAMB18E1) and zero DSPs | IMEM `ram_p0_rd1_reg_0/CLKARDCLK` to IMEM `ram_p0_rd1_reg_0/ADDRARDADDR[10]`. Vivado reports zero combinational loops |
| pico-ice `ICE40UP5K-SG48`, Yosys 0.48+51 (`17a53b838`) and nextpnr-ice40 0.7-142 (`55bd7608`), routed, working tree based on `a0b028ba` | FSM, [`REGFILE_BRAM`](#regfile_bram) | 8.18 MHz | 2.727 million | 344 cycles, 155 retired. `exit=00000001 cycles=00000158 sig=95D1723E pc=00000038 retired=0000009B` | 4,215 of 5,280 logic cells and 18 of 30 `SB_RAM40_4K` | From the FSM core's state register through decode, the register file's read, the fetched instruction and the tohost device's completion input to the RGB LED's register (`ICE_39`) |
| Arty A7-100T `xc7a100tcsg324-1`, Vivado 2019.2 (build 2708876), out-of-context synthesis, working tree based on `a0b028ba` | Staged, [`REGFILE_BRAM`](#regfile_bram) | 46.830 MHz | 15.610 million | Not rerun on this tree | 2,802 slice LUTs, including 40 LUT RAM, 1,060 registers, 24.5 block RAM tiles (23 RAMB36E1 and 3 RAMB18E1) and zero DSPs | IMEM `ram_p0_rd1_reg_0/CLKARDCLK` to IMEM `ram_p0_rd1_reg_0/ADDRARDADDR[11]`. Vivado reports zero combinational loops |
| pico-ice `ICE40UP5K-SG48`, Yosys 0.48+51 (`17a53b838`) and nextpnr-ice40 0.7-142 (`55bd7608`), routed, working tree based on `a0b028ba` | Staged, [`REGFILE_BRAM`](#regfile_bram) | 9.11 MHz | 3.037 million | 344 cycles, 155 retired. `exit=00000001 cycles=00000158 sig=95D1723E pc=00000038 retired=0000009B` | 4,537 of 5,280 logic cells and 18 of 30 `SB_RAM40_4K` | From the fetch stage through the IMEM, the register file and the execute and memory stages to the run report's adder and the report UART's shift register |
| pico-ice `ICE40UP5K-SG48`, Yosys 0.48+51 (`17a53b838`) and nextpnr-ice40 0.7-142 (`55bd7608`), routed, working tree based on `a0b028ba` | FSM, [`MOST_REGISTERS_COMB_EXE`](#most_registers_comb_exe) | 14.90 MHz | 1.656 million | 1,150 cycles, 155 retired. `exit=00000001 cycles=0000047E sig=95D1723E pc=00000038 retired=0000009B` | 4,039 of 5,280 logic cells and 18 of 30 `SB_RAM40_4K` | From a register of the FSM core through execute's result mux, decode and the tohost device's completion input to the report UART's TX register |
| pico-ice `ICE40UP5K-SG48`, Yosys 0.48+51 (`17a53b838`) and nextpnr-ice40 0.7-142 (`55bd7608`), routed, working tree based on `a0b028ba` | Staged, [`MOST_REGISTERS_COMB_EXE`](#most_registers_comb_exe) | 16.24 MHz | 1.804 million | 1,150 cycles, 155 retired. `exit=00000001 cycles=0000047E sig=95D1723E pc=00000038 retired=0000009B` | 4,493 of 5,280 logic cells and 18 of 30 `SB_RAM40_4K` | From the decode stage through the execute and memory stages, the run report's adder and the tohost device's completion input to the report UART's TX register |

In the pico-ice log, `MEMORY_MAP` reports `created 512 $dff cells and 0 static
cells of width 8` for each of DMEM's four byte lanes and `created 32 $dff cells
and 0 static cells of width 32` for the register file. IMEM expands with
`0 write mux blocks`. Optimization consolidates identical inputs in its constant
read mux tree. The block RAM mapping pass maps the console RX and TX FIFOs
`via $__ICE40_RAM4K_`.
The ABC9 snapshot has 18,321 flip-flops for the UP5K's 5,280. Yosys was stopped
after 43 min 33 s in whole-design synthesis, before the final `SB_LUT4` tally
and JSON export. nextpnr printed `ERROR: Failed to open JSON file 'top_f508b974.json'.`
The run left no packed logic-cell count, placement estimate or limiting path.
The command passes `--syn_tool open_tools`, since `pypelinec` selects Diamond
for iCE40 parts where Diamond is installed.

#### REGFILE_BRAM

Both multi-cycle cores use the following instruction lines. The three-cycle memory line sets
the rate used in the instructions-per-second column.

```text
other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC
load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC
```

The multi-cycle measurement rows that name no tree use the working tree based on
`e02b624e`,
unconstrained pins, the same board-specific memory sizes, trap settings and full
map as the single-cycle measurements, and `riscv32-unknown-elf-gcc` 12.1.0
(`g1ea978e3066`). The Arty uses Vivado's default out-of-context synthesis
settings. The Arty firmware SHA-256 is
`cdd0df0e594fc410d2b1369f0a7ead7942461565cfb5df30034cb69c57aeee3d` in
the FSM synthesis, staged synthesis and staged native runs. The rebuilt FSM
matches its `4e285e27` timing estimate, utilization and path endpoints.
The pico-ice uses ABC9 and nextpnr seed 1. Its capacity firmware SHA-256 is
`85423dadfb567a44ec21217883b42d21cd098f7ebb68b653e7ce4f9d1d1cb620` in
both native runs and both synthesis builds.

For both styles, the Arty's Vivado ROM report lists the IMEM as `16384x31 | Block RAM`.
The final RAM mapping lists the DMEM as `8 K x 32` with eight `RAMB36` primitives, one write enable
per RAM across the byte lanes. Vivado recognizes the register file as a
`true dual port RAM template` and reports both `ram_mem_reg_1` and `ram_mem_reg_2` as
`implemented as a Block RAM`. The final distributed RAM mapping lists `RAM32M x 2`
for each console FIFO and `RAM32M x 6` for the loopback FIFO. The staged
Arty build reports zero combinational loops and prints no `TIMING LOOPS!` warning
([#318](issues_inventory.md#issue-318)).

On both FSM pico-ice tops, Yosys's `MEMORY_LIBMAP` reports
`mapping memory ... via $__ICE40_RAM4K_` for IMEM, each of the DMEM's four byte
lanes, the register file and both console FIFOs. The loopback FIFO's
`MEMORY_MAP` creates `4 $dff cells and 0 static cells of width 32`.
Both Yosys `SCC` passes report zero strongly connected components, and neither
nextpnr log reports a logic loop before placement fails. The failure is
`Failed to expand region ... of 5294 ICESTORM_LCs` on the measurement top
on the working tree based on `e02b624e`. On the earlier tree based on
`4e285e27`, nextpnr packed 5,301 cells with the same 18 EBRs. The rebuild uses
the same ELF, tool versions, seed and unconstrained pins, with the same
memory inference and zero SCCs. Yosys maps 4,276 `SB_LUT4` cells on the current
tree, up from 4,272, with equal flip-flop, carry and EBR counts. The registered
fit check fails on both trees.

On the staged pico-ice measurement top, `MEMORY_LIBMAP` also reports
`via $__ICE40_RAM4K_` for IMEM, all four DMEM byte lanes, the register
file and both console FIFOs. The loopback FIFO's `MEMORY_MAP` creates
`4 $dff cells and 0 static cells of width 32`. The `SCC` pass reports zero
strongly connected components, and nextpnr reports no logic-loop warning.
The pack uses 506 more logic cells than are available. Placement reports
`no BELs remaining to implement cell type 'ICESTORM_LC'` for a cell in
the memory stage.

On the working tree based on `a0b028ba`, execute is `execute_shared_units`: every
instruction shares one adder, one subtractor and one shifter. Each handshake register of
the memory map keeps its data and a one-bit flag, behind the same C layout. Both
pico-ice styles then place, with the conditions above, and both limiting paths end in
the measurement top's run report. Yosys maps the FSM measurement top to 3,217
`SB_LUT4` cells, 1,308 flip-flops and 313 `SB_CARRY` cells. On the working tree based
on `a836597b`, without either change, it maps 4,276, 1,480 and 343, nextpnr packs 5,294
logic cells, and placement fails. On that tree with `execute_shared_units` alone, it
maps 3,570, 1,480 and 313, packs 4,621 logic cells, and places at 8.48 MHz.

The pico-ice board top runs `rv32ui/lui` without traps, with the same memory sizes
and map, the run report and a 16 MHz PLL setting. The native and synthesis ELF
SHA-256 is `6663972b411d195c0dc899c75958db7937e16fd45e4a0ae3fcb8bbc355b73f03`.
With the same tools, unconstrained pins and seed 1, its FSM build on the working tree
based on `4e285e27` packs 5,307 logic cells and 18 `SB_RAM40_4K`, and placement
fails on the logic-cell count. On the working tree based on `f77b4975`, with
`execute_shared_units` and the one-bit handshake flags, it places in 4,225 logic
cells and the same 18 EBRs. Yosys maps 3,229 `SB_LUT4` cells, 1,312 flip-flops and
316 `SB_CARRY` cells, and nextpnr's routed estimate is 7.87 MHz against the 16 MHz
PLL setting. The native result is 60 active cycles and 29 retirements. The staged native
run of the same board top and ELF on the working tree based on `e02b624e`
has the same result. The FSM
[bench check](../examples/pypeline/pico_ice/riscv/README.md#the-multi-cycle-cores) of
that image is the user's ([The bench](#the-bench)).

That FSM board build, on the working tree based on `4e285e27`, maps 4,286 `SB_LUT4`
cells and 1,484 flip-flops. Attributed to the block named by the shortest named net each
drives, which is rough after flattening and ABC9, the LUTs split into 1,784 in the FSM
core's own logic, 876 in the memory map and its stream adapter, 372 in the register
file's wrapper, 247 in the data memory's, 59 in the IMEM's, 538 in the run report and
its UART, and 143 in the console. The core's own logic has 384 of the flip-flops.
Yosys's `fsm` pass leaves the core's state register binary, reporting `Users of
register don't seem to benefit from recoding` and `Register has an initialization
value`.

#### MOST_REGISTERS_COMB_EXE

`MOST_REGISTERS` without the register stages inside execute, which the pico-ice can't
build until [#446](issues_inventory.md#issue-446) is fixed
([Known issues on the CPU's path](#known-issues-on-the-cpus-path)). The nine-cycle
memory line sets the rate used in the instructions-per-second column.

```text
other:       PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE | WRITE_BACK TRAP NEXT_PC
load, store: PC$start | PC$end FETCH$start | FETCH$end | DECODE REG_RD$start | REG_RD$end | | EXE | MEM$start | MEM$end | WRITE_BACK TRAP NEXT_PC
```

On the working tree based on `a0b028ba` its name was `MOST_BARS_EXE_LATENCY_0`, and
execute's input register stood where the register file's second output register is now,
at the same clock edge. Its pico-ice rows use that tree and the conditions of the
[REGFILE_BRAM](#regfile_bram) pico-ice rows: ABC9, nextpnr seed 1, unconstrained pins
and the same capacity firmware. Both styles meet 12 MHz in nextpnr's routed estimate,
and both run the capacity program in the same 1,150 cycles in native simulation.

#### Comparing the styles

The FSM reads the table at its state transitions. The staged core reads the
same table at its fetch and memory stages' `delay_request` hooks. Both count the
latencies of the units built in `multi_cycle.py` by waiting for their responses. The
two cores give identical `ld_st` records and completion cycles. The staged
simulation takes roughly four times as long on the same machine
([simulation conditions](#simulation-and-test-cost)).

| Measurement, on the working tree based on `e02b624e` unless the row names another | FSM | Staged |
|---|---:|---:|
| Core source lines | 299 | 495 |
| Native `ld_st` | 2.746 cycles/s, 1.135 instructions/s | 0.668 cycles/s, 0.276 instructions/s |
| Arty out-of-context synthesis | 47.021 MHz, 15.674 million instructions/s, 3,509 slice LUTs, 1,246 registers, 24.5 BRAM tiles | 44.707 MHz, 14.902 million instructions/s, 3,581 slice LUTs, 1,225 registers, 24.5 BRAM tiles |
| pico-ice packed | Placement fails, 5,294 logic cells and 18 EBRs | Placement fails, 5,786 logic cells and 18 EBRs |
| Arty out-of-context synthesis, `REGFILE_BRAM`, working tree based on `a0b028ba` | 49.611 MHz, 16.537 million instructions/s, 2,640 slice LUTs, 1,074 registers, 24.5 BRAM tiles | 46.830 MHz, 15.610 million instructions/s, 2,802 slice LUTs, 1,060 registers, 24.5 BRAM tiles |
| pico-ice routed, `REGFILE_BRAM`, working tree based on `a0b028ba` | 8.18 MHz, 2.727 million instructions/s, 4,215 logic cells and 18 EBRs | 9.11 MHz, 3.037 million instructions/s, 4,537 logic cells and 18 EBRs |
| pico-ice routed, `MOST_REGISTERS_COMB_EXE`, working tree based on `a0b028ba` | 14.90 MHz, 1.656 million instructions/s, 4,039 logic cells and 18 EBRs | 16.24 MHz, 1.804 million instructions/s, 4,493 logic cells and 18 EBRs |

Python's tokenizer counts lines with code, excluding comments, docstrings and
blank lines. On the working tree based on `e02b624e`, the shared source has 78 lines
in `multi_cycle.py`, 43 in `configurations.py`, 37 in `pipelined_unit.py`, 221 in
`stage_logic.py`, 35 in `trace.py`, 186 in `traps.py` and 50 in `mem_map_stream.py`.

#### Full-top estimates with registered device boundaries

These full-top measurements use the working tree based on `d2003a61`, the capacity
ELFs and hashes listed above, unconstrained pins, and the existing `--comb` measurement
tops. Vivado 2019.2 (build 2708876) estimates the Arty A7-100T at 100 MHz; Yosys
0.48+51 and nextpnr-ice40 0.7-142 route the pico-ice UP5K at 12 MHz with placement
seed 1. They are tool estimates, not board measurements. `MOST_REGISTERS` enables a
register at every configuration place the Arty cores support. The pico-ice uses
`MOST_REGISTERS_COMB_EXE` because issue #446 blocks the two internal execute stages.

| Board and core configuration | Estimate | Resources | Critical path |
|---|---:|---|---|
| Arty FSM `MOST_REGISTERS` | 90.752 MHz (11.019 ns; misses 100 MHz) | 2,275 LUTs, 1,652 registers, 24.5 BRAM tiles | Core state register to execute stage register: 11.011 ns, 28 logic levels |
| Arty staged `MOST_REGISTERS` | 90.637 MHz (11.033 ns; misses 100 MHz) | 2,402 LUTs, 1,948 registers, 24.5 BRAM tiles | Core register-file read to IMEM address: 10.383 ns, 10 logic levels |
| Arty FSM `REGFILE_BRAM` | 52.375 MHz (19.093 ns) | 2,261 LUTs, 1,210 registers, 24.5 BRAM tiles | IMEM RAM output to its next address: 18.443 ns, 27 logic levels |
| Arty staged `REGFILE_BRAM` | 59.531 MHz (16.798 ns) | 2,272 LUTs, 1,270 registers, 24.5 BRAM tiles | IMEM RAM output to its next address: 16.148 ns, 25 logic levels |
| pico-ice FSM `MOST_REGISTERS_COMB_EXE` | 15.080 MHz (66.313 ns; meets 12 MHz) | 3,770 logic cells, 18 EBRs | Routed path stays inside the FSM core |
| pico-ice staged `MOST_REGISTERS_COMB_EXE` | 16.380 MHz (61.050 ns; meets 12 MHz) | 4,060 logic cells, 18 EBRs | Routed path stays inside the staged core |

The Arty timing paths were checked through their synthesized cell sequences, not
classified from their endpoints or instance names. The failing `MOST_REGISTERS` paths
stay in core logic. A `*map_devices*` query also selected a path from the FSM state
register to the core register-file RAM write port, but every cell on that path belongs to
the core; flattened net aliases made the name filter misleading. On pico-ice,
`address_in_range` appears under the `mem_map.py` source name when the core's stage logic
instantiates it; it is not a path through the SoC's external memory map. The longest
checked paths into registered module inputs in the two fully staged builds are 8.984 ns
to `input_retired_reg` in the run report and 8.262 ns to `saved_request_reg` in the map
for the FSM, and 7.817 ns to the report and 7.999 ns to the map for the staged core.
Each is below the 10 ns budget for these registered boundaries. The standalone run
report measures 4.641 ns; the registered map with its request held until acceptance
measures 7.756 ns. The unregistered compute example measures 1.116 ns and tohost
measures 4.096 ns, both below the 5 ns budget.

Holding the map request only on its valid/ready acceptance edge increases its standalone
estimate from 6.939 ns to 7.756 ns. In the routed pico-ice comparison with the preceding
unconditional-sampling tree, the FSM changes from 15.920 MHz and 3,728 cells to
15.080 MHz and 3,770 cells; staged changes from 15.610 MHz and 4,010 cells to
16.380 MHz and 4,060 cells. This keeps request data aligned with the transfer and both
pico-ice configurations still meet their clock goal.

The staged Arty `REGFILE_BRAM` build uses 24.5 BRAM tiles here, versus 8 in the
baseline measurement above. Its Vivado ROM report lists the 16,384 by 31-bit IMEM as
block RAM; the baseline's final RAM table lists only DMEM. The capacity ELF hash is
unchanged. This mapping and utilization change is recorded separately from timing; its
cause has not been isolated.

The isolated Arty harness resource counts include the harness's registered inputs and
outputs (and the report block's UART and LED logic), so the before/after totals use the
same harness and are not raw module-only counts:

| Block | Baseline LUTs / registers | Redesigned LUTs / registers |
|---|---:|---:|
| Run report, UART and LEDs | 384 / 364 | 238 / 448 |
| Memory map | 563 / 970 | 603 / 1,129 |
| tohost | 25 / 247 | 23 / 245 |
| Byte-swap compute | — | 0 / 64 |
| Console UART (unchanged) | — | 102 / 136 |
| Clock device (unchanged) | — | 1 / 64 |

The report change adds 84 registers in the harness while reducing its LUT count by 146;
the registered request hold adds 159 registers and 40 LUTs to the map harness. The
tohost behavior is simulation-only, with no increase in synthesized cells. The
byte-swap is wiring; its 64 registers are the harness boundary registers.

With every supported core register stage enabled, both Arty builds still miss
100 MHz, while their failing paths are inside the core. The non-core boundary checks
meet the registered 10 ns target, so further timing work belongs to phase 12's core
configuration search. No additional CPU configurations were explored here.

#### Current-tree maximum-stage cross-check

The gate configurations were also rebuilt from the current tree based on
`18da8a76` after porting the registered map interface. These checks use the same
capacity firmware and board/tool settings as the table above. The Arty results match
the earlier tree; the Pico-ice results below are from this current-tree build.

| Board and core configuration | Estimate | Resources | Critical path |
|---|---:|---|---|
| Arty FSM `MOST_REGISTERS` | 90.752 MHz (11.019 ns; misses 100 MHz) | 2,275 LUTs, 1,652 registers, 24.5 BRAM tiles | Core state register to execute stage register: 11.011 ns, 28 logic levels |
| Arty staged `MOST_REGISTERS` | 90.637 MHz (11.033 ns; misses 100 MHz) | 2,402 LUTs, 1,948 registers, 24.5 BRAM tiles | Core register-file read to IMEM address: 10.383 ns, 10 logic levels |
| pico-ice FSM `MOST_REGISTERS_COMB_EXE` | 14.770 MHz (67.705 ns; meets 12 MHz) | 3,766 logic cells, 18 EBRs | Core FSM state to `check_fetch_address`: 67.71 ns (17.42 ns logic, 50.29 ns routing) |
| pico-ice staged `MOST_REGISTERS_COMB_EXE` | 16.000 MHz (62.500 ns; meets 12 MHz) | 4,019 logic cells, 18 EBRs | Core memory-control stage to `check_fetch_address`: 62.51 ns (17.34 ns logic, 45.17 ns routing) |

The complete routed Pico-ice paths stay in the core's mapped cells. Their
`soft_cmp_prefix_mem_map` name comes from the `address_in_range` helper used by the
core's stage logic; it does not identify traversal through the SoC memory-map module.
Likewise, the Vivado map-name filter can match core-to-core paths through flattened
net aliases, so the Arty classification above follows each timing report's cell
sequence. The maximum-stage Arty paths remain core-only; their registered module input
paths stay below 10 ns. This confirms that no further CPU configuration search is
needed for the non-core timing work; phase 12 owns the remaining Arty core miss.

#### Phase 12 core path cuts

The first experiment on `c7807975` uses the existing register boundaries and keeps the
`MOST_REGISTERS` lines and cycle counts. With `PC$start | PC$end`, the staged core drives
the IMEM request from the held PC. The FSM core feeds execute from the registered operand
response and previously saved fetch and decode outputs. Each `cycles` sample matches
64 records in 596 cycles, including reset and the mailbox finish delay.

| Arty core | Vivado out-of-context estimate | Limiting path |
|---|---:|---|
| FSM | 91.283 MHz, WNS −0.955 ns | FSM state through memory completion and trap selection to the register-file RAM write, 10.630 ns data delay |
| Staged | 92.421 MHz, WNS −0.820 ns | Register-file read through stage control and write-back to the register-file RAM write, 10.495 ns data delay |

These paths support a cut at `WRITE_BACK | TRAP`. In
`MOST_REGISTERS_WB_REG`, the pre-trap write, next PC and memory faults cross
that register. Trap selection, CSR changes, register-file write, next PC and
retirement still occur together. The RAM instruction lines take 10 cycles for
other instructions and 12 for loads or stores. A memory request's position within
the instruction stays the same. The already-registered SoC memory map needs no
extra stage for these paths.

Full-chip Vivado 2019.2 synthesis and routing use the fixed capacity ELF, the Arty
board pin assignments and a 10 ns clock on `CLK100MHZ[0]` (E3). The generated
out-of-context checkpoints omit I/O buffers, so the route uses the same generated VHDL
sources in a full-chip Vivado run.

| Core and configuration | Routed setup slack at 100 MHz | Limiting path |
|---|---:|---|
| FSM baseline `MOST_REGISTERS` | −0.890 ns | State to the first internal execute register |
| Staged baseline `MOST_REGISTERS` | −1.117 ns | Register-file read to the IMEM address |
| FSM `MOST_REGISTERS`, direct execute operands | −0.174 ns | State through trap selection to the register-file RAM write data |
| Staged `MOST_REGISTERS`, registered PC request | −0.528 ns | Register-file read through execute's carry chains to the first internal execute register |
| FSM `MOST_REGISTERS_WB_REG` | +0.415 ns | State to the write-back register |
| Staged `MOST_REGISTERS_WB_REG` | −0.603 ns | Staged control through execute's carry chains to the first internal execute register |
| Staged `MOST_REGISTERS_WB_REG_EXE3` | +0.458 ns | Fetch/decode control through branch selection to the first internal execute register |

The staged three-register report names a launch flop under the IMEM hierarchy. Its Q
drives a `holding_reg` net, through the held-instruction mux and execute's source-B
select. The path then traverses a carry chain, the branch-taken select and a second
carry chain before the first execute register. Removing an unrelated register can
change placement, but the stage that carries this logic still has to meet 10 ns.

The FSM write-back configuration also meets hold timing (+0.053 ns). It uses
2,007 LUTs, 1,594 registers and 24.5 block RAM tiles in the routed design. The capacity
firmware simulates to 192 retirements in 2,022 active cycles, with signature
`BD7D9385`. At 100 MHz that is about 9.50 million instructions per second for this ELF.

The staged write-back cut with two internal execute registers reaches 97.333 MHz in
out-of-context synthesis. `MOST_REGISTERS_WB_REG_EXE3` adds a third internal
execute register and reaches 103.391 MHz in out-of-context synthesis. The full
build under the permanent configuration name reproduces the trial's setup and
hold slack (+0.458 and +0.093 ns). The routed design uses
2,267 LUTs, 2,231 registers and 24.5 block RAM tiles after routing. The configuration
adds one cycle to both lines of `MOST_REGISTERS_WB_REG`, to 11 and 13 cycles.
Native simulation and GHDL match 64 records over 724 cycles. The staged capacity
run retires 192 instructions in 2,215 active cycles with signature `BD7D9385`,
about 8.67 million instructions per second at 100 MHz.

With the committed pico-ice PCF and seed 1, the archived
`MOST_REGISTERS_COMB_EXE` netlists route at 15.57 MHz for FSM and 16.37 MHz for
staged. All six ports are constrained. The two routes use 3,766 and 4,019 logic
cells respectively and each uses 18 EBRs. With the staged PC cut, the shorter
`STREAMSOC` configuration routes at 16.25 MHz with 3,982 logic cells and 18 EBRs.
It takes five cycles for other instructions and six for RAM loads or stores,
compared with seven and nine for `MOST_REGISTERS_COMB_EXE`. The routed path goes
from fetch control through the core to the execute output register. The native and
GHDL `cycles` runs compare all 64 records over 332 cycles. The pico-ice staged
capacity run retires 155 instructions in 809 active cycles with signature
`95D1723E`, about 2.30 million instructions per second at 12 MHz.

#### Phase 12 cycle reduction

The search on `accf85be` starts from the pin-constrained passes above. The Arty
trials use Vivado 2019.2 on the full-chip design at 100 MHz on E3. The pico-ice
trials use the board PCF and the 12 MHz pin clock. The capacity
firmware, memory sizes and trap settings follow the earlier measurements for each
board. The cycle columns below give ordinary instructions and RAM loads or stores.

| Core and trial | Cycles | Routed timing | Limiting path |
|---|---:|---|---|
| Arty FSM, `WB_REG_RF1` (measured as `TRY_FSM_RF1`) | 9 / 11 | +0.430 ns setup, +0.052 ns hold | FSM state through decoded byte mask and alignment to data RAM enable |
| Arty FSM, `WB_REG_RF1` without a data RAM output register | 9 / 10 | +0.654 ns setup, +0.093 ns hold | FSM state through core memory control to data RAM enable |
| Arty FSM, `WB_REG_RF1` without a register-file output register | 8 / 10 | +0.585 ns setup, +0.069 ns hold | Register-file block RAM to the first internal execute register |
| Arty FSM, `WB_REG_RF0_DM0` (measured as `TRY_FSM_RF0_DM0`) | 8 / 9 | +0.479 ns setup, +0.060 ns hold | Register-file block RAM through the first carry chain and result select to the first internal execute register |
| Arty FSM, `WB_REG_RF0_DM0_EXE1` (measured as `TRY_FSM_RF0_DM0_EXE1`) | 7 / 8 | +0.404 ns setup, +0.071 ns hold | Held instruction through write-back control to register-file write data |
| Arty FSM, `WB_REG_RF0_DM0_EXE0` (measured as `TRY_FSM_RF0_DM0_EXE0`) | 6 / 7 | −0.025 ns setup with the default route, +0.003 ns setup and +0.076 ns hold after physical optimization | FSM state to the write-back register |
| Arty staged, `WB_REG_RF1_EXE3` (measured as `TRY_STAGED_RF1`) | 10 / 12 | +0.385 ns setup, +0.057 ns hold | Decode hold control through execute's two carry chains to its first internal register |
| Arty FSM, `MOST_REGISTERS` with held fetch and decode values after the register read | 9 / 11 | −0.094 ns setup, +0.059 ns hold | FSM state to the register-file RAM write |
| Arty staged, `MOST_REGISTERS_WB_REG` with a held decode response | 10 / 12 | +0.056 ns setup and hold | Held decode and register file through execute's two carry chains to its first internal register |
| Arty staged, three internal execute stages, one execute input register and zero register-file output stages | 10 / 12 | +0.827 ns setup, +0.058 ns hold | Fetch control to data RAM enable |
| Arty staged, `WB_REG_EXE_INPUT` (measured as `TRY_STAGED_EXE_INPUT_2`) | 9 / 11 | +0.463 ns setup, +0.059 ns hold | Fetch through core memory control to data RAM enable |
| Arty staged, `WB_REG_EXE_INPUT` with one internal execute stage | 8 / 10 | +0.383 ns setup, +0.102 ns hold | Decode hold control to the data RAM write-data input |
| Arty staged, `WB_REG_EXE_INPUT` with one internal execute stage and zero data RAM output stages | 8 / 9 | +1.014 ns setup, +0.106 ns hold | Fetch through core memory control to data RAM enable |
| Arty staged, `WB_REG_EXE_IO_DM0` (measured as `TRY_STAGED_EXE_INPUT_0_DM0`) | 7 / 8 | +0.600 ns setup, +0.209 ns hold | Fetch through core memory control to data RAM enable |
| pico-ice FSM, `REGFILE_BRAM` | 2 / 3 | 11.60 MHz with seed 1, 11.96 MHz with seed 2, 12.22 MHz with seed 3 | Decode through execute, core completion control and the next-PC bypass to fetch |
| pico-ice staged, `REGFILE_BRAM` | 2 / 3 | 11.93 MHz with seed 1, best default route 11.979 MHz with seed 7 | Fetch control through execute and memory to write-back in seed 1 and the IMEM address in seed 7 |
| pico-ice staged, `STREAMSOC_COMB_EXE` | 3 / 4 | 10.83 MHz with seed 1 | Fetch control through execute and memory to the MMIO request register's clock enable |
| pico-ice staged, `REGFILE_BRAM_EXE_OUT` (measured as `TRY_PICO_STAGE_EXE_OUT`) | 3 / 4 | 16.83 MHz with seed 1 | Decode control to the execute output register |

The Arty FSM saves one clock on every instruction when the register-file output
stages drop from two to one. Native simulation and GHDL match all 64 records over
596 cycles, including reset and mailbox completion. The worst path has 1.880 ns of logic
and 7.120 ns of routing and ends at the core data RAM's `ENARDEN` pin.
Dropping the data RAM output stage saves a further cycle on RAM loads and stores,
with a 588-cycle sample. Removing the remaining register-file output stage instead
saves a cycle on every instruction, with a 532-cycle sample. The latter path starts
at the block RAM clock-to-output arc and crosses 15 carry cells into execute.
Combining both cuts gives a 524-cycle sample. The same timing interval limits
the design, with 10 mapped carry cells.
With one internal execute stage, the sample drops to 460 cycles and the
limiting path moves to register-file write data.
The combinational-execute sample matches 64 records in 396 cycles. After the
default route misses by 25 ps, `phys_opt_design -directive AggressiveExplore`
followed by `route_design` meets setup and hold on the same 10 ns pin clock.
The one-internal-stage configuration has more setup margin with the default
route.
The staged cut also saves one clock on every instruction. Native simulation and GHDL
match 64 records over 660 cycles. Its worst path still starts from decode hold control
and traverses 17 carry cells, so this trial saves a cycle while leaving the critical
arithmetic in the same timing interval.

The held-decode trial in the staged core uses the held instruction exclusively
when the registered register-file read responds. It recovers enough slack to use
two internal execute stages with both register-file output stages intact. The
execute-input trial instead saves the entire request, including the instruction
and its operands, before execute. The limiting path moves to data RAM enable
with three internal execute stages. Both staged trials match 64 records over
660 cycles in native simulation. Keeping the execute input register and reducing
the internal stage count to two saves another cycle. The named configuration's
native and GHDL traces match 64 records over 596 cycles.
With one internal execute stage, the decode-to-data-RAM control path still
sets the clock and the native sample drops to 532 cycles.
Removing the data RAM output stage saves eight more cycles in the sample.
The critical path moves to data RAM enable, with 1.552 ns of logic and
6.698 ns of routing.
With both execute boundary registers in place, the trial with combinational
execute also meets 100 MHz. The native sample matches 64 records over 460
cycles and the same core memory-control interval sets the clock.

The three-cycle pico-ice FSM uses 3,496 logic cells and 18 EBRs. The cycle sample
matches 64 records in 141 cycles. Seed 1's critical path takes 86.190 ns, including
60.48 ns of routing, so seeds 2 and 3 reroute the same mapped netlist. Seed 3 meets
the 12 MHz pin clock with the same path through the core's next-PC bypass. The path
ends at a fetch-control enable. The `soft_cmp_prefix_mem_map` name identifies the
core's fetch-address comparator.

The three-cycle staged netlist uses 4,025 logic cells and 18 EBRs. The default
router misses 12 MHz on seeds 1 through 8. Router2, a higher placement timing
weight and post-placement timing optimization also miss in the trials above.
The seed-7 path reaches the IMEM address input across the PC bypass, so removing
that clock edge changes the timing loop as expected. The flattened path includes a
LUT named for the tohost request's input cone. The physical path starts and ends
inside the CPU and does not enter the run report.

Adding the PC wait in `STREAMSOC_COMB_EXE` cuts the IMEM feedback path but leaves
fetch through the MMIO request capture in one timing interval. The registered
map's request address has mapped aliases in both tohost and the status-register
devices. The path ends at its capture enable, before the map decodes the
registered address. This trial uses 4,036 logic cells and 18 EBRs.

The execute-output cut spends the cycle on execute's result and leaves the PC
bypass in place. Its path takes 59.41 ns, with 18.54 ns of logic and 40.87 ns of
routing. The design uses 4,044 logic cells and 18 EBRs and the native sample
matches 64 records in 205 cycles.

#### Standard compiler estimates

Use the board measurement tops with `pypelinec --jobs 1` and the backend's default
settings. For an exact fixed configuration, `--comb` measures the top with the
specified register placements. The normal sweep also measures design pieces and
can choose the depth of an automatic pipeline. The capacity ELFs for the named
configurations match the board-specific SHA-256 values in this section.

| Core and configuration | Cycles, other / RAM | Compiler estimate | Limiting path |
|---|---:|---:|---|
| Arty FSM, `WB_REG_RF0_DM0_EXE0` | 6 / 7 | 107.377 MHz | Fetch through core memory control to data RAM enable |
| Arty staged, `WB_REG_EXE_IO_DM0` | 7 / 8 | 120.149 MHz | Fetch sent state through core memory control to data RAM enable |
| Arty FSM, `WB_REG_RF0_DM0_EXE0_PC_BYPASS` (automatic trial `TRY_FSM_BYPASS_PC`) | 5 / 6 | 110.86 MHz | Fetch through core memory control to data RAM enable |
| Arty staged, `WB_REG_EXE_IO_DM0_PC_BYPASS` (automatic trial `TRY_STAGED_BYPASS_PC`) | 6 / 7 | 120.13 MHz | Fetch sent state through core memory control to data RAM enable |
| Arty FSM, `TRY_FSM_IMEM_OUT_0` | 4 / 5 | 104.811 MHz, IMEM mapped to logic | Saved instruction through trap control to an IMEM read register |
| Arty staged, `TRY_STAGED_IMEM_OUT_0` | 5 / 6 | 105.742 MHz, IMEM mapped to logic | Saved write-back instruction through trap control to an IMEM read register |
| Arty FSM, `TRY_FSM_WB_0` | 4 / 5 | 91.954 MHz | FSM state through completion and trap selection to the IMEM BRAM address |
| Arty staged, `TRY_STAGED_WB_0` | 5 / 6 | 91.241 MHz | Execute hold through stage control to the IMEM BRAM address |
| Arty FSM, `TRY_FSM_EXE_OUT_0` | 4 / 5 | 83.278 MHz | Decoded opcode through execute's subtract carry chain to data RAM enable |
| Arty staged, `TRY_STAGED_EXE_OUT_0` | 5 / 6 | 85.317 MHz | Execute input register through the subtract carry chain to data RAM enable |
| Arty FSM, `TRY_FSM_MEM_IN` | 4 / 6 | 83.375 MHz | Decoded opcode through the same carry chain to data RAM enable |
| Arty staged, `TRY_STAGED_MEM_IN` | 5 / 7 | 88.129 MHz | Execute input register through the same carry chain to data RAM enable |
| Arty FSM, `WB_REG_MEM_IN_PC_BYPASS` and trial `TRY_FSM_HELD_MEM_IN` | 4 / 6 | 101.978 MHz | Register-file BRAM through the subtract carry chain to the write-back register |
| Arty staged, `WB_REG_EXE_INPUT_MEM_IN_PC_BYPASS` and trial `TRY_STAGED_HELD_MEM_IN` | 5 / 7 | 104.428 MHz | Execute input register through the subtract carry chain to the write-back fault register |
| pico-ice FSM, `REGFILE_BRAM` | 2 / 3 | 11.900 MHz | Execute and completion control through the next-PC bypass to fetch enable |
| pico-ice staged, `REGFILE_BRAM` | 2 / 3 | 10.560 MHz | Decode control through the register-file and memory handshake to fetch enable |
| pico-ice FSM, `STREAMSOC_COMB_EXE` | 3 / 4 | 12.550 MHz | Saved decode through the register file and memory response control to the core's halt enable |
| pico-ice staged, `REGFILE_BRAM_EXE_OUT` on `39516dfd` | 3 / 4 | 16.930 MHz | Decode control through the register-file handshake to the execute output register |
| pico-ice staged, `REGFILE_BRAM_EXE_OUT` with the held-memory changes | 3 / 4 | 16.600 MHz | Power-on reset through core control to fetch enable |

The first two `--comb` builds use Vivado out-of-context synthesis at the 100 MHz
target and generate the named configurations from the main tree.
The normal sweep of `TRY_FSM_BYPASS_PC` estimates the standalone execute function
at 6.848 ns. It tries one top-level cut and trims back to zero at the same
110.86 MHz estimate. The retained `latency_profile.json` records zero internal
execute stages and zero cuts in every MAIN. The native sample matches 64 records
in 333 cycles. The derived stateful delay estimate predicts a 5.6 MHz soft
ceiling before synthesis, so the measured whole-design report decides this trial.
The staged sweep also measures execute at 6.848 ns. It reaches 120.08 MHz with
one top-level cut and keeps the zero-cut implementation at 120.13 MHz. Its
native sample matches 64 records in 397 cycles. The pre-synthesis soft ceiling
is 4.5 MHz and the retained hardware meets the 100 MHz target.

Removing the IMEM output register on `39516dfd` passes the clock estimate for
both cores. Their 64-record native samples take 269 cycles for FSM and 333 for
staged. Both builds change the memory mapping. The preliminary ROM tables say
block RAM. The final mapping uses nine BRAM tiles, down from 24.5. Both
limiting paths terminate at an IMEM fabric register. These trials fall outside
the comparison with all three memories in block RAM.
Removing the FSM write-back register instead keeps 24.5 BRAM tiles. The clock
estimate drops below 100 MHz on the completion-to-fetch loop. The path runs
through the state-dependent decode and completion muxes, trap selection, and the
PC bypass to the IMEM BRAM address. Its 64-record native sample takes 269 cycles.
Removing the staged write-back register also keeps 24.5 BRAM tiles and misses
100 MHz on the feedback to the IMEM BRAM address. Intermediate LUT names contain
`input_retired`, but the cells belong to the core's fetch and memory controllers.
The staged 64-record native sample takes 333 cycles.
With the FSM execute-output register removed, the carry chain and the load/store
request logic share one interval before the data RAM enable. The estimate drops
to 83.278 MHz with 23.5 BRAM tiles. Its 64-record native sample takes 269 cycles.
The staged trial exposes the same carry chain from the execute input register.
It uses 24.5 BRAM tiles and matches 64 native records in 333 cycles. These two
paths motivate trying a register on load and store requests only.
The FSM memory-only register delays the request in the cycle sample, which
matches 64 records in 279 cycles, but its datapath still selects between the
live ALU result and the held register. The same 21-level static path remains.
A trial that drives the request directly from the saved result tests whether
removing this connection supplies the intended timing cut.
The staged memory-only option retains the same live connection through its
stage-control mux. Its native sample matches 64 records in 343 cycles.
The FSM request driven directly from the held result meets 100 MHz with 24.5
BRAM tiles and 2,085 LUTs. The limiting path moves to the interval from the
register-file BRAM through execute to the write-back register. The 64-record
native sample still takes 279 cycles. Ordinary instructions save one cycle
because they pass the live execute result straight to write-back.
The staged core also meets 100 MHz with 24.5 BRAM tiles and 2,300 LUTs when
requests use only the held instruction. The limiting path moves from the data
RAM enable to the write-back register's memory-fault input. The 64-record native
sample still takes 343 cycles. Both permanent configuration names reproduce the
corresponding trial estimates.

The standard Open Tools estimate for the three-cycle pico-ice FSM misses the
12 MHz goal by about 0.7 ns. Its slowest path goes through the core's completion
logic to the fetch clock enable, so a PC wait is the next boundary to compare.
The three-cycle staged build misses by about 11.4 ns. Its longest path has
25.01 ns of logic and 69.71 ns of routing. The mapped cells stay within the core,
from the decode controller through the register-file and memory stages to a
fetch clock enable. The FSM and staged builds use
3,489 and 4,041 logic cells respectively, and both use 18 EBRs.

The FSM meets 12 MHz after restoring the PC wait in `STREAMSOC_COMB_EXE`. This
build uses `39516dfd`, Yosys 0.48+51 and nextpnr-ice40 0.7-142, with the standard
Open Tools settings and unconstrained pins. The path to the core's halt-register
enable takes 24.13 ns of logic and 55.57 ns of routing. The design uses 3,494 logic
cells and 18 EBRs. The native instruction sample matches
64 records in 204 cycles, and the capacity simulation retires 155 instructions
in 499 active cycles with signature `95D1723E`, or 3.73 million instructions per
second at 12 MHz.

The staged core meets 12 MHz with `REGFILE_BRAM_EXE_OUT` under the same compiler
and device settings. The execute-output register cuts the path between decode
and completion while keeping the next-PC bypass. The new longest path takes
18.62 ns of logic and 40.45 ns of routing. The design uses 4,044 logic cells and
18 EBRs. The native instruction sample matches 64 records in 205 cycles, and the
capacity simulation retires 155 instructions in 500 active cycles with signature
`95D1723E`, or 3.72 million instructions per second at 12 MHz.

The final-source FSM rerun reproduces 12.550 MHz, the limiting halt-enable path
and the earlier utilization. The staged rerun uses 4,048 logic cells and 18 EBRs.
Its path starts at the power-on reset register and crosses the core's decode,
execute and memory controls to a fetch enable, with 16.47 ns of logic and
43.76 ns of routing. Both final-source reruns use the same capacity ELF as the
earlier pico-ice measurements.

In native capacity simulation the Arty FSM PC-bypass configuration retires 192
instructions in 1,013 active cycles, or 18.95 million instructions per second at
100 MHz. The staged configuration retires 192 in 1,206 cycles, or 15.92 million
instructions per second. The FSM with the memory-only cut retires the same 192
instructions in 866 cycles, or 22.17 million instructions per second at 100 MHz.
The staged core with the memory-only cut retires 192 in 1,059 cycles, or 18.13
million instructions per second. All four produce signature `BD7D9385`.

Native and GHDL simulation match all 64 instruction records for each selected
configuration. The sample takes 279 and 343 cycles on the Arty FSM and staged
cores, and 204 and 205 on the pico-ice cores. The report UART, registered
memory-map backpressure and execute boundary-register comparisons also pass.

Execute's reverse skid buffer holds results during backpressure. Both cores keep
execute's response ready, so synthesis removes that buffer. A full skid buffer
would add a registered data path and a second storage slot. The execute input and
output options already provide the forward register cuts tried here.

The separate pico-ice fit runs enable traps in the measurement top and keep the
same memory sizes and compiler settings. Both use capacity ELF SHA-256
`e95e01bc7a4b12759f62c978c2fec4c260d1de2659fccb4a8a785916cb81d549`.

| Trap-enabled fit run | Logic cells out of 5,280 | EBRs out of 30 | Compiler estimate | Limiting path |
|---|---:|---:|---:|---|
| FSM, `STREAMSOC_COMB_EXE` | 4,097 | 18 | 11.260 MHz | Saved decode through the carry chain and core memory control to fetch |
| Staged, `REGFILE_BRAM_EXE_OUT` | 4,957 | 18 | 16.200 MHz | Fetch and core memory control through trap selection to the IMEM address |

Both fit. The FSM misses 12 MHz with 30.40 ns of logic and 58.38 ns of routing
on its limiting path. The staged path takes 19.72 ns of logic and 42.01 ns of
routing. Its mapped LUT named for `run_report.input_retired` feeds both the
report input register and several core LUTs. The timed path takes the core
branch through the CSR read mux to IMEM.

### Phases

Each phase below is one session of work, taken in this order, and starts when the one
before it is done. Each passes its own tests and updates its own docs: the
[library guide](../include/pypeline/riscv/pypeline_riscv_guide.md), the example's and
the boards' READMEs, and [RISC-V CPU coverage](pypeline_TESTS.md#risc-v-cpu-coverage).
Its numbers go in this file with their conditions
([Measuring and testing](#measuring-and-testing)), and bench checks are the user's
([The bench](#the-bench)). When a phase lands, its entry leaves this list, with any
design text above that no later phase uses.

Every phase below is M6, and M7 starts after the last.

13. **Search for goal 2 on both boards** ([Configurations](#configurations)).
    - On each board, from goal 1's winners, add each register where the last critical
      path says, build both styles, and scan execute's fixed latencies, until a register
      added where the path says no longer raises the instructions per second. The phase
      records where each board's search stopped and why.
    - If a critical path is one that a register stage on only some lines would cut
      ([Register stages on only some lines](#register-stages-on-only-some-lines)), that
      split by class is a session of its own before the search goes on: the bypass's
      next-PC mux and the trap unit's second decision in both cores, the parser's place
      check opened for that register stage, and
      [the reference comparison](#measuring-and-testing) repeated.
    - Records: each configuration measured, on both boards in both styles, kept apart from
      [a latency the build picks](#a-latency-the-build-picks); each board's best ratio;
      and the rates its PLL can make near that estimate, apart from the estimates.
14. **A latency the build picks** ([its section](#a-latency-the-build-picks)).
    - Sweep passes re-parse the design, and the configuration log prints once per parse;
      make it print once per build.
    - The parser takes `EXE$start * EXE$end`. A build fills in the register stages from
      its `latency_profile.json`, checked against the request-to-response cycles of a
      simulation of the built hardware.
    - Each board's winners, for both goals, get named twins with `*`. The fixed-latency
      configurations stay, and a board top uses a twin only if it wins.
    - At each pin clock, the latency the build picks is recorded beside the scan's, with
      `sweep_history.json` checked for [#381](issues_inventory.md#issue-381). For goal 2,
      clock goals swept around the scan's best estimate are compared with the scan's best
      instructions per second. A shortfall that comes from the sweep gets an issue and a
      reproducer.
    - The twins join both searches.
15. **A latency for any block** ([its section](#a-latency-for-any-block)).
    - The parser takes a block's `$start` and `$end`. `DECODE` and `WRITE_BACK` take
      execute's wrapper. If a critical path runs through `TRAP`, its pure decision is first
      split from its CSR update, and [the reference comparison](#measuring-and-testing) is
      repeated.
    - The FSM core uses the block's `is_start` flag, and the staged core gets a stage of
      the block's own from the stage factory.
    - Only configurations named for it give a block a latency. The others build as
      before.
    - Letting the register read overlap a decode with a latency is a session of its own,
      only if a measured configuration calls for it.
    - Each block's latency joins both searches as a knob, tried where the winners'
      critical paths run.
16. **Qualify the winners, and land M6.**
    - Each distinct configuration chosen, for either goal on either board, runs the full
      ISA set in both styles, natively and in GHDL: 92 pairs per configuration and style
      (step 5 of [Measuring and testing](#measuring-and-testing)). The `riscv_isa_*`
      registrations take the core and the configuration as parameters. Each
      configuration also runs the stalled load with the test device that responds late.
    - Docs: the library guide's
      [Cores and configurations](../include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations)
      covers every form of line, `*` and a block's latency included, and presents the two
      cores as examples of two coding styles, with the units' ports. The example's README
      gives `CORE` and `CORE_CONFIG`. This file then keeps only what M7 uses.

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
- **No VGA on the Arty yet:** the run report's display needs a 25 MHz pixel rate, and M5
  runs the CPU and the screen on one 25 MHz clock. The Arty's pin-clock top leaves the
  display out, so its checks read RGB LED 0 and the green LEDs, without the cycle count,
  the retired count and the signature ([Deferred](#deferred)).
- **Devices to pins:** the example's device pin files (`gpio/hardware/gpio_arty_pins.py`
  and the like) already connect devices to board pin modules. The run report's pins are
  still wired in the board tops, and move to pin files too. Generated constraints place
  the modules' own ports, so no names need to match the boards' constraint files.
- **Firmware rebuilds:** a firmware edit needs the one command again, because the
  firmware is in the IMEM and DMEM contents. The up-to-date check already declares the
  firmware files.
- **Timing:** a build that fails timing writes no bitstream
  ([bitstream planning](bitstream_planning.md#command-line)). M6's cores are what let
  these builds pass. M5's manual flows keep their PLL clocks and the pico-ice's
  `--timing-allow-fail`.
- **Native simulation:** a board top on a pin clock has one clock, so it simulates
  natively as M5's board tops do.

M7 is done when:

- one `pypelinec` command per board turns the firmware of M5's bench checks into a
  bitstream for Arty and for pico-ice, and the checks pass, the Arty's without the VGA
  display;
- no wrapper or constraint file for those boards is written by hand;
- each RISC-V board top has a registered synthesis test;
- the board READMEs give the one command beside the manual steps.

## M8: Final review and what was put off

**Before it starts:** M7 is done.

M8 is the last milestone, and builds nothing of its own. It has two parts, in this order.

**1. The review.** The user reads the CPU as a whole, as someone new to it would:
- the library, `include/pypeline/riscv/` and `include/pypeline/cpu/`;
- the example SoC and the two board tops;
- the firmware and the tests;
- the docs that describe them.

The notes go to Claude in one file. Each note is acted on, tested and documented before
the decisions start, since a note can change what was put off.

**2. The decisions.** Claude first lists every item put off, with what the user needs to
decide each one:
- **Where the items are:**
  - the [Deferred](#deferred) list;
  - the guide's
    [future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work);
  - the [StreamSoC gaps](pypeline_stream_soc_gaps.md);
  - the [known issues on the CPU's path](#known-issues-on-the-cpus-path) still open;
  - the M6 steps taken only if a measured configuration calls for them, such as
    [a register stage on only some lines](#register-stages-on-only-some-lines) and a
    register read that overlaps a decode with a latency, whichever M6 didn't build;
  - notes in the READMEs and the code that name work for later: a search for
    `future work`, `deferred` and `not yet`.
- **For each item:**
  - what it would give;
  - the designs that need it now, or that none does
    ([count the users](../AGENTS.md#scope-the-design));
  - what it would touch, and how many sessions it takes;
  - the measurements that bear on it, which stay in this file;
  - a recommendation, to pursue or to drop, with the reason.

The user then decides each item:
- **Pursue it:** it becomes a milestone in this file, with its own "Before it starts" and
  "Done when". Work outside the CPU goes into the plan for its own subject, such as the
  StreamSoC gaps.
- **Keep it deferred:** it stays in [Deferred](#deferred) with its reason and what would
  bring it back.
- **Drop it:** it leaves [Deferred](#deferred), the guide's future work, the other plans
  and every README and comment that lists it as coming.

M8 is done when:
- the review's notes are acted on, and the tests, `doc_links_test` included, pass;
- every item on the list has a decision, and [Deferred](#deferred) holds only the items
  the user chose to keep;
- no dropped item is left in any doc, README or comment;
- each item pursued has its milestone.

This file then holds only the milestones still to do. If none is left, delete it, after
moving what users need to the guide and READMEs.

## Deferred

[M8](#m8-final-review-and-what-was-put-off) decides which of these to pursue.

- **Cores and devices:**
  - pipelined cores;
  - multi-cycle devices with stalls, beyond what M6 needs;
  - stores that go on once accepted, for a target known then to succeed. That saves a
    cycle per store in a program, and gives RAM and MMIO stores lines of their own;
  - a device that halts the core apart from an access.
- **The run report's VGA display on the Arty's 100 MHz pin clock:** the display advances
  one pixel every fourth cycle, or waits for a PLL to give it 25 MHz. Its PMOD module,
  `board.arty.vga_pmod_ja_jb`, names its ports `ja_0` to `jb_5`, where the `.xdc` has
  `ja[0]` to `jb[5]`, and M5's `board.vhd` port map bridges the two.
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

M6 has none left. The boards' own questions for M7 are in
[bitstream planning](bitstream_planning.md#open-questions): reset on a pin clock, pin
syntax, and OpenXC7 for the A7-100T.
