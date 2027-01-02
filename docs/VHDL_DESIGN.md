# VHDL entity and pipeline lowering

`src/VHDL.py` turns the elaborated `Logic` graph plus its final
`TimingParamsLookupTable` into packages, entities, architectures, and the
top-level design. It does not decide how many pipeline stages are desirable;
the throughput sweep does that first. For an entity whose timing params add
latency it renders the pipelined architecture (stage records, stage-to-stage and
IO registers, submodules placed at their stage) from the decisions
`AUTO_PIPELINE.py` makes: the `TimingParams`, the pipeline map and the register
lifetimes in `PiplineHDLParams`.

See [`RAW_VHDL_DESIGN.md`](RAW_VHDL_DESIGN.md) for built-in leaf operators,
[`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md) for the pipeline
representation, stage map and register lifetimes,
[`SWEEP_DESIGN.md`](SWEEP_DESIGN.md) for placement and timing feedback, and
[`DEVICE_MODELS_DESIGN.md`](DEVICE_MODELS_DESIGN.md) for sky130 mapping and
STA.

> **Reference, not a logbook.** Describe the system as it is now, in the present
> tense. No dated entries, no session write-ups — `git log` is the change record.
> When behavior changes, edit the affected section in place; when the *reason* is
> worth keeping, revise the matching entry in this file's `History` section, if it
> has one, rather than appending a new one. See
> [documentation conventions](pypeline_DESIGN.md#documentation-conventions).

## Table of Contents

- [Artifact layers](#artifact-layers)
  - [Generated VHDL is the same in every pass of a run](#generated-vhdl-is-the-same-in-every-pass-of-a-run)
- [Entity identity and reuse](#entity-identity-and-reuse)
- [Pypeline source-based naming](#pypeline-source-based-naming)
- [Namespaced final files](#namespaced-final-files)
- [Building a pipelined architecture](#building-a-pipelined-architecture)
- [Type conversion on a mismatched connection](#type-conversion-on-a-mismatched-connection)
- [Flat code and hierarchy](#flat-code-and-hierarchy)
- [Top-level clocks and records](#top-level-clocks-and-records)
- [Resets](#resets)
- [Raw/manual VHDL and fixed boundaries](#rawmanual-vhdl-and-fixed-boundaries)
- [Synthesis boundary and verification](#synthesis-boundary-and-verification)
- [Entity text is a function of its name](#entity-text-is-a-function-of-its-name)
- [Rendering for latency-piece identity](#rendering-for-latency-piece-identity)

---

## Artifact layers

A normal build emits:

- `c_structs_pkg.pkg.vhd`, which declares translated structs, arrays, enums,
  and helper conversions;
- `global_wires_pkg.pkg.vhd`, which declares the records connecting MAINs and
  global wires, when the design has a clock crossing, a shared global or a MAIN
  with such a record (`NEEDS_GLOBAL_WIRES_VHDL_PACKAGE`, asked of the whole
  design: a single-instance synthesis lists the package when that instance has
  a record);
- built-in support entities such as FIFO implementations when referenced;
- one or more generated entities for each distinct logic/timing shape;
- a final `top/top.vhd`; and
- `vhdl_files.txt`, the exact file list for the final artifact (packages
  first, then entity files parents-before-children, so it is not a compile
  order; consumers resolve the order themselves).
- with `--module_prefix`, `<top>/vhdl/`, a renamed copy of that file set, which
  `vhdl_files.txt` then lists in place of the originals
  ([Namespaced final files](#namespaced-final-files)).

Downstream simulation and synthesis should consume `vhdl_files.txt`, not a
directory glob. Intermediate sweep candidates can coexist in the output
tree, and a glob can silently combine entities from different timing shapes.

Record `_NULL` constants are elaborated in the type package declaration, before
its body. `C_TYPE_STR_TO_VHDL_NULL_STR` emits an enum default directly from the
first value in `EnumInfo.id_to_int_val`, in declaration order, using
`CONST_VAL_STR_TO_VHDL` with `EnumInfo.int_c_type`. This preserves nonzero,
signed and one-hot encodings, including wide literals, without calling the
package body's `<enum>_to_slv` function before it is elaborated. Nested records
and arrays use the same default helper. `enum_null_test.py` checks these values
in GHDL with elaboration warnings treated as errors.
A type's `std_logic_vector` conversion is chosen by its scalar form
(`VHDL_SCALAR_BASE`: `unsigned(...)`, `signed(...)` or `std_logic_vector(...)`), never by
a name prefix, so a record named `signed_payload_t` uses its own conversion functions.

`vhdl_files.txt` is deliberately one whitespace-separated line of absolute
paths with no other formatting: that makes it usable, unmodified, as a GHDL
`@file` response file (`ghdl -i ... @vhdl_files.txt`, or cocotb's
`VHDL_SOURCES += @$(...)` — see [`SIM_DESIGN.md`](SIM_DESIGN.md#cocotb-cocotbpy)),
which is how every large design's file list avoids Linux's `MAX_ARG_STRLEN`
(131072 bytes per single argv/envp string) once it stops fitting on one
command line.

### Generated VHDL is the same in every pass of a run

One run parses the design several times. For example, each AUTO_FSM schedule pass
elaborates a new FSM. Every synthesized leaf lists its VHDL files as inputs, and
DEVICE_MODELS hashes all of them. So a file that differs between passes invalidates
cached leaf results, even on a warm rerun or in a copied warm directory. Two such
files are handled:

**`c_structs_pkg` only grows within an output directory.**

- **Why it can change.** A later pass's FSM operand muxes can use a type the earlier
  pass didn't have (`uint8_t[2]`), and each pass regenerates the package from its own
  types.
- **How it stays stable.** `_WRITE_GROW_ONLY_C_STRUCTS_PACKAGE` splits the declarations
  into one chunk per type, in the dependency order of
  `WRITE_C_DEFINED_VHDL_STRUCTS_PACKAGE`'s resolve loop (`type_chunk_marks`). Each chunk
  declares one VHDL type, plus the `_NULL`/`_SLV_LEN` constants and conversion
  functions named after it. It merges them with the chunks already recorded in
  `<out_dir>/c_structs_pkg.chunks.json`:
  - **Nothing redefined.** If every current type is either new or identical to its
    recorded chunk, the recorded chunks keep their order and the new ones are appended.
    A new type depends only on earlier chunks. Types a pass no longer uses stay. No other
    chunk declares their names, so they are still valid VHDL.
  - **A type was redefined** (or the fixed preamble changed): the package starts over
    from this pass's chunks. The build prints one line naming a redefined type.
  - **Unchanged text.** The file is only rewritten when its text changes.
- **Keyed by emitted VHDL name.** A chunk's key is its emitted VHDL type name,
  lowercased because VHDL names are case-insensitive. It is not the logical C type,
  because emitted names are unique only within one pass (see
  [PY_TO_LOGIC_DESIGN.md](PY_TO_LOGIC_DESIGN.md#generated-vhdl-names)).
  - **The case that needs it.** A factory struct whose field is sized by something
    other than a factory parameter keeps its emitted name while its layout changes.
    For example, WireGuard's Poly1305 `powers_t` has `values: uint130_t[lanes]` with
    `lanes = body_ap.latency + 2`. AUTO_PIPELINE pass 1 elaborates 2 lanes and pass 2
    elaborates 5. Each pass emits the same
    `powers_t_from_poly1305_mac_pipelined_make_poly1305_mac_pipelined_direction_encrypt`.
  - **What went wrong before.** Keyed by C type, the pass-2 chunk looked new and was
    appended after the pass-1 one. That declared the name twice, along with its
    constants, conversion functions and every record that contains it. Vivado failed
    with `[Synth 8-989] ... is already declared`.
  - **What happens now.** Keyed by VHDL name, the changed declaration is a
    redefinition, and the package starts over from pass 2's types.
- **Guards.**
  - Two types of one pass that emit the same VHDL name (ignoring case) are an error at
    package generation, not a Vivado failure later.
  - The index records a `format`. An index in any other format is not merged, and the
    package starts over. That includes format 1, keyed by C type, which may already
    hold duplicate declarations.
- **Cost of a flip.** If a layout keeps changing between passes, the package starts over
  on every change. Passes that only add types, such as AUTO_FSM schedule passes, still
  leave a warm rerun with nothing to re-synthesize.
- **Isolated syntheses read only their types.** Backends identify a synthesis by
  its input bytes (DEVICE_MODELS, Vivado's `.inputs.json`). With the whole package
  listed, one latency-sized type changing between passes would re-synthesize every
  isolated function, used or not (18 Vivado runs, 33 min, in the standalone
  WireGuard encrypt build at 80 MHz). So `SYN.GET_VHDL_FILES_TCL_TEXT_AND_TOP`
  gives an isolated (non-top) synthesis `SCOPED_C_STRUCTS_PACKAGE`: the fixed
  preamble plus the chunks whose declared names (type, constants, conversion
  functions, enum literals) appear in its listed files, closed over the chunks'
  own references, in package order. It is still `package c_structs_pkg`, written once
  to `c_structs_pkg_scoped/c_structs_pkg_<hash>.pkg.vhd` (the hash of its text; atomic
  rename, never truncated). Unused declarations can't change a netlist, and a missing
  one fails analysis loudly rather than reusing a stale result. Without a readable
  chunk index or input file, the full package is used. Whole-design syntheses and
  the final file list keep the full package.
- **Rendering.** Chunks are rendered (`RENDER_TEXT`) one at a time. Identifier
  translation is token-local, so this is byte-identical to rendering the whole package.
  A chunk's key is `RENDER_TEXT` of its declared type name, the same translation its
  text gets.

**Shared C built-in entities name no call site.** `SOURCE_COMMENT`'s `-- Source:`
fallback skips `is_c_built_in` logic. Its `ast_meta` is whichever call site the pass
elaborated first (see
[PY_TO_LOGIC_DESIGN.md](PY_TO_LOGIC_DESIGN.md#generated-vhdl-names)).

**Identical re-renders don't rewrite the file.** Every VHDL writer goes through
`WRITE_TEXT_IF_CHANGED`, which skips the write when the file already holds the same
text.

- **Why.** SYN's thread pool synthesizes leaves in parallel, and a leaf's inputs include
  entity files that other threads re-render. `open(path, "w")` truncates first, so a
  byte-identical re-render could be read mid-write. DEVICE_MODELS once recorded the
  empty-file hash as an input and re-synthesized; GHDL could equally read a truncated
  file.
- **Why skipping is enough.** An entity file's name carries its timing hash, so every
  re-render of an existing name produces the same text. Skipping those writes leaves one
  version of each file per run.

**Coverage.**
- `generated_vhdl_stability_test.py` (unit) covers all three pieces.
- `warm_copy_no_resynth_test.py` (build_report) rebuilds an AUTO_FSM design in a copy
  of its warm output directory and requires zero re-synthesized leaves. It fails when
  either fix, or DEVICE_MODELS' directory-relative cache identity, is reverted.

## Entity identity and reuse

`WRITE_LOGIC_ENTITY` renders one implementation and
`GET_ENTITY_NAME` names the timing-specific shape. Generated combinational
entities use names of the form `func_<latency>CLK_<hash>`. The hash includes
the timing structure that affects rendered content: local slices, the stages
submodules are held for, empty stages at the end, I/O registers, multi-cycle tuples, the reset
policy of an entity with a `RESET` port ([Resets](#resets)), and referenced
child entity identities. Identical shapes are
reused; different placements cannot alias merely because their total latency
matches.

Sweep-time top entities are likewise hashed so cached synthesis artifacts are
tied to one design shape. `WRITE_MULTIMAIN_TOP(..., is_final_top=True)` emits
the stable public `top` entity after the final timing table is selected.
`CHECK_VHDL_FILES_CONSISTENCY` checks that every referenced generated entity
has a definition in the final file list.

Pipeline-map graph frontiers and shared-global emission are sorted before
rendering. Source-coordinate fragments in generated `_DUPLICATE_<hash>` names
(from `LOGIC.py`'s duplicate-submodule-collapsing pass) are sorted the
same way: the pass collects one `ASTMeta` per collapsed source location into a
set, and `ASTMeta.__hash__` is a `PYTHONHASHSEED`-salted string hash, so
iterating that set directly would make the same design spell the fragment
`_py_l35_l34_` in one process and `_py_l34_l35_` in another -- same entity
hash, different VHDL bytes, an intermittent miss on a byte-hash synthesis
cache. The coordinates are instead sorted by `(src_file, line, col, end_col)`
before rendering, not by the string each `ASTMeta` hashes on, which for the C
frontend embeds a per-process memory address and would not be stable across
processes. Regression-tested by `duplicate_collapse_naming_test.py`, which
pins two `PYTHONHASHSEED` values confirmed to disagree without this sort.

## Pypeline source-based naming

`PY_TO_LOGIC.EmissionNames` translates logical function/type keys into descriptive
VHDL bases after Python elaboration. Records identify their source class and factory
settings; interface halves retain their original interface and `fwd`/`fb`/`wire` role.
Function entities retain their source symbol/module, important scalar settings and
nested payload/callable descriptions. Bases have a 192-character budget and composed
identifiers a 240-character budget, with whole-token shortening and explicit naming
digests. Timing suffixes remain separate and retain the semantics described above.

Isolated wrapper names are normalized again after appending `_top`: the suffix
can take an otherwise valid body name past the composed budget.
`WRITE_LOGIC_TOP` uses that normalized name for the declaration, architecture
and filename, and `GET_TOP_ENTITY_NAME` returns the same name to synthesis.
The body entity's name is unchanged. Classic C naming remains unchanged when
no emission registry is present.

`GET_ENTITY_NAME` and `WIRE_TO_VHDL_NAME` consult the optional registry.
`RENDER_TEXT` applies the same mapping at every VHDL file-write boundary, so record
references, array types, conversion functions, entity ports and process-local wires
agree. Its lexer rewrites basic identifiers only; comments, strings, character
literals and extended identifiers remain intact. Repeated rendering is idempotent.
Logical names remain unchanged in backend dictionaries and builtin dispatch. A
classic C build has no registry and follows the existing naming path.

Declaration comments give the Python origin, with portable source paths. Full origins,
uncollapsed descriptions, timing variants and instance/wire mappings appear in
`name_index.log`, also for `--no_synth`. Public main names and ports stay protected.
See [Generated VHDL names](PY_TO_LOGIC_DESIGN.md#generated-vhdl-names) for concrete
before/after examples and the complete tracing contract.

## Namespaced final files

Entity and package names are unique within one build only: every build declares
`c_structs_pkg`, and two builds of one source can give an entity the same
name and different text (a name carries only the timing hash, not the body).
`--module_prefix PREFIX` (`SYN.MODULE_PREFIX`) makes the final file set one
build's own, so the files of separate builds can share a project, a library
and a Verilog design (the case of wireguard-fpga's separately built encrypt
and decrypt cores, [#400](https://github.com/JulianKemmerer/PipelineC/issues/400)).

- **Final files only.** `SYN.WRITE_FINAL_FILES` takes the file list of the final
  top and passes it to `VHDL.NAMESPACE_VHDL_FILES`, which writes the renamed
  files to `<out_dir>/<top>/vhdl/`. Everything before that, from
  `GET_ENTITY_NAME` and the timing hashes to the synthesis inputs, the
  `--syn_cache` identities, the latency-memory digests and the sweep's
  attribution by name, sees the names as without the flag. That is deliberate: an
  entity name is a cache identity and an attribution key, so a prefix applied
  where names are made would re-synthesize every build once and give the sweep
  new names to match. The renamed files are a pure rename of the same
  hardware.
- **What is renamed.** Every unit that a listed file declares
  (`VHDL.GET_DECLARED_UNITS`: `entity X is` and `package X is`) except the
  top entity: generated entities, `clk_cross_*` entities, `pipelinec_fifo_fwft`
  and `pipelinec_async_fifo_fwft`, `c_structs_pkg` and `global_wires_pkg`. The
  rewrite goes token by token with the lexer `VHDL.VHDL_TOKEN_RE`, which
  `PY_TO_LOGIC.EmissionNames.text` also uses, so a declaration, an
  `entity work.X`, a `use work.X.all`, an instance label that repeats an
  entity name and the text of a raw `vhdl()` block all change together, while
  comments, strings and extended identifiers do not. Names match without case
  (VHDL is case-insensitive) and a renamed token keeps the case it was written in.
- **Files.** A file's name gets the prefix as well, except the top's `<top>.vhd`,
  so files of several builds can sit in one directory. The directory holds the
  listed files and nothing else; a build without the flag removes a copy an
  earlier build left. `SIM.GET_SIM_FILES`, which globs the output directory, skips it.
- **Lists.** `vhdl_files.txt` and the Quartus `.qip` list the copy, and the Vivado
  `read_vhdl.tcl` maps each listed path to it (`SYN.MAP_LISTED_PATHS`).
  `--verilog` converts what `vhdl_files.txt` lists, so each Verilog module name has the
  prefix and only the top module keeps its name.
- **Refusals.** A prefix that cannot start a VHDL identifier is refused by the
  driver before the build; a rename onto an identifier the files already hold, a
  file name over 255 bytes, two files with one name, and a list that does not
  declare the top are refused with the name concerned.

`module_prefix_unit_test.py` checks the renamer on hand-built files;
`module_prefix_build_test.py` links two prefixed builds of one source whose names
clash in GHDL and Yosys (see
[`pypeline_TESTS.md`](pypeline_TESTS.md#module-prefix-coverage)).

## Building a pipelined architecture

`WRITE_LOGIC_ENTITY` renders every entity. For a function whose `TimingParams`
add latency it builds `AUTO_PIPELINE.PiplineHDLParams` from
`AUTO_PIPELINE.GET_PIPELINE_MAP` and renders the architecture with the functions in
this module's "Pipelined VHDL architecture text" section:

- `GET_PIPELINE_ARCH_DECL_TEXT` (through `GET_ARCH_DECL_TEXT`) declares the stage
  records and signals, the IO-register banks (`IO_REG_BANKS` decides whether each
  bank exists; `GLOBAL_IO_REG_NAME` names an aligned global wire's field) and user
  state registers, including those of zero-added-latency holders.
- `GET_PIPELINE_LOGIC_COMB_PROCESS_TEXT` writes the combinational stage process and
  the stage-to-stage transfers.
- `GET_C_ENTITY_PROCESS_STAGES_TEXT` (through `GET_ENTITY_PROCESS_STAGES_TEXT`),
  `GET_STAGE_TEXT` and `RENDER_TEXT_FROM_DRIVER_DRIVEN_PAIR` write each stage's
  assignments; `GET_SUBMODULE_LEVEL_TEXT` places a submodule instance at its stage
  and connects it with `GET_ENTITY_CONNECTION_TEXT`.

Which stage each wire and submodule lands in, register placements, bit-split and
grouped placements, and how global wires are timed are decided in `AUTO_PIPELINE.py`
([`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md#3-pipeline-stages-and-register-lifetimes)).
The renderers also use `GET_RHS`/`GET_LHS`, `TYPE_RESOLVE_ASSIGNMENT_RHS`,
`WIRE_TO_VHDL_*`, `STATE_REG_TO_VHDL_INIT_STR` and the `LOGIC_NEEDS_*` predicates.
`WRITE_LOGIC_ENTITY`, `IO_REG_BANKS`, `GET_PIPELINE_ARCH_DECL_TEXT` and
`GET_PIPELINE_LOGIC_COMB_PROCESS_TEXT` import `AUTO_PIPELINE` (and
`GET_PIPELINE_ARCH_DECL_TEXT` also `AUTO_MULTI_CYCLE`, for MCP endpoint registers)
inside the function, so importing `VHDL` does not import `AUTO_PIPELINE`.

`io_registers_r` (the record holding a clocked function's input/output register
banks) and `REG_STAGE<n>_<wire>` are deliberately GENERIC signal names -- they
carry no reference to source location or the variable's Python name, unlike the
generated entity/instance names elsewhere in this build (see
[PY_TO_LOGIC_DESIGN.md](PY_TO_LOGIC_DESIGN.md)'s "Canonical function name
format"). This is intentional, not an oversight: `SWEEP.py`'s critical-path
attribution parses `stage(\d+)` back out of a register name
(`_PATH_REPORT_STAGE_INFO`) to report local pipeline-stage info, and a Vivado/
yosys timing report cross-references these exact strings, so renaming them would
require updating both. To find the source construct a specific `io_registers_r`/
`REG_STAGE<n>` field belongs to, read the ENCLOSING hierarchical instance path
instead -- that path segment does carry a `_py_lNN` location suffix, and
`name_index.log` (see [SYN_DESIGN.md](SYN_DESIGN.md)) decodes it further.

MCP launch/capture state signals (the registers named by `Logic.mcp_tuples`)
receive RTL `dont_touch` attributes from `GET_PIPELINE_ARCH_DECL_TEXT`, including
record and array signals. The XDC reinforcement is insufficient by itself because synthesis
can pack an endpoint into a DSP before processing it. Other user state,
combinational arithmetic, and separate pipelined helper instances receive no
MCP preservation attributes. See [MCP preservation and timing](AUTO_MULTI_CYCLE_DESIGN.md#2-constraints).

Emitting one entity must stay linear in its submodule and wire counts. A large
CPU elaborates to one entity with ~19.6k submodules and ~86k wires. Two
quadratic paths were found there:
- `PiplineHDLParams.wires_to_decl` was a list. It is now the keys view of
  `wire_to_reg_stage_start_end`: one ordered container with hashed membership.
- `WRITE_LOGIC_ENTITY` used to slice the trailing `,\n` off each port map by
  slicing the whole growing entity text, copying it once per submodule. It now
  joins each port map instead.

Plain `rv += ...` appends are not the problem, because CPython resizes the only
reference in place. A slice or copy of `rv` inside the loop is the problem.

**Coverage.** `vhdl_submodule_port_map_test.py` (unit) checks every joined port
map item by item, including a stateful submodule's leading `clk` and
`CLOCK_ENABLE`.

## Type conversion on a mismatched connection

`TYPE_RESOLVE_ASSIGNMENT_RHS` wraps the RHS expression whenever a connection's
two wires carry different C types — an ordinary assignment across a width/
signedness change, and (Pypeline only) a scalar `T(x)` cast, which lowers to
the identical connection (see `pypeline_DESIGN.md`/`PY_TO_LOGIC_DESIGN.md`'s
Casting sections). Every quadrant (same-signedness resize; unsigned driving
signed; signed driving unsigned, either direction) is meant to match C's
conversion rule: take the low `Wd` bits of the source's two's-complement
representation and reinterpret per the destination's signedness. Signed→
signed narrowing did not — `numeric_std.resize` on a `SIGNED` value is
sign-preserving (keeps the sign bit, not the low bit), not C's rule — fixed
by routing that one case through `unsigned` first, the same shape already
used for signed→unsigned narrowing. `nested_truncate_test.py` is the
regression, confirmed against real GHDL.

## Flat code and hierarchy

Pypeline and C source functions are elaboration boundaries, not mandatory
pipeline boundaries. A completely flat function still contains operation
instances and driver/consumer relationships, so output boundaries and legal
bit-internal splits can be scheduled without the user first refactoring the
source into one-helper-per-stage form. Conversely, preserving a helper does
not force a register on its boundary unless timing/placement selects it or the
interface explicitly requests an I/O register.

Hierarchy remains relevant for entity reuse, readable generated output, and
coherent-boundary tie-breaking. Correctness must not depend on whether an
equivalent dataflow was written flat or split among helper functions.

## Top-level clocks and records

The multimain writer constructs the clock ports required by the selected
MAIN frequencies, instantiates each MAIN, and connects global-wire records.
Pypeline stream interfaces commonly appear at the final top as record ports
(`input.data`, `input.valid`, `output.data`, `output.valid`) plus explicit
ready signals (flattening them to scalar ports is discussed in [#339](https://github.com/JulianKemmerer/PipelineC/discussions/339)). A stream type's
generated hash is intentionally not a stable
API; testbenches should discover types from `c_structs_pkg` or bind through a
small wrapper with scalar ports.

The global wires between MAINs are planned, then rendered. `GLOBAL_WIRE_CONNECTIONS`
reads `ParserState.global_wire_access`
([LOGIC_DESIGN.md](LOGIC_DESIGN.md#3-parserstate--the-global-compiler-context)) and
returns, for each shared wire in name order, the `TopAssignment`s of the "Directly
connected global wires" section, and the zero feeds for the readback input of a writer of
an unshared wire. A wire is driven by its writer instance's `module_to_global` field,
by its input pin when nothing writes it, or region by region when several functions write
disjoint fields (`BUILD_MULTI_WRITER_REGIONS`; a region nobody drives is zero). It feeds
its Output port, the `global_to_module` field of each instance that reads it (sorted, so
the file does not depend on string hashing) and each writer's readback input: zero in the
regions that writer drives itself, the owner's live value in the others.
`WRITE_MULTIMAIN_TOP` renders the plan and does the clock check below. The user clock
wires and `MAIN_RESET_SOURCE_TEXT` find their one writer instance in the same table.
Instance arrays, which only the C front end makes, keep their own wiring after it.

The writer checks that a shared global's functions run on one clock ("Cannot have
multiple clock domains for shared global"), except for async wires and the wires in
`parser_state.wire_clocks_checked`: the Pypeline front end has already checked those
leaf by leaf, and a split wire's leaves, or a global FIFO's two ends, may be on different
clocks ([PY_TO_LOGIC_DESIGN.md](PY_TO_LOGIC_DESIGN.md#the-crossing-check-_check_clock_crossings)).

Clock crossings are written by `WRITE_CLK_CROSS_ENTITIES` into `clk_cross_entities.vhd`
([pipelinec_multiple_clock_domains.md](pipelinec_multiple_clock_domains.md#clk_cross_entitiesvhd)).
Two helpers serve both front ends:

- `CLK_CROSS_USES_XPM(var, parser_state)` picks an async FIFO's hardware:
  `xpm_fifo_async` on Vivado unless the crossing's `ClkCrossVarInfo.async_impl` is
  `"builtin"`, and the built-in `pipelinec_async_fifo_fwft` otherwise, including when no
  tool is chosen. The Pypeline crossing report reads it too.
- `CLK_CROSS_RETURN_VHDL_TYPE(func_logic, default_type, parser_state)` is the type of a
  FIFO's `wr_return_output` / `rd_return_output` port: its crossing function's return
  type, or C's `<var>_write_t` / `<var>_read_t` text when that side is never called.

PipelineC does not synthesize an output-ready port where the source interface
has none. Verification for such an interface can cover continuous-valid
traffic, input bubbles, ordering, latency, and flush, but must not claim
output-backpressure coverage.

## Resets

Pypeline resets ([guide](pypeline_guide.md#resets),
[elaboration](PY_TO_LOGIC_DESIGN.md#resets-_assign_resets)) are synchronous and active
high. `ParserState.main_resets` gives each MAIN with a reset its reset wire and policy;
`GET_INST_RESET_POLICY(inst, parser_state)` reads an instance's from its root MAIN (the
first token of its name), `None` without one (always for the C front end).

- **Which registers.** `STATE_REG_RESETS(reg, Logic, policy)`: a `Reg[T, RESET]` under
  any policy, a plain `Reg[T]` under `"all"`, a `Reg[T, NO_RESET]` never. Under `"all"`
  the entity's pipeline stage registers (`REG_STAGE*`), its raw operator pipeline
  (`manual_registers_r`) and its I/O banks (`io_registers_r`) reset too.
- **The port.** `LOGIC_NEEDS_RESET(inst, Logic, parser_state, timing)` is true when the
  instance or one below it holds state that resets under its policy: under `"all"`, a
  nonzero latency, a resetting state register or raw `vhdl(..., reset="sync")`; under
  `"requested"`, a `Reg[T, RESET]`. Clock crossings, simulation built-ins, tool
  primitives and C memories never need it. It is computed per instance, since policy
  and latency both are, with no memo. Such an entity has `RESET : in std_logic` after
  `CLOCK_ENABLE`, in the positional order `clk, CLOCK_ENABLE, RESET, global_to_module,
  module_to_global, inputs, outputs`, at every site that writes it: the entity
  (`WRITE_LOGIC_ENTITY`), its parent's port map (the parent's `RESET`, straight through,
  not clock enabled), the MAIN instance in `WRITE_MULTIMAIN_TOP`, and the isolated top
  `WRITE_LOGIC_TOP`, which registers `RESET` like an input.
- **The source.** `MAIN_RESET_SOURCE_TEXT(main, parser_state)` maps a MAIN's port to its
  reset pin's bit, or to the bit its reset `Wire`'s one writer instance drives into
  `module_to_global`, the routing user clock wires take. No reset port is tied to a
  constant.
- **The logic.** `GET_RESET_BLOCK_TEXT` renders `if RESET = '1' then ... end if;` inside
  the register process's `rising_edge`, after the clock-enable block, so a reset wins over
  the clock enable. State registers take `STATE_REG_TO_VHDL_INIT_STR` (their initializer),
  stage registers `WIRE_TO_VHDL_NULL_STR`, and `manual_registers_r` the function
  `manual_registers_RESET` (`GET_MANUAL_REGISTERS_RESET_FUNC_TEXT`), which zeroes every
  field of every stage of `raw_hdl_variables_t`: vectors to `(others => '0')`, named types
  by the operator's C wire type. Under `"all"` the I/O bank becomes a process that resets
  it to `io_registers_NULL`.
  For Pypeline register initializers, `INIT_PYTHON_VAL_TO_VHDL_INIT_STR` converts each
  Boolean to a numeric literal, including leaves of nested arrays and records.
- **Names.** An entity with the port holds its policy's reset logic, so
  `AUTO_PIPELINE.TimingParams.RECURSIVE_GET_IO_REGS_AND_NO_SUBMODULE_SLICES` adds
  `("reset", RESET_IMPLEMENTATION_VERSION, policy)` to its hash: one function reset under
  one MAIN and not under another is two entities, and a reset-free entity's name does not
  change. Raising `RESET_IMPLEMENTATION_VERSION` renames every resetting entity.
- **Raw VHDL.** A `vhdl(text, reset="sync")` entity without the port gets
  `constant RESET : std_logic := '0';` ahead of its text, so its text always names
  `RESET`.

## Raw/manual VHDL and fixed boundaries

User `vhdl(...)` passthrough and other VHDL-text modules are opaque to normal
interior slicing. Their declared/fixed latency and boundary behavior must be
honored by the surrounding pipeline map. Clock crossings, memories, stateful
logic, and black boxes similarly form atomic or fixed-latency regions unless
their own implementation explicitly exposes a legal pipeline structure.

Auto-pipelined RAM candidates supply generated raw VHDL with a declared fixed latency.
Their request-routing tree, synchronous BRAM arrays, leaf output registers, and
return-selection tree are generated by `include/pypeline/ram.py`.
Physical-plan fingerprints distinguish equal-latency variants at the emission
boundary. See the [ASCII bank-tree diagram](AUTO_PIPELINE_DESIGN.md#ram-register-placement-and-splitting).

## Synthesis boundary and verification

The VHDL writer is intentionally independent of the Yosys/ABC recipe. A
recipe comparison is valid only when the `vhdl_files.txt` contents and every
listed file hash are byte-identical; recipe-specific artifacts and caches are
documented in `DEVICE_MODELS_DESIGN.md`.

The opt-in Divider QoR harness in
`src/tests/pypeline_tests/divider_qor_bench.py` copies the listed
final files into an immutable evidence snapshot, compiles that snapshot with
GHDL, and remaps the same bytes for the accepted STA and cell result. This
prevents a restored best sweep snapshot from being paired with the mapped
netlist of a later failed probe. Its testbench checks continuous traffic,
bubbles, divide-by-zero, ordering, valid latency, pipeline flush, and an
always-ready input. Fast unit/elaboration tests cover entity hashing,
dependency lists, I/O registers, fork/join and bypass alignment, and
flat-versus-hierarchical placement; full sky130 runs remain opt-in.

The accepted gate and arithmetic artifacts exercise this association end to
end: a VHDL snapshot passes its full ordered-vector functional test at the
generic planner's chosen slice count, and mapping those same bytes produces
the accepted fmax with zero unmapped cells. Exact hashes are recorded in
[`divider_qor_acceptance.json`](../src/tests/pypeline_tests/qor/divider_qor_acceptance.json).

`divider_struct_mux_bench.py` applies the same immutable-byte check after
wrapping the Divider's loop-carried 32-bit values in a struct. This
specifically exercises the stage-0 SLV pack, two stage-local SLV selections,
and the final unpack — the composite-MUX lowering path ("Building a
pipelined architecture", above) — rather than merely testing the scalar MUX
path again.

Current accepted fmax/slice numbers for all of these (which recipe and
model version they were taken under, and which remain live acceptance
gates) are tracked in [`pypeline_TESTS.md`](pypeline_TESTS.md#related), not
here — they are evidence about the synthesis recipe and device model, not
about this file's own VHDL-lowering correctness, and belong to one owner so
they can't drift out of sync with it.

## Entity text is a function of its name

`WRITE_LOGIC_ENTITY` prints only physical timing params in an entity's header
comment (pipeline slices, held submodules, empty stages, input and output registers), never planner state such
as `params_are_fixed`. The entity's name carries a timing hash of exactly those
params, and the per-process write cache (`AUTO_PIPELINE._NON_ZERO_CLK_FILES_WRITTEN`)
writes each name once, so any text the hash leaves out would let one name render
two ways depending on which write came first. Synthesis-store and output-directory
reuse key on file contents, so a later build that renders the same design must
produce the same bytes.

## Rendering for latency-piece identity

`WRITE_LOGIC_ENTITY(return_text=True)` returns the rendered entity text before
writing its file. `SWEEP.LATENCY_SUBTREE_DIGESTS` uses a fresh zero-clock timing
table with this mode, so a synthesized ancestor entity file cannot contaminate
the digest. Inline functions and expressions use their declarations/connections.
See [latency memory](SWEEP_DESIGN.md#5-latency-memory).
