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
  - [The configuration for each pin clock](#the-configuration-for-each-pin-clock)
  - [Goal 2's result](#goal-2s-result)
  - [Phases](#phases)
  - [Measuring and testing](#measuring-and-testing)
  - [Register stages on only some lines](#register-stages-on-only-some-lines)
  - [A latency the build picks](#a-latency-the-build-picks)
  - [A latency for any block](#a-latency-for-any-block)
  - [Standard compiler estimates](#standard-compiler-estimates)
- [M7: One-command board bitstreams](#m7-one-command-board-bitstreams)
  - [100 MHz through OpenXC7](#100-mhz-through-openxc7)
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
- **Check what each memory infers.** The IMEM and the data RAM ask for block RAM
  (`force_block_ram`), because Vivado built part of the IMEM from logic in a short
  configuration without its output register (9 block RAM tiles), although its preliminary
  ROM table still said block RAM. The two take 23.5 tiles on Arty. The register file is a
  24th when Vivado uses block RAM for it; without output registers it often picks LUT RAM
  and a register instead, which is faster.
- **Compare on one tree.** The numbers here come from several trees: rebuild a point
  before comparing against it.
- **Use the standard compiler estimate:** `pypelinec --jobs 1` on the measurement tops,
  with the backend's default settings and `--comb`, which keeps exactly the
  configuration's register places. For the highest clock, add `-D GOAL_MHZ=1000`: with a
  goal a build can meet, Vivado's estimate depends on the goal.
- **pico-ice numbers are noisy.** Cell counts move by several percent with changes that
  keep the logic, and the placement seed moves an estimate by a few percent.
- **nextpnr's iCE40 estimate is pessimistic:** bench builds estimating 9.7 to 10.4 MHz
  run correctly at 15.938 MHz. A `--pins` build still stops on a failed estimate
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
| [M7](#m7-one-command-board-bitstreams) | RISC-V board tops on an M6 core and the boards' pin clocks, built to bitstreams by one command | M6 done, and bitstream planning's pico-ice and Arty phases | One command per board, with the board's pin file, builds the bitstream for the same firmware on Arty and on pico-ice, with no hand-written wrapper |
| [M8](#m8-final-review-and-what-was-put-off) | The user's final review of the whole CPU, then a decision on each item put off | M7 done | The review's notes are acted on, and every item put off is pursued, kept deferred or dropped |

## M6: Multi-cycle cores at the boards' pin clocks

The [FSM core](../include/pypeline/riscv/pypeline_riscv_guide.md#the-fsm-core) and the
[staged core](../include/pypeline/riscv/pypeline_riscv_guide.md#the-staged-core) take the
same named
[configurations](../include/pypeline/riscv/pypeline_riscv_guide.md#cores-and-configurations).
Goal 1 and goal 2's search are complete. The [phases](#phases) list the remaining
latency work and full CPU qualification.

### Goals

- **Goal 1, met: the most instructions per second at each pin clock,** 100 MHz on Arty
  and 12 MHz on pico-ice, in each core style ([result](#goal-1s-result)). A goal 2 winner
  that meets the pin clock is used there too. A pin clock keeps a configuration of its own
  only when the winner misses it.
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

A goal 2 winner that meets its board's pin clock is the choice there too. Three of the four
do. The Arty staged winner stops at 89.3 MHz, so that core has a configuration of its own
for the 100 MHz pin clock:

| Board, pin clock | Core | Configuration | Cycles | Estimate | Routed with board pins |
|---|---|---|---:|---:|---:|
| Arty, 100 MHz | FSM | `REGFILE_BRAM_OTHER_EXE_REG`, goal 2's winner | 3 | 128.5 MHz | 110.2 MHz |
| Arty, 100 MHz | Staged | `REGFILE_BRAM_OTHER_EXE_REG`, only for the pin clock | 3 | 128.4 MHz | 109.9 MHz |
| pico-ice, 12 MHz | FSM | `REGFILE_BRAM_OTHER_EXE_REG`, goal 2's winner | 3 | 21.3 MHz | 20.3 MHz |
| pico-ice, 12 MHz | Staged | `REGFILE_BRAM_OTHER_EXE_REG`, goal 2's winner | 3 | 18.5 MHz | 19.8 MHz |

The Arty cores are synthesized at a 1 GHz goal, then placed and routed at 100 MHz in
Vivado's default steps. The synthesis goal matters here too: synthesized at 100 MHz, the FSM
core missed its clock by 0.33 ns after routing, with 1,898 LUTs instead of 1,959. The pico-ice cores are placed and routed by
nextpnr at 12 MHz with the board's PCF, seed 1.

In those tools nothing shorter meets either clock: two cycles reach 89.3 MHz in Vivado and
don't fit the pico-ice.

### The configuration for each pin clock

A board top built with `--pins` ([M7](#m7-one-command-board-bitstreams)) uses:

| Board, pin clock | `-D CORE` | `-D CORE_CONFIG` | Instructions per second |
|---|---|---|---:|
| Arty, 100 MHz | `fsm` | `EXE_IO_LATENCY_4_WB_REG` | 10 million |
| pico-ice, 12 MHz | `fsm` | `REGFILE_BRAM_OTHER_EXE_REG` | 4 million |

The pico-ice's lines put the register file in block RAM and a register after execute, so
every instruction takes three cycles. The staged core takes them at the same rate there;
the FSM core is the default because it is smaller and has a little more margin after
routing.

The Arty's `--pins` builds go through OpenXC7, where those three-cycle lines reach
90.84 MHz. Its lines put a register before and after execute, four inside it and one after
write-back, ten cycles, [found through OpenXC7](#100-mhz-through-openxc7). The three-cycle
lines do meet 100 MHz in Vivado, on both cores, at 33.3 million instructions per second. The Arty takes the
FSM core: the staged core reaches 67.17 MHz at ten cycles and 97.41 MHz at nine. Phases 14
and 15 update the table if they find a better configuration.

### Goal 2's result

The most instructions per second found on each board, in each core style:

| Board | Core | Configuration | Cycles | Clock | Million instructions per second |
|---|---|---|---:|---:|---:|
| Arty | Staged | `REGFILE_COMB_OTHER_EXE_REG` | 2 | 89.333 MHz | 44.7 |
| Arty | FSM | `REGFILE_BRAM_OTHER_EXE_REG` | 3 | 128.378 MHz | 42.8 |
| pico-ice | FSM | `REGFILE_BRAM_OTHER_EXE_REG` | 3 | 21.0 MHz | 7.0 |
| pico-ice | Staged | `REGFILE_BRAM_OTHER_EXE_REG` | 3 | 18.375 MHz | 6.1 |

Each clock is the highest rate the board's PLL can make at or under the
[estimate](#standard-compiler-estimates), with unconstrained pins: from synthesis on Arty,
placed and routed on pico-ice.

- **Neither core style is much faster on Arty.** At three cycles both reach 128 MHz. At two
  the staged core leads by 7%, since the FSM's state decoding adds a level of logic in
  front of the data RAM. On pico-ice the FSM leads by 14%.
- **Two and three cycles are close on Arty:** 44.7 and 42.8 million for the staged core,
  41.9 and 42.8 for the FSM. A small change to either can change the winner.

**The best clock at each count,** in MHz, with the million instructions per second:

| Cycles | Arty FSM | Arty staged | pico-ice FSM | pico-ice staged |
|---:|---|---|---|---|
| 2 | 83.7 (41.9) | 89.3 (44.7) | Doesn't fit: 6,464 of 5,280 cells | Not built |
| 3 | 128.5 (42.8) | 128.4 (42.8) | 21.3 (7.1) | 18.5 (6.2) |
| 4 or more | Can't win: needs 171 | Can't win: needs 179 | Can't win: needs 28.0 | Can't win: needs 24.5 |

**Why more cycles can't win.** A count of N beats the best only with a clock above N times
it.

- Arty, four or more: the SoC's memory map takes 7.3 ns to respond in every build, so no
  configuration of either core passes 136 MHz. The FSM core with the most registers, at 13
  cycles, reaches exactly that, and its next path would stop it at 144 MHz.
- Arty, three, staged core: it would need 134 MHz (7.46 ns) to beat its two cycles, and
  three cycles have one register to add. In front of execute or the data memory, it leaves
  7.73 ns from the load's address to the next fetch. After them, it leaves the two-cycle
  core's 11.2 ns in front.
- pico-ice: at three cycles execute has a cycle of its own, and it can't hold a register
  inside ([#446](issues_inventory.md#issue-446)). With a register at every other place, nine
  cycles, the FSM core reaches 22.9 MHz. Four cycles would need 28.0 MHz on the FSM core and
  24.5 on the staged core, which has the same execute.

**What limits the winners,** for whoever raises them next:

- Arty, two cycles: the IMEM's output, through the register file, the load and store
  address and its range check, to the data RAM's write enable. A store could write the RAM
  a cycle later, from registers, since no access follows it that soon. The next path is
  behind it at 11.0 ns, so that is worth up to 8% on the FSM and 2% on the staged core.
- Arty, three cycles: nothing stands out. Decode, the next PC, the address check and the
  load data are all between 7.2 and 7.8 ns.
- pico-ice: execute alone, from the saved instruction through the ALU to the result
  register. It needs registers inside execute ([#446](issues_inventory.md#issue-446)) to
  go faster.

**What made the short configurations fast.** Changes to the cores, none of which adds a
cycle, measured on the Arty FSM core as each was made. These builds' goals were 12 to 47%
above their estimates instead of 1 GHz, so the steps count here, not the last digits:

| Change | Before | After |
|---|---:|---:|
| [The stage after `EXE` on the `other` line](#register-stages-on-only-some-lines), with every block after a register stage [reading registers](../include/pypeline/riscv/pypeline_riscv_guide.md#the-fsm-core): two cycles, against `REGFILE_COMB` | 57.7 MHz | 67.3 MHz |
| An adder for the load and store address alone, off execute's result mux: two cycles | 67.3 MHz | 76.2 MHz |
| Every load and store goes to the data memory, faulting ones too, so the address checks don't gate the request: two cycles | 76.2 MHz | 83.7 MHz |
| Decode recognizes the CSR instructions, so the trap unit doesn't start from the instruction word: three cycles | 116.0 MHz | 128.5 MHz |

**Configuration lines are enough.** Every register placement the search needed can be
written as a line, once the `other` line takes its own stage after `EXE`. The other gains
were logic changes, which a structure of raw flags wouldn't express either. Not tried: a
stage after decode, in front of the data RAM's enable or after trap selection, since no
measured path called for one at a count that could win.

### Phases

Each phase is one session, taken in this order. It passes its own tests and updates its
docs: the [library guide](../include/pypeline/riscv/pypeline_riscv_guide.md), the
example's and the boards' READMEs, and
[RISC-V CPU coverage](pypeline_TESTS.md#risc-v-cpu-coverage). Its numbers go in this file
with their conditions, and bench checks are the user's. When a phase lands, its entry
leaves this list, with any text here that no later phase uses. Every phase below is M6.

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
    - Route goal 2's winners with board pins at their PLL clocks, the Arty's in Vivado and
      the pico-ice's in nextpnr. If one fails at its clock, try the next candidate. The pin
      clocks' choices [are routed](#goal-1s-result) already: repeat theirs only if a later
      phase changes them.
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
  25 ps until physical optimization. Synthesize a routed Vivado build at a 1 GHz goal too,
  with the real clock from place and route on: that alone took the FSM core's slack at
  100 MHz from -0.33 to 0.92 ns. Goal 2's numbers are estimates until a PLL clocks a
  board at them, which `--pins` builds don't support
  ([future work](bitstream_planning.md#one-pll)).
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

The stage after `EXE` on the `other` line only is not such a register. Loads and stores
wait for the data memory's own register at the same point, so every instruction waits for
a clock edge between execute and write-back, and nothing bypasses it. That has to hold for
every instruction, so a load or store whose address faults goes through the data memory
too, as a read that nothing uses.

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

Goal 2's builds, which also give goal 1's result: each board's measurement top with
`pypelinec --jobs 1`, `--comb`, default settings and unconstrained pins, on `632b9375` with
the changes [above](#goal-2s-result).

- Arty: Vivado 2019.2 (build 2708876) out-of-context synthesis for `xc7a100tcsg324-1`, at
  a 1 GHz goal, which measures the highest clock ([why](#measuring-the-hardware)).
  Firmware ELF SHA-256
  `cdd0df0e594fc410d2b1369f0a7ead7942461565cfb5df30034cb69c57aeee3d`.
  At a nearer goal the estimate changes: with 128.378 MHz as its goal, the FSM winner
  reached only 114.3. A build for a PLL clock keeps `syn_mhz=1000`.
- pico-ice: Yosys 0.48+51 and nextpnr-ice40 0.7-142, UP5K SG48, seed 1. The estimate
  doesn't depend on the goal: 6, 21, 24 and 1000 MHz gave the same. Firmware ELF SHA-256
  `85423dadfb567a44ec21217883b42d21cd098f7ebb68b653e7ce4f9d1d1cb620`.

| Core and configuration | Cycles, other / load, store | Estimate | Size | Limiting path |
|---|---:|---:|---|---|
| Arty staged, `REGFILE_COMB_OTHER_EXE_REG` | 2 / 2 | 89.3 MHz | 2,139 LUTs, 1,143 registers | IMEM through the register file, the address adder and its range check to the data RAM's write enable |
| Arty FSM, `REGFILE_COMB_OTHER_EXE_REG` | 2 / 2 | 83.7 MHz | 2,300, 1,248 | The same |
| Arty FSM, `REGFILE_BRAM_OTHER_EXE_REG` | 3 / 3 | 128.5 MHz | 2,144, 1,314 | IMEM through decode to `decoded.illegal_instruction` |
| Arty staged, `REGFILE_BRAM_OTHER_EXE_REG` | 3 / 3 | 128.4 MHz | 2,258, 1,365 | Decode's control through the ALU to memory's `alu_result` |
| Arty staged, `REGFILE_COMB` | 1 / 2 | 66.2 MHz | 2,668, 1,145 | IMEM through the whole instruction to the next IMEM address |
| Arty FSM, `REGFILE_COMB` | 1 / 2 | 63.0 MHz | 2,349, 1,249 | The same |
| Arty FSM, `MOST_REGISTERS_WB_REG_EXE3` | 11 / 13 | 135.9 MHz | 2,249, 2,047 | The SoC's memory map, from its request registers to its response registers |
| Arty staged, `MOST_REGISTERS_WB_REG_EXE3` | 11 / 13 | 109.8 MHz | 2,918, 2,417 | Register file's response valid through execute's first stage |
| pico-ice FSM, `REGFILE_BRAM_OTHER_EXE_REG` | 3 / 3 | 21.3 MHz | 3,383 cells, 18 block RAMs | `decoded` through the ALU to `alu_result` |
| pico-ice staged, `REGFILE_BRAM_OTHER_EXE_REG` | 3 / 3 | 18.5 MHz | 3,776 cells, 18 block RAMs | Decode's result through the ALU to memory's register |
| pico-ice FSM, `MOST_REGISTERS_COMB_EXE` | 7 / 9 | 22.9 MHz | 3,520 cells, 18 block RAMs | `decoded` through the ALU to execute's output register |

The clock settings that make the winners' rates:

| Clock | Settings |
|---|---|
| Arty, 89.333 MHz | MMCM `CLKFBOUT_MULT_F=8.375`, `DIVCLK_DIVIDE=1`, `CLKOUT0_DIVIDE_F=9.375` |
| Arty, 128.378 MHz | MMCM `CLKFBOUT_MULT_F=11.875`, `DIVCLK_DIVIDE=1`, `CLKOUT0_DIVIDE_F=9.25` |
| pico-ice, 21.0 MHz | iCE40 PLL `DIVR=0`, `DIVF=55`, `DIVQ=5` |
| pico-ice, 18.375 MHz | iCE40 PLL `DIVR=0`, `DIVF=48`, `DIVQ=5` |

## M7: One-command board bitstreams

**Before it starts:**

- M6 is done.
- [Bitstream planning](bitstream_planning.md#phases)'s phases 1 and 2 have landed: `--pins`
  bitstreams for the pico-ice and the Arty, and board clocks that bring their own
  power-on reset. Those phases are tested on blinks first.
- The CPU meets 100 MHz through OpenXC7, with a
  [configuration found there](#100-mhz-through-openxc7).

What M7 adds for the CPU:

- **Board tops on the pin clocks:** each RISC-V board top imports the SoC module, the
  board's clock module and the pin files of the devices it maps. It declares no pins
  itself.
  - The Arty runs on `board.arty.clocks`' `clk100`, and the pico-ice on the 12 MHz of
    `ICE_35` from its new clock module, with no PLL wrapper.
  - Each defaults to [its pin clock's configuration](#the-configuration-for-each-pin-clock).
  - UART divisors already follow each clock domain's rate. The pico-ice top also takes
    its report's repeat period from the clock rate, as it now does from `PLL_CLK_MHZ`.
- **Reset:** the board clock's own
  [power-on reset](bitstream_planning.md#power-on-reset) takes the place of the PLL lock.
  The measurement tops use it already.
- **No VGA on the Arty yet:** the run report's display needs a 25 MHz pixel rate, and M5
  runs the CPU and the screen on one 25 MHz clock. The Arty's pin-clock top leaves the
  display out, so its checks read RGB LED 0 and the green LEDs, without the cycle count,
  the retired count and the signature ([Deferred](#deferred)).
- **Devices to pins:** the example's device pin files (`gpio/hardware/gpio_arty_pins.py`
  and the like) already connect devices to board pin modules. The run report's pins are
  still wired in the board tops, and move to pin files too. The board modules' ports have
  the names in the board maker's pin file, which the build gets with `--pins`.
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
- no wrapper for those boards is written by hand, and the pin files are the board makers';
- each RISC-V board top has a registered synthesis test;
- the board READMEs give the one command beside the manual steps, and name the pin-clock
  configuration as the default, with its cycles per instruction.

### 100 MHz through OpenXC7

The Arty's first configuration was chosen with Vivado and misses 100 MHz through OpenXC7.
The fewest cycles per instruction found to meet it, by OpenXC7's own timing, are **ten, on
the FSM core**: `EXE_IO_LATENCY_4_WB_REG`, at 100.1 MHz with board pins. Nine for most
instructions, ten for loads and stores.

Each row is one build of the Arty measurement top with `--syn_tool open_tools --comb`,
placed and routed for the xc7a100t by nextpnr-xilinx (OpenXC7), with the default seed and
settings: `capacity.c`, a 64 KiB IMEM and a 32 KiB DMEM, both in block RAM (29 RAMB18E1 and
8 RAMB36E1 in every build). "Pins" builds add `--pins`, which places the design again with
the board's pins, and the LUT and flip-flop counts are theirs where one was made. The
register file is in block RAM unless a row says otherwise. Added registers:

- `other`: after execute on the `other` line only;
- WB: after write-back, before trap selection;
- in, out: execute's input register (`EXE$input |`) and output register (`EXE$end |`);
- latency N: N pipeline registers inside execute.

| Cycles | Register stages | MHz | MHz, pins | LUTs | Flip-flops | Limiting path |
|---:|---|---:|---:|---:|---:|---|
| 3 | `REGFILE_BRAM_OTHER_EXE_REG` | 90.84 | | 2,414 | 1,161 | Execute, from `decoded` to `alu_result` |
| 3 | Latency 1, `other`, the register file read in decode's cycle | 65.24 | | 2,752 | 1,440 | Decode, the register read and execute's first half |
| 4 | Latency 1, `other` | 95.71 | | 2,522 | 1,495 | The last cycle: the data memory's response, the address check, the trap unit, the next PC and the IMEM's address |
| 5 | That, with `PC$start \| PC$end` | 98.7 | | 2,498 | 1,495 | The last cycle still, into the PC register |
| 5 | Latency 1, `other`, WB | 104.82 | 84.57 | 2,508 | 1,567 | Execute |
| 6 | in, latency 1, `other`, WB | 88.39 | 83.42 | 2,531 | 1,742 | Execute |
| 6 | Latency 2, `other`, WB | 91.64 | 83.79 | 2,500 | 1,665 | Execute |
| 7 | in, latency 2, `other`, WB | 86.09 | 90.48 | 2,477 | 1,840 | Execute |
| 7 | in, out, latency 1, WB | 104.43 | 96.53 | 2,556 | 1,807 | Execute |
| 8 | Latency 4, `other`, WB | 101.04 | 89.16 | 2,536 | 2,314 | Execute |
| 8 | in, out, latency 2, WB | 89.33 | 83.70 | 2,540 | 1,905 | Execute |
| 9 | in, latency 4, `other`, WB | 80.59 | 95.81 | 2,558 | 2,489 | Execute |
| 9 | out, latency 4, WB | 92.34 | 99.10 | 2,558 | 2,379 | Execute |
| 9 | in, out, latency 4 | 92.82 | 92.76 | 2,600 | 2,482 | Execute; without pins, the last cycle into the PC |
| 10 | **in, out, latency 4, WB** (`EXE_IO_LATENCY_4_WB_REG`) | 99.16 | **100.10** | 2,576 | 2,554 | Execute, passes by 0.01 ns |

The staged core:

| Cycles | Register stages | MHz | MHz, pins | LUTs | Flip-flops | Limiting path |
|---:|---|---:|---:|---:|---:|---|
| 5 | Latency 1, `other`, WB | 76.85 | | 2,696 | 1,922 | From execute's `holding` flag, back through the handshake with decode, into execute |
| 9 | in, latency 4, `other`, WB (`EXE_IN_LATENCY_4_OTHER_EXE_REG_WB_REG`) | 100.79 | 97.41 | 2,755 | 2,849 | The memory map, from `map_stream`'s saved request to its response; misses only with pins |
| 10 | in, out, latency 4, WB (`EXE_IO_LATENCY_4_WB_REG`) | 79.21 | 67.17 | 2,911 | 2,914 | From execute's `holding` flag, back through the handshake, into the memory stage's `held` |

- **What limits every pipelined FSM line** is the same logic, "execute" in the table: from
  execute's input (the `decoded` register or its input register), through the opcode decode
  and operand select, the 32-bit subtract and one or two LUTs, into execute's first pipeline
  register. The subtract is in the first stage at latencies 2, 4 and 8, so no latency cuts
  this path, and about three quarters of its delay is routing. The clock of these lines
  then depends on where the placer puts it: 83.4 to 100.1 MHz for the same logic.
- **The margin is 0.01 ns,** from one placement with the default seed. A change to the
  design moves the placement, and can miss.
- **Why not fewer than ten:** every line of four cycles or fewer keeps one of the three
  paths that missed in those builds (a register file read in decode's cycle, execute in one
  cycle, or a last cycle with no register in it), and each FSM board-pins build of five to
  nine cycles misses on the execute path. At nine, three were built, with four registers
  inside execute and two of the input, output and write-back registers around it.
  `DECODE REG_RD |`, a register file read with a register after it, is the same hardware as
  the block RAM spelling: Yosys builds the register file as LUT RAM with flip-flops after it
  either way.
- **Latencies:** the pipeliner builds 1, 2, 4 and 8 for execute with OpenXC7's delays and
  refuses the others (`cannot build the requested latency`). With PyRTL's delays, which a
  simulation build with no part uses, it refuses 4 as well: GHDL and cocotb runs of
  `EXE_IO_LATENCY_4_WB_REG` add `--part xc7a100tcsg324-1 --syn_tool open_tools`.
- **GHDL** can't simulate a pipelined execute with no output register after it,
  `EXE_LATENCY_1` included ([#487](issues_inventory.md#issue-487)): a pipeline register has no initial value in the VHDL, so the FSM
  core's "unexpected execute response" check reads it as undefined on the first clock edge.
  Native simulation and the FPGA start it at 0.
- **Tests:** `EXE_IO_LATENCY_4_WB_REG` passes on both cores, natively and in GHDL: the cycle
  records, the stalled load from a device that responds late, and the 92 ISA programs
  (40 without traps and 52 with them).
- **To lower the count,** execute's first stage needs a logic change, a register between
  operand select and the subtract or less logic before it, that helps or leaves alone the
  pico-ice and Vivado results.
- **With a latency the build picks,** ask for margin over 100 MHz
  ([`syn_mhz=` in `--pins` builds](bitstream_planning.md#margin-for-auto-blocks)), since
  the final run places the design again with the board's pins.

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
  one pixel every fourth cycle, as the Arty's VGA test pattern will
  ([bitstream planning](bitstream_planning.md#examples-to-convert)).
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

M6 and M7 have none left.
