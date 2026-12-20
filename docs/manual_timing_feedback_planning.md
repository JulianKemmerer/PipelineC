# Manual timing feedback planning

Discussion draft. A designer wants to know **which logic limits this clock, which
registers bound it, and what happened when I changed the design?** The proposed
report should answer as much of that as the selected tool can establish, on
passing builds as well as misses. A passing build is often where the designer
starts looking for a cycle to remove.

The examples below sketch proposed output. The commands and new files are open
for discussion. The examples use the [CPU experiments](cpu_planning.md#standard-compiler-estimates)
because the builds survive for inspection. The implementation should work on
arbitrary Pypeline designs without knowing their configuration names, protocols
or intended stage counts.

## What the user would run

Today some planned-sweep warnings print `START` and `END` when the MAIN or the
limiting function cannot be pipelined. Others describe the function and how it
was identified. The saved Arty `TRY_FSM_MEM_IN` characterization prints
`FAIL Clock` with frequency and delay, then the history location. Finding the
RAM pin and the source of the carry chain takes a separate search.

Start with a **read-only report over an existing build**. This lets a designer
ask another question about a long synthesis without running it again. In the
proposed commands below, `A` and `B` are output directories.

```sh
python3 src/timing_report.py A
python3 src/timing_report.py A --clock clk_100p0 --details
python3 src/timing_report.py B --compare A
python3 src/timing_report.py B --compare A --json > comparison.json
```

- Default to one summary per clock on stdout, using the retained implementation.
  Include target, result, limiting endpoints, the strongest source matches and
  a pointer to the raw evidence. Show the next question the evidence leaves open.
- `--details` expands the same data into ordered steps where available, full
  names, stage information, scoped measurements and coverage. `--compare A`
  reads A as the baseline. `--json` emits the complete versioned report,
  including candidates and evidence references, for scripts and other viewers.
  Text is a rendering of that record.
- Initially use the ordinary compiler invocation and existing files. If the
  reader proves useful, consider `pypelinec ... --timing_feedback` to print
  the short summary at finalization and save `<out>/<top>/timing_feedback.json`
  with information available only during compilation. Use the same renderer
  for the command and the build. Keep the current failure diagnostics useful
  on their own. A report request should never change synthesis settings,
  placement, trimming, the build verdict or the up-to-date decision.
- Read `sweep_history.json` for the selected top, `name_index.log`, and when
  present `latency_profile.json`, `placement_trace.json` and matching backend
  artifacts. If several tops exist, require a choice of top. Label incomplete
  histories provisional. Use `retained_observation` and each MAIN's `final`
  verdict where present. A characterization can have a clock estimate without
  a verified MAIN verdict. If the selected implementation lacks a measurement,
  say so. The last trial may have been discarded.
  [Sweep history](SWEEP_DESIGN.md#plan) · [Name index](SYN_DESIGN.md#build-output-name_indexlog)

## What each view would show

The Arty examples use Vivado 2019.2 synthesis estimates for xc7a100tcsg324-1
at 100 MHz. The pico-ice example uses the standard Open Tools run for
ICE40UP5K-SG48 at 12 MHz, seed 1. Source locations refer to the saved builds.
Names in the text sketches are shortened for readability. The JSON keeps the
original spellings. The [feasibility check](#what-the-saved-builds-establish)
distinguishes the fields recovered in the experiment from proposed additions.

### 1. Trace a path to source

Where should I open the design? Show the launch and capture pins and the
logic in between. Show the closest user call site
above a generated wrapper as well as the exact matched instance. Keep function
definition and call site distinct when both exist.

```text
clk_100p0   10.000 ns required   slack -1.994 ns   21 logic levels
  launch    decoded_reg[opcode][4]/C   FDRE
            enclosing core instantiated at multi_cycle.py:381
  through   9 consecutive CARRY4 cells in BIN_OP_MINUS   rv32i.py:394:27
  capture   ram_mem_reg_0_0/ENARDEN   RAMB36E1 enable
            dmem at multi_cycle.py:280 inside data_memory at fsm_core.py:293
  data path 11.467 ns   logic 3.892 ns   estimated routing 7.575 ns
```

The source span identifies a subtraction. The destination pin identifies an
enable. Both facts matter when choosing between changing the arithmetic and
changing how the request is issued. The tool's data path delay and the period
implied by setup slack differ because the timing check includes clock and
setup terms. Preserve both. Never add the clock path to the data breakdown.

The pico-ice staged example illustrates a partial match.

```text
clk_12p0   16.60 MHz   tool clock ICE_35$SB_IO_IN_$glb_clk
  launch    power_on_reset / reg_comb_s1_SB_DFF_Q_DFFLC.O
  capture   …left_SB_DFFESR_Q_D_SB_LUT4_O_LC.CEN
            hierarchy matches an AND instance at soft_cmp.py:431
            original state register unknown
  tool      16.47 ns logic   43.76 ns routing
```

A packed cell can inherit the name of a combinational input. The `.CEN` pin
is evidence about the sink. The AND's source line only explains the surviving
name. A pin-to-register mapping would need additional netlist evidence.

### 2. Show the register boundaries in the measured build

Would another internal stage touch this interval? Show the region's requested
constraint, realized latency, separate I/O registers and which parts of the
reported path have evidence inside the region. The Arty FSM automatic
execute trial illustrates why the wrapper and its child need separate rows.

```text
soc_main / execute_unit / pipeline
  AUTO_PIPELINE func_stream   automatic depth   retained internal stages 0
  wrapper input 0   output 1   total forward latency 1 cycle
  worst path   imem output register -> dmem ENARDEN
  path in wrapper        2 LUT6 cells and 2 nets under execute_unit / pipeline
  path in func_stream    no reported step matches the inner region
```

The wrapper match alone gives no evidence that increasing the internal
depth would split those LUTs. A path through a region can also spend most of
its time outside it. Show the matched subsequence and gaps when available.
For a state feedback edge, RAM pin, clock enable or ready signal, identify
the role only when the pin, register metadata or connectivity establishes it.
Changing a forward data stage may leave the control path intact.

Read automatic depths from the retained region instances. Use the same timing
parameters as `AUTO_PIPELINE.CAPTURE_CONCRETE_PIPELINE` for compiler I/O cuts.
The explicit `Reg[T]`s in `make_auto_pipeline_with_io_regs` are separate state.
Expose their association with the region at elaboration if needed. Counting
those from a generated name is fragile. Add latencies only for known serial
boundaries. Design-specific transaction counts and stall behavior need their
own simulation or design metadata.
[Boundary registers](pypeline_guide.md#boundary-registers-around-an-auto_pipelined-call)

### 3. Compare two builds

Did the new register actually break the old path? The following shows two
successive comparisons. The trial labels identify the saved directories.
The first change adds a memory request register. The second change drives the
request exclusively from held values.

```text
Arty FSM   same clock, part and synthesis mode
                              worst slack    launch -> capture              levels
A  TRY_FSM_EXE_OUT_0           -2.008 ns      decoded.opcode -> RAM enable     21
B  TRY_FSM_MEM_IN              -1.994 ns      decoded.opcode -> RAM enable     21
C  WB_REG_MEM_IN_PC_BYPASS     +0.194 ns      register RAM -> write-back D     17

A -> B   same endpoint pattern and subtraction site   slack change +0.014 ns
B -> C   limiting endpoints changed   previous path delay unknown in C
         retained execute internal depth 0 -> 0
```

A and B give direct evidence that the launch-to-enable connection still
exists. The designer knows why from the live input of the request mux. Automatic
diagnosis of a bypass would require tracing connectivity around a particular
register. Timing reports alone cannot establish which source edit caused the
change. In C, the old pair could have disappeared or simply fallen outside the
reported paths.

Compare like clock groups, checks and measurement modes. Display differences
in tool, part, target, constraints, seed and build options when available.
Flag missing provenance. Within a build use the exact implementation and input
signatures. Across edits match unique logical instances, fields and pin roles
where possible. Mark pattern matches as such and show unmatched rows when
names shift or instances split. Never subtract unrelated path delays.

### 4. Put scoped estimates in context

Why does a block look fast in isolation while the top misses, or a predicted
ceiling look low while the top passes? Show which measurement the planner used
and which measurement decided the result. The automatic trial has three
different answers depending on scope.

```text
scope                 evidence                         result
run_report            composed stateful estimate        soft ceiling 5.6 MHz
func_stream           isolated, zero internal cuts      6.848 ns
  test wrapper        x_input_reg_reg -> return_output_output_reg_reg
  test constraint     1.000 ns   slack -5.848 ns
soc_main clock        retained whole-design synthesis   9.020 ns at 10.000 ns target
```

The isolated run has its own test registers and clock constraint. Its local
slack describes that test. The retained top's limiting path starts and ends
elsewhere. Preserve the scope, variant, target, endpoint pair and origin
(measured, cached measurement or composed estimate) for each number. A scalar
cache hit can supply a delay even when the original path is unavailable.

Use the ordinary sweep to see the measurements it already makes. A fixed
`--comb` top honors explicit fixed latencies and skips timing-driven
pipelining. Show the measurements that exist for that mode. A separate
characterization of a missing variant would be a new synthesis request.
[Scoped estimates](SYN_DESIGN.md#5-scoped-synthesis-and-delay-estimates)

### 5. Group failing endpoints by pin role

Is the worst bit representative? Count distinct capture pins per clock and
check within the reported query. Rank groups by worst slack. In trial B
the worst failures are at eight RAM enables.

```text
clk_100p0   414 distinct failing capture pins   414 rows parsed   limit 4096
capture                 pins   worst slack
RAMB36E1 ENARDEN           8     -1.994 ns
FDRE D                   107     -1.840 ns
FDRE CE                  106     -1.469 ns
RAMB36E1 ADDRARDADDR      96     -0.789 ns
RAMB36E1 ADDRBWRADDR      96     -0.789 ns
FDSE D                     1     -0.103 ns
```

This exposes data, enable and address failures behind one worst path. Offer
the source hierarchy within each group. Compute counts from the original
query rows before bank grouping. One representative RAM enable in this
history stands for one enable and 24 address pins. Multiplying that
pin's role by the member count would give a misleading result. Show the
query scope, truncation and parse completeness. With only clock-worst data
say `one path reported, failing endpoint count unknown`.

### 6. Show resource changes alongside timing

Did a latency reduction change the implementation being compared? For the
Arty FSM, removing the instruction RAM output register coincides with
a large change in the mapped resource counts.

```text
                      TRY_FSM_BYPASS_PC_auto   TRY_FSM_IMEM_OUT_0
RAMB36/FIFO                        23                    8
RAMB18                              3                    2
Slice LUTs                       2076                 2277
worst capture                RAMB36E1 ENARDEN       FDRE D under imem
```

The totals show a substantial change in memory use. Assigning the entire
delta to one RAM requires per-instance mapping evidence. Show it when a
backend supplies it. Preserve the tool's resource units and distinguish
preliminary inference messages from final mapped counts. Include reported
overflow even when the final count fits. Flag differences in build mode and
source revision alongside this comparison.

## What the saved builds establish

A read-only script checked the retained clock-worst row in each of the 24
standard CPU estimates. It used the saved histories, indexes and nextpnr
logs directly. The CPU results table's hand-written block descriptions and
configuration diagrams were excluded. The following is a recipe for repeating
the check on this corpus, including the weaker matches.

1. Select the path with `clock_worst` in `query_scopes` for the clock. Build
   maps from each `hierarchy` to its `scope` and from each parent scope and
   emitted child label to **all** its instance `source` spans in the name index.
2. For Vivado, take the start and end cell names. For these nextpnr logs take
   the clock's posedge-to-posedge table, excluding cross-domain sections.
   Read the `clk-to-q` and `setup` rows and check the setup pin against the
   last `Sink`. All eight matched. The first and last `Net` rows used by the
   current Open Tools parser describe nets. In the pico-ice example the last
   net name contains loop iteration 9 and the setup cell contains iteration 0.
3. Split off the leaf cell, normalize the MAIN's emitted clock/hash suffix and
   compare the full parent hierarchy case-insensitively in these artifacts.
   Resolve the child in its parent scope. For each Vivado data-path CARRY4
   strip the pin first and apply the same lookup. Keep generated call sites.
4. The parent hierarchy matched **32 of 32 Arty endpoints** and **14 of 16
   pico-ice endpoints**. One pico-ice match was a MAIN and another had two
   call sites. The two misses had extra components such as `return_output.stream`
   and `12282.0.5_RAM`. All 70 Vivado CARRY4 steps across eight paths matched
   the subtraction at `rv32i.py:394`. These counts measure surviving hierarchy
   and source labels. They leave exact register ownership open.

For spot checks, the Vivado input signature prefixes for A, B and C are
`64f52698bc157f77`, `e2826d51271e4f2d` and `86cb24f3398ad831`. The automatic
trial retains `5a485b9a03aa382c`. The pico-ice staged example uses Open Tools
input manifest `24d3826dc71e1eb0`. That history has a null input signature,
so a reader needs to verify artifact identity separately.

For a general solution use the compiler's emitted identifiers and matching
timing variant, including escaped names. Reuse the hierarchy walk in
`SYN.PATH_CELLS_BY_MAIN` where applicable. Keep the deepest confirmed ancestor
and the unmatched suffix. A MAIN fallback for sweep ownership cannot establish
the source of a register. Preserve all origins of merged logic and distinguish
a generated source from the user's instantiation. If hierarchy disappears,
try explicit aliases or connectivity in a matching saved netlist. Stop at the
last supported fact. Never infer a source statement from a suggestive LUT
name, or order a set of resources alphabetically to reconstruct a path.
[Imported helper attribution](issues_inventory.md#issue-389)

## Proposed SYN.py contract

Keep the existing synthesis entry points and the clock-worst
`ParsedTimingReport.path_reports` contract. Let backends supply optional
evidence independently on each path. Even one Vivado report mixes detailed
clock paths with compact endpoint queries. A tool-wide support flag loses that
distinction. [Current backend contract](SYN_DESIGN.md#3-the-backend-contract)

| Evidence | Where to obtain it | Handling gaps |
|---|---|---|
| Timing | Existing delay, group, period, requirement, slack and data delay | Keep tool values and mark derived values. Preserve raw requirement and cycle count for multi-cycle paths alongside per-cycle delay. |
| Endpoints | Raw cell, pin, port, net, cell type and available aliases on each side | Identify the kind explicitly. A net-only endpoint stays a net. Allow just one known side. |
| Ordered steps | Vivado `path_elements`, optional nextpnr table rows | Keep phase, resource, cell or net, edge, increment and arrival where present. Retain unordered resources independently. |
| Delay components | Tool breakdown or DEVICE_MODELS clock-to-Q, combinational and setup components | Preserve the backend's definitions. Missing components stay unknown. |
| Context | Query scope, coverage, tool, part, mode, signatures, log and relative evidence location | Distinguish unavailable, truncated, parse error and a successful empty query. |
| Attribution | Compiler-side instance, source span, register or region, matching method and alternatives | Record evidence per claim. A known pin can coexist with an unresolved source. |

In this proposed JSON fragment the compact query gives a pin and no ordered
steps. The reader can distinguish this from a failed parse.

```json
{
  "schema_version": 1,
  "clock": "clk_100p0",
  "scope": "failing",
  "capture": {
    "kind": "cell_pin",
    "cell_type": "RAMB36E1",
    "pin": "ENARDEN",
    "source_match": "ancestor",
    "call_site": "fsm_core.py:293"
  },
  "steps": null,
  "unavailable": {"steps": "compact_query"}
}
```

- In `SYN.py`, share the optional field extraction with
  `SERIALIZE_PATH_REPORT`. Include currently omitted information such as
  Vivado cell types and DEVICE_MODELS input ports and timing components.
  Read optional attributes defensively. Keep zero distinct from unknown.
  Give new report fields their own schema version and tolerate older histories.
  Preserve tool-specific details under a backend key with a reference to the
  original report. A reader can ignore unfamiliar fields.
- Feed the diagnostic view from `TIMING_REPORT_PATHS` before `DISTINCT_PATHS`
  drops individual pins. Keep the sweep's grouped rows and ranking semantics.
  Enrich a detailed path from a compact row only on a verified match of the
  same run, clock, check and endpoint pins. Keep contradictory records visible.
  For Vivado, parse the labeled data breakdown directly. The compact parser
  assigns total data delay to `logic_delay`, so that field alone cannot
  establish a logic/routing split.
- In `OPEN_TOOLS.PathReport`, optionally retain the ordered table and actual
  cell pins alongside the current net fields. Preserve the tool clock and the
  compiler clock alias. Accept older layouts with partial evidence. A PyRTL
  result with only Fmax can still show frequency and derived period.
- In `SWEEP.RECORD_SYNTHESIS_OBSERVATION`, associate any extra evidence with
  the observation that produced it. Use `RETAINED_OBSERVATION` at finalization.
  For scoped runs capture the context at `SYN.SET_MEASURED_DELAY_FROM_REPORT`
  and the corresponding stored and estimated delay paths. Final scope and
  register metadata should come from the measured variant. Only collect
  additional detail on request if storing it adds appreciable cost.
- Prefer existing structured data, then matching raw reports. Resolve relative
  paths after moving an output directory. Reject stale or ambiguous joins.
  An optional parser failure should leave the timing result readable with a
  reason for the missing detail. Keep existing errors for invalid base reports.

## First implementation decision

Try the read-only path and pin views first. Use the Arty B case, the ambiguous
pico-ice case and a frequency-only fixture. Check the counts and source matches
above, a missing log, and a restored best implementation. Test the same reader
on a small non-CPU design with repeated instances and a renamed helper.

Then decide which missing facts justify collecting more during compilation.
The main candidates are explicit wrapper register associations and scoped
measurement provenance. Check equal-depth variants with different placements
and a truncated query before relying on comparisons. Measure report size,
runtime and peak memory on a large build against reading the existing history
alone. A reporting feature should be useful without extra synthesis queries
or hierarchy-preservation constraints that could change the design being timed.
