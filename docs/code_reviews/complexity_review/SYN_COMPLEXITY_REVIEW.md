# SYN complexity review

Tool selection, measurement collection, constraints, cache/manifests and report normalization shared by Pypeline builds. [SYN design](../../SYN_DESIGN.md) defines the backend contract and several distinct cache layers.

Source: [SYN.py](../../../src/SYN.py). The timing-evidence paths were rechecked on the working tree based on `3a3d411e`; line counts and unrelated findings remain from the review snapshot based on `9eafa7d8`. Failure scenarios are hypotheses unless explicitly confirmed.

## Table of Contents

- [Measurements](#measurements)
- [Ranked hotspots](#ranked-hotspots)
- [Duplication and simplification](#duplication-and-simplification)
- [Validation](#validation)

## Measurements

| Physical lines | Lizard NLOC | Functions | Functions with CCN > 15 | Maximum function CCN |
|---:|---:|---:|---:|---:|
| 3,967 | 2,733 | 123 | 14 | 60 |

Highest-scoring functions: `ADD_PATH_DELAY_TO_LOOKUP` (3189–3512, CCN 60); `WRITE_NAME_INDEX_LOG` (3701–3838, CCN 30); `LOGIC_IS_ZERO_DELAY` (1796–1876, CCN 28).

CCN is a branch-count heuristic, not a defect count. File hash and reproducible measurement method are in [the measurement record](METRICS.json) and [experiments](REVIEW_EXPERIMENTS.md#measurement-method).

## Ranked hotspots

1. **Measurement orchestration** — `ADD_PATH_DELAY_TO_LOOKUP` (3189–3512). Full/rooted scope, measured frontiers, modeled/estimated/cached values, mux sharing, area sidecars, thread jobs and follow-up estimates all share one flow. Unknown, estimated zero and proven wiring are materially different states. If a worker raises before the final close/join, pool cleanup is not protected by a context manager.
2. **Identity and evidence reuse** — synthesis input manifests, stored measurements, delay/area/components caches and tool/recipe identity. File names, source bodies, constraints and target options jointly determine validity. A cache hit must carry enough provenance to decide whether it can drive placement or only provide a starting hint. A result kept for reuse needs the reads it rests on: `RECORDED_READS` scopes record each delay/components/area file read (replacing a process-wide record of every read), and memos replay the reads behind a value. A memo that does not keep its reads hides them from a later scope; `STORED_MEASUREMENT`'s per-parse memo and `Logic.measured_area` are not recorded, which AUTO_FSM's search cache covers by digesting the measured areas of a search's closure instead.
3. **Clock constraints** — `WRITE_CLK_CONSTRAINTS_FILE` (635–760). Tool-specific clock grouping and MCP rules are emitted in one routine. The Quartus branch writes successive asynchronous clock-group commands without a newline or semicolon.
4. **Timing-path normalization/attribution** — `TIMING_REPORT_PATHS`, `DISTINCT_PATHS`, register-bank normalization and MAIN path helpers. Flattened/renamed physical names must map conservatively to logical instances; missing evidence is not a passing observation. Two name schemes meet here and differ: an instance is labeled with the name its caller calls it by (`WIRE_TO_VHDL_NAME` of the local name), while a function is named module-qualified. On WireGuard's Poly1305 body (tree `9fbd5d9f`), `feedback_mul_add_mod_…` labels an instance of `poly1305_math_residue_mul_add_mod_inferred`, an imported alias, and an AUTO_PIPELINE call is labeled with the wrapped function's bare name. `_VHDL_INSTANCE_TRIE`, `PATH_CELLS_BY_MAIN` and `INSTANCE_LABEL_POSITION` map names through emitted labels; only diagnostic clients opt into dotted and escaped paths and unique output or state aliases. `constrained_name` has two meanings (working tree based on `f8705367`): in `_TIMING_RUN_CONTEXT`'s targets it is the design's clock name, and in a report's `clocks` rows it is the tool's, which is `clk` for every sky130 design and None for PyRTL. `design_clock_name` is the one to match against targets. `SERIALIZE_TIMING_EVIDENCE` owns path order for both the JSON and the callback. Independently enumerating the backend rows in the callback would mix endpoints and estimates. The reordered fixture in `sweep_evidence_test` checks that contract. The diagnostic publisher preserves each returned path before register-bank grouping and adds source origins and pipeline-boundary evidence from live parser metadata; the build driver supplies the read-only SWEEP callback without making SYN import SWEEP. This remains separate from sweep attribution: `RANK_PATH_FUNC_CANDIDATES` still uses the existing name-based policy. The SWEEP graph can price represented routes and an AUTO_PIPELINE subregion when the whole root has no legal landscape, but unknown leaf cost or surrounding-region logic remains explicit. Its bit-level operation and state/memory protocol limits remain documented in the [SWEEP design](../../SWEEP_DESIGN.md#8-limitations-and-future-work). `SYN._TIMING_ADVICE_TEXT` now presents a possible no-transfer MUX path with its source, register-held alternative and `entered_by` value. Selector entry requires ordered measured function evidence naming that MUX; the text remains advisory and does not infer instruction or handshake semantics.
5. **Module-global target configuration** — `SYN_TOOL`, part resolution, output paths and build settings. The driver and optimizer can both select the tool. Import order and parse-time initialization make standalone API usage harder than the CLI.
6. **Final file lists** — `WRITE_FINAL_FILES` and `GET_VHDL_FILES_TCL_TEXT_AND_TOP`. The listed files are computed in `GET_VHDL_FILES_TCL_TEXT_AND_TOP`, and each backend's Tcl generator calls it again, so `read_vhdl.tcl` and `pipelinec_top.qip` are made by filtering that generated Tcl text (`startswith("read_vhdl")`, `{` rewritten to `[subst {`). `--module_prefix` therefore needs a second remap of the paths inside the Tcl text (`MAP_LISTED_PATHS`) besides the one that writes `vhdl_files.txt`. Suspected: a future change to which files the final artifact lists needs both sites again. Passing the list to the Tcl generators, or having them return the lines `WRITE_FINAL_FILES` wants, would leave one.
   Writing the final files repeats work in builds with zero added clocks (`--comb`, `--no_synth`, the no-tool fallback). `WRITE_FINAL_FILES` passes every instance to `AUTO_PIPELINE.WRITE_ALL_NON_ZERO_CLK_VHDL_FILES`, which skips only the files in `_NON_ZERO_CLK_FILES_WRITTEN`: those it wrote itself. `AUTO_PIPELINE.WRITE_ALL_ZERO_CLK_VHDL` doesn't add its files to that set, so the final pass renders every zero-clock entity a second time. On WireGuard's `chacha20poly1305_encrypt_decrypt_shared` (`--no_synth`, Vivado 2019.2 found, tree based on `57185ab7`), that re-render took 18.6 s of `WRITE_FINAL_FILES`' 34.3 s under cProfile, for 411 entity files. Vivado's `read_vhdl.tcl` text took 7.1 s, 1.9 s of it in `vivado -version`. Without profiling, the whole build took 81–92 s, against 61 s for the same build without the final-file step (77 s with no tool found). Suggested: record the zero-clock writer's files in the same set. Its module comment already argues that within one process an entity name fixes the rendered content. Check that every file `vhdl_files.txt` lists keeps its bytes.

## Duplication and simplification

**Constraint text has no structural check** (working tree based on `a4510e43`). `WRITE_CLK_CONSTRAINTS_FILE` builds Tcl by string concatenation, one branch per backend. A missing newline in the Quartus branch once joined the `set_clock_groups` commands of three clocks, and Quartus only warned that it ignored them. `quartus_timing_unit_test` now checks that branch's lines. The other branches are checked only by real builds. The build result doesn't reveal such a mistake either: a clock whose only reported path is a crossing gets a `missing` row and no PASS line, and the build still exits 0. `quartus_three_clock_groups_test` therefore checks for each clock's PASS line.

**Repeated endpoint evidence** (working tree based on `f5f07d17`). A concrete replay snapshot includes the types of every wire in the subtree. Copying that per endpoint makes report size grow with both the number of paths and the design size. Keep `pipeline_boundaries` and `graph_intervals` scoped to one observation, with references from each bit lane. Intermediate wrapper matches also refer to the shared core snapshot. `timing_attribution_unit_test` checks both records are reused and distinguishes wrapper steps from core steps. The names themselves also dominate the size (working tree based on `a4510e43`): for a WireGuard encrypt result with 3,261 late paths, from a 12.8 MB Vivado log, the JSON is 23.6 MB with each name, source record and interval prefix written once, and was 63.6 MB without that. A new per-path field that holds an instance or endpoint name brings the cost back; refer to `instance_sources` or the endpoint instead.

**A register behind a tool's name is found in several ways** (working tree based on `e9ab5311`). `TimingNames` matches cell and net names against `Logic.state_regs`, and against the names that `VHDL.py` gives pipeline registers, for the timing reports. `TIMING_PATH_ATTRIBUTION`, `PATH_CELLS_BY_MAIN`, the sweep's register-bank normalization and `DEVICE_MODELS.MAPPED_ENDPOINT_ALIASES` (AUTO_FSM's pinned units) each parse the same names with rules of their own. `TimingNames` is apart from the sweep's because a better match there would change placement. One resolver, with the sweep moved to it as a change of its own, would leave one.

**The names of pipeline registers are a contract that nothing states** (working tree based on `388ba3e6`). `VHDL.py` writes `REG_STAGE<n>_`, `raw_hdl_pipeline` and `io_registers_r`, and each tool changes them in its own way: Vivado puts the record in brackets and names a shift register after its last register, and GHDL and Yosys make one net of a record. `TimingNames.pipeline_register`, `_TOOL_REGISTER_NAME` and the sweep's bank normalization all parse them. A test with a made-up name proves nothing here: take the names from a tool's report or netlist, as `pipeline_register_names_build_test` does. Names built and parsed in one place would let a change in `VHDL.py` show up at its reader.

**A report's field can become a decision** (same tree). `AUTO_MULTI_CYCLE` tests `start_cell_type` for a DSP, and `TIMING_REPORT_PATHS` hands `extra_paths` to the sweep, so a backend that starts to fill either one for a report changes hardware. nextpnr's cell types and arrivals therefore have field names of their own (`start_report_cell_type`, `register_inputs`). A typed split between evidence that decides and evidence that explains would make the difference visible.

**A backend doesn't get the purpose of a run** (same tree). `SYN_AND_REPORT_TIMING_MULTIMAIN` has no such argument, so `RUN_MULTIMAIN_SYN` leaves it in the global `WHOLE_DESIGN_RUN_PURPOSE` for Vivado's script. It belongs in the `BuildRequest` proposed below.

The common publisher wraps whole-design and per-instance report results and writes normalized JSON/text sidecars with run identity, cache provenance and optional coverage. It is a reporting boundary, not the shared invocation/reuse runner proposed here: backends still own their scripts, manifests, tool calls and cached-report parsing. Keep this distinction when designing `BuildRequest -> ArtifactManifest -> RunResult -> TimingReport`, so the new publisher does not duplicate or silently redefine backend cache validity.

For `built_hardware_top_design.py` with DEVICE_MODELS/sky130, one worker,
`--pipeline_min_effort 0`, and identical copies of the same 3,988-file cache,
one baseline build (tree `f5f07d17`) took 3:58.79 and peaked at 351,020 KB;
the reporting tree based on that commit took 3:56.03 and peaked at 351,252 KB.
The output grew from 130,813,369 to 142,049,092 bytes. The 16 timing sidecars
occupied 11,197,933 bytes. This single paired run shows no runtime or memory
change beyond measurement noise, with an 8.59% output-size increase.

Use typed measurement states and a common report validator. Represent clock constraints as records before rendering tool syntax. Move configuration to a build session and manage the worker pool with guaranteed cleanup. Preserve existing explicit measurement frontiers and conservative attribution rules.

## Validation

Re-run the separator probe and parse generated constraints as Tcl with stubbed commands. Fixture-test absent, malformed and reordered reports. Compare same-input warm reuse and intentional invalidation after type, constraint, tool or recipe changes. Check worker failure cleanup and measurement results independent of completion order. This review did not run a full synthesis sweep.

See the [cross-module recommendations](REVIEW_COMPLEXITY.md).

