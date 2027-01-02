# PY_TO_LOGIC complexity review

This is the Python HDL front end and the highest-priority semantic review. [Its design document](../../PY_TO_LOGIC_DESIGN.md) explains the alias and aggregate machinery that dominates the implementation.

Source: [PY_TO_LOGIC.py](../../../src/PY_TO_LOGIC.py). This is a targeted structural review of the working tree based on commit `9eafa7d8`, including concurrent multi-clock changes. Function names are the stable navigation aid; line numbers describe the measured snapshot. Suspected failure cases are not confirmed bugs unless explicitly labeled.

## Table of Contents

- [Measurements](#measurements)
- [Ranked hotspots](#ranked-hotspots)
- [Duplication and simplification](#duplication-and-simplification)
- [Validation](#validation)

## Measurements

| Physical lines | Lizard NLOC | Functions | Functions with CCN > 15 | Maximum function CCN |
|---:|---:|---:|---:|---:|
| 10,151 | 6,905 | 271 | 30 | 65 |

Highest-scoring functions: `_elab_assign` (2994–3267, CCN 65); `PARSE_FILE` (9133–9554, CCN 58); `_assign_clocks` (7785–7976, CCN 57).

CCN is a branch-count heuristic, not a defect count. File hash and reproducible measurement method are in [the measurement record](METRICS.json) and [experiments](REVIEW_EXPERIMENTS.md#measurement-method).

## Ranked hotspots

1. **Constant evaluation and assignment classification** — `_try_eval_const` (2258 onward), `_elab_assign` (2994–3267). `None` represents both a real Python value and any failed evaluation. A direct probe returned `None` for division by zero, an unknown name and literal None. This confirms diagnostic information is discarded; it does not establish a miscompile. Assignment separately probes the RHS and callee in several branches, so a failed or None-returning helper can be executed again. Classify once using `Constant(value)`, `HardwareDependent` and `EvaluationError`, retaining source information. Do not blindly rethrow every exception: hardware-call detection currently relies on evaluation failing.
2. **Partial aggregate assignment and branch joins** — `_reduce_driven_ref_toks`, `_read_branch_coverage`, `_elab_if`, `_emit_var_ref_assign`, `_emit_var_ref_rd` and their builders. An aggregate is represented by string paths, overlapping coverage tokens, aliases over time and descendant invalidation. Branch reads can temporarily replace `self.env`. Dynamic multi-dimensional writes must agree on index order, element types, untouched fields and branch defaults. These are stronger bug predictors than the length of the syntax dispatcher. On `cb54a9a1`, the join also fixes the scope rule: `_elab_if`'s `_collect_new` muxes only names present in `env_snap`, so a name first assigned inside a runtime `if` is local to its arm. That rule appears only in one code comment, and `_elab_assign`'s ternary lowering inherits it. Python and native simulation keep the name, and the elaborator reports a later read as an unknown name ([#411](../../issues_inventory.md#issue-411)).
3. **Callable identity versus emitted names** — `_canonical_func_name`, `_specialization_identity`, `_stable_val_repr`, `CANONICAL_CALLABLE_KEY`, `EmissionNames` (roughly 560–1262). Semantic keys, readable names and collision avoidance are intertwined, with overlapping machinery in pypeline. `_elaborate_live_func` requests several naming variants. Calculate one semantic descriptor/digest, then render presentation variants from it; make operator scope and dependencies explicit inputs.
4. **Source and module lifecycle** — `_elaborate_live_func` (5671 onward), source-freezing/import-loader support, `PARSE_FILE` (9133–9554). Re-imports evict modules, reset selected registries, freeze source and rebuild hierarchy. This is where missed resets and mixed-generation callables surface. A parse is currently a coordinated mutation of Python's import state plus multiple compiler modules.
5. **Global wiring and clocks** — `_discover_global_wires`, `_assign_clocks` (7785–7976), crossing and global-instance checks. Names, partial paths, writer/reader ownership, explicit clocks and inferred clocks meet here. The working tree's multi-clock changes increase the importance of leaf-level ownership tests. LOGIC's old clock inference is C-only; the current LOGIC design doc now says so correctly. On the tree after commit `259575a7`, elaboration lacked MAIN and clock context. `PARSE_FILE` Step 7 elaborated every top-level def once, as a template shared by every MAIN, before the instance walk and `_assign_clocks`. Anything that must differ per clock goal (an AUTO_FSM schedule per goal, say) needs ownership carried from an earlier parse and a distinct function per goal for every shared caller. On the tree after `edfb902a`, `PARSE_FILE` is a loop around `_PARSE_FILE_ONCE` that settles AUTO goal tables from the previous parse: separate objects per clock domain get their own bindings, and identical factory products holding them are split by goal set (up to two extra parses). One object used at several goals still has one implementation. Context-dependent functions now specialize by declared domain (working tree based on `f5f07d17`). AUTO goal binding remains a separate decision.
6. **Simulation embedded in elaboration** — `_SimPipelineGraph`, `PREPARE_PIPELINE_LATENCY_SIM` at the file's end. A Logic interpreter decodes operations through AUTO and evaluates some operators again. This is a useful seed for a reference IR simulator, but it is not yet a general replacement for native simulation.

## Duplication and simplification

On the working tree based on `787c89bc`, a store's AST shape is interpreted by
`_prescan_written_globals`, `_elab_stmt` and both native rewriters. A store the
pre-scan misses is an `ElaborationError` naming it (`_check_prescanned_write`,
working tree based on `c71657eb`), where it used to leave the wire on the
read-only path and lose the write when a read preceded the store. A missed
native rewrite attempts to mutate an immutable record. String
subscripts reuse the existing subscript branches. The pre-scan identifies the
wire root while `_parse_ref_toks` resolves the string into a field token. The
native rewriters share the path-step parser and the leaf type resolver.

A wire reached through a module held in a value adds a second copy of the
elaborator's `const_env` rules (working tree based on `057a48e7`): to find
`for m in MODULES: m.port = x` before elaborating, `build_time_statements`
binds loop targets, constant assignments and augmented assignments, and follows
constant `if`, `while` and `match`, as `_elab_for`, `_elab_assign`,
`_elab_aug_assign`, `_elab_if`, `_elab_while` and `_elab_match` do. A new way to
bind a constant must be added to both; a miss is the error above, not a lost
write. Native simulation finds a function's declarations with the same walk, but
evaluates differently (`_sim_nested_declarations`): it knows a hardware local from its
declaration, not from `env`, and doesn't trust a constant that a runtime branch
assigned, which elaboration does (#411). It reads the module wire forms a third way:
`_ModuleWireRefs` decides from the AST alone which locals may hold modules,
over-approximating where elaboration evaluates. Collecting written wires during elaboration and
declaring them afterwards would remove the copy, but the hoisted declaration
exists so that a branch can merge a wire it writes (suggestion, not tried).

Elaboration-time evaluation and wire resolution meet in `_try_eval_const`'s
guards. `_refs_bound_wire` must recognize every expression that names a wire
whose module global holds a Python object (a reset, a clock pin), or the
expression folds to that object. It used to skip its check when the function's
scope bound neither the reset nor its module (`scope_has_bound_wires`), so a
library factory given a tuple of modules folded `if module.rst:` to always true;
it now matches a module's wire by name (`pypeline_bound_module_wire_names`,
working tree based on `c71657eb`). Each new way to reach a wire has to be checked
against this guard and `_refs_hw_local`, which nothing enforces.

The VHDL writer recovers a number from a constant wire name (working tree based on `f5f07d17`). Literal and evaluated operands now share `_elab_python_value`. Keep new scalar types on that path and check the separate register initializer path with `bool_constant_test_comb`.

The ban on an `@interface`'s `.fwd_t`/`.fb_t` outside a port crossing is written three
times (working tree based on `c71657eb`): in `_elab_ann_assign` for `Reg` and for
`Feedback` locals, and in `_discover_global_wires` for global wires. The global one
finds an array's leaf element at any depth (`pypeline._array_dims_and_leaf`); the local
ones take one `_array_elem_ctype` step, so `r: Reg[chan_if_t.fwd_t[2][3]]` is
suspected to pass the ban (from the code, not run). One helper owning the ban would
keep the three in step.

Registered binary/comparison dispatch is repeated in `_elab_binop` and `_elab_compare`; variable-index read/write builders share dimension and condition construction; branch clock-enable mux construction is mirrored. Interface-half diagnostics and global-instance path collectors repeat too. Consolidate typed operations and traversal helpers before changing syntax semantics.

A registered operator implementation is instanced without the call path's steps (working tree based on `e30c7dd2`, found while fixing [#382](https://github.com/JulianKemmerer/PipelineC/issues/382)). The binary and comparison branches use `_elab_registered_binary_operator`, which declares the formal port types so VHDL converts the actual widths. That helper and `_elab_unary` build the implementation's instance with `_add_submodule_instance` directly, where a call goes through `_elab_submodule_instance`, which also adds the clock-enable input of a callee that has state (`LOGIC.LOGIC_NEEDS_CLOCK_ENABLE`). An implementation with a `Reg` therefore gets an undriven clock enable and `LOGIC.TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE` raises `KeyError` on it, verified for `/` ([#414](../../issues_inventory.md#issue-414)). Whatever else `_elab_submodule_instance` does for a call (from the code: the instance label for generic aliases) has to be copied into each operator branch by hand; one shared instancing helper would keep them in step.

The larger reduction is **whole-aggregate SSA with explicit extract/insert operations**: preserve a value for the entire aggregate and merge that value at a branch. Lower dynamic inserts to muxes later. This can replace coverage bookkeeping instead of hiding it behind a class, but must preserve partial initialization and out-of-range behavior. Add a normalization pass for augmented assignment, unpacking, conditional expressions and match statements, retaining original source locations.

Statement support has two less visible consumers (working tree based on `c0a6933b`).
`interface_func._reject_control_flow` enumerates forbidden statements before the
straight-line interface generator copies plain statements. Each new conditional form
needs a rejection there. `pypeline._local_name_bindings` finds assignments through
AST targets, while match captures store their names as strings on pattern nodes.
Supporting captures in hardware would also require accounting for these bindings
when resolving names shared with global wires.

A session-owned function descriptor should hold frozen AST, annotations, closure bindings, source origins and operator scope. Latency-dependent Python still needs re-execution when it changes topology; optimize reuse of unaffected functions rather than promising to eliminate all reparses. The [scoped-registration defect](pypeline_COMPLEXITY_REVIEW.md#duplication-and-simplification) makes lifecycle cleanup urgent.

Two name-resolution gaps found while adding resets (tree after that feature):

- The declaration-type split is resolved (working tree based on `057a48e7`). `_discover_global_wires` and native simulation use the same live annotation for every declaration. This removes the mismatch when a top-level declaration uses an alias rebound later, originally verified on Python 3.10.16 at `852811a3`. Matching a conditional source site still requires comparing kind and fields, then printed form. Pypeline annotation wrappers define no `__eq__`, and array type identity can differ (`uint8_t[4] != uint8_t[4]`). Equivalent sites can leave the location ambiguous. See the [conditional declaration rule](../../PY_TO_LOGIC_DESIGN.md#conditional-global-declarations).
- `_try_eval_const` evaluates a name against module globals, so a global wire whose module global holds what it is bound to (a `_Reset`, a clock pin's `_Clock`) folded to that Python object: `if rst:` built always-true logic. `_refs_bound_wire` now declines those. A `Fifo[T]`'s initializer object is in the same position and escapes only because its attribute reads raise (suspected latent hazard).
- Only `reset` among the compiler's implicit entity port names is renamed by `sanitize_vhdl_name` (`_IMPLICIT_PORT_NAMES`); a user local or argument named `clk` or `CLOCK_ENABLE` still collides with the entity's port of that name (suspected; not reproduced).

A hardware input has two spellings (working tree based on `b75cfa69`). The
callee's `_setup_inputs` records their correspondence on `Logic`, so `_elab_call`
can match Python keywords, read omitted arguments from the live signature and
connect emitted ports without repeating the naming rule. Native simulation
binds by the Python name. The general wire name check in `_hw_name` detects
case-only differences after sanitization. `_setup_inputs` also detects exact
collisions at declaration time, where both source names are available. The
distinction matters because some local-wire paths, such as the implicit
declaration in `_elab_assign`, pass an already sanitized reference through
`_hw_name` again.

Struct registration has no single owner (tree after the reset work). `_register_struct_recursive` is called from `_discover_structs_from_module` (module globals), `_resolved_annotation_to_ctype` and `_inner_ctype_to_str` (annotations, and `Reg[T]`/`Wire[T]` inner types), `_elaborate_live_func` (closure variables), `_elab_cast_call` (cast targets) and the unannotated-constructor branch of `_elab_assign`, which lacked it: `c = mag.complex_t(...)`, a factory's struct reached only as an attribute, crashed with a `KeyError` in `_ref_toks_to_ctype` until that branch registered it (regression case in `inst/compound_init_test.py`). Any other path that declares a local from a type object, without an annotation, can have the same gap; registering wherever a type becomes a C type name (one hook in `_resolved_annotation_to_ctype`'s callers) would close the class.

A top-level def has two elaboration paths (working tree based on `9d46b10b`). `PARSE_FILE` Step 7's `_elaborate_top_level_def` elaborates it with its own file's module globals and module prefix, and a `@MAIN`'s clock context, in its turn or first for a call that reaches it before then. `_elaborate_live_func`, reached when a call gets the def through a value (a factory's `func` parameter, an indexed list, an alias), hands a def Step 7 has yet to reach to `_elaborate_top_level_def`; it had elaborated the def itself, with the top file's globals over the def's own and no module prefix, so a def in an imported module that used a name the top file also defines did not elaborate (`Module global 'SCALE' (str) is not a hardware-usable value`), and Step 7 then elaborated the def a second time (`later_callee_elab_test.py`). What remains (working tree based on `75ab7c7c`) is every function `_elaborate_live_func` elaborates itself: a context-dependent def, a factory's function or `@MAIN` and a struct method still get the top file's globals over their own, which builds wrong hardware when both bind a name ([#441](../../issues_inventory.md#issue-441)); one entry that takes a def and decides its namespace once would remove that difference.

Which clock the hardware of a global instance or FIFO runs on is decided in four places (working tree based on `05c7bd87`, found while adding split instances). `_assign_clocks` decides whether its wire passes a clock on (`_wire_joins_clocks`, `_stated_clock`); `check_users` and `realize` of its declaration compare its users' clocks and make its MAINs; `_check_clock_crossings` turns its crossings into report rows; and `_assign_resets` asks which of its MAINs get no reset (`unreset_mains`). Each once tested for the FIFO by type, with its own idea of what is on two clocks. The declaration classes now answer those questions (`joins_clocks`, `crossings`, `unreset_mains`, `holds_in_reset`), and a new kind, `SplitInstDecl`, needed `isinstance` only for the order of MAINs (Step 6.1 or after clock assignment), a message and the clock search. That order is the remaining coupling: an instance's MAIN exists before clock assignment so that `context.clock` inference can pass through it, while a FIFO's and a split instance's are made after it.

Global wire writers and readers have one table, `ParserState.global_wire_access` (`LOGIC.BUILD_GLOBAL_WIRE_ACCESS`). The rule had been derived at about a dozen sites (found on the tree after commit `f862ed6f` while adding the design diagram), each combining its own subset of the per-function access records (`write_only_global_wires`, `read_only_global_wires`, `state_regs`, `readback_global_wires`, `global_wire_driven_paths`, `global_wire_dynamic_index_writes`, `global_wire_write_locs`, `global_wire_read_paths`) with `FuncToInstances`. The table holds one `GlobalWireUse` per function and wire, built once after trimming and again after late MAINs. `_assign_clocks`, `_check_global_insts`, `_check_clock_crossings`, `_assign_resets`, the global-wire rule block of `PARSE_FILE`, the native pipeline evaluator, `VHDL.GLOBAL_WIRE_CONNECTIONS` (with the user clock wires, `MAIN_RESET_SOURCE_TEXT` and the package predicate), `DIAGRAM._links` and its wire stubs, and `SWEEP.RESET_DISTRIBUTION_PATH` read it. The copies had disagreed: the package predicate did not follow the port predicate (a readback in a design with no shared wire gave invalid VHDL, #384), the top level looped over unsorted instance sets (`top.vhd` changed with `PYTHONHASHSEED`, #380), the diagram drew no link for a variable-index write when its writer also wrote a constant field, and the sweep's reset-path classification did not count a writer's readback as a read (so a reset MAIN reading back the source MAIN's field of a split wire was classified as reset fanout). What still reads the per-function records directly is one function's own contract (its record ports, purity and timing alignment: `LOGIC_NEEDS_GLOBAL_TO_MODULE`, `AUTO.FIND_EFFECTS`, `SIM`, AUTO_FSM's purity check) and the C front end's instance-array wiring in `VHDL.WRITE_MULTIMAIN_TOP`, which reads `used_in_funcs` and loops over unsorted sets (its `top.vhd` order still depends on `PYTHONHASHSEED`, #403 in the [issues inventory](../../issues_inventory.md)). The table's domain is the wire's `used_in_funcs` rather than a scan of the Logic table, because the C front end drops FSM duplicates from `used_in_funcs`; `global_wire_access_test.py` checks that the two agree for Pypeline designs. A C parser-state cache written before the table existed is a miss. `parser_state.file_to_module_prefix` was set by `PARSE_FILE` without a declaration and read with `getattr`; it is now declared in `LOGIC.ParserState` with `pypeline_file_imports`.

A function that writes some fields of a global wire it also reads elaborates the write as a `CONST_REF_RD` assembly over the read-back value (tree after commit `70922c58`, found while drawing global wire stubs in the design diagram): the read-back drives the assembly's whole-variable input and each written field overrides its part, so `wire_drives` shows the fields the function does not write flowing from its read to its write. No hardware drives those fields from that function; only `global_wire_driven_paths` says which parts the write really drives (VHDL connects only those), and a graph consumer has to check it. `DIAGRAM` does (a write stub's `driven`, and an assembly's longer input paths overriding a shorter one's). Recording the overridden parts on the assembly, or not wiring the read-back into it, would let the graph say what the hardware does.

Type descriptions are parse state with no declaration, and an interface half's role does not survive into it (tree after commit `a4440697`, found while adding interface roles to the design diagram). `PARSE_FILE` assigns `pypeline_name_descriptions`, `pypeline_type_canonical`, `pypeline_user_names`, `pypeline_type_identities` and the other `pypeline_*` tables at its start rather than `LOGIC.ParserState` declaring them, so `DIAGRAM._Types` reads them with `getattr`. A type's interface role lives on the Python class (`_pypeline_interface_role`); the parse keeps only the description kind (`interface_fwd` / `interface_fb`) of the halves themselves. `interface_func._plain_shape_of` copies a half into a role-less `<half class>_plain` struct for the `Feedback`s it generates, so the diagram recovers a copy's role by matching its fields against the halves' and its half by C-name prefix ([DIAGRAM_DESIGN.md](../../DIAGRAM_DESIGN.md#types-and-interface-roles)). Recording, where `_register_struct_recursive` registers a type, its role and the half a plain copy stands for in a declared table would make both exact. `pypeline_operator_impl_ops` (registered operator implementation → the operators dispatched to it, every dispatch site since the tree after `70922c58`; it was `pypeline_compare_impl_ops`, comparisons only) is another such table: AUTO reads it for comparisons and `DIAGRAM` to draw a call as the operator the source wrote, both with `getattr`. It is per callee, not per call site, so a direct call to the same specialization looks like an operator. The names a design's modules give its types (`aead_axis_if_t = make_stream_interface(...)`) are not recorded at all (tree after commit `dd3b3204`): `DIAGRAM._module_type_names` walks the other design files' modules in `sys.modules` and, for the top file, which `PARSE_FILE` runs with `module_from_spec` outside `sys.modules`, the globals `_new_parser_state` keeps in `top_level_module_globals`, again set without a declaration.

The module-discovery walk reaches host-only libraries as well as hardware types
(tree based on `9b2cb7cb`, issue [#394](https://github.com/JulianKemmerer/PipelineC/issues/394)).
`_register_struct_recursive` cannot treat the existence of `__annotations__` as
evidence of typed fields: Python 3.10+ supplies an empty dictionary on untyped
`collections.namedtuple` classes, including `statistics.LinearRegression` imported
by `stream_perf`. The registration gate requires nonempty annotations;
`untyped_namedtuple_test.py` reproduces the old GHDL package rejection and checks
that typed and nested structs survive. Discovery still walks host modules; this
guard does not consolidate the registration paths described above.

The `@MAIN` registry had seven direct readers and no shared filter (tree after commit
`84685d25`, found while making `@MAIN` over `@sim_output`/`@sim_input` a simulation-only
MAIN). `PARSE_FILE` Step 3 (`main_func_ids`, `main_raw_ids`), `_elaborate_registered_mains`,
`_assign_clocks`, `_design_clocks`, `_assign_resets` and `ELABORATE_LIVE_ROOTS` each read
`pypeline._main_registry` themselves. Native sim runs every registered MAIN while
elaboration must see only the hardware ones. `pypeline.HARDWARE_MAINS()` is the filter and
each of those readers calls it; `pypeline_sim.run_sim` keeps the raw registry on purpose.
A reader added later still has to choose between the two by hand, and the tests catch only
part of a wrong choice. `sim_input_output_elab_test` fails when no reader filters:
`_elaborate_registered_mains` then elaborates a Python-only body. No test checks the
other readers one at a time, and none fails for the reverse mistake in a place that must
see every MAIN.

Bits of a leaf have no ref-token form (working tree based on `06a65bc7`, found while adding single-bit stores). An integer is recognized as the base of a bit select or store only before `_parse_ref_toks` runs: `_try_elab_bit_slice` takes a bare name or an attribute chain, and `_try_elab_bit_slice_assign` a bare name. Both find a bare name through `_bit_base_key`, a second copy of `_elab_name`'s lookup order (working tree based on `dd9df328`, found while writing the RISC-V example's LED printer): `env` under the sanitized name, then nothing for an elaboration constant, then `_resolve_global_wire`. A global wire is in `env` under its registry key, which is module-prefixed in an imported module, and a wire the function only reads is there only after its first read, so `_try_elab_bit_slice` takes that wire's type from `parser_state.global_vars` before `_elab_name` declares the read. A lookup step added to `_elab_name` and not to `_bit_base_key` makes a bit select or store of such a name a ref token, which stops in `_array_elem_type` ([test](../../../src/tests/pypeline_tests/inst/global_wire_bit_select_test.py) of the global wire steps). Any other subscript of an integer becomes a ref token, and `_is_var_tok` counts every AST node as a variable array index, the `ast.Slice` of `x[3:0]` included. So `s.f[3:0] = v` reaches `_emit_var_ref_assign`, `a[1][0] = v` reaches `_write_ref`, and `x[i]` read with a hardware `i` reaches `_elab_ref_read`, and all three stop in `_array_elem_type` or `_array_first_dim` with `ValueError: substring not found` ([#362](https://github.com/JulianKemmerer/PipelineC/issues/362)). Nothing at the token layer checks that the type being indexed is an array. A check there (an index step into a scalar type) would turn every such case into one `ElaborationError`, and a bit-store-at-a-path form would need the leaf read, `bit_assign` and leaf write that `_try_elab_bit_slice_assign` does for a name.

The `sim_print`/`sim_assert` message is an internal C-printf string with no single owner
(working tree based on `ec3eee13`, found while making native and VHDL prints agree).
`_build_sim_fmt_string` encodes it: it escapes literal `%` as `%%`, picks `%X`, `%c`, `%s`,
`%d` or `%u` per interpolation, and rejects forms whose Python rendering differs from the
hardware's. `LOGIC.PRTINTF_STRING_TO_FORMATS` decodes it into the argument list, and
`VHDL.PRINTF_FORMAT_TO_VHDL_STRING` into the VHDL text. Native simulation never reads it: it
prints the f-string Python evaluated, through `pypeline.hex`, `CharArray.__str__` and
`int.__str__`. A new escape, specifier or accepted form must change all four places
together, and only the native-versus-VHDL diffs (`sim_print_hex_signed_test`,
`sim_print_decimal_test`) check them against each other. The accepted forms are listed in
[pypeline_sim_DESIGN.md](../../pypeline_sim_DESIGN.md#sim_print--printf-style-console--hardware-output).

The fixed-pipeline dispatch picks a stage graph by call site, not by instance path (working tree based on `e30c7dd2`, found while fixing [#382](https://github.com/JulianKemmerer/PipelineC/issues/382); suspected, from the code). When a `@pipeline_latency` function has several graphs, `PREPARE_PIPELINE_LATENCY_SIM`'s `dispatch` keeps the candidates under the running MAIN's root frame, then matches each candidate's own call site (`submodule_instance_to_ast_meta`) against every frame location on the native stack. Two instances reached through one helper line have the same own call site, so both match; so does a candidate whose call site equals an ancestor's (`g(x) + fn(y)` on one line, where `g` calls `fn`). The dispatch then takes the first candidate when the timings agree and raises "ambiguous timing variant" when they differ. Every hardware call pushes a frame ([Instance Path Stack](../../pypeline_sim_DESIGN.md#instance-path-stack)), so below the root frame the stack's call sites follow the hardware instance path, apart from loop frames and calls made from pypeline's own code; matching a candidate's whole `inst` path against them would make the choice exact. No test builds different timings behind one helper line.

Two views of the wire graph must agree (working tree based on `f5f07d17`).
`pypeline.ContextAnalysis.infer_main_clocks` needs a clock for a bare reader before
its body can be elaborated. `_assign_clocks` works on trimmed logic after elaboration.
The static pass can see a reference that the latter never sees. The compiler compares
both results and diagnoses a disagreement. Keep the post-trim check when extending
static inference. `context_elab_test` covers independent, ambiguous and circular wiring,
and `double_parse_file_test` checks stable specialization across imports.

A body's context values come from whoever elaborates it (working tree based on
`b25d31eb`). `FuncElaborator` falls back to `_context_values(parser_state)` when given
none, and a `ParserState` no parse has set up holds a build's defaults (no part,
`is_sim=False`, no clock). `ELABORATE_LIVE_ROOTS` makes such a state for native
alignment, and nothing compares the values it elaborates with to those `sim_call` binds:
a mismatch shows only as different values in native simulation and HDL. Both take
`pypeline.NATIVE_SIM_CONTEXT_VALUES`; a new elaboration entry point needs its own source
of values. `context_sim_test_comb` checks an aligned caller's `is_sim` and clock against GHDL.

## Validation

`_elaborate_live_func` sees both the callable and its source function. The
wrapper carries the explicit IO flags, which cannot be recovered reliably
from generated signal names. `name_index_test` checks both enabled registers
against two core depths (working tree based on `f5f07d17`).

Use branch/loop partial struct writes, nested arrays, dynamic indices, hardware-local shadowing and custom operators as differential cases. Verify exceptions preserve original helper diagnostics and helpers are not evaluated repeatedly after classification. Compare cold/warm/reparsed builds, emitted type identities, source locations and clock crossing reports. The [constant-evaluation probe](REVIEW_EXPERIMENTS.md#constant-evaluation-outcomes) is a method-level experiment, not a complete design compile.

See the [cross-module recommendations](REVIEW_COMPLEXITY.md).

