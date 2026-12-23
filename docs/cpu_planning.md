# Pypeline CPU Planning

This plans the remaining work on the RISC-V CPU and SoC written in Pypeline
([pypeline_guide.md](pypeline_guide.md)). What is built is documented elsewhere:

- the [RISC-V library guide](../include/pypeline/riscv/pypeline_riscv_guide.md): the
  single-cycle, FSM and staged cores, their configurations, the memory map, traps,
  firmware, ISA tests and future work;
- the [CPU library README](../include/pypeline/cpu/README.md): the parts no ISA owns,
  and the run report;
- the [example SoC's README](../examples/pypeline/riscv/README.md): commands, programs
  and devices;
- the [Arty](../examples/pypeline/arty/riscv/README.md) and
  [pico-ice](../examples/pypeline/pico_ice/riscv/README.md) board READMEs: board and
  measurement tops, and hardware checklists.

The wider StreamSoC port is surveyed in
[pypeline_stream_soc_gaps.md](pypeline_stream_soc_gaps.md), and one-command bitstreams
are planned in [bitstream_planning.md](bitstream_planning.md).

This file holds only what the remaining phases and milestones need. When one lands, move
what users need into those documents and delete its text here. Measured CPU numbers stay
here, with their conditions. Delete this file when the milestones are done.

## Table of Contents

- [Principles](#principles)
- [Working on the CPU](#working-on-the-cpu)
  - [The bench](#the-bench)
  - [Known issues on the CPU's path](#known-issues-on-the-cpus-path)
  - [Measuring the hardware](#measuring-the-hardware)
  - [Simulation and test cost](#simulation-and-test-cost)
  - [Single-cycle baselines](#single-cycle-baselines)
- [Milestones](#milestones)
- [M6: Multi-cycle cores at the boards' pin clocks](#m6-multi-cycle-cores-at-the-boards-pin-clocks)
  - [Goals](#goals)
  - [Goal 1's result](#goal-1s-result)
  - [What goal 1 showed about clock rates](#what-goal-1-showed-about-clock-rates)
  - [Phases](#phases)
  - [Measuring and testing](#measuring-and-testing)
  - [Register stages on only some lines](#register-stages-on-only-some-lines)
  - [A latency the build picks](#a-latency-the-build-picks)
  - [A latency for any block](#a-latency-for-any-block)
  - [Standard compiler estimates](#standard-compiler-estimates)
- [M7: One-command board bitstreams](#m7-one-command-board-bitstreams)
- [M8: Final review and what was put off](#m8-final-review-and-what-was-put-off)
- [Deferred](#deferred)
- [Open questions](#open-questions)

## Principles

- **Library first.** Cores and decoders go in `include/pypeline/riscv/`, parts no ISA
  owns in `include/pypeline/cpu/`. A compiler change enters the plan only when a
  milestone needs it and no clean library workaround exists, and it goes through the
  [issues inventory](issues_inventory.md).
- **Fix blocking bugs first.**
- **One firmware ELF, one command.** The same ELF runs natively, in GHDL and on each
  board, and every `pypelinec` run compiles it at import. Firmware inputs never include
  elaboration, pipelining or synthesis results, so a device whose result takes cycles
  gives the firmware a status bit to poll, not a cycle count.
- **Simulate before the bench.** A new board top or block runs natively before its first
  bitstream, and bench checks compare the board's run report with that simulation's.
- **Standard tools:** RISC-V GCC and the
  [pinned riscv-tests](../include/pypeline/riscv/riscv-tests/README.md).
- **Where this plan leaves a detail open,** do as StreamSoC's C core,
  [`fsm_riscv_decl.h`](../include/risc-v/fsm_riscv_decl.h), does.
- **Each milestone passes its own tests and updates its docs** before the next starts.

## Working on the CPU

### The bench

The user runs the hardware checks, on two boards as they are wired for StreamSoC.

| Board | Programmed through | Results come back through | Connected, but unused by the CPU tests |
|---|---|---|---|
| Arty A7-100T | JTAG over the board's USB cable, from Vivado's Hardware Manager (volatile) | The four green LEDs, RGB LED 0, and a monitor on the 12-bit VGA PMOD in JA and JB | The camera PMOD in JC and JD; the Ethernet port, cabled to the pico-ice |
| pico-ice | USB DFU (`make prog_pico`) | The RGB LED. The USB serial port, which the RP2040 bridges to `ICE_25` (TX) and `ICE_27` (RX) at 115,200 baud | The I2S PMOD on PMOD1, and the LAN8720 RMII board on PMOD0 |

- The bench Arty's USB-UART does not work, so no Arty check uses a serial port.
- A CPU bitstream replaces the pico-ice's audio design. Program it again after the tests
  ([pico-ice README](../examples/pypeline/pico_ice/riscv/README.md#afterwards-the-audio-design)).

### Known issues on the CPU's path

| Issue | Effect | Workaround or plan |
|---|---|---|
| [#446](issues_inventory.md#issue-446) | The pico-ice can't time an `AUTO_PIPELINE`'s operators: they need more pins than the SG48 has | Execute stays combinational there: no registers between `EXE$start` and `EXE$end`, and no picked latency. `MOST_REGISTERS_COMB_EXE` stands in for `MOST_REGISTERS` |
| [#318](issues_inventory.md#issue-318) | Vivado can remove logic that it treats as a timing loop | Check each Vivado log for `TIMING LOOPS!` |
| [#457](issues_inventory.md#issue-457) | Vivado can keep registers whose only use is simulation control | Keep observer state out of synthesized hardware |
| [#381](issues_inventory.md#issue-381) | After the sweep meets timing, it can keep a failed trim trial | With [a latency the build picks](#a-latency-the-build-picks), check the verdict against `sweep_history.json` |
| [#379](issues_inventory.md#issue-379) | After a build, native simulation runs a `@pipeline_latency` function unpipelined, when a `@MAIN` of an imported module reaches it | Matters only if the SoC's `soc()` reaches one. `make_stream_ram` is not one |
| [#122](issues_inventory.md#issue-122) | A `ready` or clock enable into an `AUTO_PIPELINE`d function is delayed with the data, so it can't stall a result already in the pipeline | `make_pipelined_unit` holds one request and buffers a result not taken |
| [#192](issues_inventory.md#issue-192) | A `Feedback` assigned on one arm of a runtime `if` is undriven on the other in VHDL only | Give it its idle value before the `if`s |
| [#146](issues_inventory.md#issue-146) | Native simulation misses a `Feedback` declared inside a compile-time `if` | Declare it before the `if` |
| [#411](issues_inventory.md#issue-411) | A local first assigned inside a runtime `if` or ternary is unknown after it | Declare it before the `if` |
| [#454](issues_inventory.md#issue-454) | An interface function doesn't feed back a plain value used before the call that produces it | Make it an interface port, or keep it in a stage's register |
| [#441](issues_inventory.md#issue-441) | A top-level `CORE` binding shadows a generated stream RAM callable | Bind `CORE_STYLE = param("CORE", ...)` |
| [#425](issues_inventory.md#issue-425) | Reusing a local for another struct type is not reliably rejected | Give each type its own local or field |
| [#402](issues_inventory.md#issue-402) | A struct constant from a module-level table does not elaborate | A typed local, `k: ctrl_t = ctrl`. Fix it before the table decoder in the [guide's future work](../include/pypeline/riscv/pypeline_riscv_guide.md#future-work) |
| [#362](issues_inventory.md#issue-362) | No bit index from a hardware value, or bit store into a struct field or array element | Index a `uint_to_array_le` array, and store into a local first |
| [#71](issues_inventory.md#issue-71) | Reading a field of a call's result, `f(x).y`, stops elaboration | Bind the result to a local first |
| [#406](issues_inventory.md#issue-406) | The Verilator and CXXRTL conversion drops `sim_print` and `sim_finish()` | CPU tests run natively and in cocotb + GHDL |

### Measuring the hardware

- **The firmware decides what synthesis keeps.** Synthesis specializes the core to its
  ROM: with trap-free `rv32ui/lui`, Vivado removes every register of the trap unit.
  Measure a feature with firmware that uses it, and check that the register count moves.
  The measurement tops run
  [`capacity.c`](../examples/pypeline/riscv/software/capacity.c).
- **Check what each memory infers.** Dropping the IMEM's output register from a short
  configuration makes Vivado build part of the IMEM from logic (9 block RAM tiles instead
  of 24.5), although its preliminary ROM table still says block RAM. Such a build is
  outside the block RAM comparison.
- **Compare on one tree.** The numbers here come from several trees: rebuild a point
  before comparing against it.
- **Use the standard compiler estimate:** `pypelinec --jobs 1` on the measurement tops,
  with the backend's default settings and `--comb`, which keeps exactly the
  configuration's register places.
- **pico-ice numbers are noisy.** Cell counts move by several percent with changes that
  keep the logic, and the placement seed moves an estimate by a few percent.
- **nextpnr's iCE40 estimate is pessimistic:** bench builds estimating 9.7 to 10.4 MHz
  run correctly at 15.938 MHz. A `--bit_gen` build still stops on a failed estimate
  ([bitstream planning](bitstream_planning.md#command-line)), so M6 and M7 target the
  estimate.

### Simulation and test cost

- The ISA programs run 6 to 928 cycles in the trap-free environment and 83 to 1,005 in
  the `p` environment. A multi-cycle core multiplies each count by its cycles per
  instruction, and `MAX_CYCLES` scales with it.
- Native simulation of the example top with `-D CORE_CONFIG=STREAMSOC --comb`: the FSM
  core simulates 60 cycles in 4.6 s, the staged core 20 cycles in 3.1 s (working tree
  based on `31c7e088`, Intel Core i5-750, run alone).
- GHDL: the 97 single-cycle `native_vs_vhdl_sim` comparisons took 1,965 s on three
  workers, 28 to 177 s each (GHDL 4.0.0-dev mcode, Python 3.8).

### Single-cycle baselines

Sizes are IMEM/DMEM bytes. The single-cycle core's memories read combinationally, so it
is a reference for the multi-cycle cores, not a candidate.

| Build | Tool and part | Result |
|---|---|---|
| Arty board top `riscv_board_arty`: checksum with traps, the run report, VGA and USB-UART pins | Vivado 2019.2 out-of-context synthesis, A7-100T `xc7a100tcsg324-1` | 39.014 MHz, 3,420 LUTs (344 of them LUT RAM), 883 registers, no block RAM or DSP |
| pico-ice board top `riscv_board_pico_ice`: `rv32ui/lui` with the run report, 256/16, unconstrained pins, seed 1 | Yosys 0.48+51, nextpnr-ice40 0.7-142, UP5K SG48 | 10.76 MHz, 2,464 of 5,280 logic cells, one block RAM |
| pico-ice bench builds, `ice40.pcf` pins, seed 0: blink (128/4), UART echo (256/16), `rv32ui/lui` report (256/16) | The same tools and part | 9.80, 9.69 and 10.36 MHz; 3,969, 4,156 and 2,287 logic cells. All three run correctly at 15.938 MHz |
| Arty measurement top: `capacity.c`, 64 KiB/32 KiB, traps, working tree based on `55ba3f3f` | Vivado 2019.2 as above | 43.592 MHz at one cycle per instruction. 7,723 LUTs (4,184 of them LUT RAM), 829 registers, no block RAM |
| pico-ice measurement top: `capacity.c`, 4 KiB/2 KiB | Yosys, stopped after ABC9 | Far over capacity: 21,369 LUTs and 18,321 flip-flops |

## Milestones

| Milestone | Delivers | Before it starts | Done when |
|---|---|---|---|
| [M6](#m6-multi-cycle-cores-at-the-boards-pin-clocks) | Two multi-cycle RV32I cores whose clock edges fall where a configuration puts them, searched for the most instructions per second | M5, done | Goal 1 is met and goal 2's search is done, latencies the build picks and latencies for any block are tried, and the winners pass the ISA tests in both styles, natively and in GHDL, and a test device that responds late |
| [M7](#m7-one-command-board-bitstreams) | RISC-V board tops on an M6 core and the boards' pin clocks, built to bitstreams by one command | M6 done, and bitstream planning's pin-clock phases for iCE40 and Vivado | One command per board builds the bitstream for the same firmware on Arty and on pico-ice, with no hand-written wrapper or constraint file |
| [M8](#m8-final-review-and-what-was-put-off) | The user's final review of the whole CPU, then a decision on each item put off | M7 done | The review's notes are acted on, and every item put off is pursued, kept deferred or dropped |

## M6: Multi-cycle cores at the boards' pin clocks

The [FSM core](../include/pypeline/riscv/pypeline_riscv_guide.md#the-fsm-core) and the
[staged core](../include/pypeline/riscv/pypeline_riscv_guide.md#the-staged-core) take the
same named
[configurations](../include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations).
Goal 1 is met. What remains is goal 2's search, two more forms of latency and
qualification ([Phases](#phases)).

### Goals

- **Goal 1, met: the most instructions per second at each pin clock,** 100 MHz on Arty
  and 12 MHz on pico-ice, in each core style ([result](#goal-1s-result)).
- **Goal 2: the most instructions per second each FPGA can run.** It comes after goal 1
  and before M7.
  - The clock is whatever gives the most, slower or faster than the pin clock. Goal 1's
    pin clocks serve bring-up and M7, and don't limit this goal.
    - Arty: any rate the FPGA's PLL or MMCM makes, close to any estimate.
    - pico-ice: the 12 MHz pin clock, or a PLL rate from about 16 MHz. An estimate
      between the two is worth 12 MHz.
  - A configuration's **cycles per instruction** are the register stages on its longest
    line: its slowest instruction, with every unit at its fixed latency. Its
    instructions per second are the clock divided by that count. No program or
    instruction mix enters the measure.
  - Area and power are not goals, as long as the design fits.
- **The IMEM and DMEM stay in block RAM.** Every search build is a board's measurement
  top: 64 KiB and 32 KiB with traps on Arty, 4 KiB and 2 KiB without traps on pico-ice,
  both read on a clock edge. The register file is in block RAM, or in LUTs or flip-flops.
  A pico-ice build with traps is a fit result, recorded apart.

### Goal 1's result

The fewest cycles per instruction found to meet each pin clock:

| Board | Core | Configuration | Cycles, other / load, store | Estimate |
|---|---|---|---:|---:|
| Arty, 100 MHz | FSM | `WB_REG_MEM_IN_PC_BYPASS` | 4 / 6 | 101.978 MHz |
| Arty, 100 MHz | Staged | `WB_REG_EXE_INPUT_MEM_IN_PC_BYPASS` | 5 / 7 | 104.428 MHz |
| pico-ice, 12 MHz | FSM | `STREAMSOC_COMB_EXE` | 3 / 4 | 12.550 MHz |
| pico-ice, 12 MHz | Staged | `REGFILE_BRAM_EXE_OUT` | 3 / 4 | 16.600 MHz |

These are selected on synthesis estimates with unconstrained pins
([Standard compiler estimates](#standard-compiler-estimates)). None of the four has been
routed with board pins. The shortest configurations that have met their clock routed
with board pins take more cycles:

- Arty: `WB_REG_RF0_DM0_EXE0` (FSM, 6 / 7, after physical optimization) and
  `WB_REG_EXE_IO_DM0` (staged, 7 / 8);
- pico-ice: `MOST_REGISTERS_COMB_EXE` (FSM, 7 / 9) and `STREAMSOC` (staged, 5 / 6).

### What goal 1 showed about clock rates

Goal 2's search starts from this knowledge, not from goal 1's winners. Goal 1 aimed at
the pin clocks: most cycle counts had one placement or two tried, on several trees, so a
better placement at any count is likely.

**Best estimate at each count of cycles per instruction,** in MHz, with the million
instructions per second it gives at a clock the board can make. An empty cell was not
measured.

| Cycles | Arty FSM | Arty staged | pico-ice FSM | pico-ice staged |
|---:|---|---|---|---|
| 2 (`REGFILE_COMB`) | | | | |
| 3 | 52.4 (17.5) | 59.5 (19.8) | 12.2 (4.0) | 12.0, misses 12 MHz |
| 4 | | | 12.6 (3.0) | 16.6 (4.1) |
| 5 | 92.0 (18.4) | | | |
| 6 | 110.9 (18.5) | 91.2 (15.2) | | 16.25 (2.7) |
| 7 | 107.4 (15.3) | 120.1 (17.2) | | |
| 8 | | 120.1 (15.0) | | |
| 9 | | | 15.6 (1.3) | 16.4 (1.8) |

Every count above 9 measured under 10 million.

**What it takes to beat the best.** A count of N cycles beats it only with a clock above
N times the best:

- Arty, 19.8 million: 79 MHz at 4 cycles, 99 at 5, 119 at 6, 139 at 7, 159 at 8.
- pico-ice, 4.1 million: 16.5 MHz at 4 cycles and 21 at 5. At 3 cycles any PLL rate wins
  (16 MHz gives 5.3), and at 2, meeting 12 MHz is enough (6.0).

**Arty: what limited the clock**

| Clock reached | Limiting path |
|---|---|
| 3 cycles, 52 to 60 MHz | IMEM block RAM output, through decode, execute and the next PC, to the IMEM address: 16 to 18 ns, 25 to 27 logic levels |
| 83 to 88 MHz | Execute's subtract carry chain into the data RAM's enable, with no register after execute on the `other` line |
| 91 to 92 MHz | Completion and trap selection through the PC bypass to the IMEM address, with no write-back register |
| 107 to 120 MHz, the best reached | Fetch through the core's memory control to the data RAM's enable. Nothing has cut this path yet |

- **Helped:** `WRITE_BACK |`; a register on execute's input or result; the PC bypass,
  which saves a cycle for little clock; dropping the register file's and data RAM's
  output registers, which saves cycles and still meets 100 MHz.
- **Helped only with its path removed:** `EXE | MEM$start` raised the clock once loads
  and stores took their request from the held result alone. While the request could still
  take the live ALU result, the static path stayed.
- **Execute alone takes 6.85 ns,** so above about 146 MHz it needs registers inside
  (`EXE$start | ... EXE$end`).
- **Paths out of the core:** core logic into the run report's and the memory map's input
  registers took up to 9 ns in `MOST_REGISTERS` builds. Check them as the clock passes
  about 110 MHz.

**pico-ice: what limited the clock**

- Routing is about 70% of the limiting path.
- The limiting paths run from decode through execute and completion control to the next
  PC and fetch. `PC$start | PC$end` and execute's output register are the cuts that moved
  them.
- No registers inside execute until [#446](issues_inventory.md#issue-446) is fixed.
- With traps on, goal 1's two configurations still fit: 4,097 (FSM) and 4,957 (staged)
  of 5,280 logic cells. The FSM then misses 12 MHz, at 11.26 MHz.

### Phases

Each phase is one session, taken in this order. It passes its own tests and updates its
docs: the [library guide](../include/pypeline/riscv/pypeline_riscv_guide.md), the
example's and the boards' READMEs, and
[RISC-V CPU coverage](pypeline_TESTS.md#risc-v-cpu-coverage). Its numbers go in this file
with their conditions, and bench checks are the user's. When a phase lands, its entry
leaves this list, with any text here that no later phase uses. Every phase below is M6.

13. **Search for goal 2 on both boards.**
    - Start at the fewest cycles the memories allow and go up: 2 (register file in LUTs
      or flip-flops) and 3 (where it can be in block RAM), then 4, 5 and on.
    - At each count, on each board and in both styles, find the placement with the
      highest estimate. One count can be reached by many placements: cut the path that
      limits, spread the stages evenly, and compare several. Execute's fixed latency is
      one of the places
      ([Writing a configuration](../include/pypeline/riscv/pypeline_riscv_guide.md#writing-a-configuration)
      lists them all, and what each shortens).
    - Don't grow the search from goal 1's winners. Use
      [what goal 1 showed](#what-goal-1-showed-about-clock-rates) to choose the first
      placements, and rebuild its best points on the current tree first.
    - Keep going until the best instructions per second is known: stop on a board when
      the clock a higher count would need is out of reach of the paths that then limit,
      and record why.
    - If a limiting path is one that
      [a register stage on only some lines](#register-stages-on-only-some-lines) would
      cut, that split is a session of its own before the search goes on.
    - An idea for the FSM core, from StreamSoC's notes: a one-hot state register.
    - Record each configuration measured: its cycles, estimate, instructions per second
      and limiting path. Record each board's best, with the PLL setting that makes its
      clock, and give each configuration kept a name in `CONFIGURATIONS`.
14. **[A latency the build picks](#a-latency-the-build-picks).**
    - The parser takes `EXE$start * EXE$end`. A build fills in the register stages from
      its `latency_profile.json`, checked against the request-to-response cycles of a
      simulation of the built hardware.
    - Sweep passes re-parse the design and print the configuration log each time: print
      it once per build.
    - Each winner of both goals gets a named twin with `*`. The fixed-latency
      configurations stay, and a board top uses a twin only if it wins.
    - At each pin clock, record the latency the build picks beside the fixed scan's,
      checking `sweep_history.json` for [#381](issues_inventory.md#issue-381). For goal 2,
      sweep clock goals around the best estimate and compare instructions per second. A
      shortfall that comes from the sweep gets an issue and a reproducer.
15. **[A latency for any block](#a-latency-for-any-block).**
    - The parser takes a block's `$start` and `$end`. `DECODE` and `WRITE_BACK` take
      execute's wrapper. If a path runs through `TRAP`, split its pure decision from its
      CSR update first, and repeat
      [the reference comparison](#measuring-and-testing).
    - The FSM core uses its `is_start` flag, and the staged core gets a stage of the
      block's own from the stage factory.
    - Only configurations named for it give a block a latency. Each block's latency joins
      both goals' searches.
16. **Qualify the winners and land M6.**
    - Each distinct configuration chosen, for either goal on either board, runs the full
      ISA set in both styles, natively and in GHDL: 40 programs without traps and 52 with
      them, 92 pairs per configuration and style. The `riscv_isa_*` registrations take
      the core and the configuration as parameters. Each configuration also runs the
      stalled load with the test device that responds late.
    - Route the winners with board pins, the Arty's in Vivado and the pico-ice's in
      nextpnr. If one fails at its clock, try the next candidate.
    - Docs: the guide's Cores and configurations covers every form of line, and the
      example's README gives `CORE` and `CORE_CONFIG`. This file then keeps only what M7
      uses.

### Measuring and testing

- **Changing shared logic:** before changing stage logic, the decoder or the trap unit,
  save the single-cycle core's `RISCV_TRACE` traces of fixed ELFs, and compare them line
  for line afterwards: two cores that share a changed decoder can agree on the same
  error. The ELFs are `rv32ui/ld_st` with and without traps, every `rv32mi` program in
  `TRAP_ISA_TESTS`, the checksum with and without traps, `traps.c`, `compute.c`,
  `loopback.c`, `hello.c` and `blinky.c` (`BLINK_CYCLES=32`, 160 cycles). Also run
  `riscv_halt_test`, `riscv_reset_test`, `riscv_trap_test` and `riscv_mmio_fields_test`.
- **A new configuration** runs
  [`riscv_core_records_test.py`](../src/tests/pypeline_tests/inst/riscv_core_records_test.py)
  `--program cycles` before its numbers are trusted: each load and store width, a branch,
  a jump and a trap. Its instruction records match the single-cycle core's whatever the
  cycle counts, and native simulation matches GHDL cycle by cycle.
- **With each number, record what it was measured on:** the revision, top, core,
  normalized lines, part, tools, timing stage (synthesis or routed), constraints, seed,
  firmware hash, traps and memory sizes, with the limiting path and each memory's
  resources. Record failures too.
- **Synthesis and routing:** pypelinec's Vivado estimate is from synthesis, and a
  bitstream build checks routed timing, which can be worse. For example,
  `WB_REG_RF0_DM0_EXE0` is estimated at 107 MHz, but its routed build missed 100 MHz by
  25 ps until physical optimization. Goal 2's numbers are estimates until a PLL clocks a
  board at them ([bitstream planning's later phases](bitstream_planning.md#phases)).
- **A program's own rate** is recorded apart from the configuration's: the clock times
  the retired instructions over the cycles, for a named ELF, from the reset's release to
  the halt. The [run report](../include/pypeline/cpu/README.md#run-report) counts both.
- **Builds and their cost,** on the working tree based on `e02b624e`, on a shared
  machine, so rough: the Arty measurement top takes 7 min (FSM) and 11.5 min (staged) of
  Vivado synthesis, and the pico-ice's 38 and 47 min of Yosys and nextpnr, to a failed
  placement.

### Register stages on only some lines

Every line of a configuration has the same register stages, except after execute. A
register on only some lines, at a place every line passes, is a register with a bypass
around it. Static timing times the path through the bypass although no instruction takes
it (a false path), so the clock doesn't improve, and the classes with the register pay a
cycle for nothing.

Making one pay takes a split of the logic by class, which removes the path from the
hardware. A register at the PC for branches and jumps only, for example, needs classes of
their own for them, and a next-PC mux of the bypass's own:

```python
next_pc = next_pc_mux(decoded, alu_result, pc_plus4)  # into the PC register
bypass_decoded: decoded_t = decoded
bypass_decoded.pc_src = 0  # PC + 4: execute's result and the compare are off this path
bypass_next_pc = next_pc_mux(bypass_decoded, alu_result, pc_plus4)  # to the IMEM
```

The trap unit's decision reads the next PC, so it gets a second instance with `pc_src` 0
too, while its CSR update stays one instance. Each place needs its own split: a register
before execute for loads and stores only needs an address adder of their own. Don't use a
false-path constraint: no tool checks that no instruction takes the path.

Only the longest line counts, so a register on shorter lines costs nothing in the
measure. Build a split only when a measured path calls for it.

### A latency the build picks

Execute's latency is fixed in the lines, as `AUTO_PIPELINE(latency=N)`. Without
`latency=`, an `AUTO_PIPELINE` gets the fewest registers that meet the clock goal
([Controlling the latency](pypeline_guide.md#controlling-the-latency-latency-start_latency-max_latency)).
A line written `EXE$start * EXE$end` leaves the count to the build.

- Cores and firmware don't change: both cores wait for execute's `valid`, nothing reads
  `.latency`, and the build needs no extra elaboration pass. One configuration can serve
  both boards.
- The cycle count is known only after the build, from
  [`latency_profile.json`](SWEEP_DESIGN.md#5-latency-memory).
- Goal 1 takes one build per board, itself several synthesis runs, since it retries with
  fewer registers ([`--pipeline_min_effort`](SWEEP_DESIGN.md#6-command-line)). That
  doesn't prove the fewest.
- For goal 2 the knob becomes the clock goal, and each one tried is a sweep, so a scan of
  fixed latencies is cheaper.
- The build adds registers only inside execute. When the path is elsewhere, it stops and
  names the function.
- A plain native run reads a picked latency as 0, so its cycle counts differ from the
  hardware's. A bench comparison needs
  [a simulation of the built hardware](README.md#simulating-a-testbench-on-built-hardware).
- `sweep_fsm_auto_pipeline_test.py` sweeps an FSM with an `AUTO_PIPELINE` region inside.
  No CPU-sized design has been tried.

### A latency for any block

`DECODE`, `WRITE_BACK`, `TRAP` and `NEXT_PC` are combinational. A line can give a block a
latency as execute has:

```text
PC FETCH$start | FETCH$end DECODE$start | DECODE$end REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC
```

- The block's pure function goes in execute's wrapper, an `AUTO_PIPELINE(latency=N)`
  behind stream ports, and the core waits for its `valid`. A picked latency then applies
  to it too.
- Only pure logic takes the wrapper. `DECODE` and `WRITE_BACK` are pure. `TRAP` holds the
  CSRs, so its pure decision is split from the one CSR update first. `NEXT_PC` has no
  logic to pipeline.
- In the FSM core the block's code splits around the wrapper: `$start` sends the request
  and `$end` waits, using the state's `is_start` flag. The staged core gets a stage of the
  block's own.
- A line that lists a block without `$start` and `$end` keeps it combinational.
- The register read then waits for `DECODE$end`, since lines list blocks in order.
  Overlapping the two is a change of its own, made only if a measured configuration calls
  for it.

### Standard compiler estimates

The trials behind goal 1: each board's measurement top with `pypelinec --jobs 1`, default
settings, `--comb` and unconstrained pins, on working trees based on `accf85be` and
`39516dfd`.

- Arty: Vivado 2019.2 (build 2708876) out-of-context synthesis for `xc7a100tcsg324-1` at
  100 MHz. Firmware ELF SHA-256
  `cdd0df0e594fc410d2b1369f0a7ead7942461565cfb5df30034cb69c57aeee3d`.
- pico-ice: Yosys 0.48+51 and nextpnr-ice40 0.7-142, UP5K SG48 at 12 MHz, seed 1.
  Firmware ELF SHA-256
  `85423dadfb567a44ec21217883b42d21cd098f7ebb68b653e7ce4f9d1d1cb620`.

A `TRY_` name is one change to the Arty configuration of its style that has the PC
bypass: without the IMEM output register (`IMEM_OUT_0`), without the write-back register
(`WB_0`), without execute's output register (`EXE_OUT_0`), or with that register on loads
and stores only (`MEM_IN`).

| Core and configuration | Cycles, other / load, store | Compiler estimate | Limiting path |
|---|---:|---:|---|
| Arty FSM, `WB_REG_RF0_DM0_EXE0` | 6 / 7 | 107.377 MHz | Fetch through core memory control to data RAM enable |
| Arty staged, `WB_REG_EXE_IO_DM0` | 7 / 8 | 120.149 MHz | Fetch sent state through core memory control to data RAM enable |
| Arty FSM, `WB_REG_RF0_DM0_EXE0_PC_BYPASS` | 5 / 6 | 110.86 MHz | Fetch through core memory control to data RAM enable |
| Arty staged, `WB_REG_EXE_IO_DM0_PC_BYPASS` | 6 / 7 | 120.13 MHz | Fetch sent state through core memory control to data RAM enable |
| Arty FSM, `TRY_FSM_IMEM_OUT_0` | 4 / 5 | 104.811 MHz, IMEM mapped to logic | Saved instruction through trap control to an IMEM read register |
| Arty staged, `TRY_STAGED_IMEM_OUT_0` | 5 / 6 | 105.742 MHz, IMEM mapped to logic | Saved write-back instruction through trap control to an IMEM read register |
| Arty FSM, `TRY_FSM_WB_0` | 4 / 5 | 91.954 MHz | FSM state through completion and trap selection to the IMEM BRAM address |
| Arty staged, `TRY_STAGED_WB_0` | 5 / 6 | 91.241 MHz | Execute hold through stage control to the IMEM BRAM address |
| Arty FSM, `TRY_FSM_EXE_OUT_0` | 4 / 5 | 83.278 MHz | Decoded opcode through execute's subtract carry chain to data RAM enable |
| Arty staged, `TRY_STAGED_EXE_OUT_0` | 5 / 6 | 85.317 MHz | Execute input register through the subtract carry chain to data RAM enable |
| Arty FSM, `TRY_FSM_MEM_IN` | 4 / 6 | 83.375 MHz | Decoded opcode through the same carry chain to data RAM enable |
| Arty staged, `TRY_STAGED_MEM_IN` | 5 / 7 | 88.129 MHz | Execute input register through the same carry chain to data RAM enable |
| Arty FSM, `WB_REG_MEM_IN_PC_BYPASS` | 4 / 6 | 101.978 MHz | Register-file BRAM through the subtract carry chain to the write-back register |
| Arty staged, `WB_REG_EXE_INPUT_MEM_IN_PC_BYPASS` | 5 / 7 | 104.428 MHz | Execute input register through the subtract carry chain to the write-back fault register |
| pico-ice FSM, `REGFILE_BRAM` | 2 / 3 | 11.900 MHz | Execute and completion control through the next-PC bypass to fetch enable |
| pico-ice staged, `REGFILE_BRAM` | 2 / 3 | 10.560 MHz | Decode control through the register-file and memory handshake to fetch enable |
| pico-ice FSM, `STREAMSOC_COMB_EXE` | 3 / 4 | 12.550 MHz | Saved decode through the register file and memory response control to the core's halt enable |
| pico-ice staged, `REGFILE_BRAM_EXE_OUT` on `39516dfd` | 3 / 4 | 16.930 MHz | Decode control through the register-file handshake to the execute output register |
| pico-ice staged, `REGFILE_BRAM_EXE_OUT` with loads and stores requesting from held values | 3 / 4 | 16.600 MHz | Power-on reset through core control to fetch enable |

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
  - UART divisors already follow each clock domain's rate. The pico-ice top also takes
    its report's repeat period from the clock rate, as it now does from `PLL_CLK_MHZ`.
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
  - pipelined cores, which would read `.latency` to size their hazard checks and
    forwarding paths;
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
  - loading firmware at run time;
  - the UP5K's SPRAM, which takes no initial contents from the bitstream.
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
