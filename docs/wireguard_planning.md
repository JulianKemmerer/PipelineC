# WireGuard Planning

Work planned on PypelineC for the ChaCha20-Poly1305 design in
[wireguard-fpga](https://github.com/chili-chips/wireguard-fpga)
(`3.build/pypeline_build`), and design changes there that go with it. New ideas for either
belong here. When one lands, move what users need into the guides and design docs and
delete its text here. Delete this file when nothing is left.

## Table of Contents

- [The design](#the-design)
- [The 256-bit build without latency hints misses 80 MHz](#the-256-bit-build-without-latency-hints-misses-80-mhz)
- [The sweep cannot grow a pipeline through a shared function](#the-sweep-cannot-grow-a-pipeline-through-a-shared-function)
- [AUTO_PIPELINE in place of the hand-made stages](#auto_pipeline-in-place-of-the-hand-made-stages)
- [Build time](#build-time)
- [Reset](#reset)
- [Other PypelineC items the design waits on](#other-pypelinec-items-the-design-waits-on)

## The design

The [design's README](https://github.com/chili-chips/wireguard-fpga/blob/main/3.build/pypeline_build/README.md)
describes it; `pipelinec.ref` beside it names the PypelineC commit it is tested with. Two
profiles matter here, both at 80 MHz on Artix-7:

- **256 bits (the default):** ChaCha20 and the Poly1305 body and coefficient are
  `AUTO_PIPELINE` regions, and the Poly1305 start and finish are `AUTO_FSM` units. Builds
  start from the depths kept in `latency_hints/`.
- **128 bits (`--soc`):** the Poly1305 body, its start and finish, and ChaCha20's adds are
  pipelined by hand in Python, shaped to the DSP48E1.

Changes to the design are made in wireguard-fpga, with `pipelinec.ref` updated in the same
commit when they need a newer PypelineC.

## The 256-bit build without latency hints misses 80 MHz

`build.py --latency-hints none` fails its confirmation run. Vivado 2019.2,
xc7a200tffg1156-2:

| Compiler | Poly1305 accumulate / coefficient registers kept | Confirmation |
| --- | --- | --- |
| the old slicer (PypelineC `388ba3e6`) | 2 / 8 | 71.70 MHz |
| the [schedule-based scheduler](AUTO_PIPELINE_DESIGN.md#9-registers-by-schedule) | 2 / 7 | 63.90 MHz |

ChaCha20 meets timing at 19 registers with both.

- **With the old slicer** the limit is the Poly1305 fold adder, shared by both Poly1305
  pipelines, so the sweep never gives the accumulate pipeline its third register
  ([below](#the-sweep-cannot-grow-a-pipeline-through-a-shared-function)). The saved depths
  (accumulate 3, coefficient 8, ChaCha20 19) gave 81.566 MHz.
- **With the scheduler** the passes stop on the same adder, and the confirmation's slowest
  path is a different one, inside the Poly1305 finish `AUTO_FSM` unit (15.65 ns). Whether
  the scheduler causes it is not known: it changed how `AUTO_FSM` times its units, and the
  old build never reached a comparable schedule.
- **A third accumulate register is not enough by itself:** that function alone measured
  79.974 MHz at 3 registers, 4 ps short, and 71.7 at 2. The scheduler asks for 2.

Not run with the scheduler:

- **The normal build, with the tracked latency hints.** Run it first: it decides whether
  WireGuard can move to the scheduler. The scheduler has only been checked by timing the
  pipelined functions alone and by native simulation (encrypt, decrypt and shared).
- **The 128-bit profile.**

One build takes 9 hours or more and peaks near 9.4 GB of memory: run one at a time, with
nothing else heavy.

## The sweep cannot grow a pipeline through a shared function

Two `AUTO_PIPELINE` call sites call the same small function, and the slowest path is in it,
inside one of them. The sweep should give that pipeline a register
([#496](issues_inventory.md#issue-496)).
`AUTO_PIPELINE.REGION_FOR_HOTSPOT` looks at every instance of the function in the MAIN,
not at the instances on the failing path, and returns no region when they belong to
different region groups, or when one is outside every region. The sweep then raises the
function's estimated cost everywhere.

- **Old slicer:** the build ends on a plateau with `TIMING NOT MET` (a 30-line design with a
  made-up timing report, on `388ba3e6` and `878e719a`).
- **Scheduler:** the same function is unchanged. The small design now meets timing, because
  raising the cost everywhere ends up placing the needed register, but the other pipeline
  gets one or two registers it does not need. A sweep with less room than that would still
  fail.
- **Fix to try:** choose the region from the instances on the failing path
  (`SYN.TIMING_PATH_ATTRIBUTION` has them). Nobody has tried it.
- **Workaround:** a copy of the function for each pipeline, or latency hints.

## AUTO_PIPELINE in place of the hand-made stages

The goal downstream is to stop maintaining the hand-made 128-bit pipelines
([wireguard-fpga#116](https://github.com/chili-chips/wireguard-fpga/issues/116)): a switch
leaves plain combinational math for `AUTO_PIPELINE` to cut, with the hand-made pipelines
still the default. That switch gives the compiler work a test case: the same design, with
the hand-made result as the target.

PypelineC needs, for the switch to become the default:

- **DSP48 awareness** ([#396](issues_inventory.md#issue-396)): infer the DSP48s and put
  registers on their A/B, M and P ports, so that they are absorbed, and use the pre-adder
  and post-adder chains. The hand-made body does all of this except the Karatsuba pre-add.
- **No reset on a pipeline's data registers.** With `reset_registers="all"`, an
  `AUTO_PIPELINE`'s data stages and a library buffer's are reset too, and there is no way
  to leave them out. This costs flip-flop control sets and reset routing in the 256-bit
  profile's ChaCha20 pipeline.
- **No deeper than needed on inferred multiplies**
  ([#390](issues_inventory.md#issue-390)): the scheduler takes the Poly1305 body at 80 MHz
  in 7 stages instead of 10. Whether fewer are reachable without DSP48 registers is not
  known.
- **Blame the repeated helper, not the function around it**
  ([#389](issues_inventory.md#issue-389)): WireGuard's `feedback_mul_add_mod` alias is the
  case in the issue.

A design-side idea, if ChaCha20 ever needs more than one round per stage: a quarter round
that takes only its four words.

## Build time

The default build runs 7 whole-design syntheses, 54 of its 115 minutes, each resynthesizing
all three MAINs, those that already met timing included
([#397](issues_inventory.md#issue-397),
[wireguard-fpga#38](https://github.com/chili-chips/wireguard-fpga/issues/38); measured with
Vivado 2026.1).

## Reset

The design has one synchronous reset, the top port `rst`
([README](https://github.com/chili-chips/wireguard-fpga/blob/main/3.build/pypeline_build/README.md#reset)),
with `Reg[T, NO_RESET]` on data, key and tag registers.

One piece of an earlier reset patch, [wireguard_reset.patch](wireguard_reset.patch), is not
in the design: **mid-packet reset cases in the random testbenches**
(`-D TB_MID_RESETS=40,120`). The patch no longer applies. Take the method from it:

- `chacha20poly1305_tb.py` drives `rst` from a `@sim_input`, for one cycle at the first
  cycle at or after each requested one in which a packet is part way into the DUT, and in
  cycle 0 as the simulator otherwise would. A `@final` check fails the run if a requested
  reset never fired.
- `encrypt_tb.py` and `decrypt_tb.py` record every packet they started. When a reset fires
  after cycle 1, they clear the source and scoreboard and send every started but unchecked
  packet again, in order, each expected once.
- The converged AXIS models get the reset (`_src.commit(ready, reset=rst)`,
  `_snk.step(..., reset=rst)`). Without it the simulator's default pulse resets the DUT in
  cycle 0, packet 0 is lost and every later comparison is off by one packet.

## Other PypelineC items the design waits on

| Item | Downstream |
| --- | --- |
| [#398](issues_inventory.md#issue-398): prove the generated HDL matches the Python source (LEQ) | [wireguard-fpga#42](https://github.com/chili-chips/wireguard-fpga/issues/42) |
| [#419](issues_inventory.md#issue-419): native simulation rejects a clock with a reset imported by name | [wireguard-fpga#111](https://github.com/chili-chips/wireguard-fpga/issues/111) |
| [#427](issues_inventory.md#issue-427): array order makes byte reversals in the Verilog netlist | [wireguard-fpga#120](https://github.com/chili-chips/wireguard-fpga/issues/120) |
