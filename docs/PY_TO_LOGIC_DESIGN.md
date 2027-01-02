# PY_TO_LOGIC — Design Document

This document covers `PY_TO_LOGIC.py` — the hardware elaborator that translates pypeline
Python design files into PypelineC's internal `Logic()` graph representation. For the shared
`pypeline.py` foundations (type system, `SimVal`, operator registry), see
[`pypeline_DESIGN.md`](pypeline_DESIGN.md). For simulation, see
[`pypeline_sim_DESIGN.md`](pypeline_sim_DESIGN.md).

> **Reference, not a logbook.** Describe the system as it is now, in the present
> tense. No dated entries, no session write-ups — `git log` is the change record.
> When behavior changes, edit the affected section in place; when the *reason* is
> worth keeping, revise the matching entry in this file's `History` section, if it
> has one, rather than appending a new one. See
> [documentation conventions](pypeline_DESIGN.md#documentation-conventions).

## Table of Contents

- [Overview](#overview)
- [Execution Model: Two Layers](#execution-model-two-layers)
- [`ParserState` and the `Logic()` Object](#parserstate-and-the-logic-object)
  - [C Type Strings](#c-type-strings)
  - [Struct method calls](#struct-method-calls)
  - [Bit-Accurate Constant Inference](#bit-accurate-constant-inference)
- [`FuncElaborator` — per-Function Elaboration State](#funcelaborator--per-function-elaboration-state)
  - [`env` vs `const_env` Routing](#env-vs-const_env-routing)
  - [`_try_eval_const` — the Elaboration/Hardware Boundary](#_try_eval_const--the-elaborationhardware-boundary)
  - [Hardware Locals Shadow Python Names](#hardware-locals-shadow-python-names)
  - [Annotation Evaluation](#annotation-evaluation)
  - [Return Type and Void Functions](#return-type-and-void-functions)
- [Basic Function Calls — Submodule Instances](#basic-function-calls--submodule-instances)
  - [Callee Expression Shapes](#callee-expression-shapes)
  - [Bare (Void) Call Statements](#bare-void-call-statements)
- [Reference Tokens — the Core Addressing System](#reference-tokens--the-core-addressing-system)
- [Alias Tracking — Assignments Over Time](#alias-tracking--assignments-over-time)
  - [Reassigning a Different Width — One VHDL Type Per Signal, Not a Type-Changing Variable](#reassigning-a-different-width--one-vhdl-type-per-signal-not-a-type-changing-variable)
  - [`self.env` Staleness — Invalidating Descendant Keys on a Coarser Write](#selfenv-staleness--invalidating-descendant-keys-on-a-coarser-write)
- [Finding the Covering Wire](#finding-the-covering-wire)
  - [Temporal Sort of Covering Wires](#temporal-sort-of-covering-wires)
- [CONST_REF_RD — Reading Compound Types](#const_ref_rd--reading-compound-types)
- [VAR_REF_RD — Variable-Index Reads](#var_ref_rd--variable-index-reads)
- [VAR_REF_ASSIGN — Variable-Index Writes](#var_ref_assign--variable-index-writes)
  - [Out-of-Range Dynamic Index: Silent Truncation, Not Rejection](#out-of-range-dynamic-index-silent-truncation-not-rejection)
- [`if` Statements — Hardware MUX Generation](#if-statements--hardware-mux-generation)
  - [Names First Assigned Inside an `if`](#names-first-assigned-inside-an-if)
  - [Clock Enable Propagation Through `if`](#clock-enable-propagation-through-if)
  - [Reduction (`_reduce_driven_ref_toks`)](#reduction-_reduce_driven_ref_toks)
  - [Reading Branch Wires](#reading-branch-wires)
- [`match` Statements — Lowered to `if` Chains](#match-statements--lowered-to-if-chains)
- [For and While Loop Unrolling](#for-and-while-loop-unrolling)
  - [For Loops](#for-loops)
    - [Struct fields named at elaboration](#struct-fields-named-at-elaboration)
  - [While Loops](#while-loops)
  - [Why Naming Stays Unique Across Iterations](#why-naming-stays-unique-across-iterations)
- [Closure Factory Pattern](#closure-factory-pattern)
  - [Specialised Functions](#specialised-functions)
  - [Specialised Types](#specialised-types)
  - [Enum Types](#enum-types)
- [`@interface` — Generated Reverse Wiring](#interface--generated-reverse-wiring)
- [Char Array Support](#char-array-support)
  - [String Literal Initializers](#string-literal-initializers)
  - [`strlen()` Builtin](#strlen-builtin)
  - [Conditional Type-Driven Code](#conditional-type-driven-code)
- [Registers (`Reg[T]`)](#registers-regt)
  - [Register Init Values](#register-init-values)
  - [Never-Written (Read-Only) Registers](#never-written-read-only-registers)
  - [Clock Enable and Function Calls](#clock-enable-and-function-calls)
- [Feedback Wires (`Feedback[T]`)](#feedback-wires-feedbackt)
- [Global Wires (`Wire[T]`)](#global-wires-wiret)
  - [Discovery](#discovery)
  - [Which names mean a wire](#which-names-mean-a-wire)
  - [Read side — behaves like a module input](#read-side--behaves-like-a-module-input)
  - [Write side — hoisted declaration, implicit zero-init or readback-init alias](#write-side--hoisted-declaration-implicit-zero-init-or-readback-init-alias)
  - [Const-path bypass](#const-path-bypass)
  - [Pre-scan: `_prescan_written_globals`](#pre-scan-_prescan_written_globals)
  - [`AugAssign` on ref targets (not just bare names)](#augassign-on-ref-targets-not-just-bare-names)
  - [Access records](#access-records)
  - [Constraints](#constraints)
  - [Implementation mapping](#implementation-mapping)
- [Global I/O (`Input[T]` / `Output[T]`)](#global-io-inputt--outputt)
  - [I/O Port Names Have No Module Prefix](#io-port-names-have-no-module-prefix)
  - [Discovery](#discovery-1)
  - [Read side — `Input[T]`](#read-side--inputt)
  - [Write side — `Output[T]`](#write-side--outputt)
  - [Constraints](#constraints-1)
  - [Implementation mapping](#implementation-mapping-1)
- [Global instances (`Inst[f]`, `Fifo[T]`)](#global-instances-instf-fifot)
  - [Instance discovery](#instance-discovery)
  - [Instance MAINs: Step 6.1](#instance-mains-step-61)
  - [Checking users: `_check_global_insts`](#checking-users-_check_global_insts)
  - [Async global FIFOs](#async-global-fifos)
  - [Pipelines: `func_no_added_latency`](#pipelines-func_no_added_latency)
  - [Which parts are FIFO-specific](#which-parts-are-fifo-specific)
- [Multi-File Import Support](#multi-file-import-support)
  - [Motivating example](#motivating-example)
  - [Name mangling rule](#name-mangling-rule)
  - [`PARSE_FILE` import pre-pass (`_process_imports`)](#parse_file-import-pre-pass-_process_imports)
  - [Conditional imports (module-level `if` / `try`)](#conditional-imports-module-level-if--try)
  - [Conditional global declarations](#conditional-global-declarations)
  - [Registered MAINs: Step 7.2](#registered-mains-step-72)
  - [MAINs added after clock assignment: `_add_late_mains`](#mains-added-after-clock-assignment-_add_late_mains)
  - [Elaboration ordering — sub-files first](#elaboration-ordering--sub-files-first)
  - [Wire access in hardware function bodies](#wire-access-in-hardware-function-bodies)
  - [Function name mangling](#function-name-mangling)
  - [Cross-file function calls](#cross-file-function-calls)
  - [Module-level constants from imported files](#module-level-constants-from-imported-files)
  - [Struct types — no mangling](#struct-types--no-mangling)
  - [Proto-simulation limitation](#proto-simulation-limitation)
  - [Constraints specific to multi-file imports](#constraints-specific-to-multi-file-imports)
  - [Implementation mapping](#implementation-mapping-2)
- [Compound Initializer Syntax](#compound-initializer-syntax)
  - [Compound Init from Python Function Call](#compound-init-from-python-function-call)
  - [Float Type and `as_const`](#float-type-and-as_const)
- [Casting](#casting)
  - [Two hooks, and why de-classification is enough](#two-hooks-and-why-de-classification-is-enough)
  - [Call arguments convert at the call boundary](#call-arguments-convert-at-the-call-boundary)
  - [`_elab_cast_call(expr, dst_t)`](#_elab_cast_callexpr-dst_t)
  - [Struct discovery: a cast target reached only through cast syntax](#struct-discovery-a-cast-target-reached-only-through-cast-syntax)
  - [Interface-half bans: three exemptions](#interface-half-bans-three-exemptions)
- [Ternary (IfExp) Assignment](#ternary-ifexp-assignment)
- [Tuple/List-Unpacking Assignment](#tuplelist-unpacking-assignment)
- [Augmented Assignment (`+=`, `-=`, etc.)](#augmented-assignment----etc)
- [Boolean Operators (`and` / `or`)](#boolean-operators-and--or)
- [Bit Manipulation Syntax](#bit-manipulation-syntax)
  - [Single-Bit Select](#single-bit-select)
  - [Bit-Slice Read](#bit-slice-read)
  - [Bit-Slice Assignment](#bit-slice-assignment)
  - [Bit Concatenation — `concat()` and tuple literal](#bit-concatenation--concat-and-tuple-literal)
- [Built-in Bit Manipulation Functions](#built-in-bit-manipulation-functions)
- [Type-to-Bytes Conversion (`byte_length`, `make_type_to_bytes`, `make_type_from_bytes`)](#type-to-bytes-conversion-byte_length-make_type_to_bytes-make_type_from_bytes)
  - [`@enum` leaves](#enum-leaves)
- [Raw VHDL Passthrough (`vhdl(...)`)](#raw-vhdl-passthrough-vhdl)
- [`sim_print` — printf-style Console Output](#sim_print--printf-style-console-output)
  - [Syntax: ordinary Python interpolation, not C's `printf(fmt, *args)`](#syntax-ordinary-python-interpolation-not-cs-printffmt-args)
  - [Recognition and dispatch](#recognition-and-dispatch)
  - [`_elab_sim_print_stmt(stmt)` — f-string → internal `%`-format translation](#_elab_sim_print_stmtstmt--f-string--internal--format-translation)
  - [Entity naming: why source coordinates alone aren't enough](#entity-naming-why-source-coordinates-alone-arent-enough)
  - [Why a bare `char_t` scalar / `uint8_t[N]` array still need an explicit wrapper](#why-a-bare-char_t-scalar--uint8_tn-array-still-need-an-explicit-wrapper)
  - [`%s` uses the argument's real array size (both frontends)](#s-uses-the-arguments-real-array-size-both-frontends)
  - [Frontend-agnostic format-string plumbing (`Logic.printf_format_string`)](#frontend-agnostic-format-string-plumbing-logicprintf_format_string)
  - [`_add_submodule_instance`'s optional output wire](#_add_submodule_instances-optional-output-wire)
  - [`%f` is not yet supported](#f-is-not-yet-supported)
  - [VHDL console output is clocked, not value-change-triggered](#vhdl-console-output-is-clocked-not-value-change-triggered)
- [`sim_print(..., debug=True)` — tagged prints for `pypeline_sim_debug.py`](#sim_print-debugtrue--tagged-prints-for-pypeline_sim_debugpy)
- [`sim_assert` / `sim_finish` — simulation control builtins](#sim_assert--sim_finish--simulation-control-builtins)
  - [Shared printf-family naming: `IS_SIM_CTRL_FUNC_NAME`](#shared-printf-family-naming-is_sim_ctrl_func_name)
  - [Elaboration: `_elab_sim_assert_stmt` / `_elab_sim_finish_stmt`](#elaboration-_elab_sim_assert_stmt--_elab_sim_finish_stmt)
  - [VHDL codegen: `GET_SIM_ASSERT_MODULE_TEXT` / `GET_SIM_FINISH_MODULE_TEXT`](#vhdl-codegen-get_sim_assert_module_text--get_sim_finish_module_text)
  - [Native simulation: `SimFinish` and the CLI run loop](#native-simulation-simfinish-and-the-cli-run-loop)
- [Custom Operator Registration](#custom-operator-registration)
  - [Three registration functions](#three-registration-functions)
  - [Binary operator lookup in `_elab_binop`](#binary-operator-lookup-in-_elab_binop)
  - [Unary operator lookup in `_elab_unary`](#unary-operator-lookup-in-_elab_unary)
  - [Comparison operator lookup in `_elab_compare`](#comparison-operator-lookup-in-_elab_compare)
  - [Scoped operator registrations](#scoped-operator-registrations)
- [Pypeline Pragmas (`PART` / `MAIN_MHZ`)](#pypeline-pragmas-part--main_mhz)
  - [`PART(...)` — FPGA Target Device](#part--fpga-target-device)
  - [`@MAIN` clocks](#main-clocks)
  - [Context-aware elaboration](#context-aware-elaboration)
  - [Clock domains](#clock-domains)
  - [Clock bindings, markers and clock names](#clock-bindings-markers-and-clock-names)
  - [Clock assignment (`_assign_clocks`)](#clock-assignment-_assign_clocks)
  - [The crossing check (`_check_clock_crossings`)](#the-crossing-check-_check_clock_crossings)
  - [The crossing report](#the-crossing-report)
  - [Resets (`_assign_resets`)](#resets-_assign_resets)
- [`AUTO_PIPELINE(func, latency, start_latency, max_latency)` — Forced Submodule Pipelining](#auto_pipelinefunc-latency-start_latency-max_latency--forced-submodule-pipelining)
  - [Syntax — a callable tag object, not a wrapper around a call expression](#syntax--a-callable-tag-object-not-a-wrapper-around-a-call-expression)
  - [Validation](#validation)
  - [Elaboration (`FuncElaborator._elab_call`)](#elaboration-funcelaborator_elab_call)
- [`AUTO_COMB_AREA_OPT(func)` — Combinational Area Optimization](#auto_comb_area_optfunc--combinational-area-optimization)
- [`AUTO_FSM(func)` — Resource-Shared State Machines](#auto_fsmfunc--resource-shared-state-machines)
  - [Elaboration (`FuncElaborator._elab_call`)](#elaboration-funcelaborator_elab_call-1)
  - [Side tables for code generation](#side-tables-for-code-generation)
  - [Determinism requirements](#determinism-requirements)
  - [Repeated `PARSE_FILE` support (the pin-and-confirm loop's foundation)](#repeated-parse_file-support-the-pin-and-confirm-loops-foundation)
  - [AUTO objects at several clock goals: `PARSE_FILE` parses until the goal tables settle](#auto-objects-at-several-clock-goals-parse_file-parses-until-the-goal-tables-settle)
  - [Design parameters (`param()`, `-D`)](#design-parameters-param--d)
  - [Test coverage](#test-coverage)
- [`MULTI_CYCLE[ncycles]` / `Reg[T, tag]` — Multi-Cycle Path Constraint](#multi_cyclencycles--regt-tag--multi-cycle-path-constraint)
  - [Syntax — tag the `Reg[T]` declarations, not a call](#syntax--tag-the-regt-declarations-not-a-call)
  - [Elaboration (`FuncElaborator._elab_ann_assign` / `_tag_multi_cycle_reg`)](#elaboration-funcelaborator_elab_ann_assign--_tag_multi_cycle_reg)
  - [Test coverage](#test-coverage-1)
- [Fixed User Pipelines](#fixed-user-pipelines)
- [`@wires` — Just-Wires Synthesis Hint](#wires--just-wires-synthesis-hint)
  - [Syntax — `@wires` decorator, implies `@hw_func`](#syntax--wires-decorator-implies-hw_func)
  - [Elaboration — two name-finalization hook points](#elaboration--two-name-finalization-hook-points)
  - [Validation — `_validate_wires_funcs`](#validation--_validate_wires_funcs)
  - [Test coverage](#test-coverage-2)
- [`@sim_output` / `@sim_input` Calls — Elaborator Skip](#sim_output--sim_input-calls--elaborator-skip)
- [`@initial` / `@final` Simulation Hooks](#initial--final-simulation-hooks)
- [Predicting C/VHDL Output Names](#predicting-cvhdl-output-names)
  - [Generated VHDL names](#generated-vhdl-names)
  - [Source Location String](#source-location-string)
  - [Struct Type Names](#struct-type-names)
  - [Hardware Function Names](#hardware-function-names)
  - [Submodule Instance Names](#submodule-instance-names)
  - [Port Wire Names](#port-wire-names)
  - [Alias Wire Names](#alias-wire-names)
  - [Built-in Primitive Function Names](#built-in-primitive-function-names)
  - [VHDL Identifier Safety — Name Sanitization](#vhdl-identifier-safety--name-sanitization)
  - [Summary Table](#summary-table)
- [End-to-End Flow Summary](#end-to-end-flow-summary)
- [Tests](#tests)

---

## Overview

`PY_TO_LOGIC.py` is the Python frontend for the PypelineC hardware compiler. It translates
Python design files into PypelineC's internal `Logic()` graph representation, which the
backend then lowers to VHDL. Operation calls produced from a flat expression remain
explicit `Logic` instances with driver/consumer wiring, so auto-pipelining does not require
the source author to manufacture one helper function per intended stage. See
[`SWEEP_DESIGN.md`](SWEEP_DESIGN.md) for placement,
[`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md) for pipeline lowering and
[`VHDL_DESIGN.md`](VHDL_DESIGN.md) for final entities.

The central idea is to **use Python itself as the elaboration language**. A design file is
executed as a live Python module before any AST analysis begins. This means Python's full
runtime — arithmetic, conditionals, list comprehensions, class instantiation, closures — is
available at elaboration time. Only the hardware-typed function bodies need AST elaboration;
everything else is plain Python that runs normally.

---

## Execution Model: Two Layers

```
Design file (.py)
      │
      ▼  Layer 1 – Python runtime (importlib.exec_module)
      │  Runs factories, constants, @struct/@MAIN decorators, module-level code
      │
      ▼  Layer 2 – AST elaboration (FuncElaborator)
         Translates hardware-typed function bodies into Logic() graphs
```

**Layer 1** (`PARSE_FILE`):
- Executes the design file as a Python module
- Discovers `@MAIN` entry points via `pypeline.HARDWARE_MAINS()` (`pypeline._main_registry`
  without the simulation-only MAINs): `@MAIN` defs and MAINs made in code
- Discovers struct types via `_discover_structs_from_module`
- Discovers enum types via `_discover_enums_from_module` (registers them in `parser_state.enum_info_dict`)
- Captures all module-level names (constants `N`, `M`, helper functions, closures) into
  `module_globals` for use during elaboration

**Layer 2** (`FuncElaborator.elaborate`):
- Parses the source again with `ast.parse`
- Collects top-level `def` statements that have type annotations (`_is_hardware_func`)
- Two-pass: first registers stubs in `FuncLogicLookupTable` (forward references),
  then elaborates each function body in source order; a call to a function whose turn
  has not come yet elaborates that function first
  ([Elaboration ordering](#elaboration-ordering--sub-files-first))

---

## `ParserState` and the `Logic()` Object

The elaborator fills a `ParserState` with one `Logic()` per hardware function: a directed
graph of wires and submodule instances. Both are shared with the C front end and defined in
`LOGIC.py`; their fields are described in
[LOGIC_DESIGN.md](LOGIC_DESIGN.md#2-the-logic-object). `LogicInstLookupTable` is populated
by `_build_inst_lookup` after all functions are elaborated.

### C Type Strings

All types are plain strings matching PipelineC's C-level naming:

| Python annotation | C type string |
|---|---|
| `uint32_t` | `"uint32_t"` |
| `uint32_t[4]` | `"uint32_t[4]"` |
| `uint32_t[4][2]` | `"uint32_t[4][2]"` |
| `point_t` | `"point_t"` |
| `point_t[3]` | `"point_t[3]"` |

Helper functions navigate these strings:

```python
_is_array("uint32_t[4]")         # True
_array_elem_type("uint32_t[4]")  # "uint32_t"   (strips outermost dimension)
_array_first_dim("uint32_t[4]")  # 4
_is_struct("point_t", ps)        # True if point_t in struct_to_field_type_dict
_is_scalar("uint32_t", ps)       # True (not array, not struct)
```

`"char"` / `"char[N]"` follow this exact same convention (`char_t[16]` → `"char[16]"`)
and need no elaborator-side special-casing beyond it — the shared backend
(`LOGIC.py`/`VHDL.py`) already understands `char`/`char[N]` natively. See
[Char Array Support](#char-array-support) below.

### Struct method calls

`@struct` registers methods separately from the field layout, keyed by the
receiver's canonical C type name. `_elab_call` resolves `value.method(args)` to
that callable, infers the first `self` port from the registered owner type, and
elaborates a normal hardware function instance. Methods with receiver writes
return the updated receiver internally. A method with a declared return type
uses a cached private result struct containing both the visible value and the
updated receiver. The caller writes the receiver field path back and exposes
only the visible value. A method with no visible return returns its updated
receiver directly. `_prescan_written_globals` also treats a modifying method's
receiver path as written, so a method update of a `Wire` participates in the
existing access ownership checks.

`_elab_call` handles a class-qualified call of a method that keeps its receiver
(`point_t.total(p)`) directly: `_class_qualified_method` finds the method by the
callee's value, so an alias or list entry is found too, and `_has_method_call`
gates it like any method call. `_split_class_receiver` takes the first argument,
or `self=`, as the receiver. `_elab_class_receiver` elaborates it in Python's
evaluation order and checks the resulting C type against the method's struct. A
constant is bound by value, except when evaluating it would run an annotated
hardware function, which is elaborated instead. A modifying method called that
way raises `ElaborationError`, as native simulation raises `TypeError`.
`_reject_wrapped_method` raises it for a method inside a `functools.partial`,
`AUTO_PIPELINE`, `AUTO_FSM`, `AUTO_COMB_AREA_OPT` or `AUTO_COMB_DELAY_OPT`,
nested or not, and for a bound method called under a name other than its own.

`_writable_method_receiver` binds each dynamic index once so the receiver read
and write address the same element. Replacing `self` with a constructor such as
`self = point_t(x=self.y, y=self.x)` evaluates the entire constructor before
writing any field. To preserve evaluation order, `_elab_if_expr` routes branches
with method calls through `_elab_if` for the usual branch merges and clock enables.
This also handles [short-circuit evaluation](#boolean-operators-and--or).

`install_handshake_methods` provides the predicates: `@struct` installs them on
every struct with `data` and `valid` fields (what `_hs_classify_type` calls a
stream), `@interface` on its halves and wire, and `Fifo[T]` on its ends. They
lower to the same valid/ready bit expressions as the public `hs_*` helpers,
which accept raw 1-bit pairs only. A call of a name the receiver's struct class
does not have raises an `ElaborationError` naming the struct and the method
(native simulation raises `AttributeError`). `_reject_missing_method` raises one for
the other calls `owner.name(...)` that find no hardware function: a missing method
called through the class (`point_t.totl(p)`), a field, or a name on an integer or a
plain Python object. `_writable_method_receiver`
rejects a modifying method on a module constant as on a temporary. Float and fixed-point
`.to_bits()` calls use ordinary typed methods. For `.to_uint()`, `uint_conversion_type`
validates the destination and the receiver type caches a converter per width.
Neither feature changes packed struct fields or enum representation.

### Bit-Accurate Constant Inference

When a plain Python integer literal appears in hardware context (e.g. `my_points[1].x = 1`),
`_infer_const_ctype` automatically squeezes it into the minimum-width PipelineC integer type:

```python
_infer_const_ctype(0)    # "uint1_t"   (bool / 0–1)
_infer_const_ctype(1)    # "uint1_t"
_infer_const_ctype(5)    # "uint3_t"   (3 bits covers 0–7)
_infer_const_ctype(255)  # "uint8_t"
_infer_const_ctype(-1)   # "int1_t"
_infer_const_ctype(-2)   # "int2_t"
```

The rule: non-negative values use `val.bit_length()` bits unsigned; negative values use
`(-val - 1).bit_length() + 1` bits signed. A constant wire `CONST_1_myfile_py_l5_c12`
of type `"uint1_t"` is added to the Logic() graph and connected to the appropriate port.
This ensures the VHDL backend always sees correctly-sized constants with no implicit
sign-extension or truncation surprises.

---

## `FuncElaborator` — per-Function Elaboration State

```python
self.func_def       # ast.FunctionDef being elaborated
self.parser_state   # shared ParserState
self.src_file       # source file path (used for unique naming)
self.module_globals # live Python namespace from exec_module
self.logic          # the Logic() being built
self.env            # env_key_str -> (wire_name, c_type_str)
self.const_env      # name -> Python value (loop counters, elaboration constants)
```

`env` maps **string keys** (e.g. `"points[0].dim[1]"`) to the current wire for that path.
`const_env` holds plain Python values used only at elaboration time — loop variables, index
counters, etc. — that never become hardware wires.

### `env` vs `const_env` Routing

Every assignment in a hardware function body goes through `_elab_assign`, which applies
this decision tree:

```
target is a simple Name AND not already in env?
    │
    ├─ _try_eval_const(RHS) succeeds (pure Python value)
    │       └─ const_env[name] = value        ← elaboration-time only
    │
    └─ _try_eval_const(RHS) fails (references a hardware wire)
            └─ emit hardware: create wire, connect, update env
```

The `env` check comes first at every step, and stays first inside `_try_eval_const` itself
(see [Hardware Locals Shadow Python Names](#hardware-locals-shadow-python-names)) — note a
name can be in **both**, since nothing removes a `const_env` entry when that name later
becomes hardware.

This is why `b = 0` and `i = i + 1` inside a loop body update `const_env` rather than
creating hardware wires: `0` and `i + 1` (where `i` is already in `const_env`) both
evaluate successfully as plain Python. The moment the RHS touches a wire — reading a
hardware-typed input or a previously elaborated expression — the `eval()` inside
`_try_eval_const` raises a `NameError`, the const path fails, and hardware synthesis
proceeds instead.

`_elab_if` snapshots `env` around a runtime `if`'s arms, but not `const_env`: each arm's
constant bindings land in it in turn, so a name the arms assign different constants
holds the else arm's after the `if`, while native simulation runs the arm taken
([#411](issues_inventory.md#issue-411)). A name bound to a constant before the `if` is
not in the `env` snapshot, so a runtime value an arm assigns it is dropped with the arm's
`env`, and later reads find the constant. For a module, which hardware can't pick at run
time, the const path raises instead
([wire access](#wire-access-in-hardware-function-bodies)).

### `_try_eval_const` — the Elaboration/Hardware Boundary

```python
def _try_eval_const(self, node, allow_hw_shadow=False):
    if not allow_hw_shadow and self._refs_hw_local(node):
        return None            # a hardware local shadows the Python name
    expr = ast.Expression(body=node)
    ast.fix_missing_locations(expr)
    return eval(compile(expr, "<const_eval>", "eval"), self._make_eval_ns())
```

It compiles the AST node into a Python code object and runs it through Python's native
`eval()` against `{**module_globals, **const_env}`. This namespace contains only plain
Python values — integers, strings, ranges, type objects, helper functions — never hardware
wire names. If the expression references anything that only exists as a string in `self.env`
(e.g. a hardware input), `eval()` raises `NameError` and `_try_eval_const` returns `None`.

This clean boundary means: if Python can compute it, it stays Python; if it requires knowing
a hardware signal value at runtime, it becomes hardware.

**`_elab_binop` constant short-circuit:** `_elab_binop` calls `_try_eval_const` on the
entire BinOp expression before elaborating any operand. If the result is an `int` or `bool`
(e.g. `n_bits - 1 - i` where `n_bits` is a closure variable and `i` is a for-loop counter
— both in `_make_eval_ns()`), `_elab_python_value` is called directly and a CONST wire is
emitted. This prevents spurious `BIN_OP_minus` submodule instances from appearing in the
Logic() graph for expressions that are entirely compile-time constants, even when the LHS
variable being assigned to is already a hardware wire in `self.env`.

`_elab_expr` routes literal integers and booleans through the same `_elab_python_value`
path as evaluated constants. Both paths encode a Boolean operand as `0` or `1` in the
constant wire name so the VHDL writer can parse it as a number.

**Value-context subscript/attribute reads:** bare-name reads (`_elab_name`) resolve a
name that isn't a declared hardware variable by checking `const_env`, then
`module_globals` (an `int`/`bool` value is emitted as a CONST wire via
`_elab_python_value`; anything else is an `ElaborationError`). `_elab_ref_read` — the
counterpart for subscript/attribute reads (`CQ[j]`, `obj.attr`) — mirrors this: if the
base name isn't in `self.env` (and isn't a global wire), it falls back to
`_try_eval_const` on the *whole* expression before giving up, so a plain Python
container (a module-level or closure list/dict, e.g. `CQ = [3, -5, 7, 2]`) indexed with
an elaboration-time-constant key can be read as a value, not just used as an index
expression (`arr[IDX[j]]`, handled separately by `_parse_ref_toks`'s own
`_try_eval_const` call on the subscript slice). If the fallback also fails — the name
is genuinely undefined anywhere — `_elab_ref_read` raises a clean `ElaborationError`
naming the base, rather than an unguarded `self.env[base_var]` `KeyError`.

### Hardware Locals Shadow Python Names

`_make_eval_ns()` holds module globals and `const_env`, never `self.env`. So a name that
*is* a hardware local still resolves — to whatever unrelated module-global or
factory-closure value happens to share its name. That is the opposite of Python's own
scoping, of `_elab_name`'s env-first lookup, and of native sim, which just runs the body as
Python. `_refs_hw_local(node)` restores the correct order for every caller at once: if any
name read by the expression is a declared hardware local, the expression is simply not a
Python constant.

Global wire names are the one exception: inside their declaring module they cannot be
shadowed at all. A local binding of such a name is an error (see "Which names mean a
wire" under Global Wires).

The failure modes it prevents are worth knowing, because only the first one is loud:

| Source | Without the guard |
| --- | --- |
| `o: wrap_t = ...; return o.p0.a`, module global `o` whose `.p0.a` is a NamedTuple | `_elab_return`'s compound branch is taken on the global's value → `KeyError: 'uint8_t'` in `_ref_toks_to_ctype` |
| same, but the global's `.p0.a` is a `str` | emitted as a string-literal CONST wire |
| `arr[IDX]` with a hardware `IDX` and a module global `IDX = 2` | **silently** folds to a fixed index — `arr[2]` for every input |
| `b = 0; b = x; b + 1` | **silently** folds to `1` — nothing ever removes `b`'s `const_env` entry when the name becomes hardware |

Two exemptions, both of which mirror what Python itself does with the expression:

- **Names bound inside the expression** — `names_bound_inside` collects comprehension
  targets and lambda args, so `[i * 3 for i in range(4)]` still folds when a hardware local
  `i` exists. That `i` is the comprehension's own.
- **`allow_hw_shadow=True`** — passed by `_elab_ann_assign` for `stmt.annotation`. Python
  never evaluates a local variable's annotation, so a hardware local can't be what
  `Reg[T]` or `uint8_t[N]` means there.

Two sibling paths that read `const_env`/module globals *without* going through
`_try_eval_const` enforce the same rule directly, by checking `self.env` first:
`_try_resolve_int_constant`'s bare-`ast.Name` fast path (used for bit-slice bounds, shift
amounts and array indices) and `_elab_aug_assign`'s const_env branch (so `b += 1` updates
the hardware `b`, not a stale `const_env` value).

Regression coverage: `src/tests/pypeline_tests/inst/local_shadows_global_const_test.py`.

### Annotation Evaluation

Function signature annotations are evaluated against `{**module_globals, **const_env}`:

```python
def concat(bits_lo: uint1_t[LO_SIZE], bits_hi: uint1_t[HI_SIZE]) -> uint1_t[OUT_SIZE]:
```

`LO_SIZE`, `HI_SIZE`, `OUT_SIZE` are resolved from `module_globals` or closure variables
at elaboration time, producing concrete C type strings like `"uint1_t[3]"`.

### Return Type and Void Functions

A function with no `->` return annotation is **void**. `_setup_outputs` checks the return
annotation via `_annotation_to_ctype`; if the result is `None` (void), **no** `return_output`
wire is added to `logic.outputs` or `logic.wires`. A void function's `Logic()` has an empty
`outputs` list.

`_elab_return` enforces three rules:

1. **Void function with any `return` statement** — `ElaborationError`. Void functions must
   have no `return` statement at all.
2. **Non-void function with bare `return` (no value)** — `ElaborationError`.
3. **Multiple `return` statements** — `ElaborationError`. Hardware functions must have
   exactly one `return` statement; a second one would attempt to drive `return_output`
   twice, which is detected by checking `RETURN_WIRE_NAME in logic.wire_driven_by`.

---

## Basic Function Calls — Submodule Instances

A call `foo(a, b)` in a hardware function body creates a submodule instance:

```
inst_name    = "foo[myfile_py_l10_c4]"          ← unique per call site (file+line+col)
output_wire  = inst_name + "____return_output"
port_wire_a  = inst_name + "____a"
```

All instance wires are recorded in `logic.wire_to_c_type` and connected via
`logic.wire_driven_by`. The callee's `Logic()` is looked up in `FuncLogicLookupTable`
to determine port names and the return type.

**Binary ops, unary ops, MUX** are all represented as submodule instances with
auto-generated built-in function names:

```
BIN_OP_LOGIC_NAME_PREFIX_plus_uint32_t
UNARY_OP_LOGIC_NAME_PREFIX_not_uint1_t
MUX_uint32_t
MUX_point2d_t          ← compound-type MUX is valid
```

### Callee Expression Shapes

`_elab_call` resolves the callee (`expr.func`) in priority order: an AUTO_PIPELINE/AUTO_FSM
tag object (detected by value, via `_try_eval_const(expr.func)` — the callee needn't be a
literal direct-call expression for these), a cast (`dst_t(x)`), a statically
resolved callable attribute (`ops.add(x, y)`, including nested factory bundles),
a module-qualified `ast.Attribute` (`module.func(x)`), then a bare `ast.Name` (`func(x)`, the common case,
resolved against `FuncLogicLookupTable` / `module_globals` when the name is absent from
`const_env`). An elaboration-time binding such as a loop variable shadows a module
function of the same name. Bare loop bindings and other shapes, an indexed or otherwise
computed expression such as `LEAF_FNS[j](x)` selecting one closure from a closure-planned
list inside an unrolled loop, reach the final branch. If the same
`_try_eval_const(expr.func)` probe already computed for the tag checks above resolved to a
live callable, it is elaborated exactly like a bare-name call (`_elaborate_live_func`,
labeled with the resolved callable's own `__name__` since the call-site expression has no
useful name of its own). A non-callable bare loop binding raises an `ElaborationError`
naming the variable and its Python type; a conditional or `and`/`or` callee raises
`ElaborationError("Unsupported call form: ...")`, and any other non-callable expression
raises `NotImplementedError("Unsupported call form: ...")`, naming the AST shape. This is what
lets a per-iteration closure list
built at elaboration time (`ADDERS = [make_adder(1), make_adder(2), ...]`, each call site
indexed by an unrolled loop's ordinal) be called directly, without funneling every op
through one shared bare-named entity the way `include/pypeline/operators/soft_cmp.py`'s
chunk-compare leaves still deliberately do (a QoR choice — one shared, width-normalized
entity beats N per-op ones — not a compiler limitation).

Callable attributes use that same live-callable elaboration path and retain the
function's own identity and instance label. Existing module-qualified calls keep
their module-alias lookup. `_try_eval_const` refuses an attribute expression
rooted in a hardware local, so a local named `ops` cannot silently resolve to an
unrelated Python-global operation bundle.

### Bare (Void) Call Statements

`_elab_stmt`'s `ast.Expr(ast.Call(...))` branch recognizes a fixed whitelist of special
markers (`INTRF_ASSIGN` via `_elab_INTRF_ASSIGN`, `_is_sim_output` including `sim_wave`/`hs_wave`,
`_is_sim_input`, `_is_sim_print`, `_is_sim_assert`, `_is_sim_finish`, and bare-name `vhdl`)
and, for everything else, falls through to `self._elab_call(stmt.value)`, discarding the result:

```python
else:
    self._elab_call(stmt.value)
```

```python
foo()          # bare statement, result discarded -- elaborates foo via _elab_call
x = foo()      # assignment form -- also via _elab_call
```

This covers both a genuinely `void` callee (no `->` annotation) *and* a non-void function
called purely for its side effects — ordinary, legal Python either way. `_elab_call` itself
handles a void callee's return type correctly:

```python
ret_typ = callee_def.wire_to_c_type.get(LOGIC.RETURN_WIRE_NAME)
port_return = _port_wire(inst, LOGIC.RETURN_WIRE_NAME) if ret_typ is not None else None
```

`callee_def.wire_to_c_type` never gains a `RETURN_WIRE_NAME` entry for a void callee
(`_setup_outputs` only adds one when a function has a `->` annotation), so `ret_typ` is
`None` for a void call — `.get()` rather than a bare subscript avoids a `KeyError` on that
case. `_add_submodule_instance(..., port_return, ret_typ, ...)` already tolerates
`output_wire=None`/`output_type=None` (needed for `sim_print`'s own printf submodule
instance — see "`sim_print` — printf-style Console Output" above), so a void callee here
simply skips registering a `return_output` wire.

If the callee can't be resolved at all, `_elab_call` still raises `NotImplementedError`
("Call to unknown function ..."), so invalid code is still rejected — only an
otherwise-resolvable bare call is accepted. (An earlier version of this branch recognized
only the fixed marker whitelist and unconditionally raised `NotImplementedError` for
anything else, rejecting a bare call to an ordinary Pypeline hardware function even though
the assignment form `x = foo()` always worked; found via, but not specific to, `sim_print`:
`sim_print_test.py`'s `main_a_b` calls two plain helper functions, each containing a
`sim_print(...)` call, as bare statements from inside an `if` branch.)

---

## Reference Tokens — the Core Addressing System

A *reference token tuple* (ref_toks) is the canonical way to describe a path into a
compound variable:

```python
("points", 0, "dim", 1)    # points[0].dim[1]  — all concrete
("points", i_ast, "dim")   # points[i].dim      — i is an ast.AST node (variable index)
```

Tokens are:
- `int` — concrete array index
- `str` — struct field name
- `ast.AST` node — variable (hardware) index; acts as a wildcard in coverage matching

```python
_is_var_tok(tok)               # True for ast.AST nodes
_has_variable_index(ref_toks)  # True if any token is an ast.AST
_ref_toks_to_env_key(ref_toks) # ("points",0,"dim",1) -> "points[0].dim[1]"
_ref_toks_to_ctype(ref_toks, base_type, ps)  # C type at the path end
```

`_parse_ref_toks(ast_node)` converts an AST expression to ref_toks: constant subscripts
and `const_env` values become concrete array-index (`int`) or struct-field (`str`)
tokens. A variable array subscript becomes the raw
AST sub-expression node, preserving variable indices for later wildcard matching.

---

## Alias Tracking — Assignments Over Time

Every write to a variable creates a new **alias wire** rather than mutating the existing
wire. This models the sequential nature of assignments within combinational hardware:

```python
# points[0].dim[1] = test_u32
alias = "points_0_dim_1_myfile_py_l15_c4"
logic.wire_aliases_over_time["points"].append(alias)   # oldest first
logic.alias_to_driven_ref_toks[alias] = ("points", 0, "dim", 1)
logic.alias_to_orig_var_name[alias]   = "points"
self.env["points[0].dim[1]"]          = (alias, "uint32_t")
```

`wire_aliases_over_time[base_var]` is an **ordered list, oldest alias first, newest last**,
representing the assignment history of that variable within the function. This temporal
ordering is critical: it is the single source of truth for reconstructing partial writes
when reading the variable back.

### Reassigning a Different Width — One VHDL Type Per Signal, Not a Type-Changing Variable

A Python local can be assigned values of *different* widths across its lifetime —
different branches of an `if`, different iterations of an unrolled loop, or simply a
narrower value into an already-wider-declared name:

```python
x: uint2_t = 0
if sel == 1:
    x = narrow      # narrow : uint1_t
else:
    x = wide         # wide : uint2_t
```

This does **not** mean the rendered VHDL variable for `x` has more than one type — VHDL
signals/variables are always monomorphic, exactly one subtype, for their entire scope.
What actually happens: `_write_ref` (`PY_TO_LOGIC.py:5799`) never mutates an existing wire
in place. Every write — including this one — allocates a **fresh alias wire**, named from
the write's own source location (e.g. `x_myfile_py_l15_c12_...`), and declares that alias
at the **target's own declared type** (`lhs_type = _ref_toks_to_ctype(ref_toks, base_type,
...)`), not the RHS's type:

```python
alias = _alias(f"{prefix}x", self.src_file, node)   # one alias per write SITE
_add_wire(self.logic, alias, lhs_type)               # declared at x's type, uint2_t here
_connect(self.logic, rhs_wire, alias)                 # rhs_wire (uint1_t) -> alias (uint2_t)
```

`_connect` (`PY_TO_LOGIC.py:1372`) is pure graph bookkeeping — `wire_driven_by`/
`wire_drives` dict entries, nothing else. **No type-compatibility check or width
reconciliation happens at elaboration time at all.** That happens exactly once, uniformly,
for *every* driver→driven pair in the finished wire graph (a plain assignment, a mux
input, a submodule port, a return wire — no special-casing between them), during the
separate VHDL-rendering pass: `VHDL.TYPE_RESOLVE_ASSIGNMENT_RHS(RHS, logic, driving_wire,
driven_wire, parser_state)` (`VHDL.py:6962`, called from the generic per-connection text
emitter at `VHDL.py:6862`) compares `logic.wire_to_c_type[driving_wire]` against
`logic.wire_to_c_type[driven_wire]` and, if they differ, wraps `RHS` in the VHDL
conversion the pair needs before emitting `driven_wire := <wrapped RHS>;`.

If the two branches above alias to different wires (`x_..._l15_c12` at uint2_t,
`x_..._l17_c9` — a bare `x = wide`, no width change, so no new resize needed either) the
post-`if` MUX (see "`if` Statements" below) reconciles them into the value `x` carries
after the branch — itself just another `_connect` pair, resolved by the same generic pass.
The declared-but-superseded `x: uint2_t = 0` from the initial declaration is simply never
read again if every path reassigns it; nothing forces it to be "the" wire for `x`.

**This coercion is narrower than it looks, and is int/uint-shaped specifically** —
verified by reading every branch of `TYPE_RESOLVE_ASSIGNMENT_RHS` (`VHDL.py:6962-7095`):

- **Same-signedness int/uint, any width** (`VHDL.py:6992-7010`): a plain VHDL
  `resize(RHS, left_width)`, in *either* direction. This is safe and exact because
  `numeric_std.resize` on an `unsigned` zero-pads on widen and takes the low N bits on
  narrow — precisely C's (and this codebase's native-sim `_sim_cast`'s) truncation
  semantics, no separate narrowing code path needed.
- **Signed narrowing** (`VHDL.py:6998-7008`) gets extra care: `numeric_std.resize` on a
  `signed` value is sign-preserving (copies the sign bit into the new MSB, keeps the low
  N−1 bits), which is *not* what C's truncation does. The generated conversion routes
  through `unsigned` first (`signed(std_logic_vector(resize(unsigned(std_logic_vector(
  RHS)), N)))`) so the truncation is a plain bit-select regardless of sign.
- **Mixed int/uint signedness** (`VHDL.py:7013-7042`) inserts an explicit sign-bit
  add/drop alongside the resize.
- **Arrays** (`VHDL.py:7059-7095`) get a much narrower, size-only form: element types must
  match exactly (with one hard-coded `char`/`uint8_t` exception) or elaboration prints
  "Unhandled array assignment vhdl type resolve" and hard-exits (`sys.exit(-1)`, not an
  `ElaborationError`) — there is no general element-type coercion the way int/uint widths
  get one.
- **General multi-field structs have no branch here at all.** A struct-to-struct
  assignment across genuinely different struct types is not a case this function handles.

A soft-operator author leaning on "just reassign a narrower/wider value, VHDL will sort it
out" (as `include/pypeline/operators/soft_mult.py`'s carry-save multiplier does throughout
its per-level reduction loop, and as the established `ae: eff_l_t = a` idiom used across
`operators/soft_*.py` already relies on for fresh declarations) should keep this scoped to
plain unsigned integers — it is not a general "any type reconciles automatically"
guarantee.

### `self.env` Staleness — Invalidating Descendant Keys on a Coarser Write

`self.env` is a flat, string-keyed cache (`env_key -> (wire, type)`) of the *last* wire
written at each exact path, used by `_read_ref`'s scalar fast path
(`if env_key in self.env: return self.env[env_key]`, `PY_TO_LOGIC.py:3949-3950`) to skip
the alias-chain search in the common case. Because a write can happen at *any* granularity
— a single leaf (`o.axis.valid = 1`), an intermediate compound field (`o.axis.data = ...`),
or the whole variable (`o.axis = axis_in`) — a coarser write does not automatically make
`self.env`'s existing *finer* keys for the same path disappear; the dict just gains a new
key at the new write's own granularity, leaving the old, now-superseded keys in place.

If a later scalar read then requests one of those stale finer keys directly — most notably
the implicit false-branch of a nested `if` with no `else`, which reads the pre-if value of
whatever it doesn't overwrite — `self.env`'s blind fast path returns the stale wire (e.g. a
compound-init default from *before* the coarser write) instead of correctly resolving
through `_find_covering_wire`, which *would* find the coarser write as the most recent
covering alias. This was a real, silent miscompile: a wireguard-fpga port function with
`o.axis = axis128_null()` (compound-init default, leaf writes) followed in one branch by
`o.axis = axis_in` (whole-aggregate reassignment) and then a nested per-element `if` masking
`o.axis.data.frag.data[i]` — the implicit false branch of that nested `if` read back the
*pre-reassignment* default (0) instead of `axis_in`'s byte, silently corrupting ciphertext
bytes that should have been passed through unchanged.

The fix: `_invalidate_descendant_env(env_key)` is called immediately after every place that
sets an `self.env` entry for a write (not a declaration) — `_write_ref`
(`PY_TO_LOGIC.py:4197-4216`) and the `if`-merge's post-MUX env update
(`PY_TO_LOGIC.py:2665-2669`, see below). It removes any existing `self.env` key that is a
strict descendant of the one just written (i.e. starts with `env_key + "."` or
`env_key + "["`), forcing any later scalar read of that finer path to fall through to
`_find_covering_wire`'s correct, temporally-ordered alias-chain search instead of returning
a cached-but-superseded wire. Compound (non-scalar) reads were never affected by this —
they always enumerate leaves and consult the alias chain directly, never `self.env`.

---

## Finding the Covering Wire

`_find_covering_wire(leaf_ref_toks)` returns the most recent wire that covers a concrete
leaf path. It walks `wire_aliases_over_time[base_var]` in **reverse chronological order**
(newest alias first), using `_var_ref_toks_covers` for both concrete and variable aliases.
The first covering alias wins. If no alias covers the path, `self.env[base_var]` provides
the original input/declaration wire as a fallback.

```python
def _var_ref_toks_covers(var_ref_toks, concrete_ref_toks):
    # ("points", i_ast, "dim", 1) covers ("points", 0, "dim", 1) ✓
    # ("points", i_ast, "dim", 1) covers ("points", 0, "dim", 0) ✗  (1 ≠ 0 at pos 3)
    # ("points",) covers any leaf under points                    ✓
```

This guarantees **strict temporal correctness**: a later full assignment like
`out_state = state` (ref_toks `("out_state",)`) always shadows an earlier partial write
like `out_state.sB = 0` (ref_toks `("out_state", "sB")`), because the full-assignment
alias sits later in `wire_aliases_over_time` and is therefore encountered first in the
reverse walk.

### Temporal Sort of Covering Wires

When a CONST_REF_RD needs multiple covering wires, they must be presented to the VHDL
backend in **oldest-first** order so that base assignments appear before partial overrides.
The algorithm (`_temporal_sort_covering_wires`) achieves this in three steps:

```
1. Walk wire_aliases_over_time[base_var] BACKWARDS (newest alias first)
2. For each alias whose ref_toks appears as a covering-wires key, collect it
   (both identity check `is` and equality check `==` are tried)
3. Any covering entries not matched by any alias are the input wire / base
   fallback — append them last
4. Reverse the collected list → oldest first
```

Example for `return my_points` after writes to `[1].x`, `[1].y`, `[2]`, `[3]`, `[4]`:

```
Backwards walk collects: alias_4, alias_3, alias_2, alias_1y, alias_1x
Remaining (no alias): ("my_points",)  ← original input wire
After reverse:
  ref_toks_0: my_points      (covers [0], [5..9]  — oldest, input wire)
  ref_toks_1: alias_1x       (covers [1].x)
  ref_toks_2: alias_1y       (covers [1].y)
  ref_toks_3: alias_2        (covers [2])
  ref_toks_4: alias_3        (covers [3])
  ref_toks_5: alias_4        (covers [4])
```

The backend applies these in order: `base := ref_toks_0; base(1).x := ref_toks_1; …`

---

## CONST_REF_RD — Reading Compound Types

Reading a compound value (struct, array) when it may have been partially written requires
a `CONST_REF_RD` submodule. This is the mechanism behind `return points`, field reads like
`p = my_struct.field`, and array element reads like `v = arr[2]` when `arr` was partially
updated.

**Process:**

1. Enumerate all scalar leaf ref_toks of the target type (`_get_leaf_ref_toks`)
2. For each leaf, call `_find_covering_wire` → `(wire, covering_ref_toks, type)`
3. Collect unique covering wires and sort temporally (`_temporal_sort_covering_wires`)
4. If a single covering wire already matches the exact target ref_toks: return it directly
   (no submodule needed — the wire is already the right type)
5. Otherwise emit a `CONST_REF_RD_<output_type>_<base_type>_<path>_<hash>` submodule.
   When called from branch coverage (`_read_branch_coverage`), a `branch_tag` (`"true"` or
   `"false"`) is forwarded through `_read_ref` → `_emit_const_ref_rd` and appended to the
   instance tag (`"{func_name}_{branch_tag}"`). This prevents a collision when both branches
   read the same compound variable through the same covering wires and the same AST node.

**`return my_points` example** (after `my_points[1].x=1`, `my_points[2]=p0`, etc.):

```python
CONST_REF_RD(
    ref_toks_0 = my_points_input,   # type: point_xy_t[10]  covers [0],[5..9]
    ref_toks_1 = alias_1x,          # type: uint32_t         covers [1].x
    ref_toks_2 = alias_1y,          # type: uint32_t         covers [1].y
    ref_toks_3 = alias_2,           # type: point_xy_t       covers [2]
    ref_toks_4 = alias_3,           # type: point_xy_t       covers [3]
    ref_toks_5 = alias_4,           # type: point_xy_t       covers [4]
) -> point_xy_t[10]
```

The backend recognises the `CONST_REF_RD_` prefix and generates VHDL that starts from
the base wire and applies each partial override in sequence.

**Variable alias as covering input:** if a covering wire came from a VAR_REF_ASSIGN alias
(which has variable ref_toks like `("points", i_ast, "dim", 1)`), `_var_alias_internal_path`
computes the correct CONST_REF_RD index path into that alias's output type. For example,
alias type `uint32_t[3]` covering `("points", i_ast, "dim", 1)`, used to extract concrete
leaf `("points", 0, "dim", 1)` → internal path `(0,)` → `CONST_REF_RD([0])` from
`uint32_t[3]` → `uint32_t`.

---

## VAR_REF_RD — Variable-Index Reads

Reading with a variable index (`points[i]`, `points[i].dim[j]`) requires a `VAR_REF_RD`
submodule that selects one element from among all possible positions using a binary mux tree.

**Call site** (`_emit_var_ref_rd`):
1. Enumerate all concrete scalar leaves under the variable path (`_get_var_ref_leaves`)
2. Find covering wires for each leaf and sort temporally
3. Elaborate each variable index expression to get a select wire
4. Build or reuse the `VAR_REF_RD_<output>_<base>_<path>_<hash>` Logic() in `FuncLogicLookupTable`
5. Emit a submodule instance call

**Standalone Logic() structure** (`_build_var_ref_rd_logic`):

The Logic() definition is built once and reused for all call sites with the same signature.

*Step 1 — Extract all concrete scalar leaf wires via CONST_REF_RD:*

For `points[i]` with a 3-element array of `point2d_t` (each having 2 `uint32_t` fields),
this extracts 6 scalar wires: `points[0].dim[0]`, `points[0].dim[1]`, `points[1].dim[0]`, …

If any covering input is a variable alias (from a prior VAR_REF_ASSIGN), internal CONST_REF_RD
submodules index into it using `_var_alias_internal_path`.

**Covering-port selection is newest-first, not declaration-order-first.** `covering_wires`
(and therefore the `ref_toks_i` port list) is still declared oldest-first, matching
`_temporal_sort_covering_wires`'s contract above. But when more than one covering port could
supply a given concrete leaf — e.g. a whole-array alias and a later, more specific
single-element alias both cover position 0 — that leaf must be wired from whichever port is
actually the *most recent* writer of it, or a newer, more specific write would be silently
shadowed by an older, broader one. So the per-leaf covering-port search walks
`covering_port_info` in **reverse** (newest port first) and takes the first (= newest) match,
even though the ports themselves stay declared in oldest-first order.

*Step 2 — Trimmed binary mux tree per variable dimension:*

For each variable dimension of size N, a mux tree reduces N leaf wires to 1 output.
The tree uses `_largest_pow2_leq(N)` as the split point rather than padding to the next
power of two:

```
N=3: split at 2 (largest pow2 ≤ 3)         N=100: split at 64
     left subtree:  leaves[0..1]                  left subtree:  leaves[0..63]
     right subtree: leaves[2]                      right subtree: leaves[64..99]
```

This means a 100-element array uses a mux tree of depth log₂(64)=6 on the left plus a
depth-6 tree on the right for 36 elements — **no dummy zero-padding hardware is ever
synthesized**. A naïve power-of-two approach would pad to 128 elements, wasting 28 MUX
levels on unreachable inputs.

Each split uses a single-bit extraction from the select wire:

```
bit_pos = split.bit_length() - 1
bit_func = "uint2_3_3_3"  ← extracts bits [bit_pos:bit_pos] from uint2_t select wire
MUX(bit, right_subtree, left_subtree)   ← bit=1 → index ≥ split → right
```

*Step 3 — Assemble compound output:*

If the output type is compound (e.g. `point2d_t`), the scalar outputs of the final mux tree
are assembled back into the compound type via a CONST_REF_RD assembly submodule. If the
output is scalar, it is connected directly. A struct with only one scalar field
still needs the assembly step to preserve its type.

---

## VAR_REF_ASSIGN — Variable-Index Writes

Writing with a variable index (`points[i].dim[1] = val`) creates a `VAR_REF_ASSIGN`
submodule and a **variable alias** with AST node ref_toks preserved.

**Output type:** `elem_c_type[var_dim_0][var_dim_1]...` where `elem_c_type` is the type
at the end of the ref_toks path. For `points[i].dim[1]` with `i` ranging over 3 elements:
output type = `uint32_t[3]` (one slot per possible value of `i`).

**Wire diagram for `points[i].dim[1] = val` (3-element array):**

```
Covering input
  ref_toks_0: points  (point2d_t[3])
      │
      ├─ CONST_REF_RD → points[0].dim[1]  (uint32_t)  old_elem[0]
      ├─ CONST_REF_RD → points[1].dim[1]  (uint32_t)  old_elem[1]
      └─ CONST_REF_RD → points[2].dim[1]  (uint32_t)  old_elem[2]

Variable index
  var_dim_0: i  (uint2_t)
      │
      ├─ EQ(i, 0) ─────────────────────── cond[0]
      ├─ EQ(i, 1) ─────────────────────── cond[1]
      └─ EQ(i, 2) ─────────────────────── cond[2]

For each slot k ∈ {0, 1, 2}:
  MUX(cond[k], val, old_elem[k]) → updated_elem[k]   (MUX_uint32_t)

CONST_REF_RD assembly:
  (updated_elem[0], updated_elem[1], updated_elem[2]) → uint32_t[3]
      │
      └─ return_output  (uint32_t[3])
```

**Operates at elem level:** the MUX always works on `elem_c_type` (the type at the end of
the ref_toks path), not on decomposed scalars. If `elem_c_type` is a struct or inner array,
the MUX is a `MUX_my_struct_t` — compound-type MUXes are valid and produce correct VHDL.

If earlier writes cover different fields of an element, no single input may hold
the complete old value. In that case `_emit_var_ref_assign` uses `_read_ref` at
each concrete position to assemble the latest fields before the mux. This
includes a modifying method call on an indexed struct.

**Standalone Logic() construction** (`_build_var_ref_assign_logic`):

*Step 1 — CONST_REF_RD extracts old elem-typed values* from the covering inputs for each
concrete position. `_var_alias_internal_path` is used when a covering input is itself a
variable alias. Same newest-first covering-port selection as VAR_REF_RD's Step 1 above: when
a position is covered by more than one port, the most recent write wins, not whichever port
comes first in declaration order.

*Step 2 — EQ comparators + AND tree + MUX per concrete position.* For multi-dimensional
variable indices (e.g. `points[i].dim[j]`), comparators for each dimension are ANDed
together before the MUX select.

*Step 3 — CONST_REF_RD assembly* packs the updated elem wires into the output type. For
`uint32_t[3]`, this emits a single assembly CONST_REF_RD mapping positions 0, 1, 2.

**The assembly pseudo-variable:** the assembly CONST_REF_RD inside a standalone Logic()
references an internal pseudo-wire (e.g. `"var_assign_out"`) as its base type anchor. This
wire is registered in `logic.wire_to_c_type` of the standalone Logic() so the backend can
look up the output type. It is not a real hardware signal — it carries no driver and does
not appear in VHDL signal declarations.

**The alias** records variable ref_toks with AST nodes intact:

```python
logic.wire_aliases_over_time["points"].append(alias)
logic.alias_to_driven_ref_toks[alias] = ("points", i_ast, "dim", 1)  # AST node preserved
logic.wire_to_c_type[alias] = "uint32_t[3]"
```

This lets `_find_covering_wire` discover the alias later via `_var_ref_toks_covers`, and
`_var_alias_internal_path` computes the correct index into the alias's output type when a
subsequent CONST_REF_RD or VAR_REF_RD needs to extract a specific concrete element from it.

**`self.env` invalidation.** Unlike `_write_ref` (concrete-path writes) and `_elab_if`'s
post-MUX env update — both described in the `self.env` Staleness section above — a
VAR_REF_ASSIGN call site cannot set a single `self.env` scalar entry for the position it
wrote, since that position isn't known until runtime. But an *existing* `self.env` leaf entry
under the write's longest concrete prefix (the ref_toks path up to, not including, the first
variable-index token) can still be stale: a later scalar read of one of those exact paths
would otherwise hit `_read_ref`'s fast path and return a wire that predates this write,
never seeing it through the alias chain at all. `_emit_var_ref_assign` calls
`_invalidate_env_for_var_write(ref_toks)` after recording the alias (and `_elab_if` calls the
same helper from its variable-ref_toks branch, where the "write" is the if-mux's own output)
to drop those stale descendants — the same purge `_invalidate_descendant_env` performs for a
concrete write, just rooted at the longest concrete prefix instead of the full (partly
variable) ref_toks, since the exact leaf touched isn't known statically.

### Out-of-Range Dynamic Index: Silent Truncation, Not Rejection

The `var_dim_i` port for a variable dimension of size `dim_size` is declared as
`_select_type_for_dim(dim_size)` — the minimum unsigned type that holds `0..dim_size-1`
(e.g. size 10 → `uint4_t`). The index expression itself is usually wider (e.g. a `uint33_t`
sum). VHDL's implicit `resize()` at the port connection truncates the wide value down to the
port's width modulo 2^N — for a non-power-of-two `dim_size` this means an out-of-range index
can silently alias onto a real slot instead of being rejected (e.g. `dim_size=3` → `uint2_t`,
index 4 wraps to slot 0). Native sim instead raises `IndexError` for the same access, since it
operates on the full Python int. This divergence is real but orthogonal to the VAR_REF_ASSIGN
/ VAR_REF_RD correctness issues described above — callers must keep dynamic indices in range
themselves (as e.g. `make_axis_byte_sink` does, oversizing its buffer so every dynamic access
it performs stays in bounds).

---

## `if` Statements — Hardware MUX Generation

Compile-time constant conditions → branch elimination (no hardware emitted).

Runtime hardware conditions → snapshot/restore + MUX per driven variable:

```
1. Evaluate condition:  cond_wire, cond_type = _elab_expr(stmt.test)
   If cond_type != uint1_t: emit BIN_OP_NEQ(cond_wire, 0) → cond_wire : uint1_t
   (matches Python truthiness: any non-zero value is true, same as and/or convention)
2. Emit clock-enable MUX wires (permanent, see below)
3. Snapshot env and wire_aliases_over_time → env_snap, aliases_snap
4. Push true_ce_wire onto clock_enable_wires
5. Elaborate true branch  → capture env_true, aliases_true
6. Pop clock_enable_wires
7. Restore snapshot
8. Push false_ce_wire onto clock_enable_wires
9. Elaborate false branch → capture env_false, aliases_false  (empty if no else)
10. Pop clock_enable_wires
11. Restore snapshot
12. Collect driven ref_toks from new aliases in both branches
13. Reduce:  _reduce_driven_ref_toks(driven, env_snap, parser_state)
14. For each reduced (ref_toks, mux_type):
      true_wire  = _read_branch_coverage(env_true,  aliases_true,  ...)
      false_wire = _read_branch_coverage(env_false, aliases_false, ...)
      MUX(cond, true_wire, false_wire) → mux_alias
```

**Non-`uint1_t` condition coercion:** the MUX select input must be `uint1_t`. If the
condition expression has a wider type (e.g. `if num:` where `num: uint8_t`), `_elab_if`
emits a `BIN_OP_NEQ(cond_wire, 0)` submodule immediately after elaborating the condition,
producing a `uint1_t` wire before continuing. This mirrors the `!= 0` wrapping that
`_elab_bool_op` applies to `and`/`or` operands. The coercion correctly implements Python
truthiness: `num=2` (bit[0]=0 but `num != 0`) evaluates as true, not as bit[0].

Both branches elaborate **into the same `logic` object** — wires and submodule instances
accumulate permanently. Only `env` and `wire_aliases_over_time` are snapshot/restored, so
the hardware graph is additive across both branches while the alias view remains consistent.

### Names First Assigned Inside an `if`

Step 12 collects only variables that exist in `env_snap`: `_collect_new` skips every
name first assigned inside the `if`, and step 11's restore drops it. Such a name is
therefore local to its arm, as a C block variable is. That holds even when both arms
assign it, with the same annotated type, which Python and native simulation accept.
A later read stops with `Unknown name`, which does not say why. This is a
[#411](issues_inventory.md#issue-411).
A name declared before the `if` (`value: uint8_t`) is muxed normally.

### Clock Enable Propagation Through `if`

Every `Logic()` starts with a `clock_enable_wires` list initialised to `["CLOCK_ENABLE"]`
(the function's top-level CE input). This list acts as a stack: the last element is the
**current CE wire** at any point during elaboration.

When a runtime `if` is encountered, two permanent MUX instances are emitted before any
branch is elaborated:

```
true_ce_wire  = MUX(cond, parent_ce, 0)   # CE passes through only when cond=1
false_ce_wire = MUX(cond, 0, parent_ce)   # CE passes through only when cond=0
```

`parent_ce` is `clock_enable_wires[-1]` at the point the `if` is processed, so nesting
works automatically: an `if` inside another `if` sees the outer branch's gated CE, not
the top-level one.

Each branch is elaborated with its CE wire pushed onto the stack and popped afterwards,
so `clock_enable_wires[-1]` always reflects the correct gating context. The push/pop
affects only the stack — the MUX instances and their output wires are permanent additions
to `self.logic`.

When a submodule call inside a branch needs a CE connection (see **Clock Enable and
Function Calls** below), `clock_enable_wires[-1]` is already the branch-gated wire, so
the correct gated CE is wired to the submodule's `CLOCK_ENABLE` port automatically.

### Reduction (`_reduce_driven_ref_toks`)

Eliminates redundant patterns before emitting MUXes, in two passes:

**Pass 1 — Completeness (bottom-up, iterated):** if all children of a concrete parent path
are present, replace them with the parent and emit one compound MUX:

```
("points",0), ("points",1), ("points",2) for 3-element array
    → ("points",)   with mux_type point2d_t[3]   (one MUX instead of three)
```

Iterated so that `dim[0]` + `dim[1]` → `dim` → `points[i].dim` → `points[i]` can chain.

**Pass 2 — Prefix coverage:** if ref_toks B is a strictly more general prefix of ref_toks A
(shorter, or same length with wildcards where A has concrete), remove A:

```
("points", i_ast) covers ("points", 0, "dim", 1) → remove the latter
```

### Reading Branch Wires

`_read_branch_coverage` temporarily swaps `self.env` / `wire_aliases_over_time` to the
branch snapshot, reads the required wire, then restores the originals. It handles two cases:

**Concrete ref_toks (no variable indices):** calls `_read_ref(ref_toks, mux_type, ast_node,
branch_tag=branch_tag)`. `_read_ref` forwards the tag to `_emit_const_ref_rd`, which appends
it to the instance tag so the true-branch and false-branch CONST_REF_RD instances get
distinct names even when the covering wires are identical (see **CONST_REF_RD** above).

**Variable ref_toks (contains AST nodes):** `_read_branch_coverage` calls
`_assemble_var_ref_coverage` to produce a wire of `mux_type` from the branch's env/aliases:

1. Temporarily swap `self.env` and `wire_aliases_over_time` to the branch snapshot
2. Use `_get_var_ref_elem_positions` to enumerate all concrete elem positions
3. Call `_read_ref` for each position, forwarding `branch_tag` — this naturally finds the
   right covering wire from the branch state (the VAR_REF_ASSIGN alias in the true branch, or
   the original input in the false/pre-if branch). Forwarding `branch_tag` here matters for
   the same reason as the concrete-ref_toks case above: without it, a later loop iteration's
   false branch reading a prior iteration's own variable-indexed if-mux alias can request the
   exact same per-position CONST_REF_RD instance name as that same iteration's true branch
   (variable ref tokens collapse to the literal `"VAR"` in the naming hash regardless of which
   AST node produced them), and the two instances collide with a "Duplicate submodule instance
   name" `ElaborationError` — this was a real crash, the shape documented and worked around in
   `include/pypeline/axi/axis.py`'s `make_axis_byte_sink` (a conditional dynamic-indexed array
   write inside a `for` loop), now fixed.
4. Assemble the elem wires into `mux_type` via a CONST_REF_RD assembly submodule
5. Restore `self.env` and `wire_aliases_over_time`

**The assembly pseudo-variable (`DUMMY_OUT`):** the CONST_REF_RD assembly inside the
caller's Logic() needs a type-anchor wire so the backend can look up the output type during
VHDL generation. A pseudo-wire `"cov_assemble_<mux_type_tag>"` (e.g.
`"cov_assemble_uint32_t_3"`) is registered in `self.logic.wire_to_c_type` with the
`mux_type`. It is added to `wire_to_c_type` only — not to `logic.wires` — so no spurious
VHDL signal is declared.

**The MUX output alias** inherits the driven ref_toks with AST nodes intact, so any
subsequent reads after the if statement correctly discover it via `_find_covering_wire`
wildcard matching.

**`self.env` update after the MUX:** for concrete (non-variable) `ref_toks`, `_elab_if`
also sets `self.env[env_key] = (mux_alias, mux_type)` and immediately calls
`self._invalidate_descendant_env(env_key)` (`PY_TO_LOGIC.py:2665-2669`) — the same
staleness-purge described in **[`self.env` Staleness](#alias-tracking--assignments-over-time)**
above, needed here for the same reason: the reduced `ref_toks` this MUX was built for may be
coarser than pre-existing finer `self.env` keys left over from before the `if` (e.g. an
earlier compound-init default), which must not be returned by a later scalar read once this
MUX has produced the authoritative, more recent value for that path.

---

## `match` Statements — Lowered to `if` Chains

`_elab_stmt` dispatches an `ast.Match` to `_elab_match`. A value pattern tests
equality, `|` combines value tests with `or`, and a guard adds an `and`. A
guarded wildcard tests the guard alone. An unguarded wildcard supplies the
fallback body. Captures (including `as`), singleton, class, sequence, star
and mapping patterns raise an `ElaborationError` identifying the pattern and
its source location. A bare name is a capture in Python.

The subject is evaluated once. A source-derived temporary holds the value in
`const_env` for constant folding, or points at the existing wire in `env` for
a runtime subject. All comparisons of a field or dynamic subscript therefore
share one read. Known case values are compared at elaboration time for a constant
subject, leaving only the matching cases’ guards. For a runtime enum subject,
`_enum_const_wire` represents each numeric case value by the corresponding
member of the subject type. A number outside the enum cannot match.
For an integer subject, a constant enum pattern uses its integer encoding.
These temporary bindings exist only while elaborating this statement.

For a runtime enum subject, the last arm supplies the fallback, with no
comparison or member constant built for it, when every pattern names members
of the subject's enum, the unguarded cases cover every member value, and the
last arm is unguarded. The VHDL carries an enum as its unsigned encoding
(`VHDL.C_TYPE_STR_TO_VHDL_TYPE_STR`), which can have room for codes that are
not members, but Pypeline code never produces one: an enum register powers up
as its first member, every write is a member, and casting to an enum is not
supported. A value entering from outside the design, such as a top-level enum
input, is trusted to be a member. A missing member or a guard on the only case
covering a member keeps the explicit comparison.

`_match_if_chain` assigns the pattern's location to each synthetic `if` and
the alternative's location to its equality test. Instance names and timing
paths therefore identify the case in the design source. The chain uses
`_elab_if`'s constant folding, clock enables, and muxes. A sole default body
is elaborated directly. Locals used after a runtime match must be declared
before it, just as for a [runtime `if`](#names-first-assigned-inside-an-if).

---

## For and While Loop Unrolling

Both loop constructs are **fully unrolled at elaboration time**. The loop condition or
iterable must evaluate to a plain Python value via `_try_eval_const`. No hardware mux trees
are generated for loop control; loops exist purely at elaboration time.

### For Loops

```python
for i in range(LO_SIZE):   # range(3) evaluated by _try_eval_const
    bits[b] = bits_lo[i]   # unrolled 3 times with concrete i=0,1,2
    b = b + 1

for kind, x, y in OPS:     # nested-tuple/list targets destructure too
    ...                    # (OPS a closure-constant list of tuples)
```

The loop variable (or every leaf of a nested Tuple/List target) is stored in `const_env`
at each iteration via `_bind_const_target`. Body statements are elaborated once per
value, producing distinct hardware for each unrolled copy.

Supported iterables: anything Python can iterate over a plain value returned by
`_try_eval_const` — `range`, `tuple`, `list`, `dict` (yields keys), `str`, `enumerate(...)`,
`zip(...)`, a generator expression, etc. — **except** `set`/`frozenset`: their iteration
order is `PYTHONHASHSEED`-dependent, not a pure function of the design source, which the
canonical-naming determinism contract (`_stable_val_repr`, above) requires; `_elab_for`
rejects them with an `ElaborationError` naming the fix (`sorted(...)` the set first).
A loop over `point_t._fields` binds each field name in `const_env`.

The target may be a bare `Name` or a nested `Tuple`/`List` (module-level
`const_target_names` walks the target tree; `FuncElaborator._bind_const_target` does the
per-iteration binding) — a starred target (`a, *rest = ...`) is not supported
(`NotImplementedError`, naming the target).

#### Struct fields named at elaboration

`_parse_ref_toks` resolves `record[name]` to the same path as an attribute
when `name` evaluates to a string in the elaboration environment. The existing
path logic handles reads, stores, augmented stores and nested paths, including
wire access records and branch muxes. `_check_struct_subscript` reports a field
name requirement if a struct index is numeric or hardware-dependent.
`_ref_toks_to_ctype` identifies the type and field when a field is missing.

### While Loops

```python
i = 0
while i < LO_SIZE:         # condition re-evaluated each iteration via _try_eval_const
    bits[b] = bits_lo[i]
    b = b + 1
    i = i + 1              # updates const_env["i"], not a hardware wire
```

Each iteration: evaluate condition, elaborate body if true, repeat. Loop counter updates
(`i = i + 1`) route through `_elab_assign`: `i` is not in `env`, `_try_eval_const(i+1)`
succeeds → `const_env["i"]` updated. A safety limit of 65 536 iterations prevents
non-terminating loops from hanging the compiler.

### Why Naming Stays Unique Across Iterations

A concern when unrolling is that multiple iterations of the same source line might produce
colliding wire/instance names. The primary mechanism is `loop_instance_prefix`:

**`loop_instance_prefix`** (the general solution) — `_elab_for` accumulates a string prefix
like `"FOR_i_ITER_0_"` (or `"FOR_i_ITER_0_FOR_j_ITER_2_"` when nested) that is prepended
to **every** alias wire name and submodule instance name emitted inside the loop body.
The prefix is applied when emitting:

- `_write_ref` — all assignment aliases (`result`, `bits[0]`, struct fields, etc.)
- `_elab_if` — MUX output aliases produced by if-statements inside the loop
- `_emit_var_ref_assign` — VAR_REF_ASSIGN output aliases
- `_inline_ctor_name` and `_declare_var` — inline compound-constructor temporaries
  and their zero-initializer wires. Each iteration can pass a distinct port type.

When `loop_instance_prefix` is `""` (outside any loop), the names are identical to before.

The `ITER_<n>` component is the **iteration ordinal** (`enumerate(items)`'s `n`), never the
iterator value itself — only the loop-variable *name(s)* appear in the prefix (sanitized via
`_sanitize_vhdl_name`), joined with `_` for a tuple/list target. This is deliberate: the
iterator value can be any Python object a `for` loop can range over (a tuple, a float, a
negative int, a dict key, an opaque struct instance) and is not guaranteed to be a legal,
unique, or deterministic VHDL name fragment, whereas the ordinal always is, by construction,
regardless of what the loop iterates over. (An earlier scheme named iterations after the
*value* — `FOR_i_0_`, `FOR_i_1_`, ... for `range(...)` — which happened to read naturally for
plain integer ranges but broke down anywhere else: a tuple value's `repr()` contains parens,
commas and spaces, which are not legal in a VHDL identifier and were never sanitized; a
negative int's `-` survived as far as `VHDL.WIRE_TO_VHDL_NAME`, which maps `-` to `_`,
colliding two otherwise-distinct names into one; and a duplicate value produced a genuine
alias collision with no guard against it, since `_add_wire`/`_connect` — unlike
`_add_submodule_instance` — never check for one.)

Native simulation mirrors this structural choice without changing the elaborated C/Logic/VHDL
graph: `pypeline.py`'s `_SimLoopInstanceRewriter` pushes a temporary source-span-plus-ordinal
frame onto `_sim_inst_stack` for each Python-executed loop body. A stateful call therefore uses
the same independent iteration identity in native simulation as this elaborator assigns to the
hardware instance, including duplicate iterable values, nested loops, and runtime-gated calls.
See [pypeline_sim_DESIGN.md](pypeline_sim_DESIGN.md#instance-path-stack).

**Additional natural uniqueness** for some patterns that also helps (but is not needed for
the loop-unrolling problem itself, since the ordinal alone is already sufficient):

- **Concrete-index writes:** `bits[b] = bits_lo[i]` — the alias prefix includes `b`'s
  resolved value (`"bits_0_..."`, `"bits_1_..."`), producing different alias names even
  before the loop prefix is applied
- **VAR_REF_ASSIGN func_name hash:** includes the covering_ref_toks, which differ across
  iterations as each iteration's output alias becomes the next iteration's covering input —
  a chain of distinct hashes for the submodule definition (not the alias wire)
- **CONST_REF_RD reads:** the func_name includes the concrete access path (e.g. index 0 vs
  index 1), giving different func_names → different inst_names

---

## Closure Factory Pattern

The closure factory pattern lets Python generate specialised hardware functions and types
at elaboration time, with all sizing and structure resolved to concrete values before any
hardware graph is built.

### Specialised Functions

```python
def make_concat(LO_SIZE, HI_SIZE):
    OUT_SIZE = LO_SIZE + HI_SIZE

    def concat(bits_lo: uint1_t[LO_SIZE], bits_hi: uint1_t[HI_SIZE]) -> uint1_t[OUT_SIZE]:
        bits: uint1_t[OUT_SIZE]
        b = 0
        for i in range(LO_SIZE):
            bits[b] = bits_lo[i]
            b += 1
        ...
        return bits

    return concat

concat_3_4 = make_concat(3, 4)   # module-level alias, discovered by elaborator
```

When a call to `concat_3_4` is first encountered in a hardware function body, `_elab_call`
finds it in `module_globals`, sees it is callable but not in `FuncLogicLookupTable`, and
invokes `_elaborate_live_func`:

1. [`pypeline.parse_func_source`](pypeline_DESIGN.md#reference-pypelinepy-public-api)
   parses the source from `inspect.getsource`, and `ast.increment_lineno` moves its
   snippet-relative lines to the file's. Its columns are the file's, so the names inside
   an indented function ([Source Location String](#source-location-string)) carry the
   column the user sees.
2. Closure variables are extracted with `pypeline._closure_values` (`_closure_cells_ns`)
   — e.g. `{"LO_SIZE": 3, "HI_SIZE": 4, "OUT_SIZE": 7}`. On Python 3.14+, or under `from
   __future__ import annotations`, that includes the factory variables the function uses
   only in local annotations, recorded when it was decorated
   ([Lazy annotations](pypeline_DESIGN.md#lazy-annotations-python-314))
3. Bare names used only in parameter or return annotations are recovered from
   `func.__annotations__` and merged into the closure namespace (for naming; the port
   types themselves come straight from `func.__annotations__`, see **Port types** below).
   Where Python keeps no closure cell for it, a local-annotation name of a nested function
   that still resolves nowhere stops elaboration with an `ElaborationError` asking for
   `@hw_func` (`_check_annotation_names_kept`). Under the future import that also covers
   the port annotations of an undecorated nested function, which are strings
4. A **canonical name** is computed from the factory chain + its REAL captured argument
   values (or, as a fallback, closure variables — see Canonical function name format)
5. Dedup check: if the canonical name is already in `FuncLogicLookupTable`, return the
   existing Logic() immediately — no re-elaboration
6. Otherwise, a fresh `FuncElaborator` elaborates the function; the result is stored under
   the canonical name in `FuncLogicLookupTable` with `logic.func_name = canonical`. The
   elaborator's `logic.func_name` is that key from the start, before `elaborate()`: a
   global wire records each function that uses it (`VariableInfo.used_in_funcs`, read
   by clock inference and VHDL) under `logic.func_name`, and a def name there (`writer`)
   would name no table entry. Messages still use the def name (`FuncElaborator.func_name`).

A forced key, `_elaborate_live_func(name, func, key=name)`, replaces only the key choice:
`_elaborate_main` uses it to key a @MAIN by its MAIN name (see
[Registered MAINs: Step 7.2](#registered-mains-step-72)). The function's description is
still recorded under that key, giving its VHDL a `-- Python:` / `-- Specialization:`
comment and a name-index row; `_record_user_name` and `pypeline_name_full`, which
describe a canonical name, are skipped. When the owner guard trips on a key that is a
MAIN's name (a function made after that MAIN), its message says so.

The Python alias (`"concat_3_4"`) is **not** stored in `FuncLogicLookupTable`. The dict
only holds concrete functions that map to VHDL entities. The next time `concat_3_4` is
encountered, `_elab_call` calls `_elaborate_live_func` again; the dedup check at step 5
returns immediately.

After finding the `callee_def`, `_elab_call` passes `callee_def.func_name` (the canonical
name) — not the Python alias — to `_add_submodule_instance`, so all references in
`submodule_instances` and VHDL output use the canonical name consistently.

**Plain top-level functions passed *into* a factory.** Step 4 above only synthesizes a
canonical name when the callable itself is a factory-produced closure (`.<locals>.` in its
`__qualname__`). Several factories instead take an *ordinary top-level function* as an
argument and call it internally through their own closure variable — `make_stream_multi_cycle`,
`make_stream_auto_pipeline`, and `make_auto_pipeline_with_io_regs` all name that variable `func`:

```python
divider_mcp = make_stream_multi_cycle(divider, 16)   # divider: a plain top-level func
# make_stream_multi_cycle's internal func_mcp wrapper calls it as `func(launch)`
```

For `divider` itself, `_canonical_func_name` returns `None` (it has no `.<locals>.` — it's
just `divider`), so `_elaborate_live_func` falls back to `_top_level_func_key`, which
returns the function's own module-qualified identity — its bare name if it's defined in the
top design file (`FuncLogicLookupTable` key: `"divider"`), or `{module_prefix}_{name}` if
it's defined in an imported sub-file (looked up via `parser_state.file_to_module_prefix`,
the same `module_prefix` `PARSE_FILE` Step 6/7 already use for that function) — **never**
the call-site alias text (`"func"`), which is just the name of the factory's own internal
parameter and is shared by every wrapper of every one of these factories. Keying on that
shared alias instead of the function's own identity would let two different top-level
functions, each wrapped by a different factory (or two instantiations of the same factory),
both resolve their inner `func(...)` call through whichever entry got written under `"func"`
first, silently reusing the first function's hardware for the second wrapper — exactly why
the identity-based key above is used instead.

The dedup check (step 5) runs for this case too, gated on `existing.ast_meta is not None`
rather than merely the key being present in the table — `Logic.ast_meta` is assigned as
virtually the first statement of `FuncElaborator.elaborate()`, so checking it distinguishes
a genuinely completed elaboration from a not-yet-elaborated stub (e.g. one PARSE_FILE Step 6
planted for a forward reference that this call is racing).

**Closure globals merge:** when elaborating a closure function, the namespace used for
`_try_eval_const` and body annotation resolution is built as:

```
merged_globals = {**func.__globals__, **parser_state.top_level_module_globals, **closure_ns}
```

Priority: `closure_ns` > the top design file's globals > `func.__globals__`. The
lowest-priority `func.__globals__` captures types imported at the top of the closure's
source file (e.g. `vga_pos_t` imported in `vga/timing.py`) that are not present in the
design file's globals. A name both bind comes from the design file, not from the
function's own module, for every function elaborated here: closures, struct methods and
context-dependent functions ([#441](issues_inventory.md#issue-441)). The calling
`FuncElaborator`'s own namespace is never merged in (see
[the same-named local variable case](#interface--generated-reverse-wiring) under `@interface`). The
struct-scan pass that registers closure structs in `parser_state.struct_to_field_type_dict`
also inspects `func.__globals__` for struct types.

**Port types** do not go through that namespace. Python evaluates a parameter or return
annotation once, in the *enclosing* scope (at `def` time before Python 3.14, when first
read from 3.14; `@hw_func` reads it at decoration), so a name used only there never
becomes a closure cell: in

```python
def make_consumer(src):
    @hw_func
    def consumer(p: src.pair_t) -> uint16_t:   # src: annotation-only
        return p.a + p.b
    return consumer
```

`src` is not in `consumer.__closure__`, and re-evaluating the annotation's AST would either
fail or find some unrelated global that happens to be named `src`. `_elaborate_live_func`
therefore passes the function's own `__annotations__` to `FuncElaborator`
(`port_annotations`), and `_setup_inputs`/`_setup_outputs` convert those resolved objects
(`_resolved_annotation_to_ctype`, which also registers the struct/enum they name). This
covers every annotation form — `T`, `elem_t[n]`, `some_if_t.fwd_t`, `src.pair_t`,
`hw_return_type(src)` — and uses the same objects `@hw_func`'s simulation casts arguments
to. The AST is re-evaluated only when there is no resolved value: top-level `def`s
elaborated by `PARSE_FILE` (their annotations name module globals), and undecorated
functions of a module with `from __future__ import annotations`, whose annotations are still
strings. An annotation whose value is a string is a type the user quoted (`x: "uint8_t"`),
which `_annotation_to_ctype` rejects with an `ElaborationError` at its line
([Annotations that are strings](pypeline_DESIGN.md#annotations-that-are-strings)).

**Nested factory functions** — factory-produced functions whose result is local to another
factory (never bound at module level) — work the same way. The closure of the outer
function contains the inner callable; when its body is elaborated, `merged_globals`
includes the closure var, `_elab_call` finds it as a callable, and `_elaborate_live_func`
computes a canonical name for it:

```python
def make_sum3(T):
    local_add = make_adder(T)   # local — never in module_globals

    def sum3(a: T, b: T, c: T) -> T:
        return local_add(local_add(a, b), c)

    return sum3

sum3_u32 = make_sum3(uint32_t)
# local_add (inner function "add") gets canonical "add_T_uint32_t" regardless of
# which outer factory created it — make_sum3(uint32_t) and make_sum3(uint8_t)
# produce distinct "add_T_uint32_t" and "add_T_uint8_t" respectively
```

Only top-level `def` statements are scanned by `ast.walk` on `tree.body`. Nested functions
inside factory closures (like `def concat` inside `make_concat`) are deliberately excluded
— they are elaborated on-demand through `_elaborate_live_func` when first called.

**Canonical function identity and readable names:**

Factory functions have two names with different jobs. `_canonical_func_name` supplies
an internal `FuncLogicLookupTable` key; `EmissionNames` supplies the
VHDL presentation after elaboration. Python aliases such as `bcast4` are call-site
names, not function identities.

The logical key has this form before its 128-character collapse:

```text
<inner_func_name>_<param1>_<value1>_..._s<12 SHA-256 digits>
```

The readable prefix encodes captured arguments in factory declaration order. Integers,
booleans, strings, types, lists/tuples, mappings and callables have readable encodings.
The `_s` digest covers typed argument values, closure values, defining module/qualname,
and resolved annotations. A list and a tuple, `True` and `1`, or strings `"a-b"` and
`"a_b"` cannot alias merely because their readable encodings match. Interface types
contribute their structural identity, including nested payload fields and dimensions.
Callable identity uses code, defaults and closure values without process addresses;
an AUTO_PIPELINE tag contributes its constructor latency constraint (nothing when
unconstrained) but never its discovered `.latency`, which changes during pin-and-confirm.
A named tag (`AUTO_PIPELINE(func, name=)`) contributes its name, `latency=` and
`max_latency=` instead, and `_callable_canonical_name` encodes it as
`AUTO_PIPELINE_<name><suffix>`.

**User names.** A function decorated `@hw_func(name=...)` inside a factory has the
logical key `<name>_s<digest>`. `_finish` computes the key above and returns
`pypeline._named_key(name, key)`, so the digest covers the complete unnamed key. With
`user_names=False` it returns the unnamed key instead: `name_index.log`'s USER NAMES
section shows it as the key the name replaced (`parser_state.pypeline_user_names`,
filled by `_record_user_name`). Named structs and enums carry their key from the
decorator (see [pypeline_DESIGN.md](pypeline_DESIGN.md#user-names-name)).

`capture_factory_args` runs at decoration time and walks enclosing factory frames,
skipping decorator plumbing and comprehension frames. It captures parameters even
when the factory consumes them before returning its function. If the complete factory
chain is no longer live (for example, a returned factory is called later), it falls
back to closure introspection. Partial capture must not hide an outer specialization:
`make_soft_cmp_prefix("LT")` and `make_soft_cmp_prefix("GTE")` have the same inner
`l_t`/`r_t` parameters, but different `greater`/`strict` closure values. Identity always
includes closure values as well as any captured arguments.

`_callable_canonical_name` handles functions passed into other factories, recursively
including nested specializations and partial arguments. Recursion is bounded and
cycles use stable hashes. Overflow keeps whole readable tokens plus eight SHA-256
digits of the complete logical name. The full logical name is retained in
`parser_state.pypeline_name_full` for `name_index.log`.

Before reuse, `_elaborate_live_func` checks both defining source ownership and the full
specialization identity. A compact-key collision raises `ElaborationError` instead of
silently reusing incompatible `Logic`. The two-width interface regression specifically
covers the former failure: both widths previously had the function key
`axis_broadcast_interlock_axis_if_t_stream_if_t_n_2`, so the second call reused the
first width's function despite having a different return record.

VHDL names are built from the separately captured source description. They show the
function, defining module/factory and settings instead of exposing the compact logical
key. For example, `make_fifo(uint32_t, 9)` can retain `depth_9` even when the factory
rounds its storage capacity to 16; nested callable descriptions retain the wrapped
function's name. See [Generated VHDL names](#generated-vhdl-names) for concrete output
examples and limits. Hardware source does not need manual `__name__` or `__qualname__`
assignments, and those overrides are unsupported: a factory that wants its own name for
what it produces passes `name=` to `@hw_func` / `@struct` / `@enum`.

### Specialised Types

```python
def make_point_t(dim_type, dim_size):
    @struct
    class point_t(NamedTuple):
        dim: dim_type[dim_size]
    point_t.dim_type = dim_type
    point_t.dim_size = dim_size
    return point_t

point_t = make_point_t(uint32_t, 2)
```

`_discover_structs_from_module` walks the live module namespace after `exec_module` and
registers `NamedTuple` subclasses with nonempty field annotations in
`struct_to_field_type_dict`. Untyped host-side `collections.namedtuple` classes
(including `statistics.LinearRegression`, reached through `stream_perf`) are ignored:
Python 3.10+ supplies an empty `__annotations__` even on an untyped class, so merely
checking for that attribute would emit an invalid empty VHDL record. Registration is
handled by `_register_struct_recursive`, which recursively registers nested struct field
types (e.g. `vga_pos_t` inside `vga_timing_signals_t`) so that the backend can look up
every field type at any depth. The `@struct`
decorator adds `__class_getitem__` so `point_t[10]` produces the array C type `point_t[10]`
— a valid array C type object usable in further annotations.

**Factory struct canonical naming (`_pypeline_ctype_name`):**

This is the logical backend key. See [Generated VHDL names](#generated-vhdl-names)
for the separate source-based presentation; a truncated nested key does not limit
the descriptive information available to VHDL rendering.

The `@struct` decorator immediately stamps a **canonical C type name** on the class that
is derived from the class name, field types and captured factory arguments (in
declaration order), with no dependence on the Python variable name used at the call site. This allows structs created inside nested factories
(where there is no module-level variable name) to have stable, unique names.

**Canonical name rule:**

```
<class_name>_<field1>_<type1_mangled>_<field2>_<type2_mangled>_...
```

where mangling removes array brackets: `uint32_t[2]` → `uint32_t_2`. When a field's type
is itself a `@struct`, its `_pypeline_ctype_name` (possibly already truncated) is used as
the field type string, so truncation propagates upward through nested structs naturally.

**Length truncation:** if the fully-expanded name exceeds `_MAX_MANGLE_NAME_LEN` (96 chars),
it is collapsed via the shared `pypeline.collapse_overflow_name` (a truncated-but-readable
prefix, trimmed back to a `_` boundary so it never ends mid-token, plus `{sha256[:8]}` of
the full name) — not replaced outright with `{class_name}_{hash}`. The full name is always
retained in `_pypeline_ctype_canonical` for debugging, and when collapsing actually
happened it is also recorded in `parser_state.pypeline_type_canonical[collapsed_name]` for
`SYN.WRITE_NAME_INDEX_LOG`'s `name_index.log` (see [docs/SYN_DESIGN.md](SYN_DESIGN.md#build-output-name_indexlog)).

Examples:

```python
@struct
class point_t(NamedTuple):
    dim: uint32_t[2]
# _pypeline_ctype_name = "point_t_dim_uint32_t_2"  (kept)

@struct
class float_t(NamedTuple):
    sign: uint1_t
    exp: uint8_t
    man: uint23_t
# As a bare, module-level struct (as shown here): _pypeline_ctype_name =
# "float_t_sign_uint1_t_exp_uint8_t_man_uint23_t"  (kept). But the real
# float_t is defined inside make_float_t(exponent_width, mantissa_width) -- see
# "Factory parameter disambiguation" below for what that adds.

# stream_t produced by make_stream_t(data_t):
# full canonical: "stream_t_data_uint8_t_valid_uint1_t_data_t_uint8_t"  (kept under 96)
# _pypeline_ctype_name = "stream_t_data_uint8_t_valid_uint1_t_data_t_uint8_t"

# stream_auto_pipeline_t (nested stream fields + factory params): full name > 96 chars → truncated
# _pypeline_ctype_canonical = "stream_auto_pipeline_t_stream_out_stream_t_data_uint8_t_valid_uint1_t_..."
# _pypeline_ctype_name retains a prefix plus an eight-digit digest; VHDL uses NameInfo.
```

Two factory calls with the same field definitions *and* (for a struct defined inside a
factory function) the same factory parameters produce structs with the same canonical
name and the same `struct_to_field_type_dict` entry — correct deduplication with no
redundant generated types.

**Factory parameter disambiguation:** a struct class defined directly inside a factory
function (its `__qualname__` contains `.<locals>.`) has that factory's own declared
parameters appended to its canonical name, in **declaration order** (not sorted by
parameter name — matches `_canonical_func_name`'s convention: the most identifying
parameter leads) — unconditionally, as a pure function of the call's own inputs, so the
result never depends on elaboration order (no shared registry is consulted, unlike a
naive "detect and disambiguate on collision" approach would need). This is what makes two
factory calls whose parameters combine arithmetically before reaching any field's type
(e.g. a fixed-point factory where only `int_bits + frac_bits` sizes the single field, so
`make_fixed_t(4, 8)` and `make_fixed_t(8, 4)` would otherwise both produce a `val: int12_t`
field and hence an identical canonical name) still get distinct names — without requiring
any change at the `@struct` call site. Parameter capture uses
`pypeline.capture_factory_args` (walking the live enclosing-factory frame directly, the
same mechanism `_canonical_func_name` uses for `@hw_func` closures — see above), so a
parameter *consumed* before reaching the struct's own definition is captured too, not just
ones referenced directly in the class body. Each value is formatted by the shared
`pypeline.encode_param_value` (a pypeline C type contributes its own canonical name,
`int` contributes its value with a `neg` prefix for negatives since a bare `-` is not legal
inside a VHDL identifier, `bool`/`None`/`str`/`float`/`dict`/`IntEnum` member and a module (its import name) each
have their own encoding, a function its module and qualname (plus a digest of what a
nested function or lambda captures), anything else a labeled digest of its typed
snapshot — see [`@struct` Decorator](pypeline_DESIGN.md#struct-decorator) and
`encode_param_value` in `pypeline.py`). A bare, module-level `@struct` (no enclosing factory function) is unaffected.

**Nested factory structs:**

A struct created inside a nested factory is never visible to `_discover_structs_from_module`
(which only walks `vars(module)`). Because `@struct` stamps `_pypeline_ctype_name`
immediately at decoration time, the struct already carries its canonical name when
`_elaborate_live_func` finds it in a closure. `_elaborate_live_func` checks each closure
variable: if a NamedTuple subclass with `_pypeline_ctype_name` is not yet in
`struct_to_field_type_dict`, it is registered there before elaboration begins. A struct
a caller reaches only as an attribute (`mag.complex_t`), in no annotation, is registered
by the unannotated constructor that declares a local of it (`c = mag.complex_t(...)`,
in `_elab_assign`); annotations register theirs through `_resolved_annotation_to_ctype`.

```python
def make_swap(T):
    local_pair_t = make_pair_t(T)   # local — NOT in vars(module)

    def swap(p: local_pair_t) -> local_pair_t:
        rv: local_pair_t = {"a": p.b, "b": p.a}
        return rv

    return swap

swap_u32 = make_swap(uint32_t)
# When swap_u32 is first called:
#   _elaborate_live_func sees local_pair_t in closure
#   local_pair_t._pypeline_ctype_name already = "pair_t_a_uint32_t_b_uint32_t_T_uint32_t"
#   (the "_T_uint32_t" suffix is make_pair_t's own parameter, appended automatically)
#   registers it in struct_to_field_type_dict if not already there
```

`_annotation_to_ctype` reads `getattr(result, '_pypeline_ctype_name', ...)` which is
always set by `@struct` before any annotation resolution occurs. `_struct_class_getitem`
(which backs `point_t[10]` syntax) also uses `_pypeline_ctype_name` so that array types
of factory structs carry the correct canonical base name.

This closure-scan registration (`_elaborate_live_func`) delegates to the same
`_register_struct_recursive` helper `_discover_structs_from_module` uses, so a
closure-local struct with a field typed as *another* closure-local struct — e.g.
`local_pair_t`'s own fields referencing a third factory-local type — gets that nested
type registered too, with its real canonical name rather than a raw `str(class)` repr.
Regression test: `src/tests/pypeline_tests/inst/closure_local_nested_struct_test.py`.

**Struct factories called inline in a signature annotation:**

`_discover_structs_from_module` (module-level names) and the closure-scanning pass above
(closure/global-bound names) both register a struct from somewhere it is *bound to a name*.
A struct produced by a factory call written directly in a parameter or return annotation —
never bound to any name at all — is invisible to both:

```python
@MAIN
def f(frag: make_ndarray_fragment_t(uint8_t, 2)) -> uint1_t:   # never bound to a name
    return frag.eod[0]
```

Without registration this fails with `KeyError: 'ndarray_fragment_t_..._2'` from
`_ref_toks_to_ctype` (`struct_to_field_type_dict` lookup) the moment a field of `frag` is
read — `_annotation_to_ctype` resolves the annotation expression to the correct canonical
*name string* fine, but nothing ever registered that name's field layout.

The fix: `_annotation_to_ctype(ann, eval_ns=None, parser_state=None)` takes an optional
`parser_state`. After `eval()`-ing the annotation expression (the same `result` used to read
`_pypeline_ctype_name`), if `parser_state` is given it calls `_register_struct_recursive(result,
parser_state)` on the live type object *before* returning the name string — reusing the exact
same registration helper `_discover_structs_from_module` and the closure-scanning pass already
use, so dedup (`visited`/`struct_to_field_type_dict` membership) and nested struct-field
registration come for free. `_register_struct_recursive` itself is a no-op for any non-struct
`result` (plain ctypes, ints, etc. — it returns immediately if `result` isn't a `NamedTuple`
subclass), so passing every evaluated annotation type through it is safe.

`FuncElaborator._setup_inputs`, `_setup_outputs`, and the local-variable `AnnAssign` handler
(the three places that evaluate a live annotation expression with an `eval_ns`) all pass
`self.parser_state` through. This means inline factory-call annotations now work for
parameters, return types, and local variable declarations alike — not just module-level-bound
struct types.

### Enum Types

Enum types follow the same discovery / registration pattern as struct types, with three
entry points and a different backend dict (`enum_info_dict` instead of
`struct_to_field_type_dict`):

**`_register_enum(ctype_obj, parser_state)`** — populates `parser_state.enum_info_dict`
with a `LOGIC.EnumInfo` built from the `IntEnum` members:

```python
info.id_to_int_val = {m.name: m.value for m in ctype_obj}   # e.g. {"IDLE": 0, "RUNNING": 1}
info.int_c_type    = ctype_obj._pypeline_enum_int_ctype       # e.g. "uint2_t"
```

Member names are stored unchanged, and `VHDL.WRITE_C_DEFINED_VHDL_STRUCTS_PACKAGE` emits
them as the bare literals of the VHDL enumeration type. Nothing checks them against VHDL
reserved words, or against the port names of the functions that use them (VHDL names
ignore case), so either clash gives invalid VHDL
([known issue #358](issues_inventory.md#issue-358)).

**`_discover_enums_from_module(module, parser_state)`** — walks `vars(module)` and registers
every object with `_pypeline_is_enum = True`. Called immediately after
`_discover_structs_from_module` in both `PARSE_FILE` (main module) and `_process_imports`
(imported sub-modules).

**`_annotation_to_ctype` + `_elaborate_live_func`** — the same two late-registration paths
used for inline struct annotations also register enums: `_annotation_to_ctype` calls
`_register_enum` when it evaluates an annotation to an enum type; `_elaborate_live_func`
calls `_register_enum` for every enum-flagged object in the function's closure.

**Enum member constants in `_elab_expr`** — `state_t.IDLE` appears in hardware function
bodies as `ast.Attribute(value=Name(id='state_t'), attr='IDLE')`. After the module-wire
check, `_elab_expr` checks whether `state_t` in `module_globals`/`const_env` has
`_pypeline_is_enum = True`. If so it emits a constant wire:

```
wire_name = CONST_PREFIX + member_name + ENUM_CONST_MARKER + coord_str
           = "CONST_IDLE$<file>_<line>_<col>"
wire_type  = "state_t_IDLE_RUNNING_DONE"   # the enum's canonical ctype name
```

**Canonical enum name value elision:** `enum()` (`pypeline.py`) builds the canonical name
as `{ClassName}_{MEMBER1}_{val1}_{MEMBER2}_{val2}_...` sorted by value — except when every
member's value is a plain `0..n-1` sequence in DECLARATION order (the near-universal
`auto()`/explicit-sequential case, e.g. `IDLE=0, RUNNING=1, DONE=2` above), in which case
the redundant values are dropped entirely: `state_t_IDLE_RUNNING_DONE` rather than
`state_t_IDLE_0_RUNNING_1_DONE_2`. A non-sequential (explicit/sparse-valued) enum keeps its
values (e.g. `sparse_t_A_0_B_5`), so two differently-valued enums still can never collide
on one name.

`LOGIC.ENUM_CONST_MARKER = "$"` distinguishes enum constants from plain integer
constants in the backend. The rest of VHDL generation (comparison operators,
`wire_to_c_type` propagation, `enum_info_dict` lookup) is already handled by the existing
shared LOGIC/VHDL backend — no changes to VHDL generation are needed.

## `@interface` — Generated Reverse Wiring

`@interface` (`include/pypeline/interface.py`) declares a bundle of signals with
per-field direction: plain fields are feedforward, `Feedback[T]` fields are reverse. It is a
pure library construct — it derives ordinary `@struct`s attached directly onto the class as
`.fwd_t` / `.fb_t` (there is no public `make_interface_type` / `make_interface_feedback_type`),
and only those reach the elaborator. A whole interface is never a hardware type. A field holding
another interface gives each half that interface's half, and in `Feedback[...]` the opposite one
(`_split_field`), so a reversed part's halves are the inner interface's own types: port pairing,
naming, casts and the handshake methods need no case for it. The with-ready
stream interface (`stream.make_stream_interface`) nests a plain `stream.make_stream_t(data_t)`
as its forward field rather than re-declaring `data`/`valid` itself, so `.fwd_t` is
`{stream: {data, valid}}` and a real port's payload is reached as `.stream.data`/`.stream.valid`
— this makes a standalone valid-only stream and the forward half of a with-ready one the same
underlying type, crossable with a single `.stream` field access instead of a per-field copy.
A third attribute, `.stream_t`, gives that nested plain type directly off the interface
(`some_if_t.stream_t`, `None` for non-stream-shaped interfaces) — it replaces the older
`<fwd_t value>.typeof("stream")` idiom, since the shortcut conceptually belongs on the interface,
not on one of its derived structs.

Every use site accesses `.fwd_t`/`.fb_t`/`.stream_t` directly off the `@interface`-holding
variable — never through a bound local alias (`chan_t = chan_if_t.fwd_t`). Convention: a
variable holding the interface class itself is suffixed `_if_t`; a variable holding one
*instance* of a port half is suffixed `_if` — the two suffixes never collide, so a reader (and
the elaborator, see below) can always tell which kind of name they're looking at.

**A dotted-attribute port annotation inside a factory closure** (`stream_in_if:
in_if_t.fwd_t`, with `in_if_t` a factory-local variable used *only* in annotations) is the
usual case of an annotation-only name: `in_if_t` never becomes a closure cell. The port
type is the resolved `.fwd_t` in `func.__annotations__`, not a re-evaluation of the
annotation (see **Port types** under
[Specialised Functions](#specialised-functions)), so no interface-specific recovery is
involved. Where an annotation still is re-evaluated (a top-level `def`, a local
`x: some_t` in a body), an `eval()` failure falls through to `_annotation_to_ctype`'s
"static" fallback, which returns the bare attribute name (`ann.attr`, e.g. the literal
string `"fwd_t"`) as if it were the resolved ctype. That fallback exists for annotations that
generally can't be `eval`'d, and gives no direct signal when it fires: elaboration proceeds
with the wrong type until a later field access raises `KeyError: 'fwd_t'`.

**A same-named local variable in two different factory closures must not leak between
them.** `_elaborate_live_func`'s merged namespace uses a separate, never-mutated
`parser_state.top_level_module_globals` (the true design-file globals, set once in
`PARSE_FILE`) as its fallback for names imported at the top of a closure's defining file —
not `self.module_globals` (the *calling* `FuncElaborator`'s own already-merged namespace).
When elaboration of one factory closure is reached *from inside* another's (e.g.
`make_stream_auto_pipeline`'s returned function, called while elaborating `make_fir`'s),
`self` at that point is the *caller's* `FuncElaborator`, and `self.module_globals` already
contains the caller's closure variables. Both of those factories name their own interface
variable `in_if_t` — a likely coincidence given the `_if_t` naming convention above
(`fir.py`'s scalar per-sample data vs. `stream_auto_pipeline.py`'s windowed, array-shaped
data that `fir_core` operates on). Merging the caller's namespace would let the caller's
`in_if_t` resolve a name in the callee — for an interface type, a scalar-typed
`CONST_REF_RD` wire feeding an array-typed field, which `TYPE_RESOLVE_ASSIGNMENT_RHS`
(`VHDL.py`) rejects only at VHDL writing, with "Cant support this assignment in vhdl?".
`func_own_globals` (`func_for_source.__globals__`, the closure's *own* defining module)
already covers the "names imported at the top of the file" intent without that risk.

Relatedly, `Reg[T]`/`Feedback[T]` local declarations and global `Wire[T]`/`Input[T]`/`Output[T]`
declarations resolve their inner type via `_inner_ctype_to_str`, a different, narrower path than
a plain `x: some_t` local annotation (which goes through `_annotation_to_ctype`'s eval_ns branch
and, as a side effect, registers any struct/enum type it evaluates to via
`_register_struct_recursive`/`_register_enum`). `_inner_ctype_to_str` optionally accepts
`parser_state` and performs the same registration, for the same reason: without it, a struct
reached only through one of these three declaration forms — never separately bound to a name
that some other annotation would register — could reach elaboration with its fields never
entered into `struct_to_field_type_dict`, surfacing later as a `KeyError` keyed on the *whole
struct's canonical name* (unlike the bare `'fwd_t'` of the attribute-annotation case above) the
first time a nested field read needed it.

`Reg[T]` additionally rejects `T` being one of an `@interface`'s derived `.fwd_t`/`.fb_t`
types outright — a **hard error**, checked in `_elab_ann_assign` right where the `_RegType`
branch is detected, before `_inner_ctype_to_str` is even called. A register is internal
state, never a port, so it never needs (or should imply) `.fwd_t`/`.fb_t`'s port-pairing
signal; `.stream_t` (or a bare `make_stream_t(...)`) is always the correct type for register
state that happens to look like stream data. The check (`_interface_half_owner`, shared by
every site below) takes an array's leaf at any depth (`pypeline._nested_interface_half`, so
`Reg[some_if_t.fwd_t[n][m]]` is caught too), then looks for `_pypeline_interface_role` on it —
set only by `@interface`'s `_derive` on `.fwd_t`/`.fb_t`, deliberately *not* on `.stream_t` even
though a struct `.stream_t` also carries a `_pypeline_interface` back-reference (so
`interface_of()` answers for it; a scalar or array one is shared by every user and isn't
stamped) — `_pypeline_interface_role` is what distinguishes "a real paired half" from
"the plain type that happens to know which interface it came from." An alias of a half (a
factory's `.in_fwd_t`) is the same class, so it is caught alike.

**`Feedback[T]` is banned the same way, not exempt.** `Feedback[some_if_t.fwd_t]` might look
legitimate — a `Feedback` wire stands in for a real, forward-referenced port value rather than
internal state — but exempting it would just relocate the same problem: a `Feedback` wire is
not itself a port either (nothing else ever binds to it as a port), so allowing the paired
type there would let `.fwd_t`/`.fb_t` values sit in a named variable across statements —
exactly what the rest of this restriction exists to prevent. `_elab_ann_assign`'s
`_FeedbackType` branch runs the identical `_pypeline_interface_role` check (on the leaf of
`inner_ctype` at any array depth) and raises the same shape of
`ElaborationError` naming `Feedback[uint1_t]` (for a bare ready/valid signal) or
`Feedback[some_if_t.stream_t]` (for a stream) as the replacement. A design that would
otherwise declare `foo_ready: Feedback[some_if_t.fb_t]` instead declares
`foo_ready: Feedback[uint1_t]` and constructs `some_if_t.fb_t(ready=foo_ready)` inline at the
one real call site that needs the paired type (mirroring the existing
`f(port=some_if_t.fwd_t(stream=x))` idiom below) — the same mechanical transform applies to a
`.fwd_t`-typed Feedback feeding back a whole stream.

**Generalized beyond `Reg[T]`**: the same `_pypeline_interface_role` check also fires for
*any* plain local `AnnAssign` in `_elab_ann_assign` — not just `Reg[T]`-wrapped ones — right
after the `Feedback[T]`/`Wire`/`Input`/`Output[T]` branches and before the "normal local
variable" fallthrough. A plain local is not a port either, so the same reasoning applies
uniformly; the only exemptions are hw_func signature args and return-struct fields (parsed by
entirely different code, never reaching `_elab_ann_assign` at all) and an inline
`some_if_t.fwd_t(...)`/`some_if_t.fb_t(...)` constructor-call *expression* used directly as a call
argument or return value — never stored in any local, `Reg[T]`, `Feedback[T]`, or global
`Wire[T]` first. This generalization depends on a struct-constructor call being elaborable as
a call *argument*, not just as a whole assignment's right-hand side (`_elab_ann_assign`/
`_elab_assign` special-case that via `_elab_compound_init` before general expression
elaboration ever sees it): without it, `f(port=some_if_t.fwd_t(stream=x))` would have nowhere to
go — as a call argument, the constructor call would fall through to `_elab_call`'s
plain-Name-call/module-qualified-call resolution, which has no struct-constructor awareness
of its own, and stop with an error.
`_elab_call`'s argument-binding loop (`for port_name, arg_expr in bound_args`) instead detects
whether `arg_expr` is an `ast.Call` whose callee resolves (via `_try_eval_const`) to something
with `_fields` (i.e. a NamedTuple/struct type) — if so, a synthetic call-site-unique wire name
is declared (`_declare_var`, zero-init, same as any local) and populated via the same
`_elab_compound_init` walk used for variable initializers, then used as the argument's wire.
This is what makes `f(port=some_if_t.fwd_t(stream=x))` elaborate with no local variable ever
declared, which is what makes banning local `.fwd_t`/`.fb_t` declarations practical rather
than just moving the boilerplate around.

**Closing the bare-assignment loophole.** `_elab_ann_assign` only ever sees an *annotated*
declaration (`x: T = ...` or `x: T`); a bare `x = some_if_t.fwd_t(...)` (no annotation at all) is a
plain `ast.Assign`, handled by `_elab_assign`'s own struct-constructor-call path (the one that
also backs `x = MyStruct(field=val)` compound-init and infers `x`'s ctype from the callee's
name) — a different code path, so it must independently consult `_pypeline_interface_role`:
without that, `x = some_if_t.fwd_t(...)` followed by ordinary reuse of `x` across several
statements would bypass the entire restriction above, even though `x: some_if_t.fwd_t = ...`
right next to it hard-errors. `_elab_assign` runs the identical
`_pypeline_interface_role` check in two places: once early, when the RHS folds to a plain
Python constant via `_try_eval_const` and gets cached into `const_env` (the common case for a
directly-constructed `.fwd_t`/`.fb_t` value, since its inner fields are themselves usually
constants), and again in the struct-constructor-call branch that declares a brand-new hardware
variable, for the same RHS shape when it does *not* fold to a pure constant (e.g. it closes
over a live wire). A third check covers a copy of a half that is already hardware
(`x = stream_in_if`, `x = inst.out_if`, or `x = f(...)` for an `f` returning a bare half),
where a new local is declared from the RHS's wire:
only its C type is known there, so `_is_interface_half_ctype` looks for an `interface_fwd`/
`interface_fb` kind among the descriptions `_register_struct_recursive` recorded for it
(`parser_state.pypeline_name_descriptions`), at any array depth. An unpacking temporary
(`a, b = x_if, y`, marked `pypeline_unpack_temp` by `_elab_unpack_assign`) is skipped there,
so the error names the target the user wrote. All of them raise the same `ElaborationError`
as the annotated form (`_interface_half_local_error`).

**A plain (non-hw_func) Python function may not return a `.fwd_t`/`.fb_t` value either**,
even though nothing stores it in a local *inside that function*. A helper like
`def foo_null(): return some_if_t.fwd_t(stream=...)`, called as `x = foo_null()` or
`o.field = foo_null()`, hides the exact same paired-type construction behind a call boundary
instead of at a real port crossing — indistinguishable, from the caller's side, from any other
banned pattern above. Checked in `_try_eval_const` itself (`_check_no_indirect_interface_pairing_return`,
run on every successfully-evaluated `ast.Call`), so it fires no matter which caller invoked
`_try_eval_const` for whatever reason. The one exemption: a call whose `func` is literally a
`.fwd_t`/`.fb_t` attribute access (`some_if_t.fwd_t(...)`/`some_if_t.fb_t(...)` itself) — the sanctioned
inline-construction idiom, which must keep working as a call argument or return expression.
Everything else — any named function, however many layers of indirection — must return
`.stream_t` (or `uint1_t` for a bare ready/valid signal) instead, with the paired type
constructed inline by the caller, at the real port crossing.

**Global `Wire[T]`/`Input[T]`/`Output[T]` are banned from `.fwd_t`/`.fb_t` the same way**,
checked in `_discover_global_wires` (not `_elab_ann_assign`, since these are module-level
declarations, never inside a function body). None of the three are themselves a paired-port
construct: a `Wire` is plain internal wiring between two `@MAIN`s, and `Input`/`Output` are
single flattened top-level chip signals — so allowing any of them to carry `.fwd_t`/`.fb_t`
would just relocate the same "paired value living somewhere other than a real port crossing"
problem to module scope. Split into a plain `Wire[some_if_t.stream_t]` (or `Input`/`Output`) plus
a separate `Wire[uint1_t]` for the ready/valid half, and construct `.fwd_t`/`.fb_t` inline only
where a real hw_func port actually needs it — or, better, use the compound-Wire sugar below,
which keeps the two halves as one Wire instead of two independently-named globals.

**`Wire[SomeInterface]` — the bare `@interface` class itself, not `.fwd_t`/`.fb_t`/`.stream_t` —
is sugar for a single compound Wire holding both halves.** A global stream+ready pair used to
require two separate globals (`foo: Wire[some_if_t.stream_t]` plus `foo_ready: Wire[uint1_t]`),
disconnected in name even though they're one logical port. `@interface` derives a fourth
attribute alongside `.fwd_t`/`.fb_t`/`.stream_t` — `.wire_t` — a flat, non-directional struct
with one field per interface field (`Feedback[T]` fields unwrapped to plain `T`, exactly like
`.fb_t` unwraps them; direction only matters at a real port crossing, and a Wire is not one).
A field that is itself an interface holds that interface's `.wire_t`, and an array of
interfaces an array of its `.wire_t` of the same shape, so a nested interface keeps both
halves (`interface._wire_field`).
`_discover_global_wires` recognizes a bare interface class in `Wire[...]`'s inner ctype
(`is_interface(t)` true, i.e. `_pypeline_is_interface` set but no `_pypeline_interface_role`)
and substitutes `.wire_t` transparently, also as the leaf element of an array at any depth
(`Wire[some_if_t[2][3]]` is `Wire[some_if_t.wire_t[2][3]]`; `pypeline._map_array_leaf`
rebuilds the dimensions in C order) — `Wire[some_if_t.fwd_t]`/`Wire[some_if_t.fb_t]` stay
banned exactly as above, as an array's leaf element too (`_array_dims_and_leaf`); only the
bare class gets the sugar. Because `.wire_t` is built via the same
`struct(NamedTuple(...))` call `.fwd_t`/`.fb_t` already use, it is an ordinary `@struct` once
derived and gets full flattened multi-writer support for free — `foo_if.stream` written by one
function, `foo_if.ready` written by another, both read by a third, no new flattening logic
needed. Elaboration and native sim's module scan and per-function wire rewriting use
the shared `pypeline._wire_ann_inner_ctype(ann)` helper. When normalization changes
the inner type, `_discover_global_wires` records a copy of the annotation. This keeps
the original module annotation available to other readers.

A function annotated with a whole `@interface` is an **interface function**: its body wires
only the feedforward direction. `make_hw_func_from_interface_func(f)`
(`include/pypeline/interface_func.py`) runs at import time, analyzes `f`'s AST, and
**generates real source** for an ordinary reverse-threaded `@hw_func` (plus its port struct),
which it `exec`s into a synthetic module registered in `sys.modules` + `linecache`. Both
native simulation and elaboration consume that one artifact, so they cannot disagree.
Statements are emitted from templates or copied verbatim with `ast.get_source_segment`.

The constructor returns the generated callable itself and memoizes that
callable, not a `(function, type)` pair. Its `.return_t` exposes the generated
port struct. Nested interface-function compilation consumes the same callable.
User annotations such as `Feedback[stage.return_t]` resolve to the original
annotated type before elaboration; the metadata introduces no hardware port.

**Port introspection is structural, not name-based.** A port's two halves share a name across
args and return fields; whichever side holds the feedforward half sets the direction
(`callee_ports`). A `ready_for_<name>`-style prefix convention would not generalize —
wireguard's `chacha20_fsm` mixes `ready_for_from_pipeline` (prefix) with `to_pipeline_ready`
(suffix) — so pairing instead goes by the port's own name plus the interface the two halves
derive from. Because of that, port names are arbitrary and hand-written modules, generated
modules, and multi-output modules all introspect identically.

Declaring only one half of a port is a **hard error** that names the port and the missing side.
Without this check, that shape — an interface-typed `axis_in` next to a leftover scalar
`axis_in_ready` — would be half-recognized and then fail much later with an unrecognizable
message (or, worse, silently drop the reverse connection). The diagnostic *quotes* a likely legacy scalar
(`<port>_ready`, `ready_for_<port>`, `<port>_rdy`) to say what to replace, but no affix is ever
consulted to decide a connection; reviving a naming convention was considered and rejected.

That error fires at *composition* (`callee_ports`, reached only when an interface function
instantiates the module). A complementary, earlier signal lives in `pypeline.py`'s `@hw_func`
itself: `_check_partial_interface_ports` raises `InterfacePortError` at decoration time for a
signature that declares one half of a port without the other, catching it even for a module no
interface function has composed yet -- also a **hard error**, not a warning. It also rejects an
argument and a return field of one name that don't pair: one half on both sides, halves of two
interfaces, or array ports of different dimensions. Halves compare by type name
(`_is_other_half`), so two `make_stream_interface(T)` calls with the same `T` pair, and arrays of
halves count at any depth (`_nested_interface_half`). What a call gives a port is checked too:
`FuncElaborator._check_port_argument` refuses a struct of another type, such as the value of a
whole interface wire, whose port map would join two record types in the VHDL. It covers a half
nested in an argument built in the call, and plain struct arguments. For interface ports, native
simulation makes the same check in `_check_port_value`, and `port_argument_message` gives both
their text. The identical shape
is legitimate for a valid-only stream, but that case does not overlap with the check at all:
a valid-only signal is built with `make_stream_t`/`axi.make_axis_t` (`dsp/fir.py`'s
`handshake="valid_only"`, the dwidth chunk helpers), which is a genuinely one-directional plain
struct with no `@interface` and no reverse half to omit, so the check's own
`_pypeline_iface_derived`-based exemption for one-directional interfaces covers it structurally
-- there is no suppressible-warning escape hatch to reach for. Both checks (`callee_ports` here
and `_check_partial_interface_ports`) also warn -- non-fatally -- when a paired port name doesn't
end in `_if`, the codebase-wide naming convention for a port that shares a name between an arg
and a return field. `pypeline._struct` warns the same for any struct field holding a half: a
return field, or a field of a struct that carries ports, such as a memory map's inputs.
`interface()` warns for an `@interface` field holding an interface (in a `Feedback[...]`, an
array of any depth, or both), and `make_hw_func_from_interface_func` for an
interface function's interface parameter. `_discover_global_wires` has
`pypeline.lint_global_interface_name` warn for a global `Wire`, `Input` or `Output` holding a
whole interface (its `.wire_t` or the `@interface`, or an array of one; a half is an error
there): it reads the declaration from source, so the warning names the declaration's line
itself, through the module's warning registry, and a second scan of one loaded module doesn't
repeat it (a design `PARSE_FILE` executes again for another pass warns again, as its field
lints do). Native simulation doesn't scan the declarations' source and doesn't lint globals. Each
name warns once, where it is written: the
structs an `@interface` derives (its halves and `.wire_t`, stamped
`_pypeline_named_by_interface` before `struct()` sees them) take their field names from the
`@interface`, and the module an interface function generates is built with the lint silenced,
since its port names are the parameters, `@interface` fields and callee ports linted already.

**Array ports (fan-out).** A port may be `T[n]` where `T` is a derived half, paired with the
other half's `T'[n]` under the same name. Each element is an independent interface: producers
and consumers are tracked per element (`var.field[i]`), each element must be consumed exactly
once, and the reverse array is assembled into a local immediately before the call. This is what
`make_axis_broadcast_interlock` exposes, and it is the only supported way to fan out an
interface. Array ports are output-side only — an array input port raises, since there is no
body syntax that could build an array of interface values.

**Naming determinism.** The following names are internal generated-Python/logical keys.
The generated function and result record separately retain the original interface
function's `NameInfo`, so their VHDL names describe that source and its parameters
rather than generated module boilerplate. The suffix includes a typed parameter
digest to distinguish values with the same readable encoding.

The generated function and struct names fold in a factory-parameter
suffix (`capture_factory_args` + `encode_param_value`, the same mechanism `_canonical_func_name`
and `@struct` use — see [PY_TO_LOGIC_DESIGN.md's Canonical function name
format](#closure-factory-pattern)), so an interface function defined inside a factory is named
for that factory's REAL parameter values. Without it, `make_encrypt_dataflow_core(A)` and `(B)`
produce identical canonical names for different hardware. The frame walk (`_factory_suffix`)
skips this module's own frames so a nested interface function still resolves to its real factory
rather than to the pass. A long suffix (`_MAX_SUFFIX_LEN`, 96 chars) is collapsed via the shared
`pypeline.collapse_overflow_name` (readable prefix, trimmed to a `_` boundary, plus a hash of the
full suffix — not a bare hash) — the generated module's name becomes a *directory* name during
synthesis, and a factory with many parameters (`dsp/fir_interp`) overflows the filesystem limit
otherwise.

Every name the pass introduces (injected type aliases, feedback locals, the function and its
struct) also carries an 8-hex tag derived from the interface function's module + qualname +
factory suffix — `_Emitter.gensym` puts it LAST (`{hint}{n}_if{tag}`, not `if{tag}_{hint}{n}`),
so the readable part of every name it mints leads. Two generated modules would otherwise both
define `if_t1`, `if_t2`, … — and because `_elaborate_live_func` merges `{**func_own_globals,
**self.module_globals, **closure_ns}`, a *caller's* globals outrank the callee's own, so a
generated module calling another generated module would then resolve the caller's
same-numbered type, silently giving a local the wrong port type — surfacing only as an
unrelatable "Cant support this assignment in vhdl?" during VHDL writing. Interface functions
nest in real designs (wireguard's
dataflow cores call `poly1305_mac_instance`), so the tag is load-bearing, and being a hash of
identity it keeps generated source byte-identical across runs.

The generated module's own instantiation function is named directly —
`{orig.__name__}{suffix}_if{tag}` — rather than through `gensym`'s counter (the tag alone already
guarantees global uniqueness; there is exactly one such function per generated module), and the
synthetic module filename registered in `linecache`/`sys.modules` is
`ifgen_{orig_module}_{orig_name}_if{tag}.py` rather than the older
`pypeline_interface_func_gen_{fname}.py`. This filename is embedded (via
`PY_TO_LOGIC._loc_str`, see [Source Location String](#source-location-string)) into every
instance name inside the generated module, so shortening it
directly shortens every hierarchy path under that interface function — e.g.
`if8040c842_decrypt_dataflow_core_077e07da383ed36e_inst18` (hash-first, a stale `_inst18`
gensym-counter suffix, `pypeline_interface_func_gen_` boilerplate) becomes
`decrypt_dataflow_core_if8040c842` (readable, no counter, no boilerplate).

**Subscripted annotations on factory-local types.** A name used only inside an annotation is not
captured as a closure cell, so `axis_out: axis_fb_t[n]` cannot be re-evaluated during
elaboration. The port takes the already-resolved array type from `__annotations__` instead
(see **Port types** under [Specialised Functions](#specialised-functions)).
`pypeline.py`'s `_build_reg_sim_func` does the same on the simulation side: it substitutes
the pre-resolved annotation objects into the AST it re-`exec`s.

**The wiring rule.** Calls are emitted in source order over the full dataflow graph; an edge
gets a `Feedback[T]` iff the value's source is emitted *after* the destination consuming it.
This is direction-agnostic — it fires on a reverse edge (ordinary backpressure) and equally on
a feedforward edge, which is what makes FSM+datapath loops expressible (wireguard's
`chacha20_instance` / `poly1305_mac_instance`, whose two hand-threaded `Feedback`s the pass
now reproduces exactly).
A plain value follows the same rule. `first_def` records where the body first assigns each
local and the hardware type that statement writes for it: an annotation, a type's constructor,
or the return type of a hardware function (`AUTO_PIPELINE` and `AUTO_FSM` wrappers included),
whose interface ports are left out. `_FeedPlainBack` replaces a read, in a call argument or a
plain statement, at or before that position by a `Feedback[T]` of the value's own type, and
raises if no hardware type is written. A read after it stays direct. A call's result with no
interface port in it is a plain value, even when the callee has an input port (one without a
reverse half).

**Keyword arguments at call sites.** Both an interface function's own body (calls compiled by
`make_hw_func_from_interface_func`) and ordinary submodule calls elaborated directly by
`PY_TO_LOGIC` accept keyword arguments, mirroring Python's own binding rules: positional args
fill the callee's caller-visible parameters left to right, keyword args bind by name, and the
two may be mixed. An unknown name, a name bound both positionally and by keyword, a missing
required argument, or `*args`/`**kwargs` unpacking is a clear error naming the callee and the
call site — not a downstream `KeyError`.

- In `interface_func.py`, `_bind_call_args` does this for calls inside an interface function
  body. Only a callee's feedforward parameters (`fwd_params`) are caller-suppliable; the reverse
  halves of its output ports (`fb_params`) are synthesized by the pass, so naming one by keyword
  is rejected. This is a source-parsing change only — the *generated* call
  ([interface_func.py:~750](../include/pypeline/interface_func.py)) is still emitted
  positionally in callee-declaration order regardless of how the caller wrote it, so native sim
  and VHDL elaboration consume an unchanged artifact either way.
- In `PY_TO_LOGIC.py`'s generic submodule-call elaborator (`_elab_call`), positional
  arguments bind in port declaration order. Keyword arguments match the exact source names
  recorded by the callee's `_setup_inputs`. The same mapping gives the emitted port and
  allows duplicate checks across positional and keyword arguments. This matters because a
  purely positional binding
  (`zip(expr.args, callee_def.inputs)`, ignoring `expr.keywords` entirely) would leave a
  keyword-argument call's matching input ports with no driver, surfacing much later and
  unrelatably as a `KeyError` in `TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE`'s `wire_driven_by` lookup
  (duplicate-submodule detection, `LOGIC.TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE`) — a Layer-2-only failure, invisible to
  native sim (Layer 1, plain Python, which always handles keywords) and only reachable once
  auto-pipelining/VHDL generation actually walks the wiring. A purely positional `zip` produces
  exactly this failure on wireguard's `chacha20_pipeline_shared.py`'s
  `pipeline_func(stream_in=..., stream_out=...)` call: `stream_in` would have no driver.
  `keyword_call_test.py` checks all-keyword, reordered, mixed and renamed-parameter calls
  in native and GHDL simulation. `keyword_call_error_test.py` checks misspelled keywords,
  duplicate binding and parameter declarations that collide after sanitization.
- After binding, `_elab_call` fills each input still without an argument from the callee's
  Python signature default (read from the live callable in `pypeline_entity_callables`
  under the original name recorded for the port), as native sim does. The default is
  lowered like a literal argument. A missing argument with no
  default, or a default that is not an int or str constant, is an `ElaborationError`
  naming the argument as the Python parameter (`report`, not its port `report_v`); an
  undriven input otherwise surfaces as the same trimming `KeyError`.
  Regression tests: `hw_func_default_arg_design.py` (`elab`) and
  `hw_func_default_arg_error_test.py` (`elab_introspect`).

**Core touchpoints.** Interfaces are library-level, but three small changes were needed:

1. **Top-level sweep skip (Step 5 of `PARSE_FILE`).** A raw interface function sits at module
   level with a body that omits its callees' reverse args, so it is not directly elaboratable.
   The unconditional sweep skips any function whose annotations include a whole `@interface`,
   the same way `@sim_output`/`@sim_input` are skipped. Only the generated function elaborates
   (reached on demand via `_elaborate_live_func`).
2. **Struct discovery (`_register_struct_recursive`).** An `@interface` is a NamedTuple
   subclass, so module-namespace discovery would otherwise register it as a hardware struct —
   but its `Feedback[T]` fields have no C type. Interfaces are skipped; only their derived
   one-directional structs are real.
3. **`@struct` validation (`pypeline.py`).** A plain struct has one direction, so a
   `Feedback[...]` field or a whole interface inside it is meaningless and is rejected at
   declaration rather than producing a nonsense C type name that fails later in VHDL writing.
   (`_FeedbackType` also gained a `__call__` so `typing.NamedTuple`\'s `_type_check`, which
   only requires `callable()` before Python 3.11, accepts `Feedback[T]` as a field annotation
   on Python 3.10.)

**Rejections.** Straight-line wiring only: `if`/`match`/`for`/`while`/`with` and conditional
expressions raise; interfaces are point-to-point so fan-out of one interface, dangling outputs,
input-to-output bypass, and use of an interface value outside a module call all raise with a
specific message, and so does a plain value read before it exists whose type isn't written. A
plain statement *may* read a non-interface field off a call result (a status
flag, a count) — only the interface ports themselves are off limits — and every plain field of a
return bundle must be assigned. Modules whose reverse signal is computed from state stay
hand-written; the pass wires such modules together rather than replacing them.

**Crossing the two styles.** Both directions are ordinary. A hand-written `@hw_func` or `@MAIN`
instantiating a generated instance matches nothing by name — it is a plain hw_func call, whose
port shape is: args = params (interface ones as their feedforward half) then one feedback-half
arg per output port; return = feedforward half per output port, then plain bundle fields, then
feedback half per input port. Going the other way, a hand-written module becomes callable by
declaring both halves of each port under the port's name; its body keeps computing `.ready`
explicitly.

**Caveat for port renames.** Interface port names become VHDL identifiers, so they can collide
with other VHDL names — notably enum literals (a port named `poly_key` collided with the
`POLY_KEY` member of a `chacha20_state_t` enum, which Vivado resolved to the literal). Such
collisions are invisible to native sim and to elaboration; only real synthesis catches them.

Tests: `inst/interface_test.py` (the primitive, on a deliberately non-stream interface),
`inst/interface_func_test.py`, `inst/interface_func_loop_test.py`,
`inst/interface_func_plain_loop_test.py` (plain backward edges: fields, whole results,
constructors, typed locals, `AUTO_PIPELINE`),
`inst/interface_boundary_test.py` (both style crossings + plain signals across them),
`inst/interface_array_port_test.py` (array fan-out through the real axis broadcast),
`inst/interface_mixing_rules_test.py` (the hard errors, plain-statement rules, factory naming).


## Char Array Support

Unlike enum types, char arrays need **no discovery/registration pass** — `"char[16]"` is
already a self-describing C-type-string, exactly like `"uint8_t[16]"`, so no out-of-band
side table (`enum_info_dict`-equivalent) is needed. `char_t[N]` rides the existing
array/struct machinery unmodified for struct fields, function params/returns, and nested
arrays. The only new elaboration code is string-literal-initializer support and the
`strlen()` builtin, both described below.

### String Literal Initializers

`name: char_t[16] = "hello"` (a bare Python `str` constant used where a char/uint8_t array
is expected) is handled by `FuncElaborator._elab_str_literal(py_str, target_ctype,
ast_node)`, which builds a **single CONST wire**, mirroring PipelineC's C frontend exactly
(`C_TO_LOGIC.NON_ENUM_CONST_VALUE_STR_TO_LOGIC` / `LOGIC.BUILD_CONST_WIRE`) rather than
per-character wires:

```python
const_wire = f'{LOGIC.CONST_PREFIX}"{py_str}"_{coord_str}'
```

The literal's text — with its surrounding quote characters preserved, matching how a C-AST
string constant's `.value` already includes them — lives directly in the wire name. The
shared backend's `GET_VAL_STR_FROM_CONST_WIRE` (`LOGIC.py`) recovers it later by
splitting on `"_"` and taking the first token, so **no new value-decoding code is needed
on the Pypeline side at all**. Known bug ([#356](https://github.com/JulianKemmerer/PipelineC/issues/356)), shared by both front ends (same recovery
function): a literal containing `"_"` is cut at the first `_` on readback, which also drops
its closing quote, so the emitted VHDL does not compile (`to_byte_array("ab, 8)` for
`"ab_cd"`). It is not worked around.

**Zero-padding is free.** When `target_ctype` is known (e.g. the declared type of the
variable/field/param being assigned), the CONST wire's `c_type` is set to `target_ctype`
directly rather than the literal's own inferred length — this is the same
`known_c_type`-override trick `NON_ENUM_CONST_VALUE_STR_TO_LOGIC` already uses. Downstream,
`VHDL.py`'s `to_byte_array(s, size)` helper already zero-initializes its full `size`-length
output before copying in the literal's own characters, so a 5-character literal assigned
into a declared `char[16]` is zero-padded entirely by existing, unmodified backend code.
Elaboration raises `ElaborationError` if the literal is longer than the declared target
array (checked explicitly, since the VHDL backend has no bounds check of its own here).

Four call sites hook into `_elab_str_literal`, all of which already have the target ctype
in scope: `_elab_ann_assign` (annotated local declaration), `_elab_assign` (plain
reassignment of an already-declared var), `_elab_return`, and the argument-passing loop in
`_elab_call` (a string literal passed directly as a call argument, e.g.
`print_3x3("Current:", ...)`). Because `_elab_str_literal` returns a `(wire, type)` pair —
the same shape `_elab_expr`/`_elab_python_value` return — it drops directly into each call
site's existing `_write_ref`/`input_ports` plumbing with no per-leaf writes or scratch
variables needed.

**Known limitation — `Reg[T]` initializers** ([#357](https://github.com/JulianKemmerer/PipelineC/issues/357)): `Reg[T]` where `T`'s leaf element type is
`"char"` cannot have *any* explicit initializer (int, list, or string) — see
[pypeline_DESIGN.md's Char Array Support section](pypeline_DESIGN.md#char-array-support)
for why (a pre-existing `VHDL.py` bug in the Python-value register-init path, independent
of this feature). `_elab_ann_assign` raises a clear `ElaborationError` for this case;
zero-init (`Reg[T]` with no `=`) is unaffected. The C front end reaches the same bug
unguarded: `static char c = 65;` emits `character'pos('65')`, which GHDL rejects, while
`static char c = 'A';` works.

### `strlen()` Builtin

`FuncElaborator._elab_strlen_call(expr)` handles calls to a function literally named
`strlen`, dispatched from `_elab_call` before the `_BIT_MANIP_FUNC_NAMES` check (`strlen`
is Pypeline-local, not inserted into that `pypeline.py`-owned frozenset). Unlike bit-manip
builtins, it builds no submodule instance — it's a **pure elaboration-time constant**,
exactly like an integer literal:

```python
_, arg_type = self._elab_expr(expr.args[0])   # only the type is used, not the wire
n = _array_first_dim(arg_type)
out_type = _infer_const_ctype(n)               # reuses the same width-inference rule
                                                # as plain int literals
```

This mirrors `C_AST_STRLEN_FUNC_CALL_TO_LOGIC` exactly: the result is the array's
*declared capacity* (`n`), not a runtime scan for a NUL terminator or content length —
`strlen()` on a `char_t[16]` holding `"hello"` returns `16`, not `5`. Works for any array
type, not just char arrays, matching the C frontend's own genericity.

### Conditional Type-Driven Code

Because closure variables are real Python objects at elaboration time, hardware functions
can branch on type properties — this is evaluated completely at elaboration time:

```python
def types_test_foo(point: point_t) -> point_t:
    rv: point_t
    if point_t.style == "array":        # _try_eval_const → True or False → branch elimination
        for i in range(point_t.dim_size):
            rv.dim[i] = point.dim[i]
    else:
        for f in point_t._fields:
            rv[f] = point[f]
    return rv
```

Only the taken branch's hardware is emitted; the other branch produces no Logic() nodes.

---

## Registers (`Reg[T]`)

A local variable annotated `Reg[T]` declares a hardware register — a value that persists
across clock cycles. Its initial value is zero; an optional initializer expression gives
another. The initial value is the register's power-up value and the value a reset gives
it ([Resets](#resets-_assign_resets)).

```python
@MAIN
def accumulator(data_in: uint32_t) -> uint32_t:
    acc: Reg[uint32_t]       # register, initial value 0 (default)
    acc = acc + data_in      # read current value, compute next
    return acc

@MAIN
def counter_from_10() -> uint32_t:
    cnt: Reg[uint32_t] = 10  # register, initial value 10
    cnt = cnt + 1
    return cnt
```

Elaboration treats the annotation specially:

- A register read wire `acc` (type `uint32_t`) is added as a pseudo-input so the body can
  read its current value.
- A register write wire is the wire driven by the assignment to `acc`; it becomes the D
  input of a D-flip-flop in the generated VHDL.
- The return value is the combinational output, distinct from the registered state.

`Reg` is re-exported from `pypeline` as `_RegType`; `Reg[T]` uses `__class_getitem__` to
produce a typed register descriptor that `_elab_ann_assign` recognises.

A register is declared once: in the outer body or in a branch that a compile-time `if` or
`match` takes. For each declaration it reaches, `_elab_ann_assign` asks
`state_declaration_error` (`pypeline.py`), which native simulation calls too, so that both
raise the same `StateDeclarationError`. It passes whether the declaration is in an unrolled
loop (`loop_instance_prefix`), even one that runs once, or in a runtime branch
(`clock_enable_wires`, or `_runtime_match`, since a match's last case can need no mux), and
the line that first bound the name (`_declaration_lines`: a parameter, a local, a constant
or a loop variable). A declaration that a constant test skips is never reached, so each
branch of a compile-time `if` can declare the same name.

### Register Init Values

Four forms are supported for the optional initializer:

```python
cnt: Reg[uint32_t] = 10                          # scalar integer (or negative)
n:   Reg[int32_t]  = -5                          # signed scalar
buf: Reg[uint8_t[4]] = [10, 20, 30, 40]          # array — list of scalars
pt:  Reg[point_t] = {"x": 3, "y": 7}            # struct — dict-style
pt:  Reg[point_t] = point_t(x=5, y=2)           # struct — NamedTuple constructor
```

**Elaboration (`_elab_ann_assign`):** when `stmt.value` is not `None`, `_try_eval_const`
is called on the RHS. The result must be a plain Python value (`int`, `list`, `dict`, or
NamedTuple instance) — any `None` return triggers `NotImplementedError` ("Reg[T]
initializer must be a compile-time constant"). The evaluated value is passed to
`_declare_state_reg` as `init_py_val`.

**Storage:** `_declare_state_reg` sets `var_info.init = init_py_val` on the
`VariableInfo` object. `var_info.resolved_const_str` is not used on the Pypeline path
(left `None`).

**VHDL output (`VHDL.py` — `STATE_REG_TO_VHDL_INIT_STR`):** the dispatch chain checks
`isinstance(init, (int, list, tuple, dict))` before the C AST fallback and calls
`INIT_PYTHON_VAL_TO_VHDL_INIT_STR(init, c_type, ...)`:

- `bool` → `0` or `1` before scalar conversion, including each leaf of an aggregate
- `int` → `CONST_VAL_STR_TO_VHDL(str(init), c_type, ...)` — e.g.
  `signal cnt : uint32_t := to_unsigned(10, 32);`
- `list` / non-NamedTuple `tuple` → `(0 => val, 1 => val, others => null)` aggregate
- `dict` → `(field_a => val, field_b => val)` aggregate (unspecified fields → null)
- NamedTuple (has `_fields`) → same as dict using `_fields` order

`INIT_PYTHON_VAL_TO_VHDL_INIT_STR` mirrors `INIT_C_AST_NODE_TO_VHDL_INIT_STR` but
takes Python values directly and dispatches recursively on type, so nested
struct-of-arrays and arrays-of-structs are handled correctly. No existing C AST paths
are affected.

### Never-Written (Read-Only) Registers

A register may be declared with an init value and then only read — never assigned in the
function body. This is valid hardware: the register holds its power-on reset value every
cycle:

```python
@hw_func
def array_reg_read_init() -> uint8_t:
    buf: Reg[uint8_t[4]] = [10, 20, 30, 40]
    return buf[0]   # buf is never written — holds [10,20,30,40] forever
```

**VHDL behaviour:** The VHDL process always emits:
```vhdl
REG_VAR_buf := buf;          -- read current value into variable
-- (no pipeline stage writes REG_VAR_buf)
REG_COMB_buf <= REG_VAR_buf; -- write-back: holds value each cycle
```
The clocked process then does `buf <= REG_COMB_buf;`, making the register stable.

**Pipeline completion check (`AUTO_PIPELINE.py` — `GET_PIPELINE_MAP`):** The check iterates
`logic.state_regs` and requires each non-volatile register to be present in
`wires_driven_by_so_far` with a non-`None` driver. A register that was never written has
no `wire_driven_by` entry (because `_connect_final_state_wires` skips the connect when
`final_wire == reg_name`). The check allows this case:

```python
if global_wire not in logic.wire_driven_by:
    continue  # hold-value register — VHDL handles it via REG_VAR default
```

Without this exemption, an elaboration error like `"Pipeline not done global. buf"` would
be emitted at 5000 pipeline stages for any function with an unwritten register.

### Clock Enable and Function Calls

Any function whose `Logic()` contains registers — or calls functions that do, transitively
— requires a `CLOCK_ENABLE` input port. `LOGIC.LOGIC_NEEDS_CLOCK_ENABLE` determines
this recursively (with caching) by checking `logic.state_regs` and walking
`submodule_instances`.

When `_elab_call` elaborates a call site and the callee needs CE, the current CE wire
(`logic.clock_enable_wires[-1]`) is appended to `input_ports` as the `CLOCK_ENABLE` port
before passing to `_add_submodule_instance`. This produces a `inst____CLOCK_ENABLE` wire
connected to the appropriate gated CE signal.

**Example** — register inside a conditionally-called function:

```python
def accumulator(data_in: uint32_t) -> uint32_t:
    acc: Reg[uint32_t]
    acc = acc + data_in
    return acc

@MAIN
def ce_accum_test(sel: uint1_t, data_in: uint32_t) -> uint32_t:
    rv: uint32_t
    if sel:
        rv = accumulator(data_in)
    return rv
```

Elaboration of `ce_accum_test`:

1. `_elab_if` sees `if sel` → emits `true_ce = MUX(sel, CLOCK_ENABLE, 0)` and pushes it.
2. Inside the true branch, `_elab_call` for `accumulator` runs.
3. `LOGIC_NEEDS_CLOCK_ENABLE(accumulator_logic)` is True (it has `state_regs`).
4. `clock_enable_wires[-1]` is `true_ce` → `accumulator[...]____CLOCK_ENABLE` is wired to `true_ce`.
5. When `sel=0`, `true_ce=0` → `acc` does not update. When `sel=1`, `true_ce=CLOCK_ENABLE` → `acc` updates normally.

---

## Feedback Wires (`Feedback[T]`)

A local variable annotated `Feedback[T]` declares a **combinatorial feedback wire** — a
signal whose driver appears later in Python source order than its first use. This lets
feedforward function bodies describe reverse-direction signals without reordering code.

```python
@MAIN
def feedback_test(a: uint1_t, b: uint1_t) -> uint1_t:
    f: Feedback[uint1_t]   # declare feedback — NOT zero-initialised
    rv: uint1_t = f | a    # read f before it is assigned (uses base wire)
    f = ~b                 # driver of f resolved here
    return rv
```

Elaboration treats the annotation specially:

- A base wire `f` (type `uint1_t`) is added to the logic graph with **no driver** — unlike
  a normal local variable there is no `COMPOUND_NULL` zero wire. Reads of `f` before the
  assignment see this base wire directly.
- `f` is added to `logic.feedback_vars` (a `set` of names on the `Logic()` object).
- Assignments to `f` create alias wires in `wire_aliases_over_time` exactly as any other
  variable assignment.
- At the end of elaboration `_connect_final_state_wires` follows the alias chain and
  connects the final alias back to the base wire (`wire_driven_by["f"] = final_alias`).
  In generated VHDL, `f` is thus driven by `~b`; `rv <= f or a` reads the combinatorial
  value of `f`. Concurrent signal assignment in VHDL means source order is irrelevant.

Unlike `Reg[T]`:
- No flip-flop is inferred — the wire is purely combinatorial within one clock cycle.
- No zero-initialisation or power-on reset value.
- No clock-enable implications; `logic.uses_nonvolatile_state_regs` is not set.

Attempting to initialise a feedback wire at the declaration site is an error:

```python
f: Feedback[uint1_t] = x   # ElaborationError: Feedback wire 'f' cannot have an initializer
```

`Feedback` is exported from `pypeline` as `_FeedbackType`; `Feedback[T]` uses
`__class_getitem__` to produce a typed descriptor that `_elab_ann_assign` recognises,
mirroring the `Reg` / `_RegType` pattern exactly.

---

## Global Wires (`Wire[T]`)

A **module-level** variable annotated `Wire[T]` declares a named combinatorial wire that
is shared across multiple hardware functions. Unlike `Reg[T]` and `Feedback[T]`, `Wire[T]`
is valid **only at module (global) scope** — using it inside a function body is an
`ElaborationError`.

```python
main_a_in:  Wire[uint1_t]   # input into main_a
main_a_out: Wire[uint1_t]   # output from main_a

@MAIN
def main_a():
    main_a_out = ~main_a_in   # writes global; reads global

main_b_in:  Wire[uint1_t]
main_b_out: Wire[uint1_t]

@MAIN
def main_b():
    main_b_out = ~main_b_in

@MAIN
def a_b_connect():
    main_b_in  = main_a_out   # connect output of A into B
    main_a_in  = main_b_out   # connect output of B into A
```

### Discovery

`_discover_global_wires(tree, module_globals, parser_state, name_prefix=None)` scans
module-scope `ast.AnnAssign` nodes, including [conditional global declarations](#conditional-global-declarations),
for `_WireType` annotations. For each one a `LOGIC.VariableInfo()` is created (with `name` and
`type_name` set) and stored in `parser_state.global_vars[reg_name]`, where
`reg_name = f"{name_prefix}_{bare_name}"` if a prefix is given, else `bare_name`.
An initializer is an `ElaborationError` unless it binds a clock or reset.

`var_info.pipeline_timing` is set to `"volatile"` for `Wire/Input/Output[T, VOLATILE]`
and to `"aligned"` otherwise (C globals keep the `"legacy"` default). Every function's
`read_only_global_wires`/`write_only_global_wires` entry is this same object, and so is
the `_PYPELINE_READBACK` input. So the policy reaches each user unchanged.
`AUTO_PIPELINE.GLOBAL_WIRE_TIMING` reads it when a user function gets pipeline stages:
aligned wires are sampled with its arguments and published with its return value. See
[AUTO_PIPELINE_DESIGN.md](AUTO_PIPELINE_DESIGN.md#global-wires-in-pipelines). It is
deliberately not `is_volatile`, which also relaxes clock-crossing checks.

For the top-level design file, `name_prefix=None` (names used verbatim). For imported
sub-files, `name_prefix=actual_module_name` so all wires are registered under the
module-prefixed hardware name. See **Multi-File Import Support** for details.

Each declaration is also recorded in `parser_state.pypeline_module_wire_keys`, keyed
`(declaring module __name__, Python name) -> registered key`. Every resolver is handed
the Python name, never its VHDL-safe spelling: `_parse_ref_toks` resolves a reference's
base before renaming it. This registry, not `global_vars`, is what name resolution
consults (next section). Two sets record the same declarations for cheap first tests:
`pypeline_module_wire_names` (the Python names declared as wires in any module) and
`pypeline_wire_module_names` (the modules declaring them). A third,
`pypeline_bound_module_wire_names`, holds the names whose module global is the reset or
clock the wire is bound to ([resets](#resets-_assign_resets) below).

### Which names mean a wire

A bare name refers to a global wire **only inside the module that declares it**. This is
the same rule native sim follows: `_GlobalWireRewriter` only rewrites the names in the
function's own module `__annotations__`.

- `_resolve_global_wire(bare_name)` looks up `(self.module_name, bare_name)` in the
  registry. `self.module_name` comes from `FuncElaborator.scope_globals`, which holds
  only the names Python itself lets the function see: its module's globals plus its
  closure. `module_globals` can be wider: `_elaborate_live_func` merges the top design
  file's globals over a library function's own, so its `__name__` is the top module's.
  `_elaborate_live_func` therefore passes
  `scope_globals={**func_own_globals, **closure_ns}` explicitly.
- `_module_wire_key(holder, attr)` finds the module the expression `holder` holds
  (`_wire_module_of`, [wire access](#wire-access-in-hardware-function-bodies)), which
  must declare wires, then looks up `(module.__name__, attr)`. `attr` must first be
  one of the registered module wire names (`pypeline_module_wire_names`), a cheap
  test that most attribute accesses fail.
- `_parse_ref_toks` returns `(ref_toks, wire_key)`. Callers test `wire_key`, never
  `ref_toks[0] in parser_state.global_vars`.

Membership in the process-wide `global_vars` used to be the test. That silently made a
local `valid` in an unrelated helper module a **writer of the top design file's
`valid: Wire[T]`**, and native sim, which treats it as a local, never noticed. The same
went for a local spelled like a sub-file wire's registered key (`file_a_o`).

**Wire names are reserved in their module.** Pypeline has no `global` statement, so
inside the declaring module `acc = e` writes the wire and `acc` reads it. A *local
binding* of the same name is therefore ambiguous, and `_check_no_local_binds_wire_name`
(the first step of `elaborate()`) rejects it with an `ElaborationError`. A binding is any
of: a parameter, an annotated declaration (`acc: T = e`, `acc: Reg[T]`, `acc: T`), a
`for`/comprehension variable, a lambda parameter, a `:=` target, a `with`/`except ... as`
name, a nested `def`/`class`, or an import. The same applies to a name that is a
wire-declaring imported module (`def f(file_a: uint8_t)`).

The list comes from `pypeline._local_name_bindings`. Native sim raises
`pypeline.GlobalWireNameError` for the same set at decoration time, so in practice the
elaboration check fires only for bodies sim could not read. Plain, augmented and
unpacking assignments are **not** bindings: they are wire writes.

Before this check, the layers disagreed without any error:

| form | native sim | elaboration |
|---|---|---|
| `acc: uint8_t = x + 1` | wire write | `_declare_var` re-declared the wire itself (annotation's type, extra zeros driver) |
| parameter `acc` | reads the wire | reads the parameter |
| `for acc in range(3)` | reads the wire | constant loop variable |

### Read side — behaves like a module input

When a function **reads** a global wire (`main_a_in` on the RHS), the elaborator lazily
initialises it on first use, via `_declare_global_read_wire`:

- If this function's body pre-scan (`_prescan_written_globals`, see below) found that
  this function writes this wire *somewhere* in its body, delegates straight to the
  write-declaration path (`_declare_global_write_wire`) instead — though in practice
  written wires are already declared before the body is elaborated (see the hoisting
  note below), so this delegate is a belt-and-braces no-op via that function's
  already-declared guard.
- Otherwise: stores `parser_state.global_vars[name]` into
  `logic.read_only_global_wires[name]` (both point to the same `VariableInfo` object),
  adds the base wire to `logic.wires` / `logic.wire_to_c_type` with no driver, and adds
  `env[name] = (name, c_type)`.

Subsequent reads of the base name return the base wire directly, exactly like a module
input. Partial-path reads (`wire.field`, `wire[i]`) are handled by `_elab_ref_read`,
which calls the same lazy init if the base var is not yet in `env`.

### Write side — hoisted declaration, implicit zero-init or readback-init alias

Write-declaration is **hoisted**: `elaborate()` calls `_declare_global_write_wire` for
every wire in the pre-scan's written set *before* elaborating the body (sorted, for
canonical wire/alias naming), so the base wire and its implicit first alias exist from
function start — like a C global. This matters for a wire whose first textual touch
sits inside an `if` branch: pre-hoisting, the lazy mid-branch declare left the branch
merge with no pre-branch base value to mux against, and elaboration crashed with "No
covering wire found" at `_connect_final_state_wires`. (The lazy call sites in
`_elab_assign` remain, but hit the already-declared guard and return immediately.)

`_declare_global_write_wire`:

- No-ops if already declared (the hoist makes all later calls redundant).
- Errors if the wire is an `Input` (`Input[T]` is read-only).
- Stores `parser_state.global_vars[name]` into `logic.write_only_global_wires[name]`,
  adds the base wire to `logic.wires` / `logic.wire_to_c_type` with **no driver**
  (analogous to a module output port — the combinatorial driver is the final alias),
  and adds `env[name] = (name, c_type)`.
- Immediately creates an **implicit first alias**, via the same
  `_write_ref((name,), init_wire, c_type, node)` call any real write uses. What drives
  it depends on whether the pre-scan's *read* set also contains this wire:
  - **Write-only function**: zeros — a normal typed `0` constant for scalar wires
    (`LOGIC.COMPOUND_NULL` is not a legal RHS for a plain integer signal in the
    VHDL backend), the first member for an enum wire,
    `LOGIC.BUILD_CONST_WIRE(LOGIC.COMPOUND_NULL, ...)` for struct/array wires — exactly
    mirroring `_declare_var`'s treatment of a local variable's first declaration.
  - **Function that also reads the wire**: a fresh internal input wire
    `<name>_PYPELINE_READBACK` (single underscores — consecutive underscores are
    illegal VHDL), registered in `logic.read_only_global_wires` under that synthetic
    key (so the whole existing `global_to_module` record-field / entity read-stage /
    `LOGIC_NEEDS_GLOBAL_TO_MODULE` machinery feeds it for free) and recorded in
    `logic.readback_global_wires[name]`. The top level (`VHDL.py`) feeds it with
    zeros in this function's own driven regions and other writers' live values in
    foreign regions, so one init wire serves both "own read-before-write = 0" and
    "foreign leaf = other writer's value" with no own/foreign distinction needed
    during elaboration. For a single-writer wire the feed is all zeros — identical
    semantics to the zeros init.

The implicit first alias is what makes all of the following true, with **no special
casing anywhere else in the compiler** — they are ordinary consequences of the existing
alias-chain read machinery (`_read_ref` / `_find_covering_wire`, which already falls
back to the most recent covering alias — or the base wire itself if none covers a given
leaf):

- **Undriven leaves of a partially-written compound wire read as zero.** If the writer
  only ever assigns `main_a_out.x`, a read of `main_a_out.y` (from any function) resolves
  through the alias chain to the implicit init alias, since no later alias covers `.y`.
- **A writer's own read-before-write returns zero, not an error.** A read of `.x` before
  the writer's own assignment to `.x` resolves to the implicit init alias (the only alias
  that covers `.x` at that point in program order); the write afterward creates a newer
  alias that later reads (still within the writer) will find instead.
- **A writer reading a leaf another function drives sees that function's live value**
  (readback init: the covering alias reads the readback input, whose foreign regions
  the top level wires to the owning writers).
- **Conditional writes default to zero.** `if en: w.x = v` merges the branch's write
  against the pre-branch value — the implicit init alias — so the leaf lowers to
  `en ? v : 0` (or `en ? v : <foreign/readback value>` resolved per region at top level).

All real writes create further aliases in `wire_aliases_over_time` via `_write_ref`, as
for any variable — write-after-write and read-after-write both resolve through the same
temporal alias-chain lookup every local variable uses. At the end of elaboration
`_connect_final_state_wires` follows the alias chain to the *last* alias (whichever one
that is — the implicit init alias if the wire was never really written on some path, or
the most recent real write) and connects it back to the base wire
(`wire_driven_by[name] = final_alias`) — exactly like `Feedback[T]`. The write side is
completely unaffected by readback: the base wire still drives `module_to_global.<name>`.

### Const-path bypass

In `_elab_assign`, the early-return path that caches a pure-Python constant into
`const_env` is **skipped** for global wire names. This prevents `main_a_out = 0` from
being silently cached as an elaboration constant instead of driving the hardware wire.

### Pre-scan: `_prescan_written_globals`

Run at the top of `elaborate()`, right after `_check_no_local_binds_wire_name` and before
any statement is really elaborated. Because of that check, a name the pre-scan
classifies as a wire can never also be a local binding;
returns `(written, read)` sets of resolved global-wire keys, stored as
`self._written_globals` / `self._read_globals`. A side-effect-free `ast.walk` over the
function body (via the same `_resolve_global_wire` / `_module_wire_key`
helpers used for real, later, when each touch is actually elaborated):

- **written**: every `Assign`/`AugAssign`/`AnnAssign` write target rooted at a wire.
  Mirrors `_elab_assign`'s sim-input-return-value skip (`wire = some_sim_input_fn()`,
  the `@sim_input` return-value form, is a pure elaboration no-op and must not count
  as a write) so a design combining `@sim_input`/`@sim_output` with global wires
  isn't misclassified. `INTRF_ASSIGN` writes its destination, and its source only if
  that can carry feedback: `_peek_target_ctype` types the source path, so an element of
  an `Input` array or a forward-only part of a wire is only read. A source with a
  computed part, `w_if[name]`, that this walk can't type also starts the second walk
  below, which decides it.
- **read**: every wire-resolving `Name`/`Attribute` in `Load` context that is NOT
  merely the base chain of a write target. This distinction matters because Python
  puts the base `Name` of `w.x = e` in Load context — naive Load-scanning would
  classify every field writer as a reader (and give it a needless readback input).
  The scan first collects the identity set of target-chain nodes (excluding
  subscript index expressions, which are genuine reads — `w.arr[w.sel] = e` DOES
  read `w`), then counts the remaining Loads. `AugAssign` targets count as both
  written and read (`w.x += e` reads `w.x`).

That walk sees each node once, with no elaboration-time values bound, so it can't
resolve a wire whose module only such a value picks: `for module in MODULES:
module.port = x`, `MODULES[i].port` with `i` a loop index, `m = MODULES[0]` then
`m.port`. When the body holds such an access (an `Attribute` naming a module wire
whose holder the walk didn't resolve and isn't a plain global),
`build_time_statements` scans the body again as elaboration will run it: it binds
in `const_env` what elaboration binds there (a `for` target per element of a constant
iterable, a name assigned a constant, an augmented assignment to one), follows only the
branch a constant `if` takes, or the arm of an assigned ternary, unrolls a `while` while its
condition is constant, and follows the `match` cases that can run. A runtime `if`, a
non-constant iterable or a `with` body is walked once. The bindings are undone before the
pre-scan returns. Native simulation finds a function's declarations with the same walk
([Which declarations a function reaches](pypeline_sim_DESIGN.md#which-declarations-a-function-reaches)). It repeats
elaboration's `const_env` rules, so a new way for elaboration to bind a constant must be
mirrored there.

Every write site calls `_check_prescanned_write(name, target)`. A write to a wire the
pre-scan did not find would be declared in the middle of the body, where a branch can't
merge it and an earlier read has already declared the wire read-only, so the write
would be lost: it is an `ElaborationError` naming the statement. No source form reaches
it while the pre-scan mirrors elaboration; `global_wire_errors_test` reaches it with the
pre-scan stubbed out.

The written set drives the hoisted write-declaration in `elaborate()` (see "Write
side" above) and `_declare_global_read_wire`'s delegate; the read set decides whether
`_declare_global_write_wire` creates the `<name>_PYPELINE_READBACK` input. Both fix
the same class of ordering bug: without the pre-scan, a read that happened to come
first in program order was classified as a genuine cross-function global read
(`read_only_global_wires`) and a *later* write to that same name was then silently
dropped — `_connect_final_state_wires` never saw the write's final alias, so the
write vanished from the generated hardware with no error.

### `AugAssign` on ref targets (not just bare names)

`_elab_aug_assign` desugars `t = t op rhs`, reusing the same target AST node as both the
write target and the embedded read expression — safe because the elaborator dispatches
purely on node type, never `node.ctx` (Store vs Load is never inspected). This works
unmodified for `Attribute`/`Subscript` targets, including global-wire fields
(`main_a_out.x += ~main_a_in.x`), not just plain `Name` targets.

### Access records

Each function also records where its source touches each global wire:

- `Logic.global_wire_read_paths`: wire → {path tuple: `(src_file, line)` of the first read}.
  `_note_global_read` fills it from the source reads only: `_elab_ref_read` (which covers
  CONST_REF_RD and VAR_REF_RD reads), and the whole-wire reads in `_elab_name` and in
  `_elab_expr`'s module-qualified branch. The internal reads of `_connect_final_state_wires`
  and of branch merging are not recorded.
- `Logic.global_wire_write_locs`: wire → {path: `(src_file, line)` of the first write}.
  `_write_ref` and `_emit_var_ref_assign` fill it, next to `global_wire_driven_paths`. The
  implicit zero-init first write is not recorded.

A variable index records its constant prefix (`w.arr[i].x` → `("arr",)`). Unlike
`global_wire_driven_paths`, these hold both directions with source lines.

These per-function records are the front end's output. What reads them is one table,
`ParserState.global_wire_access` (`LOGIC.BUILD_GLOBAL_WIRE_ACCESS`): wire →
{function name: `GlobalWireUse`}, over the functions in the wire's `used_in_funcs` that
the Logic table holds. A `GlobalWireUse` copies, for one function and wire, its sorted
instances and the MAINs above them (`FuncToInstances`), whether it writes the wire
(`write_only_global_wires`, or a state register for C), whether it reads the wire itself
(`read_only_global_wires`), its `readback` input wire, its `driven` paths, the `dynamic`
flag, and the `write_locs` and `read_paths` of its source. `write_paths()` is every path
its source writes: the driven paths, plus the constant prefix of each variable-index write.
`LOGIC.GLOBAL_WIRE_WRITERS` and `GLOBAL_WIRE_READERS` list the uses of a wire that write
or read it; a writer that reads its own wire back is not a reader of the wire itself.

`PARSE_FILE` builds the table once, after trimming and before `_assign_clocks`, and
`_add_late_mains` rebuilds it for the MAINs it adds, so every check from `_assign_clocks`
on reads one answer to "who writes and reads this wire, and on which MAINs".
`_elaborate_live_roots` builds it for the native pipelined simulation's parser state. The
global instance and FIFO users, the clock assignment, the crossing check, the reset
checks and the global-wire rules below all read it, as do the top-level VHDL and the
diagram. The per-function records stay on `Logic` for what is one function's own
contract: its record ports, its purity and its timing alignment.
[Global instances and FIFOs](#global-instances-instf-fifot) find their users from it.

### Constraints

- `Wire[T]` inside a function body — `ElaborationError`.
- `Wire[T]` with an initializer at declaration — `ElaborationError`.
- Writing an `Input[T]` — `ElaborationError`.
- A local binding of a wire's name, or of a wire-declaring module alias, inside the
  declaring module — `ElaborationError` (see "Which names mean a wire").
- Binding a value that holds a wire-declaring module inside a runtime `if` or ternary
  — `ElaborationError` (see
  [wire access](#wire-access-in-hardware-function-bodies)).
- A write to a wire the pre-scan did not find — `ElaborationError`
  (`_check_prescanned_write`, see the
  [pre-scan](#pre-scan-_prescan_written_globals)).
- After all functions are elaborated, each global wire must appear in **at least one**
  function's `write_only_global_wires`; zero writers → `ElaborationError`. Multiple
  writer functions are legal iff their recorded driven paths
  (`Logic.global_wire_driven_paths` — static struct fields and constant array
  indices, any nesting depth) are pairwise non-overlapping across writers
  (`_check_no_overlapping_driven_paths`: conflict iff one path is a prefix of the
  other, `()` = whole wire conflicting with everything). Overlap →
  `ElaborationError` naming both functions and paths. A multi-writer wire written
  through a *variable* array index by any writer
  (`Logic.global_wire_dynamic_index_writes`) → `ElaborationError`.
- Each writing function must have exactly one instance in the fully-elaborated
  submodule hierarchy (`FuncToInstances[writer]` must contain exactly one key).
  Multiple instances would mean multiple hardware drivers for the same leaves →
  `ElaborationError`. Writers may sit anywhere in the hierarchy (helper functions
  called from a `@MAIN`), not only in `@MAIN` bodies.
- Global wires can be read from any number of functions (including non-`@MAIN`
  functions), including their own writer functions (see readback above).
- The writer function itself may also read the wire it writes (see "Write side" above) —
  this is not an error. Another writer function may write only leaves disjoint from
  this one's (the overlap rule above).

### Implementation mapping

| Concept | Storage |
|---------|---------|
| Discovery | `parser_state.global_vars[name]` → `VariableInfo` |
| Read registration | `logic.read_only_global_wires[name]` (same `VariableInfo`) |
| Write registration | `logic.write_only_global_wires[name]` (same `VariableInfo`) |
| Base wire | `logic.wires`, `logic.wire_to_c_type` (no driver) |
| Alias chain | `logic.wire_aliases_over_time[name]` |
| Final connection | `_connect_final_state_wires` → `wire_driven_by[name] = final_alias` |
| Source accesses | `logic.global_wire_read_paths[name]`, `logic.global_wire_write_locs[name]` |
| Who writes and reads a wire | `parser_state.global_wire_access[name]` (`GlobalWireUse` per function) |

`Wire` is exported from `pypeline` as `_WireType`; `Wire[T]` uses `__class_getitem__`
to produce a typed descriptor, mirroring the `Reg` / `Feedback` pattern exactly.

---

## Global I/O (`Input[T]` / `Output[T]`)

`Input[T]` and `Output[T]` are **module-level** annotations that declare top-level
design I/O ports. They follow the same elaboration path as `Wire[T]` with two
extra effects:

- `Input` names are added to `parser_state.input_wires` (a set already defined on
  `LOGIC.ParserState`)
- `Output` names are added to `parser_state.output_wires`

```python
global_in:  Input[uint1_t]
global_out: Output[uint1_t]

@MAIN
def global_io_test():
    global_out = ~global_in
```

### I/O Port Names Have No Module Prefix

`Input[T]` and `Output[T]` are **boundary ports** — globally unique by definition, like
an FPGA pin or top-level VHDL entity port. They are stored in `parser_state.global_vars`
under their **bare name only**, with no module prefix. This contrasts with `Wire[T]`,
which gets the `{module_prefix}_{bare_name}` namespace-isolating prefix.

This means `uart_rxd_out: Output[uint1_t]` declared in `board/arty/usb_uart.py` appears in
the VHDL entity as port `uart_rxd_out`, the name the board's constraints file uses.

A uniqueness check is enforced: if a bare I/O name is already registered in
`parser_state.global_vars`, `ElaborationError` is raised. This prevents accidental
shadowing between files.

### Discovery

`_discover_global_wires` (called in `PARSE_FILE`) scans module-scope
`AnnAssign` nodes for `_InputType` or `_OutputType` annotations. For
each one a `VariableInfo` is created and stored in `parser_state.global_vars`, and
the name is added to `parser_state.input_wires` or `parser_state.output_wires`.

### Read side — `Input[T]`

Identical to `Wire[T]` reads: lazy init via `_declare_global_read_wire`, which
populates `logic.read_only_global_wires[name]` and adds the base wire with no driver.
Any function may read an `Input[T]` wire.

### Write side — `Output[T]`

Identical to `Wire[T]` writes: lazy init via `_declare_global_write_wire`, which
populates `logic.write_only_global_wires[name]` and adds the base wire with no driver.
`_connect_final_state_wires` connects the final alias back to the base wire at the
end of elaboration, exactly as for `Wire[T]`.

### Constraints

- `Input[T]` is **globally read-only**. Any attempt to write it causes an immediate
  `ElaborationError` in `_declare_global_write_wire` (before `read_only_global_wires`
  conflict check, keyed on `parser_state.input_wires`).
- `Output[T]` follows the same writer rules as `Wire[T]`: at least one writing function,
  each with exactly one hierarchy instance, with disjoint leaves when several writers
  split a compound port.
- Neither `Input[T]` nor `Output[T]` may appear inside a function body — `ElaborationError`.
- No initializer allowed at declaration — `ElaborationError`.

### Implementation mapping

| Concept | Storage |
|---------|---------|
| Discovery | `parser_state.global_vars[name]` → `VariableInfo` |
| Port set | `parser_state.input_wires` (Input) or `parser_state.output_wires` (Output) |
| Read registration | `logic.read_only_global_wires[name]` (same `VariableInfo`) |
| Write registration | `logic.write_only_global_wires[name]` (same `VariableInfo`) |
| Base wire | `logic.wires`, `logic.wire_to_c_type` (no driver) |
| Alias chain | `logic.wire_aliases_over_time[name]` (Output only) |
| Final connection | `_connect_final_state_wires` → `wire_driven_by[name] = final_alias` (Output) |

`Input` and `Output` are exported from `pypeline` as `_InputType` / `_OutputType`;
both use `__class_getitem__` to produce typed descriptors, mirroring `Wire` exactly.

---

## Global instances (`Inst[f]`, `Fifo[T]`)

A global instance, `alu0: Inst[f]` ([guide](pypeline_guide.md#instf--global-instances)),
and a global FIFO, `rx: Fifo[T] = global_fifo(n)`
([guide](pypeline_guide.md#fifot--global-fifos)), are each an ordinary compound global
wire plus a compiler-made MAIN that calls one module and binds the wire's paths to its
ports. A FIFO whose ends are on two clocks gets two MAINs and a clock crossing instead
([Async global FIFOs](#async-global-fifos)), and an instance whose hardware has a `split` may
get a MAIN per part ([Split instances](#split-instances)). Both annotations are `_GlobalInstType`s,
which are `_WireType`s
([`pypeline_DESIGN.md`](pypeline_DESIGN.md#instf--_insttype--global-instances)), so
discovery, elaboration, the multi-writer rules, readback and the VHDL top treat the wire
like any other. Several functions write it: the users drive the inputs (a FIFO's
producer `wr.stream`, its consumer `rd.ready`), and the MAIN drives the outputs (a FIFO's
`wr.ready` and `rd.stream`). Each reads the leaves the others drive through its
`<name>_PYPELINE_READBACK` input.

| | `Inst[f]` | `Fifo[T]` |
|---|---|---|
| declaration in `ParserState.pypeline_global_insts` | `GlobalInstDecl` | `GlobalFifoDecl` |
| its MAIN | `<key>_INST`, registered at PARSE_FILE Step 6.1 | `<key>_FIFO`, added by `_check_global_insts` after clock assignment; across clocks, `<key>_FIFO_wr` and `<key>_FIFO_rd` |
| the MAIN's clock | assigned: a bare MAIN that `_assign_clocks` reaches through the wire | its ends' clock (each side MAIN its end's); clock assignment does not pass through the wire (`joins_clocks` False) |
| the MAIN's `func_no_added_latency` reason | `"global instance"` | `"global FIFO"` |
| a handshake user's reason | `"global instance handshake"` | `"global FIFO handshake"` |
| users | the Wire rules, leaf by leaf | one function, with one instance, per end |

### Instance discovery

`_discover_global_wires` registers an `_InstType` or `_FifoType` declaration like a `Wire`
(module-prefixed key) and adds its declaration to `ParserState.pypeline_global_insts`:
key, Python name, annotation, initializer, the declaring module's globals, file and line,
`main_name` (the key plus `ann.main_suffix`) and its MAIN's no-added-latency reason
(`ann.kind_name`). A `GlobalFifoDecl` also holds `kind` (`global_fifo`,
`global_sync_fifo`, `global_async_fifo` or `module`), `n` and `data_t`. Every
declaration has `main_names`, the MAINs that hold its hardware (`[main_name]` until an
async FIFO sets its two side MAINs, or a split instance its parts'), `unreset_mains`, those of
them that no reset resets, `label_name`, its name in messages and reports, and `crossings`,
an async FIFO's `FifoCrossing`s. `describe()` gives the report name,
`global instance alu0 [top.py:5]` or `global FIFO rx [top.py:14]`, and
`label(path, names)` a recorded path as the user writes it. An `Inst[f]` with an
initializer is an `ElaborationError`, and so is a `Fifo[T]` without one (or with a value
that is neither a `_GlobalFifoInit` nor callable). The local-annotation ban covers both,
`Inst[f]` with its own message.

Discovery only records declarations: `ELABORATE_LIVE_ROOTS` runs it too, and must not
register MAINs.

`_elab_name` resolves a module's own wire (step 3) before its module globals (step 4):
a FIFO's name is also bound to its initializer at module level, and so is a
`make_clock` wire's.

### Instance MAINs: Step 6.1

`_register_global_inst_mains`, after Step 6's stubs and before Step 7, registers the MAIN of
each `Inst` declaration without a `split`. Registering it before context clock inference lets an `Inst` of
a function that reads `context.clock` inherit its users' clock
([Context-aware elaboration](#context-aware-elaboration)).
It resolves `decl.hardware()` (`ann.hardware`; a `GlobalInstError` becomes an
`ElaborationError` with the declaration's line), builds the MAIN with `decl.make_main`
(`pypeline._make_global_inst_main`, passing `top_level_module_globals` as `reserved`),
and calls `pypeline._register_main(main, None, "<key>_INST", decl.loc)`. It records
`func_no_added_latency["<key>_INST"] = "global instance"`. Step 7.2 then elaborates it as
a made MAIN with a bare rate, and the rest of PARSE_FILE treats it as a MAIN: the instance
walk, the AUTO_PIPELINE and `pipeline_latency` checks (of a call site inside it too),
trimming, the dangling check, the call graph, and clock assignment, which joins it with its
users through the wire ([Clock assignment](#clock-assignment-_assign_clocks)). Step 7.2's checks report a name some function already has.

### Checking users: `_check_global_insts`

`PARSE_FILE` calls it right after `_assign_clocks`, and so after trimming, before the
crossing check and the global-wire rule checks. The users of a declaration are the
functions, other than its own MAIN, whose uses in `global_wire_access`
([Access records](#access-records)) touch its wire. Paths are compared in the VHDL-safe
tokens the records hold (`_sanitize_ref_tok`: a port `out` is recorded as `out_v`), and
`_global_inst_py_names` maps them back for messages. `decl.check_users` raises an
`ElaborationError` naming the declaration, the functions and their first access lines:

- `Inst`: a user write that overlaps a leaf the instance drives
  (`_global_inst_driven_paths`: each leaf of an interface port's returned half and each
  plain output port), with a list of the inputs (`_global_inst_input_paths`, the leaves of
  each argument half). A leaf is a plain field; a field that is itself an interface half
  contributes its own leaves, and an array of them each element's, with the index as an
  int token (`_global_inst_leaf_paths` over `pypeline._interface_half_leaves`, the leaves
  the MAIN drives); users whose MAINs (the
  first element of each of their instance paths) and the instance's own MAIN are on more
  than one `(main_mhz, main_clk_group)`.
- `Fifo`, for each end `E`, whose users are those overlapping `(E,)` (`LOGIC.GLOBAL_WIRE_PATHS_OVERLAP`: one
  path contains the other): no user; more than one user; a user with more than one
  instance; a user driving the half the FIFO drives (`wr.ready`, `rd.stream`), a whole end
  or the whole wire. It returns `{end: (user, MAIN, 'file:line')}` for `wr` and `rd`.

Each user that both drives and reads one interface port with both halves is a handshake
user and gets the kind's reason in `func_no_added_latency`: in a pipeline the port's reads
would be sampled at the first stage and its writes published at the last. An
`AUTO_PIPELINE` call site whose target is a handshake user is an `ElaborationError` that
points to `make_stream_auto_pipeline`.

Then `decl.realize(parser_state, hardware, ends)` gives the `LateMain`s that hold each
declaration's hardware, and `_add_late_mains` adds them
([MAINs added after clock assignment](#mains-added-after-clock-assignment-_add_late_mains)).
An `Inst` gives none, its MAIN existing since Step 6.1, unless it has a `split`
([Split instances](#split-instances)). A FIFO decides its kind from its
ends' MAINs' clocks:

| Ends | `global_fifo` | `global_sync_fifo` | `global_async_fifo` | module initializer |
|---|---|---|---|---|
| one clock | FIFO MAIN | FIFO MAIN | error | FIFO MAIN |
| two clocks | async FIFO | error | async FIFO | error ("a single-clock module, which cannot cross clocks") |

A FIFO MAIN, `<key>_FIFO`, built from the same `decl.hardware()` with `decl.make_main`,
is a `LateMain` on its ends' clock, with reason `"global FIFO"` and owner
`"<describe()>: its FIFO MAIN"`. Each two-clock error names both ends' users, MAINs and
clocks, and adds a hint when one MAIN is bare: a bare MAIN does not take its clock
through a FIFO. Being in `main_mhz` makes either kind's MAIN name
protected in the emission registry. The global-wire rule loop then runs as usual: every
writer of an instance's wire has one instance, and the writers' regions are disjoint.

### Async global FIFOs

`GlobalFifoDecl._realize_async(parser_state, wr_clock, rd_clock)` builds a FIFO whose ends
are on two clocks as clock crossings of the back end's, each the shape of PipelineC's
`GLOBAL_STREAM_FIFO`: one for a `Fifo[T]`, and one for each stream of a `Fifo[X_if_t]`. A
`Fifo[T]`'s crossing is named `<key>_FIFO` (`decl.main_name`), which here is not a MAIN, and
an interface's `<key>_FIFO_<path of the stream>` (`bus_FIFO_lanes_if_0`). The path comes
after `_FIFO`, so that the name can't be another FIFO's `<key>_FIFO`.
`_add_fifo_crossing(parser_state, decl, crossing, data_t, impl, functions)` registers one,
a `FifoCrossing` of its name, its label in reports (`bus.lanes_if[0]`), its depth and the
MAINs that write and read it, and appends it to `decl.crossings`:

1. **The name.** It may not contain `_READ` or `_WRITE`:
   `LOGIC.CLK_CROSS_FUNC_TO_VAR_NAME` finds a crossing from its functions' names by
   splitting there.
   A name that a global wire or another crossing already has is an error too.
2. **The parts.** `pypeline._make_global_fifo_async_parts` builds the stubs
   `<key>_FIFO_WRITE_1` and `<key>_FIFO_READ_1` and the side MAINs `<key>_FIFO_wr` and
   `<key>_FIFO_rd`, with `top_level_module_globals` as `reserved`
   ([`pypeline_DESIGN.md`](pypeline_DESIGN.md#fifot--_fifotype--global-fifos)). An
   interface's come from the library (`_make_interface_ends`): the stubs of each stream
   from `make_interface_fifo_crossing`, and the MAINs are `decl.make_main` of a
   `make_interface_fifo_end`, whose port `end_if` is bound to the end `wr` or `rd`. A
   reversed stream is written in the `rd` end's MAIN and read in the `wr` end's.
3. **The crossing.** A `LOGIC.ClkCrossVarInfo` under the crossing's name: `flow_control`,
   the stubs as `write_read_funcs`, the MAINs that hold their calls as
   `write_read_main_funcs`, sizes 1/1, and
   `async_impl` from the initializer's `impl`. `global_vars[<name>]` is a
   `VariableInfo` of type `T[async_depth]`, from which the back end takes the data type
   and depth; `async_depth` is `n` rounded up to a power of two, at least 4. The
   global-wire rule loop in PARSE_FILE skips names in `clk_cross_var_info`.
4. **The stubs.** Each is elaborated by `_elaborate_function`, after
   `_check_function_name_free` (so a name some function
   already has is an error naming the FIFO), and tagged `is_clock_crossing` and
   `uses_nonvolatile_state_regs` before any call of it is elaborated. The side MAINs are
   elaborated later, by `_add_late_mains`, so each call site's `CLOCK_ENABLE` port and the
   cached `LOGIC_NEEDS_CLOCK_ENABLE` already see the tag. The second tag keeps the stubs
   from being sliced or synthesized alone: the `clk_cross` entity is their hardware. The
   crossing records the table keys the stubs got: a `Fifo[T]`'s are their names, and a
   library factory's have a digest after the name, which
   `LOGIC.CLK_CROSS_FUNC_TO_VAR_NAME` drops.
5. **The side MAINs.** Two `LateMain`s, `<key>_FIFO_wr` on the write clock and
   `<key>_FIFO_rd` on the read clock, reason `"global FIFO"`. `decl.main_names` is set to
   them.

The back end does the rest as for C: `VHDL.WRITE_CLK_CROSS_ENTITIES` writes
`clk_cross_<name>` with `xpm_fifo_async` or the built-in async FIFO
(`VHDL.CLK_CROSS_USES_XPM`), and the top connects the side MAINs' calls to it.

### Split instances

An `Inst[f]` whose `f` has a `split` ([guide](pypeline_guide.md#instances-on-several-clocks))
is a `SplitInstDecl`. Like a FIFO's, its MAINs are added after clock assignment, since its
users' clocks decide them:

1. **Its clock.** `_assign_split_clocks` finds it, within
   [clock assignment](#clock-assignment-_assign_clocks).
2. **Its users.** `check_users` makes an `Inst`'s check of driven leaves. Then it takes the
   ports apart into streams and plain values (`_inst_port_parts`, by
   `pypeline.interface_parts`), and finds the clock each is used on. Two clocks for one, and a
   plain value on another clock than the instance's, are errors.
3. **One clock.** `realize` gives the `LateMain` of the MAIN that the `Inst` would have
   without a `split`, `<key>_INST`, with the same hardware and VHDL. `split` isn't called.
4. **Several.** `_split_parts` calls `split(far)`, with the `_Clock` of each stream on another
   clock, and makes a `SplitPart` of each `pypeline.SplitInstPart` it returns.
   `_join_parts` walks the streams and plain values of every part's ports and joins each to
   the longest path that the part's `ports` gives for it, in the instance's ports or in a
   link. It checks that each of the instance's is in one part, of its type and direction,
   on the clock it is used on, and that each link has two ends of one interface, one writing
   and one reading (`_check_link`), on two clocks.
5. **Links.** Each is a `SplitLinkDecl`, a `GlobalFifoDecl` of a `Fifo[X_if_t]` that the
   compiler declares: a wire `<inst>_<link>` in the instance's module (`_add_global_wire`) and
   an entry in `pypeline_global_insts`. So its crossings, side MAINs, report rows, diagram
   node and path attribution are [a FIFO's](#async-global-fifos). Its `label_name` is
   `<inst>.<link>`, and its words per stream are `SPLIT_LINK_DEPTH`, or what `depths` gives
   (`words_of`).
6. **MAINs.** Each part's is `decl.make_main` of its hardware, `<key>_<part>_INST` or
   `<key>_INST`, with `joined` giving the wire path of each of its ports' parts: in the
   instance's wire, or at the link's `wr` or `rd` end.

Only the parts on the instance's clock are reset
([Resets](#resets-_assign_resets)). A word that one of them takes from a link during the
reset would be lost, so the link's ends on that clock move none until the cycle after it:
`holds_in_reset` makes `make_interface_fifo_end` build them with a
`running: Reg[uint1_t, RESET]` that gates the handshake. A `Fifo[X_if_t]` that the design
declares has no such gate: the function at its end, which the design resets or not, decides.

### Pipelines: `func_no_added_latency`

`ParserState.func_no_added_latency` (function → reason) is honored by
`Logic.CAN_HAVE_ADDED_LATENCY` and mirrored in `SWEEP.WHY_NOT_SLICEABLE`
([`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md#functions-that-take-no-added-latency)).
It holds every instance and FIFO MAIN and every handshake user. An AUTO_PIPELINE call
inside an instance's MAIN still gets its region's stages: the tag decouples the region
from the MAIN (`AUTO_PIPELINE.ADDED_LATENCY_BLOCKER`). `ELABORATE_LIVE_ROOTS` gives a
registered root marked `_pypeline_global_inst` the same reason, so native simulation's
`pipeline_latency` model aligns nothing around a `pipeline_latency` function inside an
instance (a `make_ram` instance, say), as the hardware does not.

### Which parts are FIFO-specific

Generating the MAIN (`_make_global_inst_main`), registering or adding it, the
instance-table walk, the access-record checks, the handshake rule, the sweep's path
ownership and the report name are shared by both kinds. What is FIFO-specific: the
`{wr, rd}` wire type and the binding of the module's two stream ports onto it
(`_stream_module_ports`), one user per end, building its MAINs only after clock
assignment, no clock assignment through its wire, the async branch
([Async global FIFOs](#async-global-fifos)), and its crossing-report row.

---

## Multi-File Import Support

Multiple design files can be organized like C's `#include` by using Python's `import`
statement. The top-level file imports sub-files, and the elaborator automatically
discovers and mangles all names from the imported modules.

**Only `import file_a` (qualified attribute access) is supported.**
`from file_a import *` is intentionally excluded: inside a function body, bare-name
assignments like `main_b_in = main_a_out` look like local Python variable creation to
the runtime, which would silently break the proto-simulation layer.

### Motivating example

```python
# file_a.py
i: Wire[uint1_t]
o: Wire[uint1_t]
@MAIN
def main():
    o = ~i

# file_b.py
i: Wire[uint1_t]
o: Wire[uint1_t]
@MAIN
def main():
    o = ~i

# top.py
import file_a
import file_b
@MAIN
def a_b_connect():
    file_b.i = file_a.o   # write file_b_i, read file_a_o
    file_a.i = file_b.o   # write file_a_i, read file_b_o
```

Both sub-files can independently name their wires `i`/`o` and their `@MAIN` function
`main`. The elaborator produces `file_a_i`, `file_a_o`, `file_a_main`, `file_b_i`, etc.

### Name mangling rule

All names from an imported file are prefixed with the **actual module name** (not any
local alias), using a single underscore:

```
hardware_name = {actual_module_name}_{bare_name}   ← Wire[T] only
```

**Exception — `Input[T]` / `Output[T]`:** I/O port names are globally unique boundary
signals and are stored without any module prefix (see **Global I/O** section). This lets
board-specific I/O names appear verbatim in the VHDL entity, matching constraint files
exactly.

- `import file_a` → prefix `file_a` for Wire names; I/O names stay bare
- `import file_a as fa` → Python attribute access uses `fa`, but hardware name is still
  `file_a_i` (not `fa_i`). This ensures that two files importing the same module under
  different aliases still refer to the same hardware wire — preventing phantom
  multiple-driver errors.

The double-underscore `____` SUBMODULE_MARKER used in port wire names is left unchanged;
the single-underscore prefix is distinct and does not conflict.

### `PARSE_FILE` import pre-pass (`_process_imports`)

Before elaborating any hardware functions, `PARSE_FILE` inserts the design file's
directory into `sys.path` so that `import file_a` resolves relative to the design file.
It then calls `_process_imports(tree, module_globals, parser_state, files_to_elaborate, top_file)`,
which scans every module-level `ast.Import` **and** `ast.ImportFrom` node: those in
`tree.body`, plus those inside module-level `if`/`try`/`with`/loop blocks that actually ran
(see [Conditional imports](#conditional-imports-module-level-if--try)). Both forms
share one helper, `_discover_and_queue_module(sub_mod, actual_name, parser_state,
files_to_elaborate, top_file, processed_files, importer_file)`, so a module's
structs/wires/functions are discovered identically regardless of which import form
reached it. Every import of a local `.py` file, with hardware or not, also records the
edge `(importer_file, sub_file)` in `parser_state.pypeline_file_imports`, from which the
design diagram draws its file tree
([DIAGRAM_DESIGN.md](DIAGRAM_DESIGN.md#files-and-imports)):

For each imported module that is a local `.py` file:

1. **`ast.Import` only:** records `local_alias → actual_module_name` in
   `parser_state.module_alias_to_actual` (e.g. `'fa' → 'file_a'` for `import file_a as
   fa`). If the same local alias was already recorded elsewhere in the design pointing to
   a *different* actual module, this raises `ElaborationError` immediately — a real
   collision, not just a repeat. `from X import Y` binds no module-qualified local name
   in the importing file, so the `ast.ImportFrom` branch registers no alias — it resolves
   the *source* module `X` directly via `sys.modules.get(node.module)` (populated as a
   side effect of Python executing the `from`-import, regardless of what `Y` is) and
   skips relative imports with no resolvable module name (`node.module is None`).
2. Calls `_discover_structs_from_module(sub_mod, parser_state)` to register struct types.
3. Calls `_discover_global_wires(sub_tree, sub_globals, parser_state, name_prefix=actual_name)`
   which registers every `Wire[T]` / `Input[T]` / `Output[T]` in the sub-file under the
   mangled name (`file_a_i`, `file_a_o`) in `parser_state.global_vars`.
4. **Recurses into the sub-module's own tree** (`_process_imports(sub_tree, sub_globals, ...)`)
   to discover *its* imports in turn, before appending the sub-module itself.
5. Appends `(sub_file, sub_tree, sub_globals, actual_name)` to `files_to_elaborate`.

Modules are processed once per file path; a second alias pointing to the same file only
adds an entry to `module_alias_to_actual` without re-parsing. The `top_file` path is
passed to seed `processed_files` so the top file can never be added as its own sub-file.

**Transitive (multi-hop) imports are followed automatically, through either import
form.** If `file_a.py` itself `import file_c`s, or `from file_c import something`s,
`file_c` is discovered and elaborated too, with no depth limit — `_process_imports`
recurses into every newly discovered module's own tree. The `processed_files` set is
threaded through the whole recursion by reference (not recomputed per call), so a
diamond-shaped import graph — two different modules each importing a shared third
module, or the same module reached once via each import form — dedupes correctly
regardless of which path reaches it first. Imports inside a module-level `if`/`try`
block are followed for the branch that ran (next section); imports inside a `def` or
`class` body never are.

**Framework/stdlib modules are queued for discovery too**, since every design file does
`from pypeline import ...` and every `ast.ImportFrom` target is followed — so
`pypeline.py` itself, and everything it transitively imports (`enum`, `functools`,
`typing`, standard library and all), gets discovered exactly like any other sub-file.
`_discover_structs_from_module` / `_discover_enums_from_module` / `_discover_global_wires`
are unaffected by this: they only match specific structural shapes (a `NamedTuple` with
`_fields`, an `IntEnum` with `_pypeline_is_enum`, a `Wire[T]`/`Input[T]`/`Output[T]`
`AnnAssign`), so scanning `pypeline.py` or the standard library for them is a safe no-op (a
little wasted parsing, nothing more). A path- or module-identity-based allowlist/denylist is
not used — a design's own source files, and shared libraries it depends on, can live
anywhere (there's no fixed "framework" directory to exclude that holds in general) — so
**Step 5 and Step 7's own "which top-level defs count as hardware" checks are what have to
be robust to it**:

- **`_is_hardware_func(func_def, eval_ns=None)`** (`PARSE_FILE` Step 5's "is this
  top-level def hardware" check) is not purely syntactic — a def with a return
  annotation or a typed argument alone would qualify anything, including
  `pypeline.py`'s own plain-Python `_make_ctype(name: str)` (or a shared library's own
  plain-Python elaboration-time factory, e.g. a VGA timing library's `make_vga_timing(spec:
  VgaTimingSpec, ...)`, where `VgaTimingSpec` is an ordinary, non-`@struct` dataclass).
  With `eval_ns` (Step 5 passes each file's own module globals), it additionally evaluates
  each annotation and requires *at least one* to resolve to a genuine Pypeline hardware
  type — `_is_real_hw_ctype`: a scalar ctype (`_make_ctype`'s `_CTypeMeta` classes carry
  `_ctype_name`), an `@struct` NamedTuple (`_pypeline_ctype_name`), or an `@enum` IntEnum
  (`_pypeline_is_enum`). A plain Python type annotation (`str`, `int`, an undecorated
  dataclass) does not count by itself. If every annotation present fails to evaluate at all
  (as opposed to evaluating successfully to a non-hardware type), that's not evidence either
  way, so the check falls back to the purely syntactic form rather than risk a false negative
  for some unanticipated case — this is also why plain undecorated hardware helpers
  like `src/tests/pypeline_tests/def/file_c.py`'s `def bump(x: uint1_t) -> uint1_t`
  still work unchanged (`uint1_t` resolves to a real ctype).
- **`node.name in main_names` is identity-based, not name-based.** Comparing bare Python
  names against `{f.__name__ for f in pypeline.HARDWARE_MAINS()}` would be a real
  name-collision hazard once arbitrary stdlib modules are reachable — e.g. the standard
  library's own `tokenize.py` defines a plain, unrelated top-level `def main():` for its own
  CLI entry point, which would match a name-based check purely because *some* real `@MAIN`
  function elsewhere in the design happens to also be named `main` (an extremely common name
  to pick). Both Step 5 (deciding which top-level defs to collect) and Step 7 (assigning
  `main_mhz`/clock-domain info) instead compare the *actual function object*:
  `main_func_ids = {id(f) for f in pypeline.HARDWARE_MAINS()}`, checked via
  `id(fglobals.get(node.name)) in main_func_ids` — true only for the exact function
  object `@MAIN` registered, never a same-named unrelated function in another file.
  Step 5 takes a registered def through Steps 6/7 only when its MAIN name
  (`_pypeline_main.name`) is its own `HW_FUNC_NAME(mod_prefix, node.name)`, as for every
  `@MAIN` def without `name=`. A renamed MAIN, and a def passed to `MAIN()` unwrapped (its
  module binding is the raw function, `main_raw_ids`), are left to Step 7.2, so neither
  is elaborated twice.

### Conditional imports (module-level `if` / `try`)

A design can choose its building blocks while it is being imported, the way the
WireGuard dataflows pick a shared or a private Poly1305 resource:

```python
if sharing["poly1305"]:
    import poly1305_mcp_shared        # owns MAINs and shared wires
else:
    import poly1305_private
```

Python runs one branch. The chosen module must be discovered like any top-level import
(its wires, structs, functions and MAINs). The untaken module must stay out of the
hardware: it may own MAINs or wires that nothing drives (a wire with no writer fails
PARSE_FILE's "written by at least 1 function" check). Native sim always saw the chosen
module, because `pypeline_sim._discover_wire_names` scans live module objects. Before
this, HDL discovery scanned only `tree.body`, so the chosen module was invisible to
elaboration. The result was `KeyError` or `Unknown reference base` the first time
anything touched its wires.

`_module_level_statements(tree, (ast.Import, ast.ImportFrom))` yields
`(node, conditional)` for import statements at module scope.
Statements in `tree.body` give `conditional=False`.
Those nested in `if`/`elif`/`else`, `try`/`except`/`else`/`finally`, `with`,
`for`/`while` (and their `else`), and `match` arms give `conditional=True`. It never
enters a `def` or `class` body, because an import there binds no module global. A
top-level statement always ran, so it is handled exactly as before. A nested statement
is followed only when `_nested_import_ran(node, module_globals)` proves from the
module's **live bindings** that this statement is what bound them:

- `import X [as Y]`: `Y` (or `X`) must hold a module whose `__name__` is `X`. Each alias
  of `import A, B` is judged on its own. For `if c: import A as impl / else: import B as
  impl`, only A's statement passes, so `module_alias_to_actual['impl'] = 'A'` and A's
  prefix is used. Walking both branches would instead trip the alias-collision guard.
- `from X import a [as b], ...`: `sys.modules[X]` must exist, and **every** bound name
  must be the very object `X` has under that name (`is`). A single shared re-export
  (`uint8_t`) proves nothing. For `*`, the names checked are `X.__all__`, or else X's
  public names.

Rejected alternatives:

- **Re-evaluating the `if` test.** It can have side effects. `try`/`except` and loops
  have no test to re-evaluate.
- **Checking `sys.modules`.** An untaken branch's module may be loaded for another
  reason: by the test harness, by another design file, or by
  `importlib.import_module` under a different name.
- **Walking every branch.** That drags in the untaken modules.

Limits:

- A nested statement whose name is rebound later at module level (`from X import f`
  then `f = wrap(f)`) is not proven and is skipped. Write such imports at top level.
- Dotted `import a.b` with no alias is skipped. This is unchanged: only `a` is bound.

Everything after discovery is unchanged:

- `processed_files` dedupes a shared module reached from several files (a diamond). It
  is discovered once, under one prefix, with one copy of its MAINs.
- Discovery recurses with the same walker, so a sub-module's own conditional imports are
  followed too.
- Every `PARSE_FILE` evicts and re-executes the design's modules, then rediscovers them.
  A re-parse that changes a choice, or a shared resource's size (a lane count derived
  from an `AUTO_PIPELINE.latency`), sees the new modules.
- Source freezing is path-based (`_is_frozen_source`), so a conditionally imported file
  is frozen at its first read like any other.

### Conditional global declarations

`_global_wire_declarations` uses the same module-scope walker for `ast.AnnAssign`.
`pypeline._module_annotations` supplies the live annotations. A declaration in
a nested block counts only if Python recorded its name. This applies to
`Wire`, `Input`, `Output`, `Inst` and `Fifo`. Every declaration takes its
hardware type from the same live annotations that native simulation reads.
The source supplies its location and initializer form.

When several sites declare one conditional name (an `if`/`else` choosing a port's
width, or a top-level declaration that a nested one overrides), the live annotation
supplies its hardware type and only one site is registered. Elaboration evaluates each
site's annotation and compares it with the live one to choose the source location and
the initializer form to check. The comparison is by kind and fields (`vars()`: inner
type, clock markers, instance target), then by printed form (`str()`), never identity:
annotation wrappers are rebuilt on every subscription, and an array type is a new
object each time (`uint8_t[4] != uint8_t[4]`), so a fields comparison never matches an
array port. Equivalent sites can share the initializer check if they are all bare or
all initialized. If the live annotation cannot tell a bare site from an initialized one
(`rst: Input[uint1_t] = make_reset()` in one branch, `rst: Input[uint1_t]` in the
other), elaboration refuses the declaration by name: choosing wrong would drop a reset
or clock binding that native simulation keeps. Declaring it with the same form in every
branch, or under a different name in each, resolves it. Native simulation reads the
same live annotations through `pypeline._module_annotations`.

Rejected alternative: refusing every nested declaration with an error. It is smaller,
but board tops choose their pins under a module-level `if`.

Limits:

- Elaboration and native simulation always agree on a declaration's type, but a type
  alias rebound after the declaration (`T = uint4_t`, `led: Output[T]`, `T = uint3_t`) can
  give another type on another Python. Python 3.10–3.13 evaluate the annotation when the
  declaration runs (`uint4_t`). 3.14 and, on every Python, `from __future__ import
  annotations` leave it to the first read: `uint4_t` if a hardware function, or a struct
  with a method, is decorated between the declaration and the rebinding, else `uint3_t`.
- When one name has several sites, choosing one evaluates every site's annotation, the
  untaken branches' included, so a factory called in an annotation (`Inst[make_f(4)]`)
  runs for each.

### Registered MAINs: Step 7.2

Running the design registers every `@MAIN` it executes in `pypeline._main_registry`
([`pypeline_DESIGN.md`](pypeline_DESIGN.md#main--mainfn--registering-mains)), and native
sim runs all of them: `@MAIN` defs, and MAINs made in code with `MAIN(fn, name=...)` (a
factory's function, one per lane in a loop, generated source, a plain def). Elaboration
reads `pypeline.HARDWARE_MAINS()`, the registry without the simulation-only MAINs
([below](#sim_output--sim_input-calls--elaborator-skip)). Step 7
elaborates the top-level defs whose MAIN name is their own. `_elaborate_registered_mains`
(Step 7.2) elaborates every other registered MAIN, in registration order, after Step 7 so
that its callees exist. It reads the registry when it runs, not at Step 3, so MAINs
registered while global declarations are discovered (Steps 4.5/4.6) are included.

- **One name per MAIN.** `pypeline._duplicate_main_names` over the whole registry: two
  MAINs whose names are equal ignoring case are an `ElaborationError` naming both
  functions and where each was made.
- **Lost MAINs.** A MAIN's module counts as discovered when `fn.__module__` is the
  `__name__` of one of `files_to_elaborate`'s globals. The top file's is
  `"pypeline_design"`; a generated function's is its declaring module's, as it runs in a
  copy of those globals. A MAIN whose module was not discovered but holds explicit
  Pypeline content (`_module_has_explicit_pypeline_content`) is an `ElaborationError`
  naming the MAIN, its module and file. That happens to a module imported only inside a
  function body (`def f(): import res`): native sim would run its MAIN, but its wires and
  names are unknown to the hardware. A second copy of the top file, imported by name from
  a sub-module, is caught the same way. A pure-factory module has no content and needs no
  discovery: its closures are elaborated on demand anyway.
- **Elaboration.** `_elaborate_main(parser_state, fn, name, owner, context_values)` first
  refuses a name that a table key already has, ignoring case (an `ElaborationError` naming
  `owner`), then calls `_elaborate_live_func(name, fn, key=name)` with the caller's
  context values (Step 7.2 passes `_context_values` of `_MainInfo.clock`, or of the clock
  inferred for a bare MAIN). The Logic is keyed by the MAIN name
  whatever key its function would otherwise get (a closure's canonical name, a def's own
  name). Step 7.2 then puts it on `_MainInfo.clock` with `_set_main_clock` (a bare MAIN on
  `(None, None)` until clock assignment).

A MAIN's name is its table key, its entity name and its port prefix. Being in `main_mhz`
makes it protected in `EmissionNames`, so it is emitted verbatim.

`ELABORATE_LIVE_ROOTS` has no lost-MAIN check: it elaborates the roots it is given, each
with the context native simulation runs it with (`pypeline.NATIVE_SIM_CONTEXT_VALUES`). A
root in `HARDWARE_MAINS()` goes through `_elaborate_main` under its MAIN name, so native
sim's pipeline models are keyed like the build's MAINs; a root marked
`_pypeline_global_inst` (a global instance's or FIFO's MAIN) also gets that kind as its
`func_no_added_latency` reason. A generated root exec'd in a copy of a design module's
globals (such a MAIN) is discovered from that module's own file, whose wires its body
names; other generated roots are parsed from their own source.

### MAINs added after clock assignment: `_add_late_mains`

`_add_late_mains(parser_state, late_mains)` adds MAINs that cannot exist before clock
assignment, such as a global FIFO's, whose kind depends on its ends' clocks. Each
`LateMain(fn, name, clock, reason, owner)` is elaborated by `_elaborate_main` under
`name`, with `clock`'s context values: `fn` is a plain function, not a registered
`@MAIN`. It goes on `clock`, a clock identity `(mhz, name)`, with `_set_main_clock`, gets
`func_no_added_latency[name] = reason`, and takes no part in clock assignment. Then the functions added get what
PARSE_FILE gives the others, in its order:

1. `_build_inst_lookup` from the new MAINs;
2. `_validate_auto_pipeline_constraints` and `_validate_pipeline_latencies`, on the new
   functions only and before they are trimmed. The other functions are already trimmed,
   and trimming leaves stale `sub_inst_to_auto_pipeline_latency` entries behind (it
   copies a collapsed call's tag to the surviving instance). Re-checking them would look
   up instances that no longer exist, and would recompute
   `submodule_latencies_are_self_timed` from the collapsed ones;
3. trimming of the new MAINs and of new AUTO_FSM measurement roots;
4. `LOGIC.FIND_DANGLING_LOGIC` on the new functions;
5. `_validate_wires_funcs` (read-only).

### Elaboration ordering — sub-files first

`files_to_elaborate` is built with sub-files listed **before** the top file:

```python
files_to_elaborate = []
_process_imports(...)          # appends sub-files (recursively, callees before callers)
files_to_elaborate.append(top) # top file last
```

This guarantees that all sub-file functions are fully elaborated before the top file's
elaboration begins. If the top file calls a sub-file function
(`rv = pypeline_tests.accumulator(data_in)`), the callee is already complete in
`FuncLogicLookupTable` — no stub lookup race. The stubs registered in step 6 still
exist until each def is elaborated.

Within the list, Step 7 elaborates each file's defs in source order, so a call can reach
a callee whose turn has not come: one defined later in its file, or in a module that
imports the caller's module back (two modules importing each other list the one imported
second first). Step 7 first records every def it elaborates in
`ParserState.pypeline_unelaborated_defs` (hw name -> def, file, module globals, module
prefix, whether it is a `@MAIN`), and `_elaborate_top_level_def` elaborates one def from
there, which it leaves. `_elab_call` calls it when a bare-name or module-qualified call
finds its callee there, before using the table entry, which is still the step 6 stub,
and `_elaborate_live_func` calls it when a call reaches the def through a value (an
alias, a list, a factory's parameter): only for the def its module binds the name to
(`_queued_top_level_def`), and not for a context-dependent callee, which is specialized
for the caller's context instead. Step 7 then skips that def. On demand or in its turn, a
def is elaborated the same way: with its own file, module globals and prefix, a
`@MAIN`'s clock context, and none of the caller's scoped operator registrations
(`_elaborate_top_level_def` suspends the ones `_elaborate_live_func` pushed, listed in
`_active_scopes`, and pushes them again after). While a def is elaborated its hw name is
on `ParserState.pypeline_elaborating_defs`, and a call that reaches it again raises an
`ElaborationError` naming the cycle (`_check_not_recursive`), since a top-level def is one
entity and cannot contain itself.

This same guarantee now holds at any import depth: `_process_imports` recurses into a
sub-module's own imports **before** appending that sub-module to `files_to_elaborate`,
so if `file_a` imports `file_c` and calls one of its functions, `file_c` always lands
earlier in the list than `file_a` — the same "callees before callers" rule applied one
level deeper, transitively, for as many hops as the import graph has.

### Wire access in hardware function bodies

**Qualified attribute access** (`file_a.o` in a function body):

```
ast.Attribute(value=ast.Name(id='file_a'), attr='o')
```

In `_elab_expr`, before reaching `_elab_ref_read`, the elaborator calls
`_module_wire_key(holder, attr)`:

1. `_wire_module_of(holder)` finds the module the expression `holder` holds, which must
   declare wires (`pypeline_wire_module_names`). A name (`'file_a'`, or an alias like
   `fa`) is looked up in `const_env` (a loop variable over modules, a local assigned
   one), then in the function's own `scope_globals` (a module the function imports or
   a closure holds). A chain of attributes and subscripts rooted at such a name
   (`MODULES[0]`, `MODULES[i]` with `i` a loop index, `holder.mod`) is evaluated as an
   elaboration-time constant. A holder rooted at a hardware local is never a module.
2. Looks up `(module.__name__, attr)` in `parser_state.pypeline_module_wire_keys`. That
   yields `'file_a_o'` for a Wire, and the bare `"uart_rxd_out"` for an I/O port, which is
   registered without a module prefix. Keying by the declaring module means an I/O
   port is only reachable through its own module, never as `other_module.uart_rxd_out`.
3. If found: proceeds exactly like a single-file global wire read/write under the
   resolved name. All lazy-init, alias-chain, and validation logic is unchanged.

In `_elab_assign`, the same check runs before `_parse_ref_toks` on the LHS target,
intercepting `file_a.i = ...` writes.

A module can't be picked by a run-time condition. `_elab_assign` binds a constant into
`const_env` the same way in each arm of a runtime `if`, so the name would hold the
module of whichever arm elaborated last, while native simulation picks per cycle.
Binding a value that holds a wire-declaring module (`_wire_modules_in`, shared with
native simulation) inside a runtime `if` or ternary (more than one entry on
`logic.clock_enable_wires`) is therefore an `ElaborationError` naming the statement.

**Nested field/array access** (`file_a.cfg.field`, `file_a.cfg.bits[0]`): the
`_module_wire_key` fast path above matches only an `Attribute` whose holder holds a
module, so a longer chain (whose holder `file_a.cfg` is a wire, not a module) falls
through to the generic `ref_toks`-based path (`_elab_ref_read`/`_elab_assign`). There,
`_parse_ref_toks` generalizes the same resolution to any depth. At each `Attribute` it
first calls `_module_wire_key(node.value, node.attr)` with the Python names; on success,
the holder and the attribute become the single resolved base wire name, before any
struct/array walk over the remaining tokens runs. Otherwise it recurses into the holder,
whose root `Name` tries the bare-name `_resolve_global_wire` described below, and only a
name that is neither goes through `_hw_name`. The base is resolved before renaming, so a module imported under a
VHDL reserved word (`import ... as bus`) is found as `bus`, never as `bus_v`. This is the
same base-token-resolution step, just also covering module aliases, so everything
downstream (`_ref_toks_to_ctype`, `_read_ref`, `_write_ref`, `_elab_compound_init`,
`_elab_compound_init_from_pyval`) is unaware whether the base token came from a plain
local variable or a cross-module alias.

Once `_parse_ref_toks` resolves it into `file_a_cfg`, `file_b.out_pair.bits[0] = file_a.cfg.a`
elaborates identically to a same-file `out_pair.bits[0] = cfg.a` — the remaining
`ref_toks` (`("bits", 0)` / `("a",)`) are walked through
`parser_state.struct_to_field_type_dict` exactly as for a local struct variable.

**Bare-name access inside sub-file functions** (`o = ~i` in `file_a.py`):

`_resolve_global_wire(bare_name)` looks up `(declaring module, bare_name)` in
`parser_state.pypeline_module_wire_keys`, which records whichever key the declaration
was registered under. For a sub-file that is the module-prefixed key. `module_prefix`
is not involved; it is `None` for a sub-file function reached through
`_elaborate_live_func` on a normal build. This means:

- `i` in `file_a.main` → `_resolve_global_wire('i')` → `'file_a_i'` (found)
- `o = ~i` is elaborated as a write to `'file_a_o'` and a read from `'file_a_i'`
- `i` in a function from a module that does not declare `i` never resolves to any wire,
  even when some other module's wire key is literally spelled `i`.

`_elab_name` (step 3 global wire path), `_elab_assign` (const-bypass check and
ref_toks normalization), `_elab_ref_read` (base-var normalization) and `_bit_base_key`
(the base of a bit select or bit store) all call `_resolve_global_wire` so that compound,
indexed and bit accesses also resolve correctly.

### Function name mangling

All hardware functions in sub-files — both `@MAIN` entry points and plain hardware
helper functions (`def adder_extra(a: T, b: T) -> T`) — are elaborated under a
module-prefixed name, via the single source of truth `HW_FUNC_NAME(mod_prefix, name)`
(defined in `pypeline.py` as `_hw_func_name`, with `sanitize_vhdl_name`, so native sim
names @MAINs the same way without the compiler):

```python
safe_name = sanitize_vhdl_name(name)
hw_name = safe_name if not mod_prefix else (
    safe_name if safe_name == mod_prefix or safe_name.startswith(mod_prefix + "_")
    else f"{mod_prefix}_{safe_name}"
)
```

**Prefix elision:** the prefix is dropped when `name` already starts with it — the common
one-module-one-entry-point layout (e.g. `append_auth_tag.py`'s own `append_auth_tag`
function) otherwise stutters (`append_auth_tag_append_auth_tag`), and that name sits at
the head of every hierarchy path under it. Safe: a distinct `(mod_prefix, name)` pair that
collides after elision is still caught by the `_hw_name_lower_to_orig` guard below, which
raises naming both functions.

This happens at three sites in `PARSE_FILE`:

- **Stub registration** (step 6): `FuncLogicLookupTable[hw_name] = stub`
- **Elaboration** (step 7, `_elaborate_top_level_def`): `FuncElaborator` is constructed
  with `module_prefix`; its `__init__` computes `self.func_name = hw_name` so that
  `logic.func_name` and all submodule reference strings use the mangled name
  automatically.
- **`main_mhz` registration**: uses `hw_name` so the synthesiser sees `file_a_main` as
  the MAIN entry point, not `main`.

**Bare-name calls bind to the calling module's own name.** Step 6 pre-registers every
file's functions before any is elaborated, so the table holds both the top file's
`step` (key `step`) and an imported file's own `step` (key `file_a_step`). In
`_elab_call`, a bare `step(x)` accepts a table entry only when that entry's
`pypeline_entity_callables` callable is the object the calling module binds `step` to.
It tries the bare key, then the sub-file's prefixed key, then `_elaborate_live_func` on
the live binding (which finds an imported function's own key). An accepted entry whose
def Step 7 has not reached yet is elaborated first
([Elaboration ordering](#elaboration-ordering--sub-files-first)). Before this check, a
sub-file's `step` resolved to the top file's `step`, still an empty stub because
sub-files elaborate first, and trimming crashed with `KeyError: None`
(`cross_file_helper_name_test.py`). A `@MAIN` named after its own module (`counter.py`
defining `counter`) only triggers prefix elision; it does not collide.

**Intra-sub-file calls**: when `file_a.main` calls `adder_extra(x, y)`, `_elab_call`
first attempts `f"{module_prefix}_{callee_name}"` in `FuncLogicLookupTable` before
falling through to `_elaborate_live_func`. This ensures the call site references the
already-elaborated `file_a_adder_extra` entity rather than triggering a duplicate
re-elaboration under the unmangled name.

### Cross-file function calls

The top file (or any file with `module_prefix=None`) can call a function from an
imported sub-module using **attribute call syntax**:

```python
rv = pypeline_tests.accumulator(data_in)   # ast.Call with ast.Attribute func
```

The AST for such a call has `expr.func` as `ast.Attribute` rather than `ast.Name`.
`_elab_call` detects this at the top of the function:

1. Verifies the base (`'pypeline_tests'`) is a `types.ModuleType` in `module_globals`.
2. Fetches the callable via `getattr(base_obj, attr_name)`.
3. Computes `callee_name = f"{actual_module}_{attr_name}"` (e.g. `'pypeline_tests_accumulator'`).
4. Looks up `callee_name` in `FuncLogicLookupTable` — a fully-elaborated Logic(), never a
   stub: sub-files are elaborated first, and a def Step 7 has not reached yet (in a
   module importing the caller's back) is elaborated first by `_elaborate_top_level_def`.
5. If not found (factory closure not yet elaborated), or if the callee is
   context-dependent: falls through to `_elaborate_live_func(callee_name, live_func)`. An
   entry found for a context-dependent callee is a `@MAIN`'s own hardware, on that MAIN's
   clock, so the call gets a specialization for the caller's context instead
   ([Context-aware elaboration](#context-aware-elaboration)).

The remainder of the call elaboration (port wiring, submodule instance creation) is
identical to the simple-name path.

This same mechanism handles calling factory-closure results from imported modules:

```python
result = pypeline_tests.abs_int32(a)   # make_abs(int32_t, uint32_t) result
```

`abs_int32` is a closure (not a top-level `def`), so it is not pre-elaborated in step 6.
`_elaborate_live_func` handles it on first call; the canonical name from `_canonical_func_name`
(e.g. `make_abs_IN_T_int32_t_OUT_T_uint32_t`) is used for deduplication.

### Module-level constants from imported files

A constant defined in a sub-file (e.g. `SHIFT_AMOUNT = 5` in `pypeline_tests.py`)
reaches a hardware body of another file the same ways it reaches Python code:
- **`pypeline_tests.SHIFT_AMOUNT`.** That is an `ast.Attribute`.
  `_module_wire_key` finds no wire, and `_elab_ref_read` falls back to
  `_try_eval_const`, which evaluates the attribute against the file's globals.
- **Bare `SHIFT_AMOUNT` after `from pypeline_tests import SHIFT_AMOUNT`.** The name is
  in `module_globals`, step 4 of `_elab_name`.

A bare name the file never imported is an unknown name, as in Python. This is how a
`param()` value declared in one config module is used everywhere (see
[Design parameters](#design-parameters-param--d)).

### Struct types — no mangling

`@struct` stamps `_pypeline_ctype_name` from the class name and field types at
decoration time. Two files defining `class point_t` with identical fields produce the
same canonical name and share a single VHDL type — correct deduplication. Files defining
`class point_t` with different field types produce different canonical names based on
field content, so there is no collision without module prefixing.

### Proto-simulation limitation

Global wires in single-file designs already fail when executed as plain Python
(`Wire[T]` creates no Python value — `NameError`). The multi-file form is consistent:
`file_a.o` would raise `AttributeError` at runtime for the same reason. Both limitations
are pre-existing and documented.

### Constraints specific to multi-file imports

- `import file_a` (qualified access) is the documented form. `_process_imports` also
  follows `from file_a import ...`, so imported functions, types and constants work, but a
  global wire declared in `file_a` is only reachable through the module, as `file_a.w`
  or through a value holding it (`MODULES[0].w`, a loop or closure variable; see
  [wire access](#wire-access-in-hardware-function-bodies)): a `Wire[T]` annotation
  binds no Python name for `from ... import` to copy.
- `import` aliases are resolved to the actual module name for hardware naming:
  `import file_a as fa` → hardware prefix `file_a`, not `fa`.
- Only `.py` source files are processed; `.so`, built-in, and package modules are skipped.
- Each imported file is processed once even if imported under multiple aliases.
- **Recursive (transitive) sub-file imports are followed automatically.** If
  `file_a.py` itself imports `file_c.py`, `file_c.py` is discovered and elaborated
  too — no depth limit, and diamond-shaped graphs dedupe correctly. Each hop scans
  its module-level `import` / `from ... import` statements. That includes those
  inside module-level `if`/`try`/`with`/loop blocks that ran (see
  [Conditional imports](#conditional-imports-module-level-if--try)), but never
  imports inside a function or class body. A `@MAIN` in a module reached only that
  way raises when that module holds hardware (see [Registered MAINs: Step 7.2](#registered-mains-step-72)).
- Because every file's own aliases are folded into the same shared
  `parser_state.module_alias_to_actual` dict, two different files that reuse the
  same local alias name for two *different* modules raise `ElaborationError`
  immediately rather than silently letting whichever file was processed second
  win.

### Implementation mapping

| Concept | Storage / location |
|---|---|
| Alias → actual module name | `parser_state.module_alias_to_actual` (dict) |
| File with hardware → its module prefix (`None` for the top file) | `parser_state.file_to_module_prefix` (declared in `LOGIC.ParserState`) |
| Import edges, for the design diagram | `parser_state.pypeline_file_imports` (declared in `LOGIC.ParserState`) |
| Cross-file alias collision guard | `_process_imports` — `ElaborationError` if an alias already maps to a different actual module |
| Module-level statements, incl. imports and annotations inside `if`/`try`/`with`/loops | `_module_level_statements(tree, statement_types)` → `(node, conditional)` |
| Did a conditional import run? | `_nested_import_ran(node, module_globals)` — live-binding proof |
| Registered `@MAIN`s that are not top-level defs, duplicate MAIN names, lost MAINs | `PARSE_FILE` Step 7.2 (`_elaborate_registered_mains`) — elaborates them under their MAIN names; `ElaborationError` for a duplicate name, a clash, or a MAIN in an undiscovered module with hardware |
| Sub-file wire discovery | `_discover_global_wires(..., name_prefix=actual_name)` |
| Module-attr wire lookup | `FuncElaborator._module_wire_key(holder, attr)`, `_wire_module_of(holder)` |
| Bare-name sub-file wire lookup | `FuncElaborator._resolve_global_wire(bare_name)` |
| Nested-path module-attr resolution (`module.wire.field`, any depth) | `FuncElaborator._parse_ref_toks(node)` |
| Sub-file function hw name | `f"{mod_prefix}_{node.name}"` in PARSE_FILE steps 6–7; `FuncElaborator.func_name` |
| Intra-sub-file call resolution | `_elab_call` prefixed-name lookup before `_elaborate_live_func` |
| Cross-file function call | `_elab_call` `ast.Attribute` branch → `getattr` + `FuncLogicLookupTable` lookup |
| Elaboration order | Sub-files first in `files_to_elaborate`; top file appended last |
| Module constants in top file | `CONST = imported_mod.CONST` at module level copies into `module_globals` |

---

## Compound Initializer Syntax

A local variable of struct or array type can be initialized from a **NamedTuple
constructor call or a list literal** at declaration time (annotated assignment) or in a
plain assignment after the variable is already declared.

```python
# Preferred form — NamedTuple constructor at declaration:
my_point: point2d_t = point2d_t(dim=[0, 1])
rv: pair_t = pair_t(a=p.b, b=p.a)

# Plain assignment (no annotation) — also supported:
pmod_a_wire = pmod8_t(p1=x, p2=y, p3=z, p4=w, p5=a, p6=b, p7=c, p8=d)

# Module-qualified global wire target — also supported:
board_vga.vga_pmod = vga_12bpp_t(r=px.r[7:4], g=px.g[7:4], b=px.b[7:4], hs=px.hs, vs=px.vs)

# Array variable — list literal:
my_arr: uint32_t[2] = [v0, v1]

# Legacy dict form (still elaborated but prefer NamedTuple above):
my_point: point2d_t = {"dim": [0, 1]}           # string-keyed dict
my_point: point2d_t = {"dim": {1: 1, 0: 0}}     # int-keyed dict (C-style)
```

**Elaboration — NamedTuple constructor form:**

`_elab_ann_assign` checks whether the RHS is an `ast.Call` whose callee evaluates
(`_try_eval_const`) to a NamedTuple class (has `_fields`). If so, `_elab_compound_init`
is called with the `ast.Call` node. The `ast.Call` branch in `_elab_compound_init` zips
**positional** args against `callee._fields` (in declaration order) first, then iterates
the **keyword** arguments, recursing with `path_toks + (fname,)` / `path_toks + (kw.arg,)`
for each field — matching Python's own NamedTuple call semantics, so positional-only,
keyword-only, and mixed positional+keyword constructor calls all wire every field they
give. More positional args than fields, or a field given both ways, is an
`ElaborationError` with the text of native simulation's `TypeError`
(`pypeline.struct_arguments_message`):

```
point2d_t(dim=[v0, v1])  on  my_point: point2d_t
  ├─ kw "dim" → path_toks = ("dim",)
  ├─ list index 0, v0 → _write_ref(("my_point","dim",0), v0_wire, ...)
  └─ list index 1, v1 → _write_ref(("my_point","dim",1), v1_wire, ...)

pair_t(a_val, active)  on a struct return  (positional form)
  ├─ field "a" (1st declared field) → path_toks = ("a",)
  └─ field "b" (2nd declared field) → path_toks = ("b",)
```

Without the positional-arg zip above, the `ast.Call` branch would only iterate
`init_node.keywords` — an all-positional constructor call (`pair_t(a_val, active)`) would
silently iterate zero times, leaving every field (and, for a `return` statement, the
function's entire `return_output` wire) permanently undriven, with nothing raising an
error at the point the field went unwritten: `AUTO_PIPELINE.py`'s pipeline-stage scheduler
(`PIPELINE_DONE()`) would spin for `stage_num >= 5000` iterations waiting for
`return_output` to become driven and then hard `sys.exit(-1)`, with no traceback pointing
at the actual defect. Two things guard against this shape of bug: the positional-arg zip
above (the actual protection), and a safety-net check at the end of `elaborate()` (see
below) that raises a clear `ElaborationError` immediately if a function's `return_output`
wire is left undriven, rather than letting a defect surface only inside the scheduler's
stage-count cap.

When the `ast.Call` callee does **not** resolve to a NamedTuple (e.g. a plain
elaboration-time helper function called inline as a field initializer, like
`fwd_t(stream=make_null_stream())`), `_elab_compound_init` falls through: it first tries
`_try_eval_const` on the **whole call** and, if that fully const-folds to a
`dict`/`list`/`tuple`, decomposes it via `_elab_compound_init_from_pyval` (same as the
"Compound Init from Python Function Call" path below); otherwise it falls through further
to the generic `_elab_expr` handling in the final `else` branch.

`_try_eval_const` resolves the callee name against `{**module_globals, **const_env}`,
so struct types defined in factory closures (like `float_t` inside `make_float_adder`)
are found correctly.

**Fields left out:** a local's base wire starts as zeros, so a declaration writes only the
fields the constructor gives (`fresh_zero=True`). At any other destination (an existing
local, a register, a field or array element, a global wire, `return_output`, or a local
declared again) `_elab_compound_init` first writes a zero struct (`_zeros_wire`) to the
path of each constructor that leaves a field out, so no older value shows through. On a
global wire that write drives the whole path, so another function that drives a field left
out is reported as an overlapping writer.

**Elaboration — list / dict literal forms:**

`_elab_ann_assign` also detects `ast.Dict` or `ast.List` RHS directly and routes to
`_elab_compound_init`. `ast.Dict` keys must be compile-time string or int constants.
`ast.List` elements map to indices 0, 1, 2, … in order.

**`_elab_return` compound forms:**

The same logic applies to `return` statements: `_elab_return` checks for
`ast.Dict`/`ast.List` and NamedTuple constructor calls before the general `_elab_expr`
path, routing them to `_elab_compound_init` with `RETURN_WIRE_NAME` as the base.

After `_elab_compound_init` writes each sub-field alias (e.g. `return_output.r`,
`return_output.g`), `_connect_compound_return` is called to assemble the full struct.
It calls `_read_ref(("return_output",), return_type, ...)`, which finds each sub-field
via the concrete `env` entries and emits a `CONST_REF_RD` assembly submodule. The output
wire of that submodule is then connected to `return_output`, giving the VHDL backend a
visible driver for the return port.

**Elaboration — module-qualified global wire target:**

`_elab_assign` also handles struct constructor calls when the LHS is a module-qualified
global wire (`board_vga.vga_pmod = vga_12bpp_t(...)`). The target is an `ast.Attribute`
node; `_module_wire_key` mangles it to the hardware wire name, the wire is
declared if needed, and `_overwrite_compound` is called with the `ast.Call` node —
identical to the `ast.Name` plain-assignment path.

**Elaboration — list/dict/struct-constructor RHS on an already-declared variable's nested field:**

The forms above all assign to the *whole* variable (`my_point = ...`) or to a field at
declaration time. `_elab_assign` separately special-cases `ast.List`/`ast.Dict` RHS values, and
an `ast.Call` RHS whose callee resolves to a NamedTuple struct type (same `_try_eval_const` +
`hasattr(callee, "_fields")` check used everywhere else in this section), on **any** assignment
target shape — `Name`, `Attribute`, or `Subscript` — so these can also be written through an
already-declared variable's nested field or array element:

```python
reg: Reg[axis_t]
reg.data.frag.keep = [0, 0, 0, 0]   # whole-array field write, 2 levels deep

f: flags_t
f.bits = [5, 6, 7, 8]               # whole-array field write, 1 level deep

o: stream_fifo_t
o.out_stream = stream_t(data=r.data_out, valid=r.data_out_valid)  # struct-ctor field write
```

`_parse_ref_toks(target)` resolves the target chain to `(base_var, *path_toks)`. Provided none
of the path tokens is a variable (non-constant) index and `base_var` already exists (declared by
an earlier `AnnAssign`, or promoted to a global write wire), `_overwrite_compound` calls
`_elab_compound_init(base_var, ..., path_toks=path_toks)`, which runs the same per-leaf
`_write_ref` walk used by the declaration-time forms above — for the struct-constructor
case, `_elab_compound_init`'s existing `ast.Call` branch
(`1853-1858`) iterates the constructor's keyword args and recurses on `path_toks + (kw.arg,)`,
exactly as in the "NamedTuple constructor form" above, just rooted at the nested field path
instead of the bare variable name. If `base_var` isn't already known, the assignment falls
through to the generic `_elab_expr`-based hardware path unchanged — a brand-new compound-typed
variable can't be inferred from a bare list/dict literal or a constructor call the way the
declaration-time forms can.

A value that reads the variable it is assigned to (`p.a = point_t(x=p.a.y, y=p.a.x)`, or
`p.a = point_t(x=p.a.x + 1)`, where the zero for `y` replaces `p.a` first) would read its own
writes in that walk. `_overwrite_compound` builds such a value in a temporary, then writes
the temporary to the target. A local declared again (`p: point_t = point_t(x=p.y)`) goes
through it too.

Without the list/dict case above, `_elab_expr` would have no handling for a bare
`ast.List`/`ast.Dict` node at all, so any nested-field write with a list/dict RHS (not just
whole-array writes — even a single-level `obj.field = [...]`) would raise
`NotImplementedError: Unsupported expr: List(...)` at elaboration time. This is the
`PY_TO_LOGIC.py` counterpart to the simulation-side handling described in
[`pypeline_sim_DESIGN.md`](pypeline_sim_DESIGN.md#_typedannassignrewriter--truncation-at-every-typed-assignment)
(Rule 3b/4) — both backends support the same `reg.nested.field = [...]` pattern.

The struct-constructor case (`obj.field = T(...)`) matters as its own case because the
other three struct-ctor-call sites above only match a `Name` or module-qualified-`Attribute`
target, never an ordinary local struct's field: without it, `_elab_call` would be the only
thing that ever saw a struct-constructor call as an `ast.Call` RHS in this position, and
`_elab_call` always treats its callee as a hardware function/submodule to instantiate, so it
would try to find a `FunctionDef` for the struct's source and fail with `Could not find
FunctionDef in source of '<struct_name>'` — exactly the shape `o.out_stream = stream_t(...)`
in `include/pypeline/stream/stream_fifo.py` hits, where `stream_t` is a closure-local struct
type.

**Rules (all forms):**
- Leaf values can be any hardware expression (constants, input wires, sub-expressions).
- Nesting is allowed to arbitrary depth (struct of arrays, array of structs, etc.).
- Applies to annotated assignment (`var: T = …`), plain assignment (`x = MyStruct(...)`,
  `x = zero_helper()` — see "Compound Init from Python Function Call" below),
  module-qualified global wire assignment (`mod.wire = MyStruct(...)`), nested field/index
  assignment on an already-declared variable (`x.field = […]`, `x.a.b = […]`,
  `x.field = MyStruct(...)`, `x.field = zero_helper()`), and return statements.

This is **pure elaboration sugar** — the result is identical to writing the assignments
explicitly. No new hardware primitives are introduced.

### Compound Init from Python Function Call

Any **elaboration-time Python function** whose return value is a `dict`, `list`, or
`tuple` can be used as a compound initializer. `_elab_ann_assign` tries
`_try_eval_const` on the RHS before reaching `_elab_expr`; if a dict/list/tuple is
returned it is handed to `_elab_compound_init_from_pyval`:

```python
def make_point_const(x, y):        # plain Python, not a hardware function
    return point_xy_t(x=x, y=y)   # NamedTuple instance — treated as compound init

def my_func(...) -> point_xy_t:
    p: point_xy_t = make_point_const(3, 4)   # NamedTuple instance → compound init
    return p
```

`_elab_compound_init_from_pyval` inspects the returned value:
- **dict** — keys are string/int field or index names
- **`list` / plain `tuple`** — elements map to indices 0, 1, 2, …
- **NamedTuple** (has `_fields`) — field *names* are used as path tokens, matching the
  NamedTuple constructor form. This is important: treating a NamedTuple as a plain tuple
  would use integer indices and break struct field resolution.

**Leaf values must be plain Python `int` or `bool`.** Hardware wires cannot appear
inside the returned value.

**`_elab_assign` (plain assignment / nested field assignment):** `_elab_assign`
classifies an `ast.Call` RHS once, shared by all its struct-related special cases:
`is_struct_ctor_call` (callee itself is a NamedTuple struct type) and `compound_pyval`
(callee is a plain-Python helper — `_try_eval_const` on the *whole call* yields a
dict/list/tuple). Both the module-qualified-global-wire branch and the shape-agnostic
"any target" branch (the one that also handles nested-field writes like
`x.field = MyStruct(...)`, described above) dispatch to `_elab_compound_init_from_pyval`
instead of `_elab_compound_init` whenever `compound_pyval` is set, so the same helper
call works uniformly for:

```python
x = zero_point()                 # plain reassignment of an already-declared var
obj.field = zero_point()         # nested-field assignment
mod.wire = zero_point()          # module-qualified global wire assignment
```

`_elab_return` already had this fallback unconditionally (it never special-cased
struct-ctor calls separately from the plain-Python-helper case), so `return
zero_point()` has always worked; this generalization brings `_elab_assign` in line
with it. As with the `_elab_ann_assign` case, this can only ever activate for calls
that are fully pure-Python-evaluable — `_make_eval_ns` never binds live hardware
wires, so a call referencing a real wire argument always fails `_try_eval_const` and
falls through to normal hardware elaboration unchanged.

### Float Type and `as_const`

`pypeline.make_float_t(E, M)` lets users initialize float struct variables from a Python
float literal at elaboration time:

```python
float32_t = make_float_t(8, 23)   # standard FP32; fields: sign/exp/man

def my_func(...) -> float32_t:
    x: float32_t = float32_t.as_const(1.5)   # returns a float32_t NamedTuple → compound init
    return x
```

`float32_t.as_const(value)` is a plain Python staticmethod that converts a Python `float`
to a `float32_t(sign=…, exp=…, man=…)` NamedTuple instance at elaboration time (using
`struct.pack` for FP32/FP64; a rebased FP64 approximation for other widths). The result is
handled by `_elab_compound_init_from_pyval` exactly as a hand-written NamedTuple instance.

Direct float-literal syntax (`x: float32_t = 1.5`) is **not** supported — the
explicit `.as_const(…)` call is required.

---

## Casting

`dst_t(x)` — one positional argument, no keywords — is a **cast**, not a struct
constructor call, even though the callee is the same kind of object (a `_CTypeMeta`
scalar type or a `@struct`/interface-half NamedTuple class) a constructor call targets.
See `pypeline_DESIGN.md`'s own Casting section for the native-sim half of this story
(`_CTypeMeta.__call__`, `_CastDispatchMeta`, `_sim_cast`); this section covers only
elaboration.

### Two hooks, and why de-classification is enough

Every non-scalar cast is, once recognized, an ordinary function call — so the actual
lowering needs no new machinery, only **not being misclassified** as something else
first. Two hooks:

- **`FuncElaborator._is_cast_call(call_node)`** — purely syntactic:
  `len(call_node.args) == 1 and not call_node.keywords`. Never consults the cast
  registry, so the argument is elaborated exactly once and the decision never depends on
  what else happens to be registered (a registry-dependent rule would also break
  `copy.deepcopy`'s reconstruction of a one-field struct — see `pypeline_DESIGN.md`).
- **`_is_pypeline_type(t)`** — `hasattr(t, "_ctype_name") or hasattr(t, "_fields")`,
  applied to an already-`_try_eval_const`-resolved callee.

**Hook A — de-classification.** Every pre-existing struct-constructor interception site
gates on `hasattr(callee, "_fields")`; each now ANDs in `not self._is_cast_call(node)`:
`_elab_assign`'s `is_struct_ctor_call` classification and its separate `Name`-target
recheck, `_elab_ann_assign`'s struct-ctor branch, `_elab_compound_init`'s own recursive
struct-ctor branch (a cast used as a nested field initializer, e.g.
`fwd_t(stream=some_cast_t(w))`, must be excluded here too, or it never reaches Hook B),
`_elab_return`'s struct-ctor branch, and `_elab_call`'s inline-constructor-as-argument
handling (a cast used AS a call argument, e.g. `f(port=fwd_t(x))`). Every one of these
sites already has a generic `_elab_expr`-based fallback for "not a struct ctor" (that is
what handles an ordinary, non-struct-returning function call today) — de-classifying a
cast-shaped call is 100% of the fix; nothing else about these sites changes.

- **Hook B — `_elab_call`**, immediately after `tag_probe = self._try_eval_const(expr.
  func)` and *before* the `ast.Attribute` resolution branch (so both a bare `uint8_t(x)`
  and an attribute-form `some_if_t.fb_t(x)` are caught before either reaches ordinary callee
  resolution): `elif self._is_cast_call(expr) and self._is_pypeline_type(tag_probe):
  return self._elab_cast_call(expr, tag_probe)`.

`_elab_call`'s own tail (submodule instantiation, clock-enable port, auto-pipeline/auto_fsm
tagging) was extracted into `_elab_submodule_instance(callee_name, callee_def,
input_ports, expr, auto_pipeline_call, auto_fsm_call)`, taking pre-bound `(port_name, wire,
ctype)` tuples instead of `expr.args`/`.keywords` — the ordinary call path builds those
by elaborating AST arg nodes; `_elab_cast_call`'s registered-cast branch builds a
single-entry list directly from the wire it already elaborated, so the two paths share
everything after "how do I get input_ports" without a second elaboration of the argument.

### Call arguments convert at the call boundary

A scalar int/char argument whose type differs from the parameter's converts exactly like a
scalar `dst_t(x)` cast or an assignment to a declared local. `_elab_call`'s ordinary
argument branch declares the call's port wire at the **parameter** type
(`callee_def.wire_to_c_type[port_name]`) and connects the argument wire to it, so
`VHDL.TYPE_RESOLVE_ASSIGNMENT_RHS` inserts the resize, sign extension, or truncation.
Native sim does the same through `_sim_type_wrap`'s `_sim_cast` of every annotated
argument.

Before this, the port wire took the argument's type: `f(c + 100)` with `f(x: uint16_t)`
declared `f_..._x : unsigned(8 downto 0)`, and the instance port map joined it to an
`unsigned(15 downto 0)` port. GHDL rejects that in simulation and synthesis alike
(`actual constraints don't match formal ones`). Passing an already-typed local hid it.
Compound, array, and enum arguments are unchanged; they must already match. Coverage:
`call_arg_width_test.py`.

### `_elab_cast_call(expr, dst_t)`

1. `_register_struct_recursive(dst_t, self.parser_state)` — unconditionally, before
   touching the argument at all (see "Struct discovery" below).
2. Elaborate the single argument. A string-literal argument goes through
   `_elab_str_literal`; an inline struct-constructor argument (e.g. the source is itself
   written inline, `fwd_t(stream_t(data=d, valid=v))`) goes through the same synthetic-
   local-plus-`_elab_compound_init`-plus-`_read_ref` pattern `_elab_call`'s own inline-
   ctor-as-argument handling uses; everything else goes through plain `_elab_expr`.
3. **Identity** (`src_str == dst_str`): return the argument's wire unchanged. Free — no
   new wire, no entity.
4. **Both sides scalar int/char**: add a wire of `dst_str`, connect the argument wire to
   it, return the new wire. This is *by construction* what an assignment to a
   `dst_str`-typed variable already does (`_write_ref` does the identical
   add-wire-and-connect, just keyed off the LHS's declared type instead of a cast's
   destination type) — `VHDL.TYPE_RESOLVE_ASSIGNMENT_RHS` supplies the resize either way,
   so a cast cannot drift from assignment's truncation/sign-extension semantics; it is
   not a separately-maintained lowering. Checking *both* sides matters: an earlier
   version of this check looked at `dst_str` alone, which incorrectly took this path for
   e.g. `uint1_t(some_fb_t_value)` (the registered `fb_t -> feedback_t` unwrap cast,
   where `feedback_t` defaults to `uint1_t`) — connecting a struct-typed wire straight
   into a `uint1_t`-typed wire and skipping the cast registry entirely. Caught before
   this reached a test, but only because the two-repo build never happened to exercise a
   scalar-destination cast from a compound source until one was deliberately written.
5. **Registered cast** (`pypeline._resolve_cast_entry((src_str, dst_str))`): elaborate
   the (possibly lazily-built, e.g. a stream interface's wrap/unwrap cast — see
   `pypeline_DESIGN.md`) hw_func via `_elaborate_live_func` and instantiate it as an
   ordinary submodule through `_elab_submodule_instance`, with `input_ports` built
   directly from the already-elaborated argument wire.
6. **Miss, one-field struct**: positional field-fill, reusing the argument wire already
   elaborated in step 2 — `_write_ref((synth_name, dst_t._fields[0]), arg_wire, src_str,
   expr)` into a synthetic local, then `_read_ref` it back. Matches what `T(x)` meant for
   this shape before casting existed, and what `copy.deepcopy` relies on continuing to
   mean for an *unregistered* pair (see `pypeline_DESIGN.md`).
7. **Miss, anything else**: `ElaborationError` naming both types and pointing at
   `register_cast(...)`/`@cast`.

Casting to an array ctype (`dst_t._elem_ctype is not None`) is rejected explicitly, up
front, with its own message — not merely because it happens to fail some later check.

### Struct discovery: a cast target reached only through cast syntax

`parser_state.struct_to_field_type_dict` is normally populated by
`_discover_structs_from_module` (whole-module scan at `PARSE_FILE` start) and by
`_elaborate_live_func`'s own closure-struct-registration (any struct type appearing in
some function's signature gets registered when that function is elaborated).
`_discover_structs_from_module` explicitly **skips `@interface` objects** (`if getattr
(obj, "_pypeline_is_interface", False): return` inside `_register_struct_recursive`) —
reasonably, since an interface itself isn't a hardware struct — but that means its
derived `.fwd_t`/`.fb_t`/`.stream_t` are *only* discovered by reaching them through some
real function's signature somewhere in the design. Before casting, that was always true
in practice (an interface half's whole reason to exist is being a port type). Casting
adds a way to construct an interface-half *value* without ever writing one in a
signature: `fwd_t(stream_t(data=d, valid=v))` used purely as an inline expression. If
`fwd_t`/`stream_t` had never appeared in a signature elsewhere in the design,
`_write_ref` would hit a `KeyError` in `_ref_toks_to_ctype` reading
`struct_to_field_type_dict` — reachable in practice, since the two most common casts
(the stream-interface wrap casts) are on interface halves by construction.

Fixed by step 1 above: `_elab_cast_call` calls `_register_struct_recursive(dst_t, ...)`
itself, before the argument is touched, which — being recursive — also registers `dst_t`'s
own struct-typed fields (`fwd_t.stream: stream_t`, in the example above) in the same call.
This only needs to run for the destination: by the time a design casts *from* some type,
that type was necessarily already constructed (and therefore already registered) earlier
in the same function.

### Interface-half bans: three exemptions

A cast converts between one interface half and its plain payload — not a port crossing —
so it needs to take (or return) a lone half without the pairing checks written for real
ports objecting. `pypeline.py`'s `_check_partial_interface_ports` and PY_TO_LOGIC's
`_check_no_indirect_interface_pairing_return` are both exempted for a
`_pypeline_is_cast`-marked function; see `pypeline_DESIGN.md` for the full mechanism and
why the marker must be stamped *before* `@wires`/`@hw_func`-wrapping runs.

`_check_no_indirect_interface_pairing_return` recognizes the sanctioned
`some_if_t.fwd_t(...)`/`some_if_t.fb_t(...)` inline-constructor idiom by evaluating the callee via
`_try_eval_const` and checking `_pypeline_interface_role`/`_pypeline_is_cast` on the
resulting **value** — not by literal AST attribute name
(`call_node.func.attr in ("fwd_t", "fb_t")`), which would miss every factory-stamped alias
of the identical class object (`fir.out_fb_t(...)`, `stream_fifo.fb_t(...)`,
`divider_mcp.out_fb_t(...)`) and wrongly raise "a plain function cannot return an
@interface's port-pairing type" for any of them called where its result happens to
const-fold. Resolving the value rather than the syntax makes the check unaffected by which
attribute name reached that value.

The bans this does **not** touch — `.fwd_t`/`.fb_t` may still only be constructed inline
at a real port crossing, never stashed in a bare local — key off the *declared type* at
each of their own sites (`_elab_assign`'s brand-new-local branch, `_elab_ann_assign`,
`Reg[T]`/`Feedback[T]` annotations, global `Wire`/`Input`/`Output`), not the call shape,
so in principle they need no cast-awareness. `_elab_assign`'s bare-local ban
(`bad = some_if_t.fwd_t(x)`, no annotation) runs unconditionally once `callee` is known to be
an interface half, ahead of the `_is_cast_call` branch — deliberately hoisted there,
since living *inside* the same `if hasattr(callee, "_fields") and not
self._is_cast_call(...)` block as the struct-ctor routing would let de-classifying a
cast-shaped call skip the ban check along with the routing it was meant to skip, silently
letting `bad = chan_if_t.fwd_t(some_stream)` bypass a ban that already correctly blocks
the keyword form `bad = chan_if_t.fwd_t(stream=some_stream)`.
`cast_error_test.py`'s `test_bare_local_fwd_t_still_banned_via_cast_call` is the
regression test for this ordering — not a hypothetical guard: it failed against the
first version of this fix, which put the ban inside the cast-aware branch instead of
ahead of it.

---

## Ternary (IfExp) Assignment

Python's ternary `x = body if test else orelse` is supported in hardware assignments.

```python
out_r: uint4_t = r if sig.active else uint4_t(0)
```

**Elaboration:** `_elab_assign` detects `ast.IfExp` on the RHS and transforms it into a
synthetic `ast.If` statement:

```
x = body if test else orelse
    → if test:
          x = body
      else:
          x = orelse
```

This reuses the full `_elab_if` MUX machinery, including clock-enable propagation and
temporal sorting of covering wires. If the condition evaluates to a compile-time constant
via `_try_eval_const`, the unused branch is eliminated entirely. An unannotated `x` that
does not exist yet is therefore first assigned inside the `if`, which `_elab_if` does not
carry past the join ([below](#names-first-assigned-inside-an-if)). The annotated form
above works.

`uint4_t(0)` above is a cast (see Casting, below) — a ctype class is callable, so before
cast recognition existed this exact shape would have reached `_elaborate_live_func`
instead and died on an uncaught `OSError` from `inspect.getsourcelines`; this example
elaborates for real.

---

## Tuple/List-Unpacking Assignment

`a, b = <rhs>` (including a nested target, `a, (b, c) = <rhs>`) is handled by
`_elab_unpack_assign`, dispatched from `_elab_assign` before any of the single-Name
paths (`_parse_ref_toks` has no `ast.Tuple`/`ast.List` case, so an unpacking target must
be intercepted first). Two cases:

**Case A — fully compile-time-constant RHS.** If `_try_eval_const(stmt.value)` succeeds
*and* no target leaf is already a declared hardware wire or global wire name (mirroring
`_elab_assign`'s own single-Name constant fast path: once a name is hardware, it stays
hardware on every later reassignment), the value is destructured directly into `const_env`
via `_bind_const_target` — the same helper `_elab_for`'s loop target uses, so it recurses
through nested tuples/lists for free. No hardware is built; this is the
`op, pa, pb = plan[m]` shape (`plan` a closure constant, `m` a constant loop index) that
`include/pypeline/operators/soft_div.py`/`soft_mult.py` used to route around by indexing
each field separately (`plan[m][0]`, `plan[m][1]`, ...) — the elaborator previously tried
to build the whole RHS tuple as one hardware value before ever reaching the target.

**Case B — literal Tuple/List RHS of hardware expressions, flat target.** `a, b = b, a`
(a swap) or `o.out_if.stream, o.in_if.ready = in_if.stream, out_if.ready` lowers to
synthetic single-target assignments through per-element temporaries (`UNPACK_<i>_<loc_str>`,
evaluated in RHS order before any real target is written, so swap semantics match Python's),
each run back through the ordinary `_elab_assign` machinery — `Name`, `Attribute`, and
`Subscript` targets, struct ctors, compound init, global wires, bit-slice assign, and
existing-hardware widening, all reused rather than duplicated. A nested tuple/list target
under a hardware-valued RHS is not supported (`NotImplementedError`); a non-literal-Tuple/List
RHS that also isn't fully constant-foldable is an `ElaborationError` naming both shapes.

Anything else (arity mismatch, a starred target, a non-iterable constant RHS) raises a
precise `ElaborationError`/`NotImplementedError` — see `loop_iter_naming_test.py`'s error-
path coverage.

**Handshake & interface assignment builtins (`hs_*` and `INTRF_ASSIGN`).**
- `_elab_hs_call` handles registered `.xfer()` / `.stall()` / `.waiting()` / `.idle()`
  methods on stream types and the raw bit-pair `hs_*` helpers. It extracts `valid` and
  `ready` ASTs from a wire, interface halves, a stream plus a ready bit, or a 1-bit pair,
  then elaborates the predicate as an ordinary expression without a helper submodule. The
  free `hs_*` functions reject structured operands. `_hs_valid_ready_asts` elaborates each
  operand once and binds it to a scratch name (`hs_tmp_<loc_str>_<role>`, with no leading
  underscore for `_hw_name` to mangle) in `env`, with its type in `wire_to_c_type`, where
  `_read_ref` looks up a compound name's type; the `.stream.valid` / `.ready` reads go
  through that name, so an operand with hardware of its own is built once. Native methods
  use `_hs_extract_valid_ready`; `hs_wave` retains its diagnostic shorthand through
  `pypeline._hs_short_ports`.
- `_elab_INTRF_ASSIGN` handles standalone `INTRF_ASSIGN(dst, src)` in `_elab_stmt`.
  `_elab_call` rejects it as a value. It looks up operand types with `_peek_target_ctype`,
  normalizes compile-time string subscripts, and uses an `intrf_src_*` binding if it
  must elaborate the source to find its type. It passes the Python parameter names
  from `logic.pypeline_input_ports` to the
  [shared assignment planner](pypeline_DESIGN.md#interface-assignment-planner), then
  elaborates its pairs as assignments at successive column offsets. A hardware
  index expression shared across the pairs is bound once at its source location.

---

## Augmented Assignment (`+=`, `-=`, etc.)

Python's in-place operators (`+=`, `-=`, `*=`, `/=`, `%=`) are supported on both
elaboration-time constants and hardware wires.

**Two paths in `_elab_aug_assign`:**

**Path 1 — `const_env` target** (elaboration-time constant, never a hardware wire):

The RHS is evaluated via `_try_eval_const`. The result is applied to `const_env[name]`
using the `AUG_OP_MAP` lambda:

```python
AUG_OP_MAP = {
    ast.Add:  lambda a, b: a + b,
    ast.Sub:  lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div:  lambda a, b: a // b,
    ast.Mod:  lambda a, b: a % b,
}
```

This is the loop-counter case — `b += 1` inside a `for` body updates the Python
counter without emitting any hardware.

**Path 2 — hardware target** (name is in `env`, not `const_env`):

The augmented assignment is **desugared** to an equivalent plain assignment via a
synthetic AST node:

```python
# r += 1  desugared to:
synth = ast.Assign(
    targets=[stmt.target],
    value=ast.BinOp(left=stmt.target, op=stmt.op, right=stmt.value),
)
ast.copy_location(synth, stmt)   # copy AugAssign's source position to synth
ast.fix_missing_locations(synth) # propagate down to BinOp and other children
self._elab_assign(synth)
```

`_elab_assign` then elaborates this exactly like `r = r + 1`, reusing all the normal
binary-operator, alias-wire, and `_write_ref` machinery.

**Why `ast.copy_location` is required:**

`ast.fix_missing_locations` propagates source positions **from parent to children** within
each recursive call, but NOT across siblings. Without `copy_location`, `synth` has no
lineno and gets the global default `(lineno=1, col_offset=0, end_col_offset=0)`. That
default is then propagated into the synthetic `ast.BinOp`, giving every augmented
assignment in the file the same `_l1_c0_e0` suffix in its wire/instance names.

When two augmented assignments appear in opposite branches of a hardware `if`
(e.g. `r += 1` and `r -= 1`), they both produce the alias wire name
`r_<file>_l1_c0_e0`, causing a collision: `_connect` overwrites `wire_driven_by`
for the shared alias name while `wire_drives` for the first BIN_OP still lists it.
Logic trimming then removes the stale `wire_driven_by` entry, and
`FIND_DANGLING_LOGIC` raises an exception.

`ast.copy_location(synth, stmt)` copies the `AugAssign`'s real source position onto
`synth` so that `fix_missing_locations` propagates the actual location (e.g.
`_l45_c8_e14`) into the `BinOp`, giving each augmented assignment a unique,
source-accurate name. This mirrors the established pattern used in `_elab_if` for
ternary rewrites (lines 1648, 1654, 1661) and in `_elab_bool_op` (lines 2727, 2735).

**Hardware elaboration is identical to explicit form:**

```python
r += 1   # desugared → r = r + 1 at elaboration time
```

No new hardware primitives — the synthetic `BinOp` goes through the normal
`_elab_binop` path and emits a standard `BIN_OP_PLUS_<type>` submodule instance.

Native simulation desugars the same way: `_TypedAnnAssignRewriter.visit_AugAssign` in
`pypeline.py` (Rule 5 in
[`pypeline_sim_DESIGN.md`](pypeline_sim_DESIGN.md#_typedannassignrewriter--truncation-at-every-typed-assignment)).
That keeps a register's `reg[i] += 1` from editing committed state in place, and makes the
result truncate to the target's declared type just as hardware does.

---

## Boolean Operators (`and` / `or`)

Python's `and` / `or` keywords produce `ast.BoolOp` nodes and map to bitwise AND / OR
of boolean predicates:

```python
x and y   →   (x != 0) & (y != 0)   # result type: uint1_t
x or y    →   (x != 0) | (y != 0)

# Three-operand form — left-folds:
a and b and c   →   ((a != 0) & (b != 0)) & (c != 0)
```

**Elaboration** (`_elab_bool_op`):

1. **Constant folding first** — `_try_eval_const` is called on the entire `BoolOp` node.
   If the whole expression is a compile-time constant (all operands in `const_env`), a
   CONST wire is emitted directly and no hardware is produced.

   If a later operand contains a method call, `_elab_bool_op` instead lowers the
   operands to nested conditional expressions after constant folding. This preserves
   short-circuit evaluation so an operand skipped by `and` or `or` cannot update a
   receiver or advance a method's registers. Other expressions continue below.

2. **AST rewrite** — each operand is wrapped in a synthetic `ast.Compare` node (`!= 0`)
   and the operands are left-folded into a chain of `ast.BinOp` nodes using `ast.BitAnd`
   or `ast.BitOr`. Source locations are preserved with `ast.copy_location` so that every
   operand has its own source span. When the right operand uses the same bitwise
   operator, the combining operator takes the span from the first operand through
   the right operand. For an explicit `!=` operand, its implicit truth test takes
   the end position. Both operations can then be named on the same line.

3. **Delegation** — the rewritten `ast.BinOp` tree is passed back to `_elab_expr`, which
   dispatches through the normal `_elab_binop` / compare paths. No new hardware primitives
   are introduced — the result is the usual combination of `BIN_OP_NEQ` and `BIN_OP_AND`
   or `BIN_OP_OR` submodule instances.

**Why `!= 0` per operand:** hardware types are arbitrary-width integers, not Python bools.
Wrapping each operand in `!= 0` normalizes any non-zero value to `uint1_t(1)` before the
bitwise combination, matching Python's truthiness semantics.

**Example:**

```python
if (t < 2048) and not (d < 2):   # ast.BoolOp(And, [Compare, UnaryOp])
    ...
```

Elaborated as:

```
(t < 2048) != 0   →   BIN_OP_NEQ_uint1_t   →   tmp0 : uint1_t
(not (d < 2)) != 0   →   BIN_OP_NEQ_uint1_t   →   tmp1 : uint1_t
tmp0 & tmp1   →   BIN_OP_AND_uint1_t   →   cond : uint1_t
```

---

## Bit Manipulation Syntax

Several subscript forms on scalar hardware types produce bit-level operations rather than
array indexing. The elaborator detects these in `_elab_expr` / `_elab_assign` by checking
that the base type is a scalar integer (not an array or struct).

### Single-Bit Select

```python
bit: uint1_t = x[15]   # extract bit 15 of uint32_t → uint1_t
```

Elaborated as an instance of the bit slice `<type>_<pos>_<pos>` (`uint32_15_15`), a VHDL
function in the caller's file (`_register_bit_manip_logic`, rendered as `__slice__`).

### Bit-Slice Read

```python
lo_half: uint16_t = x[15:0]          # bare name — extract bits [15:0] → uint16_t
r_hi: uint4_t     = sig.pos.x[7:4]   # struct field access — also supported
```

`_bit_bounds` resolves the subscript for reads and stores alike: `x[i]` and `x[hi:lo]` with
constant bounds (`_try_resolve_int_constant`), and `x[S]` with `S` a constant
`slice(hi, lo)`. It checks both bounds against the base's width and preserves their written
order. A low-first subscript such as `x[0:7]` reads the same bits as `x[7:0]` in reverse order.
A non-slice index that does not fold to a
constant (a hardware value) returns `None`.
Both bare names (`x[hi:lo]`) and attribute-chain expressions (`s.field[hi:lo]`) are handled
by `_try_elab_bit_slice`: the base's wire and scalar type come first (an attribute chain is
elaborated for them), then `_emit_bit_slice` emits `<type>_<first>_<last>`
(`uint32_15_0` or `uint32_0_15`) and returns an unsigned wire with width
`abs(first - last) + 1`. `_bit_base_key` finds a bare name in `_elab_name`'s order: in `env` under
its sanitized name, then, unless it is an elaboration constant, as a global wire through
`_resolve_global_wire`, whose key is module-prefixed in an imported module. A wire the
function only reads has no `env` entry before its first read, so its type comes from
`parser_state.global_vars`. Only an integer base is then read through `_elab_name`, which
declares the wire's read and records it in `global_wire_read_paths`; an array or struct
base is left to the ref path. A hardware index
falls through to `_elab_ref_read`, which does not support it on an integer
([#362](https://github.com/JulianKemmerer/PipelineC/issues/362)).

### Bit-Slice Assignment

```python
x[15:0] = y   # write bits [15:0] of x with value y, leaving other bits unchanged
x[3] = b      # write bit 3 of x with the uint1_t b
```

`_try_elab_bit_slice_assign`, called from `_elab_assign` for a subscript target, creates a
new alias wire for `x` via a `bit_assign` instance, `<type>_<rhs_type>_<lo>`
(`uint32_uint16_0`), that takes the old `x` wire and `y` and produces an updated value.
A low-first store first calls `_emit_bit_slice` to reverse `y`, then writes it starting
at the lower index.
`x` is a bare name that `_bit_base_key` finds in `env`: a local, a parameter, a register,
or a global wire the function writes, which `_declare_global_write_wire` puts in `env`
under its registry key before the body is elaborated. A single bit is a one-bit slice, so
`x[3] = b` and `x[3:3] = b` build the same instance. `y` must be exactly as wide as the slice. A hardware index
(`_bit_bounds` returns `None`) is an `ElaborationError` that names the store and suggests
splitting the value with `uint_to_array_le`. A field or element base (`s.f[3:0] = v`)
is not handled here: its slice reaches `_emit_var_ref_assign` as a variable index, which
stops with an internal error ([#362](https://github.com/JulianKemmerer/PipelineC/issues/362)).

### Bit Concatenation — `concat()` and tuple literal

Bit concatenation packs multiple unsigned integers end-to-end, **first argument in the
most-significant position**. Two syntaxes are supported:

```python
# concat() function — preferred (works in hardware and sim):
out: uint64_t = concat(a, b)          # a:uint32_t ++ b:uint32_t → uint64_t
out: uint64_t = concat(a, b, c)       # a:uint16_t ++ b:uint16_t ++ c:uint32_t → uint64_t

# Tuple literal — hardware elaboration only (cannot run as Python):
out: uint64_t = (a, b)
out: uint64_t = (a, b, c)
```

Both forms elaborate identically: a chain of `TUPLE_CONCAT_<types>` submodule instances.
The output width is the sum of all element widths.

**`concat()` in hardware:** `concat` is in `BIT_MANIP_FUNC_NAMES`. The `concat` branch in
`_elab_bit_manip_call` synthesizes a synthetic `ast.Tuple` from the positional arguments
and delegates to `_elab_tuple_concat`. Any `out_t=` keyword argument (used by the
simulation path for width inference) is ignored.

**`concat()` in simulation:** see [`pypeline_DESIGN.md`](pypeline_DESIGN.md) for the dual-mode `concat()` implementation.

---

## Built-in Bit Manipulation Functions

`pypeline` exports several bit-manipulation helpers that elaborate to dedicated submodule
instances. All bounds / counts are evaluated at elaboration time via `_try_eval_const`.

| Function | Signature | Description |
|---|---|---|
| `bit_dup(x, n)` | `(uintW_t, int) → uintW*n_t` | Replicate `x` exactly `n` times end-to-end |
| `rotl(x, n)` | `(uintW_t, int) → uintW_t` | Rotate left by `n` bit positions |
| `rotr(x, n)` | `(uintW_t, int) → uintW_t` | Rotate right by `n` bit positions |
| `bswap(x)` | `(uintW_t,) → uintW_t` | Reverse byte order (W must be a multiple of 8) |
| `bit_assign(base, val, offset)` | `(uintW_t, uintV_t, int) → uintW_t` | Overwrite bits `[offset+V-1:offset]` of `base` with `val` |
| `array_to_uint_be(arr)` | `(uintE_t[N],) → uintE*N_t` | Pack byte array → integer, big-endian (arr[0] = MSB) |
| `array_to_uint_le(arr)` | `(uintE_t[N],) → uintE*N_t` | Pack byte array → integer, little-endian (arr[0] = LSB) |
| `uint_to_array_be(x, n)` | `(uintW_t, int) → uint(W/n)_t[n]` | Unpack integer → array of `n` elements, big-endian |
| `uint_to_array_le(x, n)` | `(uintW_t, int) → uint(W/n)_t[n]` | Unpack integer → array of `n` elements, little-endian |

Each function elaborates to a `BIT_MANIP_<func>_<types>` submodule instance in the
Logic() graph. The output type is derived from the input widths and parameters at
elaboration time.

---

## Type-to-Bytes Conversion (`byte_length`, `make_type_to_bytes`, `make_type_from_bytes`)

Generic, built-in replacement for the hand-written per-type `concat()`/bit-slicing
byte-packing code that otherwise gets duplicated across designs (e.g. wireguard-fpga's
`bytes_to_uint320()`, `chacha20_init()`). Implemented entirely in `pypeline.py`; no
`PY_TO_LOGIC.py` changes were needed — the whole feature reuses existing elaborator
mechanics (closure-factory elaboration, `@wires`, `concat()`, bit-slicing) rather than
adding a new one.

**`byte_length(t)`** is pure Python, no elaborator involvement: it recursively walks
`t` (scalar / array / `@struct`) and sums `ceil(width / 8)` per leaf scalar field, with
no other padding — a packed, unpadded layout, not C's natural alignment. Enum types
raise `NotImplementedError`, checked recursively (including through struct fields and
array elements).

**Codegen strategy — flat exec'd source, not a lexically-nested closure.** The factory
generates the packing/unpacking body as literal source text naming each concrete struct's
fields, per `(type, direction, endian)` combination, with its bit slices and field paths
resolved recursively. It predates
[struct field names known at elaboration](#struct-fields-named-at-elaboration); integer
subscript tokens still go only through the array path in `_ref_toks_to_ctype` and
`_array_elem_type`.

`_exec_generated_func` builds this source as a `def <canonical_name>(...): ...`
string and `exec()`s it, after patching `linecache.cache[fake_file]` with the source
lines under a synthetic `<pypeline_bytes:{name}>` filename — a standard technique
(also used by REPLs/notebook kernels for `exec`'d code) that makes
`inspect.getsource()`/`inspect.getsourcelines()` succeed on the resulting function
object, exactly as needed by both `FuncElaborator._elaborate_live_func` (elaboration)
and `_build_reg_sim_func` (simulation-body analysis for typed locals). This is the
first user of the linecache-patch technique in this codebase; a future maintainer
debugging an `inspect.getsource` failure on a `make_type_to_bytes`-produced function
should look here.

Because the generated `def` is **flat** (never lexically nested inside another `def`
in the source text — the factory does not define an inner closure the way
`make_shift_into_top`-style factories in `include/pypeline/axi/axis.py` do), Python's
compiler assigns `__qualname__ == __name__` with no `.<locals>.` marker by construction.
`_elaborate_live_func`'s `if ".<locals>." not in func.__qualname__` check (see
"Closure Factory Pattern" above) is therefore naturally `False`, so naming/dedup
already goes through the plain top-level path (`_top_level_func_key` →
`HW_FUNC_NAME`), using exactly the name written into the generated `def` line — no
post-hoc `__name__`/`__qualname__` manipulation is needed.

**Packing (`to_bytes`)**, per scalar leaf at byte offset `base`, width `w`,
`k = ceil(w / 8)`:
- `k == 1`: `rv[base] = <access>` — relies on the implicit width-truncating
  assignment-cast already used throughout the language for narrowing assignment.
- `k > 1`: **first materializes the leaf into a plain local** (`tmpN: <leaf_type> =
  <access>`), then bit-slices/selects the local, byte by byte. This materialization
  step is required, not stylistic: `_try_elab_bit_slice` (the function that recognizes
  `x[bit]`/`x[hi:lo]` as a bit-select rather than a structural index) only supports a
  bare `Name` or a single struct-attribute chain as its base expression — not an
  array-indexed (`Subscript`) base. Any leaf reached through an array index (a bare
  array element, or an array-typed struct field, e.g. `chacha20_state.state[i]`) would
  otherwise fall through to structural-reference resolution and fail. This mirrors the
  existing hand-written idiom this feature replaces (wireguard-fpga's
  `word: uint32_t = block.state[i]` extracted *before* slicing `word`) — the codegen
  simply automates that same pattern generically for every leaf.

**Unpacking (`from_bytes`)** does not hit this restriction: `concat()`'s arguments are
always simple single-level `src[idx]` reads on the flat byte-array parameter, and the
assignment target (`rv.field[i] = ...`) is a structural write handled by the same
constant-index compound-write resolution used everywhere else — no bit-slicing is
involved on the write side at all.

**Nested struct auto-registration.** `_elaborate_live_func`'s live-closure struct scan
(`PY_TO_LOGIC.py`) delegates to `_register_struct_recursive` for every struct type it
finds directly as a value in the function's own closure vars/`__globals__`, so it
correctly recurses into that struct's own field types too — building each struct's
field-type dict by hand with bare `str(a)` and no recursion would instead break as soon
as a struct-typed field's value only had a raw `str(class)` repr to fall back on (see
"`_process_imports` import pre-pass" above for the real-world case this caused).
Even so, the generated `make_type_to_bytes`/`_from_bytes` function's `exec()` globals
deliberately only contain `t`/`out_t` — nothing else from the caller's module is
exposed there — so if `t` itself is never one of the values `_elaborate_live_func`'s
scan happens to inspect, its recursion never gets a chance to start.
`_collect_struct_types(t)` (`pypeline.py`) walks `t` recursively up front and seeds
every distinct struct type it finds (keyed by canonical name) directly into the
generated function's globals, guaranteeing each one is *available* to be found —
independent of, and unchanged by, the `_elaborate_live_func` recursion fix.

Both factories are tagged `@wires` directly in the generated source (`@wires\ndef
...`) — see "`@wires` — Just-Wires Synthesis Hint" below; since `wires()` implies
`@hw_func`, no separate wrapping step is needed. Memoized per `(canonical_type_name,
endian)` so repeated calls with distinct-but-equal type objects (e.g. two separately
written `uint32_t[3]` expressions) reuse the same generated function rather than
re-`exec`ing.

Tests: `src/tests/pypeline_tests/inst/type_bytes_test.py`, covering scalar/array/
struct/nested-struct/array-of-struct round trips in both endiannesses, the
byte-rounding rule, enum rejection, `@wires` tagging, and a regression proof mirroring
wireguard-fpga's `chacha20_state`/`u320_t` shapes (registered in both `native_sim_tests.py`
and `elab_tests.py`).

### `@enum` leaves

An `@enum` leaf is always materialized into a same-width `uintN_t` local, in both
directions and even when it occupies a single byte:

```python
@wires
def rec_t_..._to_bytes_le(x: t) -> out_t:
    rv: out_t
    tmp0: _leaf_t0 = x.state      # _leaf_t0 is uint2_t
    rv[0] = tmp0
    ...
```

The temp is mandatory here for a different reason than the array-indexed-leaf case
above. `@enum` lowers to `unsigned(N-1 downto 0)`, and `VHDL.TYPE_RESOLVE_ASSIGNMENT_RHS`
substitutes the enum's `int_c_type` for both sides' width and signedness -- so an
enum <-> uint assignment of *identical* width is plain wiring needing no cast entity,
while a direct `rv[i] = x.state` (an enum into a `uint8_t` array element) or
`rv.state = src[i]` (a byte into a narrower enum) is a width mismatch. Routing through
the temp makes the enum <-> uint step width-identical and leaves the widening or
narrowing to the ordinary uint assignment on the other side of it. Casting is not an
alternative: `some_enum_t(x)` already means `IntEnum` member lookup.

`_leaf_type_name` therefore registers `_leaf_uint_ctype(leaf_t)` -- the *carrier* type --
so an enum leaf and a plain uint leaf of the same width share one synthetic global.

Both factories additionally seed their `exec()` globals with `_collect_enum_types(t)`,
the enum twin of `_collect_struct_types`. This is needed because
`_register_struct_recursive` calls `_inner_ctype_to_str(annotation)` *without*
`parser_state`, so an enum reachable only through a struct field is never
`_register_enum`'d; the live-closure scan for `_pypeline_is_enum` over a generated
function's own `__globals__` does see it, so seeding closes the gap from the pypeline
side. (Threading `parser_state` through `_register_struct_recursive` would be the
cleaner upstream fix.)

---

## Raw VHDL Passthrough (`vhdl(...)`)

`vhdl(text)` is pypeline's equivalent of the C frontend's `__vhdl__("...")`: it replaces
a function's entire body with literal VHDL text, spliced directly into the generated
entity's architecture. Both frontends now share a single `Logic` field for this,
`Logic.vhdl_module_text: str | None`, set once at parse/elaborate time — `VHDL.py`'s
architecture-body dispatch (and the `SYN.py`/`AUTO_PIPELINE.py`/`VHDL.py` pipelining/timing exemptions for
this kind of opaque module) just checks `vhdl_module_text is not None`, regardless of
which frontend produced the `Logic()`. There is no separate boolean flag to keep in sync.

```python
from pypeline import vhdl, uint64_t

@MAIN
def main(x: uint64_t, y: uint64_t) -> uint64_t:
    vhdl(f"""
        begin
        return_output <= x + y;
    """)
```

**Recognition (`_elab_stmt`):** a bare call statement (`ast.Expr(ast.Call(...))`) whose
callee is `ast.Name(id="vhdl")` — checked structurally by name
(`_VHDL_TEXT_FUNC_NAME = "vhdl"`), not by evaluating/calling anything — is routed to
`_elab_vhdl_text_stmt` instead of raising `NotImplementedError` like other unrecognised
call statements. `vhdl` is distinct from `LOGIC.VHDL_FUNC_NAME` (`"__vhdl__"`):
Pypeline's user-facing surface avoids dunder-style names.

**`_elab_vhdl_text_stmt(stmt)`:**

1. Requires `vhdl(...)` to be the only statement in `func_def.body`, aside from an
   optional leading docstring (`ast.Expr(ast.Constant)`, already skipped elsewhere in
   `_elab_stmt`) — `ElaborationError` otherwise. This mirrors the C side, where
   `__vhdl__("...")` likewise replaces the whole function body.
2. Requires exactly one positional argument and no keywords — `ElaborationError`
   otherwise.
3. Resolves the argument via `self._try_eval_const(call.args[0])` and requires a `str`
   result — `ElaborationError` otherwise. Because `_try_eval_const` evaluates against
   `{**module_globals, **const_env}` (never hardware wires), this is what naturally
   prevents — with a clear message rather than a stray `NameError` — referencing a
   hardware wire's value inside the text. Unlike C's literal-string-only form, the
   argument can be **any compile-time-computed Python string expression**: an f-string,
   concatenation, or a call to a plain Python helper function.
4. Sets `self.logic.vhdl_module_text = text` and `self.logic.uses_nonvolatile_state_regs
   = True` (mirrors `C_AST_VHDL_TEXT_FUNC_CALL_TO_LOGIC` in `C_TO_LOGIC.py` — prevents
   slicing/pipelining optimizations on an opaque block).

No changes are needed to `_setup_inputs`/`_setup_outputs`, `_is_hardware_func`, or
downstream synthesis: ports are generated from the function signature exactly as for any
other hardware function, and all `SYN.py`/`AUTO_PIPELINE.py`/`VHDL.py` exemptions for raw-VHDL modules
(pipeline-map skip, undriven-output skip, timing-unknown, single-submodule-delay-unknown)
key off `Logic.vhdl_module_text` directly, so they apply automatically regardless of
frontend. `LOGIC.LOGIC_NEEDS_CLOCK_ENABLE` is likewise frontend-agnostic.

**Has no built-in simulation behavior.** The real `vhdl(...)` Python function
(`pypeline.py`) is never invoked during elaboration — the elaborator recognizes it
structurally by AST name and never executes Python code for it. It *is* what actually
runs if a function containing `vhdl(...)` is called outside elaboration (directly, via
`sim_call()`, or via `pypeline_sim.py`), and it unconditionally raises
`NotImplementedError` — there is no general way to simulate arbitrary user-supplied VHDL
text in Python. Users make such functions simulable by attaching a Python model with
`sim_model(target)`; models are **simulation-only and completely invisible to
elaboration** — this elaborator neither knows nor cares whether one is attached (the
routing lives entirely inside the `@hw_func` sim wrapper). See `pypeline_DESIGN.md` and
`pypeline_sim_DESIGN.md`'s "`sim_model`" section for the runtime-side details.

---

## `sim_print` — printf-style Console Output

`sim_print(...)` is pypeline's equivalent of PipelineC C's `printf(fmt, ...)`: it elaborates
to a genuine `printf`-prefixed submodule instance, reusing the C frontend's printf backend
(`LOGIC.py`/`VHDL.py`) **completely unmodified**. Unlike `vhdl(...)`, it *does* have a
real simulation model — see `pypeline_sim_DESIGN.md`'s "`sim_print`" section for the runtime
side.

```python
from pypeline import sim_print

n: Reg[uint8_t]
sim_print(f"n={n} hex={hex(n)} ch={chr(n)}")            # -> "n=5 hex=0x5 ch=\x05\n"
sim_print(f"name={name}")                                 # %s auto-inferred from a char_t[N] argument
```

### Syntax: ordinary Python interpolation, not C's `printf(fmt, *args)`

`sim_print` takes **exactly one argument** — an f-string or a plain string literal — matching
how real Python `print()`-style code is normally written. There is no user-facing `%`-style
multi-argument form (`sim_print("n=%d", n)` isn't valid Python, so it isn't valid `sim_print`
either). A trailing newline is appended automatically, like real `print()`.

The elaborator internally reconstructs an equivalent `%`-style format string from the
f-string's AST, driving the *existing* printf backend exactly as C's own `printf(...)` would
— the `%`-style string only ever exists as an elaboration-time implementation detail.

### Recognition and dispatch

`sim_print` is a real Python function (`pypeline.py`) stamped with a marker attribute,
exactly like `AUTO_PIPELINE`'s `_is_auto_pipeline_pragma`:

```python
def sim_print(s):
    if _sim_converging:
        return SimVal(0)
    print(s)
    return SimVal(0)

sim_print._is_sim_print = True
```

`_elab_stmt`'s `ast.Expr(ast.Call(...))` branch resolves the callee via `_try_eval_const` and
checks `getattr(callee, "_is_sim_print", False)`, routing to `_elab_sim_print_stmt` —
deliberately a **separate** marker from `@sim_output`'s `_is_sim_output`, checked first in the
`if`/`elif` chain but functionally independent: `_is_sim_output` calls are skipped entirely
(no hardware emitted, see "`@sim_output` Calls — Elaborator Skip" below), while `sim_print`
calls always produce a real submodule instance. Using `@sim_output` to build `sim_print` would
have stamped `_is_sim_output` too, silently routing every `sim_print` call into the
skip-hardware-entirely branch instead — building it as an independent function avoids that
trap.

### `_elab_sim_print_stmt(stmt)` — f-string → internal `%`-format translation

1. Requires exactly one positional argument, no keywords — `ElaborationError` otherwise.
2. The argument must be `ast.Constant(str)` (plain literal, no interpolation) or
   `ast.JoinedStr` (f-string) — anything else is an `ElaborationError`.
3. Walks the argument's pieces. Each `ast.Constant` text segment is appended to an internal
   format-string buffer with literal `%` escaped to `%%` (the buffer is later fed through
   `LOGIC.PRTINTF_STRING_TO_FORMATS`, which scans for `%`-specifiers — any `%` the user
   actually typed must not be misread as one). Each `ast.FormattedValue` (an `{expr}`
   interpolation) is elaborated and mapped to a specifier:
   - `hex(expr)` (structurally recognized by bare name, the same technique `vhdl(...)`
     recognition uses) → `%X`.
   - `chr(expr)` → `%c`.
   - Bare `{expr}` with no wrapper → inferred from `expr`'s elaborated ctype: plain scalar
     ints (`%d` for signed, `%u` for unsigned) and `char_t[N]` arrays (`%s`) — see below for
     why a single `char_t` scalar and `uint8_t[N]` arrays are excluded from this inference.
   - `!r`/`!s`/`!a` conversions, format specs (`{expr:x}` included), and anything else are
     rejected with a clear `ElaborationError` (the "Minimal + hex" scope decision). Native
     simulation would format a spec with Python's own rules (`{n:x}` of `uint8_t` 10 is `a`,
     of `int8_t` -1 is `-1`), never hardware's `%X` (`0A`, `FF`), so the error points at
     `hex(expr)`.
4. Each interpolated value is elaborated via `self._elab_expr(...)` (or `self._elab_str_literal(...)`
   for a literal-string sub-expression), and its **real** elaborated type becomes the
   submodule port's type directly — there is no format-implied placeholder type to
   reconcile, unlike the C frontend's historical `%s` handling (see the `%s` real-size fix
   below).
5. Builds the func/instance name (`f"{LOGIC.PRINTF_FUNC_NAME}_{coord}{type_sig}"`,
   mirroring `C_TO_LOGIC.py`'s own `PRINTF_FUNC_NAME + "_" + coord` construction, plus a
   type-signature suffix — see "Entity naming: why source coordinates alone aren't enough"
   below) and calls `_add_submodule_instance(...)` with `output_wire=None, output_type=None` —
   see below.
6. Populates `self.logic.submodule_instance_to_printf_format_string[inst]` with the quoted,
   C-escaped format string (`_py_str_to_c_quoted`, converting the internally-built string back
   into the raw-quoted-with-C-escapes convention `PRTINTF_STRING_TO_FORMATS` expects — the
   same convention `_elab_str_literal` already uses for string-literal wire naming).
7. Manually wires `CLOCK_ENABLE`, mirroring `C_TO_LOGIC.C_AST_PRINTF_FUNC_CALL_TO_LOGIC`'s own
   explicit CE connection: `LOGIC_NEEDS_CLOCK_ENABLE` (the generic path `_elab_call` uses) only
   fires for a callee already resolved in `FuncLogicLookupTable` — never true for `sim_print`'s
   `printf_...`-named instance at its own call-site elaboration time, since it's only added to
   that table later, inside `_walk_instances`. CE is added as a separate wire connect, kept out
   of `submodule_instance_to_input_port_names` — matching C's own `input_port_names`, which
   also excludes CE (`GET_PRINTF_MODULE_TEXT`'s sensitivity list already hardcodes
   `CLOCK_ENABLE` once).

### Entity naming: why source coordinates alone aren't enough

`func_base_name` (the printf submodule's VHDL **entity** name, as opposed to its per-call-site
**instance** name) needs more than `f"{PRINTF_FUNC_NAME}_{coord}"` (file+line+column, unique
per `sim_print`/`sim_assert` *statement* in the source) to be correct. Coordinates alone are
sufficient for an ordinary C `for` loop, where the same AST node is only ever elaborated once.
They are **not** sufficient for Pypeline's own compile-time Python `for` loops, which are
unrolled by re-visiting the same AST statement once per loop iteration (`_elab_for`, via
`loop_instance_prefix` — see the "Python `for` loop unrolling" section): each unrolled visit
gets its own unique **instance** name, but a coordinate-only entity name would give them all
the *same* entity, even when a literal interpolated in the message (e.g. the loop variable
itself, `sim_print(f"lane {i}")` inside `for i in range(16):`) elaborates to a different
minimal literal width on each iteration (`i=0/1` → `uint1_t`, `i=2/3` → `uint2_t`, etc.). One
shared entity ending up with N differently-typed `argN` ports (whichever iteration happened to
define it) is invisible in native sim (which doesn't care about VHDL port widths) but fails
real synthesis — this exact shape shipped once in wireguard-fpga's
`encrypt_tb.py`/`decrypt_tb.py`, which had `sim_print(f"... lane {i} ...")` inside
`for i in range(16):`, and failed Vivado RTL elaboration with a port-width mismatch on first
real build.

Both `_elab_sim_print_stmt` and `_elab_sim_assert_stmt` append a `type_sig` suffix to
`func_base_name`, built from the already-elaborated `input_ports` list right before use —

```python
type_sig = "".join(
    f"_{ctype.replace('[', '_').replace(']', '')}" for (_, _, ctype) in input_ports
)
```

— mirroring `LOGIC.BUILD_FUNC_NAME`'s existing type-suffix pattern for ordinary submodule
entities (same bracket-sanitization, same `"_" + ctype` per-argument join) rather than inventing
a new mechanism. Call sites that share identical argument types (the overwhelming common case —
most `sim_print`/`sim_assert` calls aren't inside a literal-varying unrolled loop) still
correctly collapse onto one shared entity; only call sites whose argument types actually differ
get their own entity. Verified via a minimal `for i in range(16): if n==i: sim_print(f"lane
{i} matched")` repro: a coordinate-only name would produce one shared (broken) entity; the
`type_sig` suffix produces four correctly-typed entities
(`uint1_t`/`uint2_t`/`uint3_t`/`uint4_t`, one per distinct literal width actually used across
the 16 iterations), and the build succeeds.

The C-frontend printf path (`C_AST_PRINTF_FUNC_CALL_TO_LOGIC`) deliberately does **not** get this
suffix (`base_name_is_name = True`, with a comment noting the coordinate string was assumed
sufficient) — a safe assumption there, since real C has no equivalent compile-time loop
unrolling revisiting one AST node with varying literal types. `sim_finish()` takes no arguments
and is unaffected either way.

### Why a bare `char_t` scalar / `uint8_t[N]` array still need an explicit wrapper

A bare `{ch}` or `{name}` for any char-shaped value is **type-inferable** for hardware (the
ctype alone is enough to pick `%c`/`%s`), but silently inferring it is only *safe* for
simulation when the sim-side value's own Python formatting already matches hardware's
rendering — otherwise sim and hardware output would silently diverge. This is exactly why
`char_t[N]` arrays *can* auto-infer `%s` (see previous section) while a single `char_t`
scalar and `uint8_t[N]` arrays still cannot:

- **`char_t[N]` arrays**: the sim-side value is a `CharArray` (`pypeline.py`), whose
  `__str__` NUL-stops exactly like hardware's `%s` — Python's own f-string formatting of a
  bare `{name}` already produces the correct text, so inference is safe and no explicit
  wrapper is needed (see `pypeline_sim_DESIGN.md`).
- **A single `char_t` scalar**: `SimVal` is a plain `int` subclass, so Python's default
  `str()`/f-string formatting of a bare value gives a raw ordinal, not a character — and the
  ambiguity is genuine even in hardware (is a lone `char_t` meant as a number or a
  character?). `_sim_print_infer_spec` still raises an `ElaborationError`, pointing at
  `chr(expr)`.
- **`uint8_t[N]` arrays**: a plain `list` (not `CharArray` — only `char_t` arrays get that
  wrapper, since raw byte arrays aren't meant to behave like display strings) has no custom
  `__str__`, so Python's default list-repr formatting would be wrong. `_sim_print_infer_spec`
  still raises an `ElaborationError` here too; there is currently no wrapper that forces a
  `uint8_t[N]` array to print as `%s` (an untested, out-of-scope edge case).

`chr(...)` remains a genuine Python function (not just an elaborator marker), so it produces
identical text in both simulation (evaluated for real, before `sim_print` is ever called —
see `pypeline_sim_DESIGN.md`) and hardware (structurally recognized and unwrapped by the
elaborator).

### `%s` uses the argument's real array size (both frontends)

`%s` uses each string argument's real declared array size, in both frontends — the VHDL
codegen never actually needs a fixed size: `to_string(bytes : byte_array_t)` operates on the
*unconstrained* `byte_array_t` (`array (natural range <>) of unsigned(7 downto 0)`), so any
real length already works.

- `PRTINTF_STRING_TO_FORMATS`'s `%s` case sets `f.c_type = None` rather than a fixed
  placeholder — `None` is legal here since printf's `base_name_is_name=True` path skips the
  "all types must be concrete" check in `BUILD_FUNC_NAME`, and `.c_type` isn't consumed
  anywhere else in the `%s` codegen path (only `.specifier`/`.vhdl_to_string_toks` are).
- `C_AST_PRINTF_FUNC_CALL_TO_LOGIC` (the C frontend's printf call-site elaboration)
  pre-elaborates each `%s` argument into its own port wire — mirroring the existing
  `C_AST_STRLEN_FUNC_CALL_TO_LOGIC` precedent — and substitutes the argument's *real*
  discovered type/wire for that port.
- Pypeline's `_elab_sim_print_stmt` elaborates each interpolated value directly and uses its
  real type as the port type by construction (step 4 above), never a format-implied
  placeholder — no separate handling needed.

### Frontend-agnostic format-string plumbing (`Logic.printf_format_string`)

`VHDL.py`'s `GET_PRINTF_MODULE_TEXT` cannot read the format string via
`Logic.c_ast_node.args.exprs[0].value` for a Pypeline design — that pycparser-`FuncCall`-shaped
read only the C frontend can produce. Rather than have Pypeline fabricate a duck-typed
stand-in node just to satisfy that shape (rejected during design review as needlessly
confusing — `ASTMeta.raw` is specifically "the original AST node," not a general-purpose data
stash), `Logic` carries two real fields instead, mirroring the *existing* `vhdl_module_text`
(plain field) / `submodule_instance_to_ast_meta` (per-instance relay dict) precedent pair:

```python
self.printf_format_string = None                        # Logic.__init__
self.submodule_instance_to_printf_format_string = {}     # Logic.__init__
```

- **Population**: each frontend's printf call-site elaboration
  (`C_AST_PRINTF_FUNC_CALL_TO_LOGIC` in C, `_elab_sim_print_stmt` in Pypeline) sets
  `submodule_instance_to_printf_format_string[inst_name] = <quoted format string>` on the
  *containing* function's `Logic()`.
- **Extraction**: `BUILD_C_BUILT_IN_SUBMODULE_FUNC_LOGIC` copies the entry for a given
  instance onto that instance's own standalone `Logic.printf_format_string`, right alongside
  its existing `ast_meta` extraction — the same relay mechanism already used for instance
  source-location metadata.
- **Read**: `GET_PRINTF_MODULE_TEXT` reads `Logic.printf_format_string` directly and passes
  it to `VHDL.PRINTF_FORMAT_TO_VHDL_STRING`, as `GET_SIM_ASSERT_MODULE_TEXT` does its
  message. That calls `LOGIC.PRTINTF_STRING_TO_FORMATS(format_string)`, which is already
  frontend-agnostic — it always takes a plain string — and replaces each specifier, by its
  position, with the conversion of port `argN`; `%%` prints one `%`. A `%d`/`%u` argument
  whose type does not fit VHDL's 32-bit `integer` (`VHDL.PRINTF_INT_FITS_VHDL_INTEGER`: a
  `uint32_t` or wider, an `int33_t` or wider) prints through `to_dec_string`, which the
  module then declares (`VHDL.PRINTF_DEC_STRING_FUNCS_TEXT`); narrower ones keep
  `integer'image(to_integer(x))`, so their entities' text does not depend on the wide case.
  A `%s` argument prints through `to_string`, which stops at the first NUL and is
  declared inside `translate_off` like `to_dec_string`.

`Logic.__init__`/`DEEPCOPY`/`MERGE_COMB_LOGIC` follow the exact
`vhdl_module_text`/`submodule_instance_to_ast_meta` patterns respectively for both fields
(keep-whichever-set for the plain field; `UNIQUE_KEY_DICT_MERGE` — the plain-value variant,
not `C_AST_VAL_UNIQUE_KEY_DICT_MERGE`, since values here are ordinary strings — for the dict).
`Logic.REMOVE_SUBMODULE`/`COPY_SUBMODULE_INFO` need no matching handling: printf instances are
always uniquely named per call site (the coord string is baked into `func_base_name`), so the
duplicate-instance dedup/rename pass those two methods serve essentially never has two printf
instances to collapse or rename into each other, and a stale dict entry left behind after a
printf instance is removed as dead code is a harmless leak (never looked up again), not a
correctness bug.

### `_add_submodule_instance`'s optional output wire

`sim_print`'s printf instance is void (no return value). `_add_submodule_instance`
(`PY_TO_LOGIC.py`) gained default `output_wire=None, output_type=None` params, guarding its
final `_add_wire(logic, output_wire, output_type)` call with `if output_wire is not None:` —
the one pre-existing caller (`_elab_call`) always passes real values, so its behavior is
unchanged. This is what lets `sim_print`'s instance skip registering a `return_output` wire,
matching `BUILD_C_BUILT_IN_SUBMODULE_FUNC_LOGIC`'s existing
`elif submodule_logic.func_name.startswith(PRINTF_FUNC_NAME): pass` void handling.

### `%f` is not yet supported

No format-spec or wrapper function maps to a float specifier — `sim_print` has no way to emit
`%f`. Pypeline has no native Python-float representation for its bit-packed float type
(`make_float_t`), so there's no natural wrapper function (analogous to `hex`/`chr`) to add yet.
Discussed in [#345](https://github.com/JulianKemmerer/PipelineC/discussions/345).

### VHDL console output is clocked, not value-change-triggered

`GET_PRINTF_MODULE_TEXT` (`VHDL.py`) emits an ordinary clocked process, gated only by
`rising_edge(clk)` and `CLOCK_ENABLE(0) = '1'`, for a printf/`sim_print` submodule's console
`write(output, ...)` statement — with no argument signals in its sensitivity list, so it
fires once per enabled clock cycle unconditionally:

```vhdl
process(clk) is
begin
  if rising_edge(clk) then
    if CLOCK_ENABLE(0) = '1' then
      write(output, ...);
    end if;
  end if;
end process;
```

A VHDL `postponed process(CLOCK_ENABLE, arg0, arg1, ...)` looks like the more natural shape
but is wrong: a `postponed process` only re-executes at the end of a delta-cycle when
something in its sensitivity list actually transitions, so if `CLOCK_ENABLE` stays `'1'`
across consecutive clock cycles but none of the printed argument signals change value, the
process never gets a new event and silently skips printing — diverging from native
simulation, which prints every time the `sim_print`/`printf` statement executes while
enabled, regardless of whether the printed values repeat from the previous cycle (like a
real register clocking every enabled cycle, not just on value change).

Printf submodules have no timing latency or state regs of their own, so `LOGIC_NEEDS_CLOCK`
(`VHDL.py`) needs a special case to declare a `clk` port for them at all —
`or (Logic.is_c_built_in and LOGIC.IS_SIM_CTRL_FUNC_NAME(Logic.func_name))`, matching the
existing `LOGIC.LOGIC_NEEDS_CLOCK_ENABLE`'s `func_name.startswith(PRINTF_FUNC_NAME)` special
case that already makes `CLOCK_ENABLE` available independently. `IS_SIM_CTRL_FUNC_NAME` covers
`sim_assert`/`sim_finish` as well as printf, so all three get a `clk` port declared and wired via
the same generic port-declaration/instantiation machinery every other clocked module uses.

---

## `sim_print(..., debug=True)` — tagged prints for `pypeline_sim_debug.py`

`sim_print`'s optional `debug` keyword reuses `sim_print`'s elaboration machinery entirely —
same one-positional-argument f-string/literal constraint, same
`_build_sim_fmt_string`/`_sim_print_infer_spec` walker, same submodule-instance + CE-wiring
shape. `_elab_sim_print_stmt` first resolves `debug` from the call's keywords (via
`_try_eval_const`, raising `ElaborationError` unless it's a compile-time-constant `True`/`False`
literal); when `True`, it splices a synthetic `ast.Constant` tag node —
`"[SIM DEBUG PRINT: <abs path>:<N>]: "`, built from `os.path.abspath(self.src_file)` and
`stmt.lineno` — as the first element of the message's `JoinedStr.values`, so the tag participates
in the same f-string walk as the rest of the message (and thus renders through the same shared
printf backend as everything else). `debug=False` (the default) is a no-op at this stage. The
absolute path (rather than a bare basename) is deliberate: `path:line` text is recognized by most
terminals/editors as a clickable jump target.

The `debug` keyword is stripped before the "exactly one argument" check that applies to
`sim_print`'s message — any other keyword, or a non-constant `debug` value, is a hard
`ElaborationError`.

The tag must render **byte-for-byte identically** between native sim (built from
`sys._getframe(1)` at runtime, `pypeline.py`) and VHDL sim (built from `stmt.lineno`/
`self.src_file` at elaboration time, here) — both read line/file off the same source and both
resolve to an absolute path against the same process cwd (`pypeline_sim_debug.py` launches both
subprocesses from one unchanged working directory), so this holds by construction. That
byte-identical tagging is the basis for `pypeline_sim_debug.py`'s plain-string diff between the
two sims' console output (see `pypeline_sim_DESIGN.md`'s "`sim_print(..., debug=True)`" section
and `docs/pypeline_guide.md`).

Byte-identical *content* is necessary but not sufficient for a clean **pipelined** (non-`--comb`)
diff: there the native sim emulates the built pipeline latencies (see `pypeline_sim_DESIGN.md`
§"Pipelined native sim") and the *cycle* a tagged print lands on is subject to that emulation's
fidelity limits — valid-gate every probe (VHDL pipeline regs are `'U'` during warm-up), keep
probes in stateful (0-latency) MAINs rather than inside pipelined comb, and bundle a pipelined
MAIN's co-timed outputs into one struct wire. `--comb` compares (zero added latency) have none of
these constraints. The full list is in `pypeline_sim_DESIGN.md`'s Limitations subsection.

---

## `sim_assert` / `sim_finish` — simulation control builtins

Two more simulation-only builtins, modeled directly on `sim_print` above: `sim_assert(cond,
msg=None)` checks a condition every enabled cycle, and `sim_finish()` signals "stop simulating
now." Both are Pypeline-only (no C-frontend support) and reuse `sim_print`'s printf-family
plumbing — naming convention, manual `CLOCK_ENABLE` wiring, `LOGIC_NEEDS_CLOCK` clock-port
forcing, and the raw-HDL/void-output special cases in `LOGIC.py`/`VHDL.py`.

```python
from pypeline import sim_assert, sim_finish

sim_assert(n < 100, f"n grew too large: {n}")   # msg is optional, like sim_print's argument
sim_assert(ready)                                # bare condition, default message
if n >= 3:
    sim_finish()
```

### Shared printf-family naming: `IS_SIM_CTRL_FUNC_NAME`

`LOGIC.py` defines `SIM_ASSERT_FUNC_NAME = "sim_assert"` and `SIM_FINISH_FUNC_NAME =
"sim_finish"` alongside the existing `PRINTF_FUNC_NAME = "printf"`, plus a helper —
`IS_SIM_CTRL_FUNC_NAME(func_name)` — that's `True` for any of the three prefixes. Every place
that needs to recognize "this is a void, simulation-console-facing builtin that needs
`CLOCK_ENABLE`/`clk` and whose output never drives anything" calls `IS_SIM_CTRL_FUNC_NAME`
rather than special-casing `func_name.startswith(PRINTF_FUNC_NAME)` alone —
`LOGIC_NEEDS_CLOCK` and `C_BUILT_IN_FUNC_IS_RAW_HDL` in `VHDL.py`, `LOGIC_NEEDS_CLOCK_ENABLE`
and the various void-output/no-ripup checks in `LOGIC.py`. C-frontend-specific printf
parsing (`C_AST_PRINTF_FUNC_CALL_TO_LOGIC` and friends) has no matching `sim_assert`/
`sim_finish` counterpart, since neither has a C-callable form.

### Elaboration: `_elab_sim_assert_stmt` / `_elab_sim_finish_stmt`

`PY_TO_LOGIC.py`'s f-string-walking logic from `_elab_sim_print_stmt` was factored out into a
shared helper, `_build_sim_fmt_string(arg, stmt, builtin_name)`, which both `sim_print` and
`sim_assert`'s optional `msg` argument now call — same interpolation rules (bare `{expr}` for
ints, `char_t[N]` auto-`%s`, `hex(...)`/`chr(...)` markers), just parameterized by the calling
builtin's name for error messages.

`_elab_sim_assert_stmt` elaborates `cond` as a required hardware expression, converting it to
`uint1_t` the same way `if cond:` does (`_elab_if`: non-bool values compared `!= 0`), builds the
optional message via `_build_sim_fmt_string`, and stores it in a new frontend-agnostic dict on
`Logic` — `submodule_instance_to_sim_assert_msg` — mirroring
`submodule_instance_to_printf_format_string`. `_elab_sim_finish_stmt` takes no arguments and
just instantiates a void submodule with no message dict entry needed.

Like `sim_print` (see "Entity naming: why source coordinates alone aren't enough" above),
`_elab_sim_assert_stmt`'s `func_base_name` gets the same `type_sig` suffix built from its full
`input_ports` list (`cond`'s type plus any message-arg types) — a `sim_assert(cond, f"... {i}
...")` inside an unrolled Python loop is exposed to the identical entity-sharing/port-width-
mismatch bug as `sim_print`, fixed the same way. `sim_finish()` takes no arguments and needs no
suffix.

### VHDL codegen: `GET_SIM_ASSERT_MODULE_TEXT` / `GET_SIM_FINISH_MODULE_TEXT`

Both sample `CLOCK_ENABLE` with `GET_PRINTF_MODULE_TEXT`'s clocked-process shape (a plain
`process(clk)` gated on `rising_edge(clk)` + `CLOCK_ENABLE(0) = '1'`, not a `postponed process`
— see the previous section for why). The clocked process only records what happened on the
edge; a postponed process stops the simulation:

```vhdl
process(clk) is                                          -- sim_assert
begin
  if rising_edge(clk) then
    if CLOCK_ENABLE(0) = '1' then
      if cond(0) /= '1' then
        assert_failed <= '1';
        arg0_q <= arg0;                                  -- one copy per message argument
      end if;
    end if;
  end if;
end process;
postponed process(assert_failed) is
begin
  assert assert_failed = '0' report <msg of arg0_q, ...> severity failure;
end process;

process(clk) is                                          -- sim_finish
begin
  if rising_edge(clk) then
    if CLOCK_ENABLE(0) = '1' then
      finish_requested <= '1';
    end if;
  end if;
end process;
postponed process is
begin
  wait until finish_requested = '1';
  wait for std.env.resolution_limit;
  std.env.finish;
end process;
```

`std.env.finish` and an `assert ... severity failure` stop the simulator inside the delta
cycle that runs them, and a process the simulator has not run yet at that clock edge never
runs. Called from the clocked process, either one drops a `sim_print` of the same cycle
whenever GHDL runs the print's process later
([#361](https://github.com/JulianKemmerer/PipelineC/issues/361) for `sim_finish`). A
postponed process runs after every delta cycle of its time step, so it stops the simulation
once every process of the edge, including any clocked by a delta-delayed copy of the clock,
has run. By then the edge's register updates have changed the `sim_assert` entity's inputs,
so the message prints the copies (`argN_q`) the clocked process took on the edge; the report
expression is evaluated only when the assertion fails, so their initial `'U'`s never print.

The order of postponed processes within one time step is the simulator's choice. GHDL
(4.0.0-dev, mcode) runs them in elaboration order, which follows program order, so a finish in
the edge's own postponed phase would run before an assertion that a later `@MAIN` fails on the
same cycle, and the run would end with exit 0. So `sim_finish` waits one resolution unit (1 fs
in GHDL by default) first: every failing assertion of the finishing cycle stops the simulation
before the finish, whatever order the simulator picks, and the run ends one resolution unit
after the edge (for example `simulation finished @10001001fs` instead of `@10001ps`).
`inst/sim_finish_print_test.py` diffs a finishing cycle's prints,
`inst/sim_assert_fail_print_test.py` a failing cycle's prints and message, and
`inst/cocotb_verdict_test.py` checks that a failure on the finishing cycle fails the run.

`sim_assert`'s message is rendered by the same `PRINTF_FORMAT_TO_VHDL_STRING` as a
`sim_print` line (see "Frontend-agnostic format-string plumbing" above), which then strips the
auto-appended trailing-newline concatenation (`&LF&""`) that `_build_sim_fmt_string` always
adds — `assert ... report` messages shouldn't end with a literal newline the way a `sim_print`
line does. No message given (`msg=None`) falls back to a literal `"sim_assert failed"`.

`std.env.finish` (VHDL-2008) needs `use std.env.all;` in the per-entity `use` clause preamble
(`VHDL.py`, alongside the unconditional `use std.textio.all;`). Only `sim_finish` entities get
it: Quartus compiles VHDL-93, where `std.env` does not exist, so emitting it in every entity
failed every Quartus build.

### Native simulation: `SimFinish` and the CLI run loop

`sim_assert` raises `AssertionError` immediately in native simulation. `sim_finish()`
records a finish request and returns. Once all MAINs have completed their final pass,
`_run_clock_cycle` raises `SimFinish` before committing the cycle's register writes.
`run_sim()` catches it and prints an early-stop message. Standalone `sim_call()` reports
the same exception at its outermost call boundary. See the
[native simulation control builtins](pypeline_sim_DESIGN.md#sim_assert--sim_finish--simulation-control-builtins).

---

## Custom Operator Registration

> Elaboration reads the registries (`_operator_registry`,
> `_left_operator_registry`, `_unary_operator_registry`, `_mux_registry`, and the
> `_generic_*` matcher lists) **directly**. It never consults
> `_registered_binary_op_names` / `_registered_unary_op_names` / `_registered_mux_type_names`
> — those are the native-simulation dispatch gate and are documented in
> `pypeline_DESIGN.md`. Nothing about `SIM_SOFT_OPS` can change the hardware that gets
> built.
>
> Two elaboration rules here are the authority that simulation mirrors, and both were
> once mismatched:
> - **Unary `-` on an integer** widens by one bit and becomes signed (`_elab_unary`,
>   following `C_TO_LOGIC.GET_UNARY_OP_NEGATE_INT_UINT_C_CODE`).
> - **A constant shift amount** goes to the `CONST_SL`/`CONST_SR_<n>_<type>` built-in and
>   never reaches the registry; only a variable amount looks up an implementation
>   (`_elab_binop`).

Any binary or unary Python operator can be overloaded for specific operand types by
registering a hardware function. The elaborator checks the registry before the built-in
path; registered implementations take full precedence.

### Three registration functions

| Function | Matches on | Use case |
|---|---|---|
| `register_operator(op, lhs, rhs, impl)` | exact `(lhs, rhs)` pair | variable shifts with a specific amount type; arithmetic on struct types |
| `register_left_operator(op, lhs, impl)` | `lhs` only (rhs derived from impl's signature) | variable shifts where the amount width is inferred |
| `register_unary_operator(op, operand, impl)` | operand type | unary negation, custom bitwise ops |

All three accept either a **string name** (module-level callable) or a **callable directly**
as `impl`. They also accept an optional `scope=<callable>` keyword argument for scoped
registrations (see below).

The `op_str` values map to Python operators:

| `op_str` | Python operator |
|---|---|
| `"SL"` | `<<` (shift left) |
| `"SR"` | `>>` (shift right) |
| `"PLUS"` | `+` (addition) |
| `"MINUS"` | `-` (subtraction) |
| `"NEGATE"` | `-` (unary negation) |
| `"GT"` `"GTE"` `"LT"` `"LTE"` | `>` `>=` `<` `<=` |
| `"EQ"` `"NEQ"` | `==` `!=` |

`lhs`/`rhs`/`operand` may also be a **type matcher** (`any_uint_t`, `any_int_t`,
`any_integer_t`, `uint_upto(n)`, `int_upto(n)`) instead of a concrete type — in that case
`impl` must be a **factory** `func(lhs_type[, rhs_type]) -> hw_func`, called lazily the first
time a given concrete type (pair) is seen and memoized back into the exact registry
afterward. See `pypeline_DESIGN.md`'s "Generic (Matcher-Based) Registrations" for the full
resolution order and the `INFERRED` escape-hatch sentinel. This is what
`include/pypeline/operators/` (the soft-operator library) uses throughout, since a soft
adder can't be registered per concrete width.

### Binary operator lookup in `_elab_binop`

For shift operators (`SL`/`SR`), a non-negative constant amount uses the built-in
`CONST_SL_<n>_<type>` or `CONST_SR_<n>_<type>`. A negative constant amount raises an
`ElaborationError`. A variable shift of a plain negative constant uses the minimum
signed width of the constant, before the ordinary expression path would widen its negation.

For a variable amount, `_elab_binop` looks up the implementation by the exact type pair,
including generic matches, then by the left type alone. The shared
[`shift_operator_impl`](pypeline_DESIGN.md#operator-dispatch) validates the amount and
selects an adapter if the registered amount port is narrower. A shift without an
implementation has no inferred lowering and raises `NotImplementedError`.

For **all other binary operators** the same exact/left-match lookup runs after the operands
are elaborated. This enables `+` on struct types (e.g. `float32_t + float32_t`) to dispatch
to a registered implementation before falling through to the arithmetic built-in path.
`_elab_registered_binary_operator` is shared by shifts, the general binary path and
comparisons. It declares the connections at the callee's formal port types so the
VHDL writer converts the actual operands as it does for ordinary calls.

```python
float_add_32 = make_float_adder(float32_t)
register_operator("PLUS", float32_t, float32_t, float_add_32)   # callable, not string

@MAIN
def add_floats(a: float32_t, b: float32_t) -> float32_t:
    return a + b   # dispatches to float_add_32
```

### Unary operator lookup in `_elab_unary`

```
1. op_name = UNARY_OP_MAP[type(expr.op)]   e.g. "NEGATE"
2. operand_wire, typ = _elab_expr(expr.operand)
3. impl = _unary_operator_registry.get((op_name, typ))
4. If found: resolve impl, emit submodule instance; ret_type from callee return wire
5. If not found: fall through to built-in UNARY_OP
      - `NOT` / `~`: output type = operand type
      - `NEGATE` on integers: output type = `int(width+1)_t` (signed, one bit wider)
      - `NEGATE` on floats: output type = operand type
      - Function name always encodes the **input** type (e.g. `UNARY_OP_NEGATE_uint8_t`)
```

### Comparison operator lookup in `_elab_compare`

`_elab_compare` mirrors `_elab_binop`'s exact/generic lookup, inserted before the
sign-promotion/built-in-compare-emission code, so `<`/`<=`/`>`/`>=` can be overloaded for
any type, struct or int:

```
1. lhs_wire, l_type = _elab_expr(left)
   rhs_wire, r_type = _elab_expr(right)
2. Exact match:  _operator_registry.get((op, l_type, r_type))
3. Generic match: _resolve_registered_impl / _resolve_generic_operator (matcher scan + memoize)
4. Left match:   _left_operator_registry.get((op, l_type)) / generic left match
5. If found and not INFERRED: resolve impl, emit submodule instance
6. Otherwise: fall through to the built-in sign-promote-and-compare path (unchanged)
```

This is what lets `include/pypeline/operators/soft_cmp.py` (and, for structs,
`floating_point.py`'s `register_float_ops`) provide `>` `>=` `<` `<=` for the first time.

### Scoped operator registrations

Registrations made with `scope=<callable>` are **active only while that callable is being
elaborated**. This lets a factory function install temporary operator overloads for the
intermediate types it uses internally, without polluting the global registry:

```python
def make_float_adder(float_t):
    man_t = float_t.typeof('man')
    M_LEN = len(man_t)
    man_hidden_t = make_uint_t(M_LEN + 1)
    signed_man_t = make_int_t(M_LEN + 2)
    negate_man_h = make_negate(man_hidden_t, signed_man_t)
    sr_signed    = make_shifter_SR(signed_man_t)

    def float_add(left: float_t, right: float_t) -> float_t:
        x_signed = -x_man_h          # uses scoped NEGATE for man_hidden_t
        y_aligned = y_signed >> diff  # uses scoped SR for signed_man_t
        ...

    register_unary_operator("NEGATE", man_hidden_t, negate_man_h, scope=float_add)
    register_left_operator("SR", signed_man_t, sr_signed, scope=float_add)
    return float_add
```

**Mechanism** (`pypeline.py` + `_elaborate_live_func`):

- Global registries: `_operator_registry`, `_left_operator_registry`, `_unary_operator_registry` — keyed `(op, type_str)` → impl.
- Scoped registries: `_scoped_operator_registry` etc. — keyed `id(scope_func)` → `{key: impl}`.
- `_push_scoped_registrations(func)`: merges the scoped entries for `func` into the global registries, returning a list of `(registry, key, old_value)` triples.
- `_pop_scoped_registrations(saved)`: restores the previous values from that list.
- Called in `_elaborate_live_func` around `elab.elaborate()` in a `try/finally` block so scoped entries are always cleaned up.
- Because the push happens **before** elaboration begins and stays in effect for the entire elaboration, nested callee closures (e.g. `abs_sum` called inside `float_add`) automatically inherit the scoped overloads.

**Resolving `impl`** — `_resolve_registered_impl(impl_name, expr)`:

- If `impl_name` is a **string**: look up in `parser_state.FuncLogicLookupTable`, else in `module_globals`, else raise.
- If `impl_name` is a **callable**: call `_elaborate_live_func(impl_name.__name__, impl_name)` directly (used for scoped callables not at module level).

---

## Pypeline Pragmas (`PART` / `MAIN_MHZ`)

Pypeline provides Python equivalents for the two most common PipelineC C pragmas:

```c
// PipelineC C syntax
#pragma PART "xc7a35ticsg324-1l"
#pragma MAIN_MHZ my_main 100.0
void my_main() { ... }
```

```python
# pypeline Python syntax
PART("xc7a35ticsg324-1l")

@MAIN(100.0)
def my_main(): ...
```

### `PART(...)` — FPGA Target Device

```python
PART("xc7a35ticsg324-1l")
```

Called once at module level (usually near the top of the design file). Sets the global
`_part_registry` string in `pypeline.py`.

`PY_TO_LOGIC.PARSE_FILE` reads `pypeline._part_registry` after executing the module and
writes it to `parser_state.part`. This value is forwarded to the synthesis backend
(Vivado or PYRTL); when `None` the tool chain defaults to a software timing estimator.

### `@MAIN` clocks

```python
@MAIN(25.0)         # positional rate: the unnamed clock of that rate
@MAIN(mhz=25.0)     # keyword
@MAIN(eth_clk)      # a clock from make_clock(...); also clock=eth_clk
@MAIN               # no clock: assigned by _assign_clocks
def my_main(): ...
```

`_register_main` records the clock, a `pypeline._Clock` or None, in the MAIN's record,
`wrapped._pypeline_main.clock` (also for `MAIN(fn, mhz=...)` and `MAIN(fn, clock=...)`).
`_set_main_clock(parser_state, name, identity)` puts a MAIN on a clock identity
`(mhz, name)`: `main_mhz[name]` is the rate, `main_clk_group[name]` the clock's name, and
`main_syn_mhz[name]` the clock's `syn_mhz` (from `pypeline_clock_syn_mhz`), else the rate.
Step 7 does this for a `@MAIN` def and Step 7.2 for the others, from `_MainInfo.clock`;
a bare MAIN starts on `(None, None)`. `_add_late_mains` does it for the MAINs it adds.

`name` is the MAIN's name: the module-prefixed function name (`file_a_main` for imported
sub-files, bare name for the top file), or its `name=`.

### Context-aware elaboration

Before Step 7 elaborates MAIN bodies,
[`pypeline.ContextAnalysis.infer_main_clocks`](pypeline_DESIGN.md#elaboration-context)
resolves any bare MAIN whose body or statically named helper reads `context.clock`,
including a global instance's `<key>_INST` MAIN ([Step 6.1](#instance-mains-step-61)). It
uses the plain-wire connection graph, in which an `Inst` wire joins its MAIN to its users,
explicit MAIN clocks and clock-marked wires.
Clock-dependent branches, ASYNC wires and non-joining instances provide no edge. A reader with no independent source
or more than one clock is an `ElaborationError` recommending `@MAIN(clk)`. The ordinary
`_assign_clocks` pass remains authoritative for `main_mhz` and crossing checks.
If its result after trimming disagrees with the clock used for elaboration, the compiler
reports the mismatch and recommends an explicit clock.

`FuncElaborator.context_values` supplies the declared `(mhz, name)` identity, reconciled
part/backend names and build `is_sim` value while `BIND_CONTEXT` is active. The context
dependency scanner follows static Python helper calls and prunes constant `if` and
conditional-expression branches. It doesn't follow a method called on a value, and a
struct method's key has no context digest
([#475](issues_inventory.md#issue-475)). Context-dependent functions have no context-free Step 6
stub. On first call, `_elaborate_live_func` keys them by a digest of the context tuple, so
the same live `@hw_func` gets distinct logic when called from different clock domains or
build modes. `parser_state.pypeline_context_fields_used` records those reads for build
records and replay checks.

### Clock domains

The user guide's [Part IV](pypeline_guide.md#part-iv--multiple-clock-domains) is the
reference for what a design may say. The compiler fills the same `ParserState` fields the
C front end does (`main_mhz`, `main_clk_group`, `main_syn_mhz`, `clk_mhz`, `clk_group`,
`async_wires`, `clk_cross_var_info`), so the back end needs no Pypeline branch, plus its
own:

| Field | Holds | Filled by |
|---|---|---|
| `pypeline_wire_decls` | wire key → `WireDecl(ann, bare_name, loc, binding)` for every global `Wire`/`Input`/`Output`/`Inst`/`Fifo` | `_discover_global_wires` |
| `pypeline_clock_names` | clock identity → its Python name (`eth_clk`), for messages and the report | `_discover_global_wires` |
| `pypeline_clock_syn_mhz` | clock identity → its `syn_mhz` | `_assign_clocks` |
| `pypeline_clock_crossings` | the crossing report's `CrossingRow`s | `_check_clock_crossings` |
| `wire_clocks_checked` | wires whose clocks were checked leaf by leaf | `_check_clock_crossings` |

PARSE_FILE runs the clock steps after trimming, the dangling check and `@wires`
validation, in this order: `_assign_clocks`, `_check_global_insts` (which adds the global
FIFOs' MAINs), `_check_clock_crossings`, `_check_clock_bindings`, then the global-wire
rule checks. `ELABORATE_LIVE_ROOTS` runs none of them: native simulation runs one clock.

`_clock_str(parser_state, identity)` names a clock in messages, `eth_clk
(clk_125p0_eth_rx)` or `clk_100p0`. Notes and warnings go through
`_print_clock_message_once`: PARSE_FILE runs several times per build, and each message
prints once per process.

### Clock bindings, markers and clock names

`_discover_global_wires` records each global's `WireDecl`, and:

- **Markers.** An `ASYNC` annotation (`ann.is_async`) puts the key in
  `parser_state.async_wires`; its `pipeline_timing` is `"volatile"`, as `ann.volatile` is
  set. A clock marker stays on `ann.clock` for clock assignment and the crossing check.
- **Bindings.** A global whose initializer is a `_Clock` (`pll: Input[uint1_t] = clk`)
  binds that clock to the pin or wire; any other initializer is still an error. An
  `Output` cannot carry a clock (a clock net has one driver, which an `Output` does not
  model), a binding takes no `ASYNC` or clock marker, and the type must be `uint1_t`. A
  clock has one binding: a second pin or wire for one identity is an error that says two
  clocks of one rate need names. The binding fills `clk_mhz[key]` and, for a named clock,
  `clk_group[key]`, as the C front end's `CLK_MHZ` / `CLK_MHZ_GROUP` do, so every back-end
  consumer (`VHDL.GET_ALL_USER_CLOCKS`, the internal-signal and `dont_touch` emission in
  `WRITE_MULTIMAIN_TOP`, `get_nets` versus `get_ports` in
  `SYN.WRITE_CLK_CONSTRAINTS_FILE`) works unchanged. `WireDecl.binding` keeps the clock.
- **Clock names.** Every other module global bound to a `_Clock` gives
  `pypeline_clock_names` its first Python name for that clock. A name starting with `_`
  is skipped, and so is a declared wire, which is named after its pin.

`_check_clock_bindings` runs last: a bound clock must be the clock of some MAIN, since
that is what tells the back end which clock the net carries. The error lists the MAINs'
clocks.

### Clock assignment (`_assign_clocks`)

`_assign_clocks` replaces `LOGIC.INFER_CLOCK_DOMAINS` for Pypeline; the C front end keeps
it. First the design's clocks (every MAIN's, every marker's and binding's) are checked for
agreement with `pypeline._clock_conflict`, and each `syn_mhz` goes into
`pypeline_clock_syn_mhz`. Then a multi-source breadth-first search, one per clock
(`_clocks_reached`):

- **Nodes** are MAINs and plain wires (`_wire_joins_clocks`). A plain wire is a declared
  global that is not `ASYNC` and not the wire of a declaration with `joins_clocks` False (a
  global FIFO, or a split instance whose clock isn't known yet). An `Inst[f]`'s wire is
  plain, so its `<key>_INST` MAIN joins its users.
- **Edges** join a plain wire to every MAIN with an instance of a function that uses it
  (`global_wire_access`), writers and readers of any leaf alike. A function's MAINs
  come from `FuncToInstances` (`GlobalWireUse.mains`), so a wire used one call deep reaches
  the MAIN above it.
- **Sources** are the MAINs with a clock, the wires with a clock marker and the wires of
  split instances, which are on the instance's clock (`_stated_clock`). A
  stated-clock wire reached from another clock passes nothing on; the crossing check
  reports it.
- **Flow** reaches only bare MAINs; a MAIN with a clock keeps it.

A [split instance](#split-instances) has users on several clocks, so its own must be known
before its wire can pass it on. After each search `_assign_split_clocks` settles one more
instance from the clocks found so far, and the search runs again: first those with a
`clock`, or with a `clock_port` whose user has a clock, and then one whose users have one
clock between them. Two clocks with no `clock_port` user to choose is an error. Designs
without split instances search once.

Each bare MAIN then takes:

- **one clock**: that clock, with a note `Clock of bare @MAIN 'reader': clk_100p0, from
  @MAIN 'driver' -> wire 'shared' (used by ... at top.py:9) -> @MAIN 'reader' (...)`. An
  instance MAIN and a `@wires` MAIN get no note.
- **two clocks**: an `ElaborationError` naming both paths, built from the BFS parents
  and the access records' lines (`_wire_access_loc`). When a path passes through an
  `Inst[f]`'s wire, the error is worded for the instance instead ("it is used on ... and
  on ..."). An instance MAIN reached by two clocks takes one, and
  `GlobalInstDecl.check_users` reports its users' clocks.
- **none**: the default clock `(None, None)`, with a warning when it shares an async wire
  or a global FIFO with functions on other clocks.

### The crossing check (`_check_clock_crossings`)

Runs after `_check_global_insts`, so every MAIN, the FIFOs' included, has its clock. For
each wire in `pypeline_wire_decls`:

- **A pin** (`Input`): its readers' clocks. An `ASYNC` pin gives a row per reading clock
  (kind `ASYNC pin`, write clock None). A pin with a clock marker must be read on that
  clock. Any other pin must be read on one clock.
- **Any other wire:** for each writer (with one instance; the wire rules report the
  rest), its clock must be the wire's stated clock if it has one. Each path it writes
  (`GlobalWireUse.write_paths()`: the driven paths, with the constant prefix of a
  dynamic-index write, or the whole wire) is compared with every read path that overlaps
  it (`GlobalWireUse.read_paths`, `LOGIC.GLOBAL_WIRE_PATHS_OVERLAP`) on every reader
  instance. A reader on
  another clock is a row for an `ASYNC` wire (kind `ASYNC wire`, the longer of the two
  paths as its label) and otherwise the error:

  ```
  ElaborationError: wire 'status.eth_up' crosses clocks without a crossing.
    driven on clock eth_clk (clk_125p0_eth_rx) by eth_rx() at top.py:24
    read on clock clk_100p0 by sys() at top.py:31
  Declare it an async wire, and synchronize it in the reader:
    status: Wire[status_t, ASYNC]
  or move the values through a global FIFO:
    status_q: Fifo[status_t] = global_fifo(4)
  ```

  An `ASYNC` wire never read on another clock gets a warning: its paths stay timed.

Being leaf by leaf, the check passes a struct wire whose fields are written on different
clocks and read on their writers' clocks, and a global FIFO's `{wr, rd}` wire, whose `wr`
leaves are used on the write clock and `rd` leaves on the read clock. An instance's wire
passes, since its users share one clock, and a split one's since each stream's user and the
part that has it do. Every wire checked goes into
`wire_clocks_checked`, and `VHDL.WRITE_MULTIMAIN_TOP` skips its whole-wire "Cannot have
multiple clock domains for shared global" check for those; C designs keep that check.

Each stream of a global FIFO then gets a row, kind its initializer's kind, with the clocks
of the MAINs that write and read it (the FIFO MAIN's, on one clock). Rows are sorted by source file and line.

### The crossing report

`WRITE_CLOCK_CROSSING_REPORT(parser_state, out_dir)` writes `clock_crossings.log`, an
aligned table, and `clock_crossings.json`, one record per row with `crossing`, `clocks`,
`write_clock`, `read_clock` (port names), `kind`, `hardware`, `depth` and `source`
([guide](pypeline_guide.md#the-crossing-report)). Clocks go by their Python names, a pin
as `pin`. `_crossing_hardware` gives a row's hardware and depth:

| Row | hardware | depth |
|---|---|---|
| async wire or pin | `none` | — |
| async FIFO | `xpm_fifo_async` (`VHDL.CLK_CROSS_USES_XPM`) or `built-in async` | `async_depth`, at least 16 for XPM |
| FIFO from `global_fifo`/`global_sync_fifo` on one clock | `make_stream_fifo` | `n` rounded up to a power of two, at least 2 |
| FIFO from a module | the module's factory name | — |

A design with no rows gets a log that says so. `AUTO_PIPELINE.WRITE_0_ADDED_CLKS_INIT_FILES`
calls the writer for Pypeline builds, the first step that writes VHDL, when part and tool
are known.

### Resets (`_assign_resets`)

[Guide](pypeline_guide.md#resets). A reset is a `pypeline._Reset` (`make_reset()`) bound
to a module-level `uint1_t` `Input` or `Wire` on its declaration line.
`_discover_global_wires` records each binding as a `ResetDecl` (the `_Reset`, `Input` or
`Wire`, bare name, location) in `ParserState.pypeline_resets[wire key]`, and rejects a
binding on an `Output`, `Inst` or `Fifo`, with an `ASYNC`, `VOLATILE` or clock marker,
of another type than `uint1_t`, or of one `_Reset` twice. In hardware code the name means
the wire: `_try_eval_const` declines an expression that reads a global wire whose module
global holds its binding (`_refs_bound_wire`, also for clock pins), or `if rst:` would
fold the truthy Python object. A module's wire is matched by its name
(`pypeline_bound_module_wire_names`), so `MODULES[0].rst` or a loop variable's
`module.rst` is the wire too, in a function whose scope holds neither the reset nor its
module (a library factory given the module).

`_assign_resets(parser_state)` runs in `PARSE_FILE` after `_check_global_insts`, when every
MAIN has its clock. It fills `ParserState.main_resets[MAIN] = MainReset(source, policy)`
(reset wire key, `"requested"` or `"all"`) for each MAIN with a reset:

- a registered `@MAIN` (`_main_registry`'s `_MainInfo`): `pypeline._resolve_main_reset`
  with the clock primaries of every clock the design names (`_design_clocks`:
  MAINs' and wires' clocks, and every clock object in a design module's globals,
  `ParserState.pypeline_module_clocks`, so an unnamed `make_clock(100.0, reset=rst)` no
  MAIN references still gives `@MAIN(100.0)` its reset; `pypeline._clock_primary_resets`);
- a global instance's MAIN or a same-clock FIFO's:
  `pypeline._global_inst_main_reset`, its clock's primary reset under `"all"`. The
  `decl.unreset_mains` get none: an async FIFO's side MAINs, except a split instance's links'
  on the instance's clock, and a split instance's parts on other clocks.

Native sim calls the same two `pypeline` functions, so both agree on every MAIN's reset.
Then the rules, each an `ElaborationError`: a reset named by `make_clock` or
`MAIN(reset=)` but bound to no wire; `"all"`, or a `Reg[T, RESET]` below the MAIN, with no
reset; a MAIN whose reset a function below it drives; a `"all"` user MAIN
(`GlobalInstDecl.user_mains`, filled by `_check_global_insts`) of an async FIFO, of a split
instance on a clock of its `unreset_mains`, or of a global instance or same-clock FIFO that resets with another reset; a reset pin used on
two clocks (MAINs it resets and functions reading it); a reset `Wire` driven on another
clock than a MAIN it resets. A MAIN *uses* its reset under `"all"`, or under
`"requested"` with a `Reg[T, RESET]` below it (`_reset_regs_below`). A reset no MAIN uses
and no function reads gets a NOTE; a reset pin is then removed from `global_vars`,
`input_wires` and `pypeline_wire_decls`, so it makes no port. A raw `vhdl()` function
without `reset=` under an `"all"` MAIN gets a NOTE. Reset wires count as shared globals
(`LOGIC.GLOBAL_VAR_IS_SHARED`), so a reset `Wire`'s writer exports it in
`module_to_global` even when no function reads it.

Per register, `_elab_ann_assign` passes `_RegType.reset_mode` (`Reg[T, RESET]` "reset",
`Reg[T, NO_RESET]` "no_reset", else `None`) to `_declare_state_reg`, which stores it in
`VariableInfo.reset_mode`, and sets `VariableInfo.init_explicit` for an `= value` outside
compiler-generated source (`_is_generated_source`: the synthetic `/<marker>/` paths of
`pypeline._GENERATED_SOURCE_DIR_MARKERS`). `_elab_vhdl_text_stmt` reads `vhdl(text,
reset="sync")` into `Logic.vhdl_reset` and rejects a raw function argument named `reset`.
`VHDL.LOGIC_NEEDS_RESET` and `VHDL.STATE_REG_RESETS` decide what resets from these
([VHDL design](VHDL_DESIGN.md#resets)).

**ASIC initializers.** `CHECK_ASIC_REGISTER_INITS(parser_state, target)` raises one error
listing every `init_explicit` register, instance by instance, that does not reset under its
MAIN's policy (`VHDL.STATE_REG_RESETS`), and warns once per function about a
compiler-generated initial value (an `AUTO_FSM`'s one-hot `st1h_r = 1`) that does not.
`SYN.RESOLVE_BUILD_TARGET` calls it for a declared ASIC target
([SYN design](SYN_DESIGN.md#2-choosing-a-tool)).

---

## `AUTO_PIPELINE(func, latency, start_latency, max_latency)` — Forced Submodule Pipelining

Python equivalent of PipelineC's `#pragma AUTOPIPELINE [N]` (see
`examples/autopipelined_submodules.c`), plus a `.latency` feedback channel the C pragma
doesn't have. It forces the synthesizer to slice (insert pipeline registers) through
calls made through the tag object, even when the call sits inside a register/feedback
context that would otherwise forbid added latency (`CAN_HAVE_ADDED_LATENCY` false
there). An optional constraint fixes, seeds or caps how many registers that call gets.
The tagging mechanism lives in `LOGIC.Logic()`, `AUTO_PIPELINE.py` and `SWEEP.py` and is shared
with the C frontend. The Pypeline frontend adds one field of its own:

```python
# LOGIC.py — present on every Logic(), C and Python frontends alike
# inst_name -> LOGIC.AutoPipelineLatency(latency, start_latency,
# max_latency); all None = unconstrained. Persists per Logic().
self.sub_inst_to_auto_pipeline_latency = {}
# Explicit (input, output) Reg boundaries of make_auto_pipeline_with_io_regs.
self.pipeline_io_registers = None
# Pypeline frontend only: inst_name -> AUTO_PIPELINE.canonical_key, so the
# sweep's built latencies can be harvested per call site and fed back
# into .latency (see AUTO_PIPELINE.HARVEST_AUTO_PIPELINE_LATENCIES / AUTO_PIPELINE_DESIGN.md)
self.sub_inst_to_auto_pipeline_key = {}
```

`_elaborate_live_func` copies the wrapper's explicit `pipeline_io_registers`
pair for diagnostic use. The tag still governs only the core.

`AutoPipelineLatency` is a small, picklable value class. Its methods are `from_tag`,
`is_unconstrained`, `is_fixed`, `upper_bound`, `key_suffix`, `describe` and
`conflict_with_fixed`. The C frontend stores an unconstrained one for a bare
`#pragma AUTOPIPELINE`, and `AutoPipelineLatency(latency=N)` for `#pragma AUTOPIPELINE N`
(`-1` remains a legacy spelling of unconstrained).

Some consumers only test whether an instance is in the dict:
- `AUTO_PIPELINE.TimingParams.GET_SUBMODULE_LATENCY`, which reports zero latency for tagged instances;
- `SUB_HAS_AUTO_PIPELINE_IN_HIER`, the forced-slicing gate, checked even when
  `CAN_HAVE_ADDED_LATENCY` is false.

The constraint values themselves are read by:
- the sweep's region enforcement (`AUTO_PIPELINE.COLLECT_AUTO_PIPELINE_REGIONS` /
  `ENFORCE_AUTO_PIPELINE_REGIONS`, see [`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md#6-constrained-auto_pipeline-regions-latency--start_latency--max_latency));
- the fixed-latency table built for sweep-less builds (`AUTO_PIPELINE.BUILD_FIXED_AUTO_PIPELINE_TIMING_PARAMS`);
- the realized-constraint safety check (`AUTO_PIPELINE.CHECK_AUTO_PIPELINE_CONSTRAINTS_REALIZED`).

None of these depend on which frontend produced the `Logic()`.

### Syntax — a callable tag object, not a wrapper around a call expression

```python
MY_AP = AUTO_PIPELINE(some_func)                                  # unconstrained
MY_AP = AUTO_PIPELINE(some_func, latency=2)                       # fixed latency
MY_AP = AUTO_PIPELINE(some_func, start_latency=1, max_latency=4)  # sweep start / cap
rv = MY_AP(x)                                                    # some_func(x), auto-pipelined
MY_AP.latency                                                    # int; see below
```

`AUTO_PIPELINE` is a class in `pypeline.py`. Each instance carries:
- the wrapped `func`;
- the constructor constraint (`fixed_latency`, `start_latency`, `max_latency`);
- a lazily computed `canonical_key`: `PY_TO_LOGIC.CANONICAL_CALLABLE_KEY(func)` plus
  `latency_suffix()`, which is empty when unconstrained. Both are deterministic per source,
  never based on `id()` or call order.
- a `latency` resolved at construction.

The `latency` is resolved in this order:
1. The fixed latency, if one was given.
2. Otherwise the value in the module-level cross-pass cache
   (`pypeline._auto_pipeline_latency_cache`, installed by `AUTO_PIPELINE.DO_AUTO_PIPELINE_LATENCY_PASSES`'s
   pin-and-confirm loop). A fixed latency that disagrees with the cache raises.
3. Otherwise `start_latency`, if this is a sweep build
   (`pypeline.AUTO_PIPELINE_BUILD_MODE() == "sweep"`).
4. Otherwise 0.

The class-level `_is_auto_pipeline_pragma` flag is the elaborator's duck-type probe,
exactly like `@sim_output`'s `_is_sim_output`. `__call__` is `func(x)` while `.latency`
is 0 and an N-deep native-sim delay line otherwise, so proto-simulation needs no
special-casing.

`.latency` is a read-tracked property. Any read flips
`pypeline._auto_pipeline_latency_was_read`, and inside a build it also records the served
value in `pypeline._auto_pipeline_served`. `AUTO_PIPELINE.DO_AUTO_PIPELINE_LATENCY_PASSES` skips the extra
pass when nothing was read, or when every served value already equals what was built.

`__repr__` is deliberately address-free *and fully distinguishing*: it embeds the
wrapped func's canonical key when the compiler is loaded, plus the constraint as
written. This matters because instances get captured in factory closures whose cell
reprs feed canonical-name hashing.

Canonical-name determinism across re-executions is load-bearing for the whole feature.
It needed three hardening fixes in the naming machinery itself, all regression-tested by
`double_parse_file_test.py`'s strict key-set equality:
1. `_canonical_func_name`'s two closure-hash branches (all-params-missing and
   missing-params/derived-vars) encode cell values via `_stable_val_repr` instead of raw
   `repr(v)`, whose address content changed every execution. For callables,
   `_stable_val_repr` recurses into `_callable_canonical_name`.
2. `_callable_canonical_name` special-cases `_is_auto_pipeline_pragma` objects: it recurses
   into the wrapped `.func` and appends the constraint's key suffix. Without this, every
   instance would collapse to the same `pypeline_AUTO_PIPELINE` token, and wrappers around
   different cores would collide.
3. `pypeline.@struct`'s `_format_struct_param_value` encodes callable factory params by
   module+qualname instead of `sha256(repr(func))`.

Unlike the older wrapper-call syntax this replaced (a function wrapped around the call expression), the
constraint and `func` are genuine Python attributes resolved by genuine Python
execution. That has three consequences:
- nothing is re-parsed out of AST argument nodes;
- the callee doesn't have to be written as a literal direct-call expression;
- the tag can't leak onto a nested call inside the arguments (the old "next
  instantiation" quirk).

### Validation

There are two layers.

**At construction.** `AUTO_PIPELINE.__init__` checks:
- types and non-negative values;
- that `latency` isn't combined with the other two keywords;
- `start_latency <= max_latency`;
- consistency with a `@pipeline_latency(k)` wrapped function;
- the removed `depth=` keyword.

The errors name the user's own construction site.

**At elaboration.** `_validate_auto_pipeline_constraints` runs next to
`_validate_pipeline_latencies`, but outside that function's early return for designs
without fixed-latency functions. It rejects:
- a constrained call site whose function hierarchy contains another AUTO_PIPELINE call
  site. A nested region reports zero latency to its container, so the outer constraint
  could not count it.
- a fixed `latency=N > 0` on a function that can't take added registers (state,
  feedback, raw HDL).

`_validate_pipeline_latencies` rejects constraints that conflict with a
`@pipeline_latency(k)` callee (`AutoPipelineLatency.conflict_with_fixed`).

More registers than help are no error: the scheduler puts them in empty stages at the
end and prints a note
([`AUTO_PIPELINE_DESIGN.md` §9](AUTO_PIPELINE_DESIGN.md#from-a-number-of-registers-to-a-budget)).

### Elaboration (`FuncElaborator._elab_call`)

One branch at the top of `_elab_call`, one tagging block at the bottom.

**Probe at the top** — before the existing callee-resolution logic runs, check whether
`expr.func` resolves (closure cell or global, via `_try_eval_const`) to an
`AUTO_PIPELINE` instance; if so the callee `Logic` comes straight from the live object:

```python
def _elab_call(self, expr):
    auto_pipeline_call = None
    auto_pipeline_probe = self._try_eval_const(expr.func)
    if getattr(auto_pipeline_probe, "_is_auto_pipeline_pragma", False):
        auto_pipeline_call = auto_pipeline_probe
        callee_name = getattr(auto_pipeline_call.func, "__name__", "auto_pipelined")
        callee_def = self._elaborate_live_func(callee_name, auto_pipeline_call.func)
    elif ...:  # ── Resolve callee ── (unchanged)
```

The tag object itself never becomes a submodule instance — `_elaborate_live_func`
elaborates the wrapped `func` (with its usual canonical-name memoization), and the
ordinary instance-construction tail runs with `expr.args` as the wrapped function's own
real argument list.

**Tag at the bottom** — immediately after `_add_submodule_instance(...)`, keyed to
exactly the instance this call created:

```python
        _add_submodule_instance(...)
        if auto_pipeline_call is not None:
            self.logic.sub_inst_to_auto_pipeline_latency[inst] = (
                LOGIC.AutoPipelineLatency.from_tag(auto_pipeline_call)
            )
            self.logic.sub_inst_to_auto_pipeline_key[inst] = (
                auto_pipeline_call.canonical_key
            )
            self.logic.sub_inst_to_auto_site[inst] = (auto_pipeline_call.site,)
        return port_return, ret_typ
```

`sub_inst_to_auto_site` holds the construction site of the object the call uses
(`pypeline` `.site`): which clock goals each object is built for comes from it
([AUTO_DESIGN.md](AUTO_DESIGN.md#7-clock-goals-of-auto-objects)).

All three dicts live on `self.logic`, the `FuncElaborator`'s own per-function `Logic()`
object. A tag used inside one function body therefore only affects calls elaborated
within that same function, matching the C implementation's per-`Logic()` scoping.
The C frontend's forward-looking `next_func_call_auto_pipeline_latency` field carries a
pending `#pragma AUTOPIPELINE [N]` constraint to the next call; the Pypeline path
doesn't use it.

## `AUTO_COMB_AREA_OPT(func)` — Combinational Area Optimization

`_callable_canonical_name` recognizes the `_is_auto_comb_area_opt_pragma` tag and
includes its wrapped callable in identity. `_elaborate_live_func` handles it
before ordinary source unwrapping: `AUTO_COMB_OPT.BUILD_FUNC` elaborates and
validates the pure source, prepares shared HLS candidates and returns the
selected callable. The result is elaborated through the ordinary path.
`pypeline_comb_opt_tag_entities` maps the tag key to that result's entity.

The transformation runs in `--comb` builds too. Generated typed locals preserve
edge cast chains, including narrowing followed by sign extension. Generated
helpers are registered in the current parser state before a saved graph is
emitted; repeat parsing must never reuse live callables from a previous import.
`pypeline_comb_area_opt_candidates` holds the original and materialized alternatives,
and `pypeline_comb_area_opt_reports` holds choices for explicit tags.

The generated body contains no registers or temporal metadata, so an enclosing
`AUTO_PIPELINE` sees ordinary sliceable combinational logic. Default `AUTO_FSM`
prepares the same alternatives during bootstrap and rematerializes them before
emitting a saved schedule, comparing complete scheduled area. There is no
AUTO_COMB_AREA_OPT-specific backend operator. See
[`AUTO_COMB_OPT_DESIGN.md`](AUTO_COMB_OPT_DESIGN.md).

The same elaboration seam handles `_is_auto_comb_delay_opt_pragma`, dispatching to
the delay objective of `AUTO_COMB_OPT.BUILD_FUNC`. Its separate tables are
`pypeline_comb_delay_opt_candidates` and `pypeline_comb_delay_opt_reports`; both tags
use `pypeline_comb_opt_tag_entities`. Canonical identities preserve objective
and nesting order. Generated candidates are re-elaborated before final timing
scoring. Primitive-only generated scopes retain exact operator semantics;
arbitrary inherited user scopes still use the conservative fallback.
`AUTO.TimingModel` pins a read-only dependency-path timing snapshot across reparses;
`AUTO` also supplies the delay rewrites. No backend primitive or additional
candidate synthesis is introduced. See
[`AUTO_COMB_OPT_DESIGN.md`](AUTO_COMB_OPT_DESIGN.md).

## `AUTO_FSM(func)` — Resource-Shared State Machines

`AUTO_FSM(func)` implements a pure combinational function as a state machine
holding ONE copy of each distinct operation, instead of the parallel logic the
source literally describes. Full design in
[`AUTO_FSM_DESIGN.md`](AUTO_FSM_DESIGN.md); this section covers only what the
elaborator does.

### Elaboration (`FuncElaborator._elab_call`)

The probe sits in the same `if`-chain as AUTO_PIPELINE's, one `elif` below it,
and duck-types on `_is_auto_fsm_pragma`. The difference is what gets
instantiated: **not** the tagged function, but a generated wrapper around it,
whose shape depends on whether a schedule has been computed yet.

```python
        elif getattr(tag_probe, "_is_auto_fsm_pragma", False):
            import AUTO_FSM as _AUTO_FSM_MOD

            auto_fsm_call = tag_probe
            generated = _AUTO_FSM_MOD.BUILD_AUTO_FSM_FUNC(
                auto_fsm_call, self.parser_state, self
            )
            callee_name = generated.__name__
            callee_def = self._elaborate_live_func(callee_name, generated)
```

- **No schedule installed** (bootstrap pass, a call site new to the build until
  `AUTO_FSM.REPARSE` schedules it, `--comb`, `--no_synth`): a
  combinational passthrough, `o.data = func(s.data); o.valid = s.valid`. Its job
  is to put `func` — and every operation inside it — into the design so
  `SYN.ADD_PATH_DELAY_TO_LOOKUP` measures the delays the scheduler needs.
- **Schedule installed**: the generated FSM, produced by joining the schedule
  with a fresh elaboration of `func`. `BUILD_AUTO_FSM_FUNC` receives the
  elaborator itself so it can call `_elaborate_live_func` on the tagged function
  — code generation reads that function's `Logic` graph, and on this pass
  nothing else would elaborate it (the passthrough that did so on the bootstrap
  pass is gone).

Tagging mirrors AUTO_PIPELINE's, immediately after `_add_submodule_instance`:

```python
        if auto_fsm_call is not None:
            self.logic.sub_inst_to_auto_fsm_key[inst] = auto_fsm_call.binding_key
            self.logic.sub_inst_to_auto_site[inst] = (auto_fsm_call.site,)
```

The key is the call site's `binding_key`: its canonical key, or that key at one
clock goal when objects of the key are used at different goals
([AUTO_FSM_DESIGN.md](AUTO_FSM_DESIGN.md#310-clock-goals)).

Unlike `sub_inst_to_auto_pipeline_key`, this changes nothing about how SYN or
SWEEP treat the instance — a generated FSM entity holds `Reg` state, so it is
already atomic and zero-added-latency. The tag exists so the driver can *find*
AUTO_FSM call sites, and so `AUTO_FSM.FUNC_SUBTREE_HAS_AUTO_FSM` can open up delay
measurement inside the stateful container that holds one (see
[`AUTO_FSM_DESIGN.md`](AUTO_FSM_DESIGN.md#35-delay-measurement)).

`_callable_canonical_name` gains an `AUTO_FSM_<inner>` case beside the
`AUTO_PIPELINE_<inner>` one, for the same reason: the tag object has no
distinguishing qualname of its own, so its identity is the wrapped function's.

### Side tables for code generation

Code generation re-emits operations as Python source, which needs two things the
`Logic` graph does not carry. Both are populated as a side effect of ordinary
elaboration and initialized in `PARSE_FILE`:

| `parser_state` field | contents | written by |
|---|---|---|
| `pypeline_entity_callables` | entity name → the live Python callable that produced it | `PARSE_FILE` step 6 (top-level `@hw_func`s, before any elaboration runs) and `_elaborate_live_func` (anything reached only through a closure alias) |
| `pypeline_const_wire_values` | func name → {constant wire → Python value} | reserved for constants that cannot be recovered from the wire name |
| `pypeline_builtin_op_info` | built-in operator entity → (op name, operand c types) | `_bin_func_name`, at the two `_elab_binop` / `_elab_compare` sites that build a built-in operator instance |
| `pypeline_bit_manip_info` | bit-manipulation entity → (which builtin produced it, its constant arguments) | `_record_bit_manip_render`, beside every `_register_bit_manip_logic` call |
| `pypeline_operator_impl_ops` | registered operator implementation entity → the op names dispatched to it | `_record_operator_impl`, at the registered-operator sites of `_elab_unary`, `_elab_binop` (variable shifts and the general case) and `_elab_compare` |
| `pypeline_name_full` | collapsed canonical func name → full, uncollapsed name | `_elaborate_live_func`, only when a name actually collapsed |
| `pypeline_type_canonical` | collapsed `@struct`/`@enum` canonical name → full, uncollapsed name | `_register_struct_recursive` / `_register_enum`, only when a name actually collapsed |
| `pypeline_live_types` | `@struct`/`@enum` C type name → the live class registered under it | `_register_struct_recursive` / `_register_enum`; read by `AUTO._TypeResolver` for a type no signature names |
| `pypeline_canonical_name_owner` | canonical func name → `(module, qualname, src_file, line)` of the closure that first produced it | `_elaborate_live_func`; also the collision guard (see below) |

Three of them exist because AUTO's graph work needs what an operation means, and
each answers a question the entity NAME cannot be trusted for:

- **`pypeline_builtin_op_info`.** A built-in operator has no Python source, so
  AUTO_FSM cannot take it apart — but the soft-operator library can supply an
  equivalent that it can, and asking for the right factory needs the operator
  and its operand types. `BIN_OP_PLUS_uint32_t_uint32_t` does encode both, but
  parsing that back out is re-deriving a formatting decision; recording it is
  the same pattern `pypeline_entity_callables` already uses.
- **`pypeline_bit_manip_info`.** The name of a bit-manip entity encodes widths
  and constant positions but not which primitive produced it — `uint8_uint1_3`
  is either a bit-slice assign or a `bit_assign()` call, and `int16_0_0` is a
  bit read. AUTO_FSM has to re-emit these as source when it decomposes
  something, and a soft adder's body is almost entirely bit reads and
  `bit_assign`s: without this table, descending into one would fail to
  regenerate and silently fall back to keeping the operation atomic.
- **`pypeline_operator_impl_ops`.** An operator dispatched to a registered
  implementation, such as the default soft comparator, elaborates as an ordinary
  call. The call keeps the operator's meaning, and this table says which operators
  an entity computes. AUTO's cleanup takes the comparison from it, so the range
  proof can fold one the operand widths decide, such as `uint1 > 1`
  ([AUTO_FSM_DESIGN.md](AUTO_FSM_DESIGN.md#31-building-the-dag)); it collects a set
  of op names, and the proof uses an entity only when exactly one comparison was
  dispatched to it. The design diagram draws such a call as the operator
  ([DIAGRAM_DESIGN.md](DIAGRAM_DESIGN.md#which-functions-are-drawn)).

`setdefault` in every writer: first writer wins, matching
`_elaborate_live_func`'s own dedup. Live callables are kept off `Logic` entirely
(no `DEEPCOPY`/pickle hazard). The top-level recording happens in the *stub*
pass rather than during elaboration because AUTO_FSM code generation runs
mid-elaboration and may need a unit that has not been elaborated yet.

`pypeline_name_full`, `pypeline_type_canonical`, and `pypeline_hash_ext_info` (in `SYN.py` / `AUTO_PIPELINE.py`)
feed `SYN.WRITE_NAME_INDEX_LOG`'s `name_index.log`, so every collapsed hash in a build's own
output is decodable without cross-referencing a second log file — see
[docs/SYN_DESIGN.md](SYN_DESIGN.md#build-output-name_indexlog).

### Determinism requirements

Node ids in a schedule are local instance names — operation name plus
`_loc_str` source coordinates — and the generated entity's name is a hash of the
schedule. So the same design must re-parse to byte-identical generated source,
or entity names would churn between the driver's passes and cross-pass matching
would break. This rides on exactly the guarantees the next section describes,
and `double_parse_file_test.py` covers an AUTO_FSM design for it.

### Repeated `PARSE_FILE` support (the pin-and-confirm loop's foundation)

`AUTO_PIPELINE.DO_AUTO_PIPELINE_LATENCY_PASSES` re-runs `PARSE_FILE` after the throughput sweep so
`.latency` reads resolve to real values (see [`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md#5-latency-pin-and-confirm-loop-pypeline-designs-only)). `PARSE_FILE` therefore supports
being called more than once per process:

- **Resolved target before elaboration:** internal re-parses pass `resolved_part`
  to `PARSE_FILE`. A source `PART(...)` remains authoritative; otherwise the
  reconciled target is available before compiler-owned FSM schedules and pinned
  pipeline recipes are validated. Restoring the target after elaboration is too
  late for these caches.
- **`sys.modules` eviction**: `exec_module` only re-executes the top design file;
  modules imported as a consequence of executing a design (sub-file designs, library
  modules) are snapshot-diffed and evicted before a re-parse, so the whole design
  import graph re-executes — otherwise cached sub-files would neither re-register
  their `@MAIN`s (the registry is cleared per parse) nor reconstruct their
  `AUTO_PIPELINE` objects against the current latency cache. Compiler modules predate
  the snapshot and survive (required: the latency cache lives in `pypeline` module
  state).
- **Software exports:** the import clears and fills the host-type and software-file
  registries. `PARSE_FILE_FOR_BUILD` writes their artifacts after the first parse.
  See [The host-export registry](pypeline_DESIGN.md#the-host-export-registry).
- **Design source frozen for the whole build:** a later pass re-parses the design
  hours after the first one. If a design file were edited in between, that pass
  would elaborate different code than the one the sweep measured, or
  `inspect.getsource` would return shifted lines. So a build's first parse
  (`PARSE_FILE_FOR_BUILD`) calls `FREEZE_DESIGN_SOURCES(out_dir)` right before
  `PARSE_FILE`. After
  that, three kinds of read return a file's first-read bytes for the rest of the
  process:
  - the import loader (`SourceFileLoader.get_code` is patched), so eviction
    re-executes the frozen bytes against the new latency cache;
  - `inspect.getsource` (`linecache` entries with `mtime=None`, keyed by the
    absolute paths loaders and code objects use);
  - direct AST reads (`READ_SOURCE_TEXT`).

  Only re-read sources are frozen: the design's files and `include/pypeline`.
  The compiler's own `src/*.py` modules, Python's stdlib and site/dist-packages,
  and generated Python under the output directory load normally.
  `<out_dir>/source_provenance.json` lists each frozen file's sha256 and size,
  plus `disk_drift`: whether it changed on disk by exit, meaning an edit the
  build did not use. It is evidence only, never part of a synthesis cache key.
  `DESIGN_SOURCE_HASHES()` gives the same hashes to `SIM.WRITE_BUILT_HARDWARE`,
  whose record a testbench simulation refuses once any of them changes
  ([Simulating built hardware](SIM_DESIGN.md#simulating-built-hardware)).
  Library callers of `PARSE_FILE` don't freeze anything.
  Data files and other inputs a design's import reads (firmware sources, say) are not
  frozen: a subprocess such as gcc reads them too. They must stay unchanged while a
  build runs, since every import reads them again, and nothing runs only once per build
  ([Code that runs during design import](pypeline_guide.md#code-that-runs-during-design-import)).
  A file the import declares with `pypeline.depends_on` joins `DESIGN_SOURCE_HASHES()`
  with the hash it was first declared with (`pypeline.DECLARED_FILES()`), and
  `source_provenance.json` lists it marked `declared`. So the up-to-date check and a
  testbench on built hardware notice when it changed between builds. A later import
  that finds other contents prints a warning, and the record keeps the first hash, so
  the next build builds again.

### AUTO objects at several clock goals: `PARSE_FILE` parses until the goal tables settle

`PARSE_FILE` is a loop around `_PARSE_FILE_ONCE`, the import and elaboration above.
After each parse, `AUTO.AUTO_GOAL_TABLES` computes from its instances which binding
each AUTO_PIPELINE / AUTO_FSM object resolves to and which keys are split
([AUTO_DESIGN.md](AUTO_DESIGN.md#7-clock-goals-of-auto-objects)). When those differ
from the tables the parse used (`pypeline.AUTO_GOAL_TABLES()`), they are installed and
the design is parsed again. A design whose AUTO keys are each used at one goal yields
empty tables and parses once. Two factory calls of one function at two goals take two more parses on a build's
first parse (one telling objects apart by site, one by goal); later parses of the build
start from the installed tables and parse once. A state the loop has already been
through means the goals an object is used at depend on what it resolves to, and is an
`ElaborationError`. Once settled, an AUTO_PIPELINE object used at several goals whose
`.latency` the design read is an `ElaborationError` too
(`AUTO.AUTO_GOAL_READ_PROBLEMS`).

The tables are module state of `pypeline`, so a re-parse in the same process starts
from them, which `double_parse_file_test.py` covers with `auto_goal_split_design.py`.
- **Per-parse compiler cache cleanup**: the re-parse branch runs
  `LOGIC.DEL_ALL_CACHES()` + `SYN.DEL_ALL_CACHES()` (the shared part of the cleanup the C
  frontend's `C_TO_LOGIC.DEL_ALL_CACHES()` runs at the end of its own `PARSE_FILE`) plus the zero-clk TimingParams
  cache. Two concrete staleness bugs this prevents: the func-name-keyed trim/collapse
  memo would skip trimming freshly rebuilt Logic (leaking normally-pruned dead logic —
  e.g. built-in ops' unused clock-enable branch muxes, whose generated names GHDL
  rejects — into VHDL), and `_other_partial_logic_cache` would merge Logic objects
  mutated by the previous parse's trimming.
- The `.latency` read flag is reset at the top of every parse.
- **Design parameters** keep their values across parses. Their declarations
  re-register per parse (next section).

`src/tests/pypeline_tests/inst/double_parse_file_test.py` regression-tests all of this
in-process. Its freeze case runs in a subprocess, because the hook patches that
process's import loader. It edits a two-file design between parses and checks
that the second parse elaborates the frozen code, that `inspect.getsource` stays
frozen, that the scope rules hold, and that the manifest records the drift.

### Design parameters (`param()`, `-D`)

The user-facing rules are in
[Build Parameters](pypeline_guide.md#build-parameters-param-and--d). `param()`, the `-D`
table, the injected-global checks and the parameter report live in `pypeline.py`
([pypeline_DESIGN.md](pypeline_DESIGN.md#design-parameters-param--d)). The elaborator's
part:

- **Per parse.** `PARSE_FILE` clears the previous import's declarations
  (`RESET_DESIGN_PARAM_DECLARATIONS`) before re-executing the design, which declares
  them again. Values survive eviction, so every pass sees the ones the first parse saw.
- **After the import**, `PARSE_FILE` runs `pypeline.CHECK_DESIGN_PARAM_USE` over
  `pypeline.DESIGN_PARAM_SOURCE_FILES` (the modules loaded since the first parse) and
  then `pypeline.PRINT_DESIGN_PARAM_BANNER_ONCE`. The check reads the frozen source
  text through `READ_SOURCE_TEXT`.
- **Injected globals in hardware bodies.** Plain Python, and `_try_eval_const`'s
  `eval`, see builtins without help. `_elab_name` gets an explicit last step: an
  injected `int` or `bool` becomes a constant. Any module binding or global wire found
  earlier shadows it, as in Python.
- **Recording.** `WRITE_SOURCE_PROVENANCE` writes `pypeline.DESIGN_PARAM_REPORT()` as
  `design_params`.

`design_params_test.py` (unit) and `design_params_build_test.py` (build_report_device_models)
cover it; see [pypeline_TESTS.md](pypeline_TESTS.md#design-parameter-coverage).

### Test coverage

`src/tests/pypeline_tests/inst/auto_pipeline_test.py` is the Pypeline translation of
`examples/autopipelined_submodules.c` (FIFO omitted; backpressure faked with a toggling
`Reg[uint1_t]` instead), using a module-level `AUTO_PIPELINE(test_pipeline)` tag called
through inline `Reg[T]` boundary registers.
`src/tests/pypeline_tests/inst/auto_pipeline_harvest_test.py` unit-tests the
harvest/seed machinery and `CANONICAL_CALLABLE_KEY` determinism;
`auto_pipeline_latency_test.py` asserts the full pin-and-confirm loop end-to-end
against a real sweep.

---

## `MULTI_CYCLE[ncycles]` / `Reg[T, tag]` — Multi-Cycle Path Constraint

Python equivalent of PipelineC's `#pragma MULTI_CYCLE <ncycles> <start_reg> <end_reg>`
(see `examples/mcp/mcp_test.c`). It relaxes Vivado setup timing between two named
registers by `<ncycles>` clock cycles, letting slow combinational logic (e.g. integer
division) spread across multiple cycles without forcing the synthesizer to pipeline it.
The underlying mechanism is entirely in `LOGIC.Logic.mcp_tuples` and `AUTO_MULTI_CYCLE.py` and is
shared, unmodified, with the C frontend:

```python
# LOGIC.py — already present on every Logic(), C and Python frontends alike
self.mcp_tuples = set()  # Tuples of (ncycles, start_reg, end_reg) — strings
```

`AUTO_MULTI_CYCLE.py`'s `GET_MCP_PATH_CONSTRAINTS` emits Vivado setup `N`,
hold `N-1`, and endpoint `DONT_TOUCH` constraints. The VHDL emitter also applies
`dont_touch` to the tagged register signals before synthesis can absorb them.
Both consume `mcp_tuples` generically by register name, independently of which
frontend produced the `Logic()`. The Python elaborator populates the same field
as the C frontend; see [MCP preservation and constraints](AUTO_MULTI_CYCLE_DESIGN.md#2-constraints).

### Syntax — tag the `Reg[T]` declarations, not a call

Earlier drafts considered a bare `multi_cycle(32, data0, data1)` statement and a
`with multi_cycle(...):` block, but both read like a hardware-producing call/region. The
chosen syntax tags the two `Reg[T]` declarations directly, with no parens anywhere in the
pragma itself:

```python
MC = MULTI_CYCLE[32]
data0: Reg[my_struct_t, MC.start]
data1: Reg[my_struct_t, MC.end]
```

`MULTI_CYCLE[ncycles]` is ALL_CAPS (matching `PART`/`MAIN_MHZ`-style pragmas) and uses
**subscript, not call syntax** — matching the `Reg[T]` / `Feedback[T]` / `Wire[T]` bracket
idiom already used for declarative annotations, as opposed to parens which mean
"instantiate hardware." `Reg[T, tag]` is a 2-tuple subscript (vs. the plain `Reg[T]`
single-type subscript) that attaches the role marker to that one register declaration:

```python
# pypeline.py
class _MultiCycleRole:
    def __init__(self, tag, is_start):
        self.tag = tag
        self.is_start = is_start

class _MultiCycleTag:
    def __init__(self, ncycles):
        self.ncycles = ncycles
        self.start = _MultiCycleRole(self, is_start=True)
        self.end = _MultiCycleRole(self, is_start=False)

class _MultiCycleMeta(type):
    def __getitem__(cls, ncycles):
        if not isinstance(ncycles, int):
            raise TypeError(f"MULTI_CYCLE[ncycles] expects an int, got {ncycles!r}")
        return _MultiCycleTag(ncycles)

class MULTI_CYCLE(metaclass=_MultiCycleMeta):
    pass
```

`_RegType` carries an optional `multi_cycle_role`, and `_RegMeta.__getitem__` accepts
either the usual single type (`Reg[T]`) or a `(type, role)` tuple (`Reg[T, tag]`):

```python
class _RegType:
    def __init__(self, inner_ctype, multi_cycle_role=None):
        self.inner_ctype = inner_ctype
        self.multi_cycle_role = multi_cycle_role

class _RegMeta(type):
    def __getitem__(cls, inner_type):
        if isinstance(inner_type, tuple):
            base_type, role = inner_type   # role must be a _MultiCycleRole
            return _RegType(base_type, multi_cycle_role=role)
        return _RegType(inner_type)
```

`MULTI_CYCLE`/`_MultiCycleTag`/`_MultiCycleRole` are plain Python objects with no
hardware-wire involvement, so `MC = MULTI_CYCLE[32]` and `Reg[T, MC.start]` evaluate as
ordinary Python at every layer (module exec, proto-simulation, `_try_eval_const`) — no
simulation-specific code is needed anywhere for this feature.

### Elaboration (`FuncElaborator._elab_ann_assign` / `_tag_multi_cycle_reg`)

`_elab_ann_assign`'s existing `isinstance(ann_val, _RegType)` branch (which already calls
`_declare_state_reg`) gets one addition: if a role was attached, tag the just-declared
register:

```python
self._declare_state_reg(var_name, inner_ctype, stmt.target, init_py_val)
if ann_val.multi_cycle_role is not None:
    self._tag_multi_cycle_reg(var_name, ann_val.multi_cycle_role)
return
```

Because the tagging call happens at the exact same point `_declare_state_reg` runs, the
elaborator never needs to separately verify "is this a register declared in this
function" the way the `with`/bare-call drafts would have — it's guaranteed by
construction.

`FuncElaborator.__init__` adds one tracking dict, keyed by the live `_MultiCycleTag`
object (default identity hashing — no string lookups involved):

```python
self._multi_cycle_pending: dict = {}  # _MultiCycleTag -> [start_name, end_name]
```

`_tag_multi_cycle_reg` records each side and emits the `mcp_tuples` entry once both sides
of the same tag have been seen:

```python
def _tag_multi_cycle_reg(self, var_name, role):
    pending = self._multi_cycle_pending.setdefault(role.tag, [None, None])
    idx = 0 if role.is_start else 1
    if pending[idx] is not None:
        raise ElaborationError(...)   # same .start/.end tagged twice
    pending[idx] = var_name
    if pending[0] is not None and pending[1] is not None:
        if getattr(role.tag, "_is_auto_multi_cycle_tag", False) is True:
            ncycles = role.tag._ncycles_for_compiler()   # not a design read
            self.logic.auto_multi_cycle_tuples[(pending[0], pending[1])] = (
                LOGIC.AutoMultiCycleConstraint.from_tag(role.tag)
            )
        else:
            ncycles = role.tag.ncycles
        self.logic.mcp_tuples.add((str(ncycles), pending[0], pending[1]))
```

**AUTO_MULTI_CYCLE tags.** A `pypeline.AUTO_MULTI_CYCLE(...)` tag has the same `.start` / `.end`
`_MultiCycleRole`s, so it goes through exactly this path.
- It still emits a normal `mcp_tuples` entry, holding the elaborated count; C designs and
  constraint-writer consumers see nothing new.
- It additionally records `Logic.auto_multi_cycle_tuples[(start_reg, end_reg)]`, holding the tag's
  canonical key and its `latency=` / `start_latency=` / `max_latency=` constraint. The
  sweep uses that record to raise the count and match timing reports; see
  [`AUTO_MULTI_CYCLE_DESIGN.md`](AUTO_MULTI_CYCLE_DESIGN.md#3-sweep-feedback).
- The count is read through `_ncycles_for_compiler()`, which is **not** tracked as a design
  read. That is what lets `AUTO_MULTI_CYCLE.CHECK_AUTO_MULTI_CYCLE_TAGS_READ` refuse an AUTO_MULTI_CYCLE whose `.latency`
  no design code consumed.
- Error messages name the tag as `AUTO_MULTI_CYCLE(<constraint>)` (`_multi_cycle_tag_str`).

Handshake expressions like `cycles_since_launch == MC.latency + 1` are ordinary
`_try_eval_const` constant folding of a closure object's attribute. That evaluation is
the tracked design read.

On a pin-and-confirm pass 2, `PARSE_FILE` re-executes the design with
`pypeline.SET_AUTO_MULTI_CYCLE_LATENCY_CACHE` installed, and the tag resolves to the built count.
The resolved count is part of the tag's naming identity (`pypeline._stable_key`), so the function holding
the registers gets a new canonical name. Its content (the handshake constant) changed, so
a skip-if-exists entity file from pass 1 is never reused.
`auto_multi_cycle_unit_test.py::test_elaboration_and_cache_reparse` checks both the count and the
rename.

`elaborate()` validates, after the statement-elaboration loop and before
`_connect_final_state_wires()`, that every tag created during the function ended up fully
paired (a tag with only `.start` or only `.end` used is an `ElaborationError`):

```python
for tag, (start_name, end_name) in self._multi_cycle_pending.items():
    if start_name is None or end_name is None:
        raise ElaborationError(...)  # tag missing its .start or .end partner
```

### Test coverage

`src/tests/pypeline_tests/inst/multi_cycle_test.py` is the Pypeline translation of
`examples/mcp/mcp_test.c`: `data0`/`data1` become `Reg[my_struct_t, MC.start]` /
`Reg[my_struct_t, MC.end]` inside `my_fsm`, replacing `#pragma MULTI_CYCLE 32 data0
data1`. Like `auto_pipeline_test.py`, it includes a `PART(...)` call (Arty A7-35T) since
multi-cycle path constraints are Vivado-only and require real synthesis to exercise; it's
a synthesis-only test run by hand (see `run_all.sh`), not part of the proto-simulation
suite.

AUTO_MULTI_CYCLE elaboration is covered by `auto_multi_cycle_unit_test.py` (unit), and the library wrapper
`make_stream_auto_multi_cycle` by `stream_auto_multi_cycle_test.py`, which runs in
native sim and in synth `--comb`.

---

## Fixed User Pipelines

`@pipeline_latency(N)` populates the shared
`LOGIC.ParserState.func_fixed_latency` table. `_register_pipeline_latency`
reads the live callable's `_pipeline_latency` metadata and keys it by the final
hardware name. Top-level registration occurs during the stub pass; closure/live
registration occurs before completed-entity reuse, so neither declaration order
nor deduplication can discard timing metadata. Imported aliases and factory
specializations use the same canonical naming rules as ordinary calls.

The backend reports N total cycles and zero compiler-added cycles for the tagged
function. Its callers can acquire alignment and additional pipeline stages.
`_validate_pipeline_latencies` rejects AUTO_PIPELINE requests inside the tagged
implementation, where they would violate the immutable boundary. Explicit
AUTO_PIPELINE latency constraints on the tagged function itself must agree with N
(`latency=N`, `start_latency=N`, `max_latency>=N`).

For auto-pipelined RAMs, `_register_pipeline_latency` records the callable's
`_auto_pipeline_ram` metadata in `ParserState.auto_pipeline_rams` alongside its
selected fixed latency. Each candidate is re-elaborated as ordinary fixed-latency
hardware; the shared backend aligns callers without slicing through memory state.
Live simulation roots generated by factories obtain their source from `linecache`.
See [auto-pipelined RAM compilation](AUTO_PIPELINE_DESIGN.md#ram-compiler-sweep-and-simulation).

Within a stateful or fixed Python body, calls into a fixed-pipeline hierarchy
populate `Logic.submodule_latencies_are_self_timed`. Their physical outputs are
consumed in the current clock's stage zero, as with a stateful AUTO_PIPELINE caller.
Pure callers still account for the complete child latency and align transactions.
This Python-only annotation leaves the C frontend's scheduling behavior unchanged.

`_new_parser_state` initializes the Python side tables shared by file parsing and
`ELABORATE_LIVE_ROOTS`. The latter elaborates existing callable roots for selective
native alignment without importing a design again or requiring MAIN decorators.
Global discovery records `pypeline_global_wire_names`, mapping backend names to
native module-qualified wire keys. The simulation architecture and activation
rules are documented in
[pypeline_sim_DESIGN.md](pypeline_sim_DESIGN.md#fixed-user-pipelines).

The native-sim side of that design is the last section of `PY_TO_LOGIC.py`.
`PREPARE_PIPELINE_LATENCY_SIM(roots, build_timing=None)` runs `ELABORATE_LIVE_ROOTS`,
builds zero-added-clock (or the build's) `AUTO_PIPELINE.TimingParams`, and installs a
dispatch closure in each outermost sliceable function's `_sim_model_cell`. The dispatch
evaluates a `_SimPipelineGraph` stage by stage. A function with several graphs picks the
one for this call: first the graphs under the running MAIN, named by the root frame
`pypeline_sim._call_main` pushes (lanes made by one factory share every call-site
location), then by call-site location, skipping frames with none. Different timing among
graphs it cannot tell apart is a `RuntimeError` ("ambiguous timing variant"). `pypeline.py` and `pypeline_sim.py` import
`PY_TO_LOGIC` lazily, only once their declaration gate finds a reachable nonzero
`@pipeline_latency`, so plain native sim never loads the compiler. The section imports
`AUTO_PIPELINE` and `AUTO` inside its functions, leaving `PY_TO_LOGIC`'s own module
imports unchanged.

## `@wires` — Just-Wires Synthesis Hint

Python equivalent of PipelineC's `#pragma FUNC_WIRES <func_name>` (see
`include/leds/leds_port.c`, which tags its `#pragma MAIN leds_module` function this way).
It tells the synthesizer that a function's entire hierarchy reduces to pure
rewiring/bit-casting — no real combinational delay — so it should be treated as
zero-delay rather than timed/estimated:

```c
// PipelineC C syntax
#pragma FUNC_WIRES my_struct_to_bytes
byte_array_t my_struct_to_bytes(my_struct_t x) { ... }
```

The underlying mechanism is entirely in `LOGIC.ParserState.func_marked_wires` (a
`set()` of func names) and `SYN.py`'s `LOGIC_IS_ZERO_DELAY`, and is shared, unmodified,
with the C frontend — the same way `AUTO_PIPELINE`/`MULTI_CYCLE` are:

```python
# LOGIC.py — already present on every ParserState, C and Python frontends alike
self.func_marked_wires = set()   # func_name -> tagged "just wires" by #pragma FUNC_WIRES
```

```python
# SYN.py
def LOGIC_IS_ZERO_DELAY(logic, parser_state, allow_none_delay=False):
    if logic.func_name in parser_state.func_marked_wires:
        return True
    ...
```

Porting the feature to Pypeline therefore required **no changes to `LOGIC.py` or
`SYN.py`** — only teaching `PY_TO_LOGIC.py` to populate the same set, keyed by the
final hardware name.

### Syntax — `@wires` decorator, implies `@hw_func`

```python
from pypeline import wires

@wires
def my_struct_to_bytes(x: my_struct_t) -> uint8_t[4]:
    ...
```

Unlike `AUTO_PIPELINE(func)` (wraps a function's call sites) or `MULTI_CYCLE[...]` (tags a `Reg[T]`
declaration), `FUNC_WIRES` tags a *function definition* — the same shape as `@sim_output`
and `@MAIN`. A decorator directly on the `def` is therefore the natural fit. See
`pypeline_DESIGN.md` for the `pypeline.py`-side implementation
(`wires(func)` = `_sim_type_wrap(func)` + `_is_func_wires_pragma` stamp); it implies
`@hw_func` so a "just wires" helper can also be called directly via `sim_call()` with no
separate decorator. Because it does not introduce its own wrapper layer beyond
`_sim_type_wrap`'s, `inspect.unwrap()` in `_elaborate_live_func` recovers the original
source exactly as it already does for `@hw_func`/`@MAIN`.

`@wires` stacks with `@MAIN` in either order, mirroring the two independent C pragmas on
`leds_module`:

```python
@MAIN
@wires
def leds_module(): ...
```

### Elaboration — two name-finalization hook points

A function's hardware name (`hw_name` for top-level defs, the canonical `key` for
factory-closure functions) is settled in exactly two places in `PY_TO_LOGIC.py`; both
check the live Python function object for the `_is_func_wires_pragma` flag right after
the name is finalized.

**Top-level `def`s — `PARSE_FILE` step 7:**

```python
logic = elab.elaborate()
parser_state.FuncLogicLookupTable[hw_name] = logic
if getattr(fglobals.get(node.name), "_is_func_wires_pragma", False):
    parser_state.func_marked_wires.add(hw_name)
if node.name in main_names:
    ...
```

`fglobals[node.name]` is the live module-level object bound to that function's Python
name — i.e. the fully-decorated function (after `@wires`/`@MAIN`/etc. have all run),
which carries the stamp directly since `wires()` sets it on the object it returns.

**Closures / factory-produced functions — `FuncElaborator._elaborate_live_func`:**

```python
logic.func_name = key
if getattr(func, "_is_func_wires_pragma", False):
    self.parser_state.func_marked_wires.add(key)
self.parser_state.FuncLogicLookupTable[key] = logic
return logic
```

`func` is the live callable passed in by the caller (the closure result found via
`module_globals`/closure namespace lookup) — same stamp check, just using the canonical
`key` instead of `hw_name`. This means `@wires` works identically whether applied to a
plain top-level `def` or to an inner `def` inside a `make_*` factory function.

### Validation — `_validate_wires_funcs`

`LOGIC_IS_ZERO_DELAY` believes the tag, so the delay walk and the sweep never time a
`@wires` function. A false tag therefore hides real timing. That happened with a
WireGuard synthesizable-testbench `@MAIN @wires`: it had `Reg` counters, compares and
ROM muxes, and its measured 9.55 ns path got no timing verdict in `sweep_history.json`.
So `PARSE_FILE` checks the promise once logic trimming is done (dead logic doesn't count).

Every instantiated function in `func_marked_wires` is walked recursively through its
submodules:

- **Registers.** Any `logic.state_regs` entry (a `Reg`) anywhere in the hierarchy is an
  error. So is a callee with a nonzero `pipeline_latency`, or an AUTO_PIPELINE call site.
  A `Feedback` is a wire and is allowed. The check reads `state_regs`, never
  `uses_nonvolatile_state_regs`: `_elab_vhdl_text` sets that flag on every raw-VHDL body.
- **Logic.** The walk descends into plain user functions. Every built-in, raw-VHDL or
  black-box submodule must be `LOGIC_IS_ZERO_DELAY` on its own: constant refs and
  shifts, bit manipulation, casts and VHDL expressions, clock crossings, black boxes, and
  sim-control builtins. One exception: a submodule whose outputs only reach sim-control
  builtins (`printf`/`sim_assert`/`sim_finish`) is simulation-only. The `MUX` that
  `if flag: sim_finish()` builds for the builtin's `CLOCK_ENABLE` is the common case.
  The fanout walk follows `wire_drives`, and any other endpoint (a function output, a
  global write, a non-sim submodule) makes the logic real.
- **Nested `@wires`** callees are skipped and checked under their own name.
- **Raw VHDL can't be inspected.** A `@wires` function whose own body is `vhdl(...)` is
  trusted as-is, statefulness included. An *untagged* raw-VHDL callee is an error. The
  message suggests tagging it `@wires` if it is wires.

A violation raises `ElaborationError`. The message names the function, the register or
operator, and the source line from `submodule_instance_to_ast_meta`. It also tells the
user to remove `@wires`, and to put `@hw_func` under a logic-bearing `@cast`.
A function that wraps real hardware is simply not `@wires`. No "wrapper" tag exists or is
needed: every operator is its own submodule, so delay is always derived from what a
function instantiates.

C `#pragma FUNC_WIRES` is still a trusted, unchecked assertion. For example,
`examples/risc-v/barrel_risc-v.c` puts optional delay registers under it.

### Test coverage

`src/tests/pypeline_tests/inst/func_wires_test.py` exercises both the plain top-level
helper case and the `@MAIN`-stacked case (mirroring `leds_port.c`), plus a `sim_call()`
smoke test proving the implied `@hw_func` wrapping works correctly.

`src/tests/pypeline_tests/inst/wires_contract_test.py` (elab_introspect) covers the
validation.
- Rejected cases:
  - a stateful testbench-shaped `@MAIN @wires`;
  - an adder;
  - a stateful callee;
  - a variable index;
  - logic that feeds both an output and `sim_print`;
  - an auto-`@wires` `@cast` that adds;
  - an untagged raw-VHDL callee.
- One accepted design: rewiring, bit slices, concat, constant shift, cast, constant
  index, `Wire`/`Input`/`Output` connections, nested `@wires`, raw-VHDL `@wires`, and
  `if flag: sim_finish()`.

---

## `@sim_output` / `@sim_input` Calls — Elaborator Skip

A `@sim_output`/`@sim_input` call appearing as a bare expression statement in a `@MAIN`
body must be invisible to the hardware elaborator. The elaborator normally raises
`NotImplementedError` for any `ast.Expr` statement that is not a bare string constant. A
dedicated guard in `FuncElaborator._elab_stmt` handles this:

```python
elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
    callee = self._try_eval_const(stmt.value.func)
    if getattr(callee, "_is_sim_output", False):
        pass  # @sim_output call — sim-only side effect, skip in hardware
    elif getattr(callee, "_is_sim_input", False):
        pass  # @sim_input call (direct-write or discarded-return form) — sim-only, skip in hardware
    else:
        raise NotImplementedError(f"Unsupported statement: {ast.dump(stmt)}")
```

`_try_eval_const` evaluates the callee expression against `{**module_globals, **const_env}`.
If it resolves to a Python callable with `_is_sim_output = True` (set by `@sim_output`,
`sim_wave`, and `hs_wave`) or `_is_sim_input = True` (`@sim_input`), the statement is silently
skipped. This lets simulation-only calls like `capture_pixel(sig, px)`, `hs_wave(...)`, and `in_global()`
live in `@MAIN` bodies without any conditional guard:

```python
@MAIN
def vga_test_pattern():
    sig = vga_timing()
    px  = test_pattern(sig)
    board_vga.vga_pmod = px
    capture_pixel(sig, px)   # @sim_output — skipped by elaborator, fires in pypeline_sim.py
```

**`@sim_input`'s return-value form needs a second guard.** `in1 = in_return()` is an
`ast.Assign`, not a bare `ast.Expr(ast.Call)`, so it doesn't hit the guard above at all —
it's handled by `_elab_assign` instead. There, right after the IfExp lowering and
**before** every path that const-evaluates the RHS (tuple unpacking, the local-Name
`const_env` fold, compound init), `_sim_only_callee` resolves just the callee (a cheap
lookup that does not call it). If it is sim-only, the target decides:

```python
if isinstance(stmt.value, ast.Call):
    sim_callee = self._sim_only_callee(stmt.value)
    if sim_callee is not None:
        if self._assign_target_is_wire(target):
            return  # into a module-level wire: whole assignment is a hardware no-op
        self._raise_sim_only_local(sim_callee, target, stmt.value)
```

`_assign_target_is_wire` accepts a module-level wire or a field/element of one: `w`,
`w.f`, `w[i]`, `mod.w`, `mod.w.f` (resolved through `_resolve_global_wire` /
`_module_wire_key`). The wire becomes an input port or an undriven wire in HDL.
Anything else — a local, an annotated local (`_elab_ann_assign` has the same check), a
field of a local, an unpacking target — is an `ElaborationError`: the value exists only in
simulation. Before this check ran first, the local-Name fold `eval()`ed `in_return()`
itself and built its value into hardware as a constant.

`_is_sim_output` is included here too, for the symmetric (if unusual) case of a
`@sim_output` function's return value being assigned rather than discarded.

**No elaboration-time eval ever runs a sim-only body.** `_try_eval_const` sets
`pypeline._const_folding` around its `eval()`. A `@sim_input`/`@sim_output` wrapper reached
then — directly, nested in an expression, or inside a plain-Python helper — raises
`pypeline.SimOnlyCallInElab` instead of running (and before touching `_sim_input_cache`),
and `_try_eval_const` re-raises it as an `ElaborationError` naming the function. A sim-only
call used as a value that is not const-evaluable (`return in_return(x)` with hardware `x`)
reaches `_elab_call`, which rejects it the same way instead of elaborating the body as a
submodule. Native sim's decoration-time local-constant scan (`_build_reg_sim_func`) uses
the same flag, so it never fires a stimulus's side effects at import either.

**Native sim rejects the same set at decoration time.** `pypeline._check_sim_only_call_sites`
(run for every hw function body, skipped for sim-only bodies, which are plain Python)
raises `pypeline.SimOnlyCallSiteError` with the same message text
(`pypeline._sim_only_call_message`). A testbench that passes `--sim --comb` can't then fail
only when a pipelined run elaborates it. It resolves callees statically from globals and
closure, so a call hidden inside a helper is left to elaboration.

**Constraints:**
- Allowed: a bare call statement, and an assignment whose *entire* RHS is the sim-only
  call into a module-level wire (or a field/element of one). Everything else is an error
  in both layers.
- The callee must be resolvable via `_try_eval_const`. If not, the marker check is `False`
  against `None` and ordinary elaboration proceeds (`NotImplementedError` for the
  bare-statement case).
- No hardware node, wire, or submodule instance is emitted for a skipped call.

**Excluded from the unconditional top-level elaboration sweep, too.** `PARSE_FILE`
independently elaborates every top-level function definition that merely *looks*
hardware-shaped (`_is_hardware_func`: has any annotated argument or a return annotation),
regardless of whether it's ever actually called/instantiated. A `@sim_input` function
using the return-value form naturally has a `-> T` return annotation (e.g. `def
in_return() -> uint32_t:`), so without an explicit exclusion it would still be swept into
that pass and independently elaborated as an orphan function — even though its call sites
are correctly skipped by the guards above — which would raise if its (possibly
Python-only) body isn't representable as hardware. The collection step (`PARSE_FILE`,
"Step 5: collect top-level hardware function defs from all files") checks
`getattr(fglobals.get(node.name), "_is_sim_output"/"_is_sim_input", False)` and excludes
any match before appending to `all_func_defs`, so `@sim_output`/`@sim_input` functions
never enter the top-level elaboration/stub-registration pipeline at all, regardless of
their annotations.

**Simulation-only `@MAIN`s.** A `@MAIN` over `@sim_output`/`@sim_input` is registered
(`_MainInfo.sim_only` is that tag, see
[`pypeline_sim_DESIGN.md`](pypeline_sim_DESIGN.md#simulation-only-mains)) but is no
hardware, so every registry reader in this module takes `pypeline.HARDWARE_MAINS()`, the
registry without them, instead of `_main_registry`: Step 3's `main_func_ids` and
`main_raw_ids`, Step 7.2 (`_elaborate_registered_mains`: the duplicate-name check, the
lost-MAIN check and the elaboration), clock inference and conflicts (`_assign_clocks`,
`_design_clocks`), reset assignment (`_assign_resets`) and `ELABORATE_LIVE_ROOTS`. The
module-level def of such a MAIN is bound to its sim-only wrapper, so the sweep above skips
it by its `_is_sim_output`/`_is_sim_input` tag. A body the elaborator could not represent
is therefore never reached, and no entity or clock exists for the MAIN. A global
registry reader added later takes `HARDWARE_MAINS()` too.

**Not the same dispatch path as `sim_print`.** The same `if`/`elif` chain also checks
`getattr(callee, "_is_sim_print", False)` — a deliberately distinct marker, checked
immediately after `_is_sim_output`/`_is_sim_input` — but routes to `_elab_sim_print_stmt`
instead of `pass`: `sim_print(...)` calls are *not* invisible to the hardware elaborator;
they produce a real `printf`-prefixed submodule instance. See "`sim_print` — printf-style
Console Output" above.

---

## `@initial` / `@final` Simulation Hooks

`@initial`/`@final` functions (`pypeline.initial`/`pypeline.final`; user-facing reference in
`pypeline_guide.md`, sim-side run loop in `pypeline_sim_DESIGN.md`) are host Python that
the simulator runs around its clock loop. The elaborator handles them in two places:

- **Top-level sweep.** `PARSE_FILE` Step 5 excludes any top-level function whose live object
  carries `_is_pypeline_hook`, alongside the `_is_sim_output`/`_is_sim_input` exclusion
  above, so a hook's body (file I/O, numpy, a subprocess) is never elaborated even when it
  has annotations.
- **Calls from hardware are a compile error.** `FuncElaborator._reject_hook_call` raises an
  `ElaborationError` for a hook called as a bare statement (`_elab_stmt`) or as the whole
  RHS of an assignment (`_elab_assign`). The assignment check runs before
  `_try_eval_const(stmt.value)`, which would otherwise *run* the hook during elaboration.
`PARSE_FILE` clears `pypeline._hook_registry` on every import. Native simulation runs
the hooks from `run_sim`'s own import, and external simulators from the driver's latest
parse, so a simulation's `@initial` and `@final` hooks always share one import.

---

## Predicting C/VHDL Output Names

Logical names identify backend objects; emitted names help a reader locate their
Python definitions. Neither depends on the variable used to hold a factory result.
The mapping is automatic and is also recorded in each build's `name_index.log`.

### Generated VHDL names

Descriptions come from `pypeline.py`'s naming metadata (see
[pypeline_DESIGN.md](pypeline_DESIGN.md#naming-metadata)). A `_NameInfo` snapshots a
declaration's symbol, module, enclosing scopes, file/line, parameters and nested
field/type descriptions. `@struct`, `@enum`, `@interface` and hardware-function
decorators capture these while the original Python objects and factory arguments are
available. Rendering them into VHDL identifiers is this module's job:
`EmissionNames` lives in the "Generated VHDL names
(emission)" section of `PY_TO_LOGIC.py` and rewrites text with the lexer `VHDL.VHDL_TOKEN_RE`; source paths are shortened by
`utilities.DISPLAY_SOURCE`, which `VHDL.SOURCE_COMMENT` also uses. Derived interface records retain their interface origin and `fwd`, `fb` or
`wire` role. Generated interface functions, cast/bytes helpers and AUTO_FSM functions
retain the factory or user function that caused their generation, alongside the
synthetic source available in the build index.

After elaboration, `EmissionNames` freezes the base mapping. A name starts with the
source symbol, followed by `_from_<module>` and useful enclosing scopes. A factory
scope that repeats the symbol is omitted. Scalar settings come before primitive type
parameters, then nested types; ties retain declaration order. Factory parameters
replace repeated field expansion when available. Ordinary records without parameters
show their fields. Nested descriptions omit repeated module context, while the index
retains every nested origin.

These are actual examples from the two-width regression:

| Object | Previous name | Generated name |
|---|---|---|
| Four-byte kept-data record | `kept_data_bus_t_data_uint8_t_4_keep_uint1_t_4_data_t_uint8_t_n_4` | `kept_data_bus_t_from_kept_data_bus_n_4_data_t_uint8_t` |
| Broadcast function, four-byte interface | `axis_broadcast_interlock_axis_if_t_stream_if_t_n_2` | `axis_broadcast_interlock_from_axi_axis_n_2_axis_if_t_stream_if_t_feedback_t_uint1_t_data_t_ndarray_fragment_t_ndims_1_frag_t_kept_data_bus_t_n_4_data_t_uint8_t` |
| Broadcast function, eight-byte interface | Same key as the four-byte function (the bug) | `axis_broadcast_interlock_from_axi_axis_n_2_axis_if_t_stream_if_t_feedback_t_uint1_t_data_t_ndarray_fragment_t_ndims_1_frag_t_kept_data_bus_t_n_8_data_t_uint8_t` |

The resulting entity adds `_<latency>CLK_<timing-hash>`. The result record begins
`axis_broadcast_interlock_t_from_axi_axis_...`. Interface halves begin
`stream_if_fwd_t_from_stream_stream_...`, `stream_if_fb_t_from_stream_stream_...`
and `stream_if_wire_t_from_stream_stream_...`: the interface's name without its own `_t`
(`stream_if_t`), then the role ([naming metadata](pypeline_DESIGN.md#naming-metadata)).
Their remaining parameters identify
the payload even when the reverse half only contains a ready bit. Thus `n_2` describes
the broadcast fan-out and the nested `n_4`/`n_8` describes the byte-lane count.

Base names have a 192-character budget. Large nested descriptions are shortened first,
retaining scalar settings and an explicit `_h<12 SHA-256 digits>` of omitted identity.
Composed helper, entity and wire identifiers have a 240-character budget. Truncation
uses whole underscore-delimited tokens and preserves terminal timing, `_top`,
global-record direction and conversion-role suffixes where applicable. Hashes provide
uniqueness; the readable prefix is never used as structural identity. Case-insensitive
base collisions are resolved deterministically with a logical-key digest, independent
of discovery order. A `_NameInfo` with a `user_name` (a `name=` on `@hw_func`, `@struct`
or `@enum`) renders as that name verbatim. The same rule hashes it apart from another
name, a natural key (`reserved`) or a protected `@MAIN` or port name, by adding
`_h<digest of the logical key>`. Its `-- Specialization:` comment still shows the
automatic description (`render(user=False)`). Structurally shared types choose a deterministic source description
and retain all origins in the index.

**Emitted names are unique within one pass, not across the passes of a run.** Each
parse builds its own `EmissionNames`, and a collision is only seen, and hashed apart,
when both logical keys are in the same pass.

- **Why a name can be reused.** Factory parameters replace field expansion, so a factory
  struct whose field is sized by something else keeps its emitted name while its
  logical key and layout change. An AUTO_PIPELINE `.latency` is one example: WireGuard's
  Poly1305 `powers_t` is 2 lanes in pin-and-confirm pass 1 and 5 in pass 2, and both
  passes emit `powers_t_from_poly1305_mac_pipelined_make_poly1305_mac_pipelined_direction_encrypt`.
- **What must handle it.** Anything that merges emitted declarations across passes must
  key them by emitted name and compare their content. `c_structs_pkg` does (see
  [VHDL_DESIGN.md](VHDL_DESIGN.md#generated-vhdl-is-the-same-in-every-pass-of-a-run)).
- **Why entity files are safe.** Entity files carry a timing hash covering each child's
  logical name. The lane-dependent WireGuard entities got different hashes in the two
  passes.

The backend continues to operate on logical C type/function names. `VHDL.GET_ENTITY_NAME`,
`WIRE_TO_VHDL_NAME`, output directories and constraint paths use the emission mapping.
At VHDL file writes a lexer translates basic identifiers, including type fragments in
array/conversion helpers and record members. Strings, comments, character literals and
extended identifiers remain verbatim. Re-rendering is idempotent. This boundary avoids
changing builtin dispatch or looking up rendered names in logical type dictionaries.
Classic C builds do not install this mapping. Public main names and ports remain
protected; pipeline-local `REG_STAGE` storage names still describe their backend role.

Generated record/entity/function declarations include `-- Python:` source comments.
The build's [name_index.log](SYN_DESIGN.md#build-output-name_indexlog) connects emitted
names, full descriptions, logical keys, timing variants, source paths, instance
hierarchy and wire names. Collapsed duplicate instances retain all contributing source
locations. VHDL comments use repository-relative paths (external/synthetic files use
basenames), so changing a temporary output directory does not change VHDL bytes; the
index keeps full paths for navigation.

A C built-in operator entity (`BIN_OP_AND_uint1_t_uint1_t`, `MUX_int16_t`, ...) gets no
`-- Source:` fallback comment. One entity serves every call site, and its `ast_meta` is just
whichever call site a parse pass elaborated first. Naming that call site made the entity
file, and every parent that embeds the operator as a VHDL function, differ between passes
of one run. That in turn invalidated cached DEVICE_MODELS leaf results (see
[VHDL_DESIGN.md](VHDL_DESIGN.md#generated-vhdl-is-the-same-in-every-pass-of-a-run)).

### Source Location String

Many logical instance and alias-wire names embed the originating AST location:

```text
<file_base>_l<line>_c<col>[_el<end_line>][_ec<end_col>]
```

The end-column term is present when the AST supplies it; end-line is included only
for a multiline span. `file_base` is `LOGIC.SRC_FILE_NAME_PART(src_file)`: the source
file's basename with each run of characters other than letters and digits replaced by one
`_`, and none left at either end, so it is legal anywhere in a VHDL identifier. The same
helper builds the basename part of `ASTMeta.coord_str()` and of a merged instance's name
(`TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE`). Line numbers are 1-based and columns 0-based.
A call in `my_design.py` at line 42, column 8 starts with `my_design_py_l42_c8`.
The source index also records the complete location without requiring name parsing.

### Struct Type Names

`@struct` stamps `_pypeline_ctype_name`, the internal C type key:

```text
<class_name>_<field1>_<type1_mangled>_..._<factory_param>_<value>_...
```

Nested fields use their logical type keys and brackets become underscores. Above 96
characters the key keeps a prefix plus eight SHA-256 digits; `_pypeline_ctype_canonical`
retains its full pre-collapse form. Class name, fields and factory arguments determine
structural reuse independently of call-site aliases. Registration checks full metadata
identity and field layout before sharing a key. An array uses `<logical_type>[N]`
in the IR; emission replaces its base with the readable record name.

For a module-level `point_t` in `geometry.py` with `x: uint32_t, y: uint32_t`, the
logical key is `point_t_x_uint32_t_y_uint32_t` and the emitted record is
`point_t_from_geometry_x_uint32_t_y_uint32_t`. The source description, rather than
recursively truncated logical keys, supplies VHDL presentation.

### Hardware Function Names

Top-level design functions keep their sanitized Python name, and imported ordinary
functions retain their module prefix. Factory functions use the specialization keys
in [Closure Factory Pattern](#closure-factory-pattern), with source descriptions
supplying the readable VHDL base above. A call-site alias such as `bcast4` remains useful
in instance/wire names but does not determine which implementation is shared.

The entity name is the emitted function base plus `_<latency>CLK_<timing-hash>`.
The timing hash distinguishes implementations with different register placements or
child timing configurations even if total latency is equal. AUTO_FSM bootstrap
passthroughs include `comb` in their source-based name; the scheduled FSM retains the
wrapped function's origin with an `auto_fsm_` prefix.

### Submodule Instance Names

Every call site in a hardware function body becomes a submodule instance:

```
<func_name>[<loc_str>]
```

`func_name` here is the raw callee-derived name (e.g. a call-site alias for a
factory-returned closure) passed through `_sanitize_vhdl_name` inside
`_inst_name` before the `[<loc_str>]` suffix is appended — see
[VHDL Identifier Safety](#vhdl-identifier-safety--name-sanitization). This
covers a Python-private-style alias such as `_compute_mcp = make_stream_multi_cycle(...)`:
the instance name becomes `v_compute_mcp[<loc_str>]`, not the illegal
`_compute_mcp[<loc_str>]`.

**Generic call-site aliases:** when the raw callee-derived name is one of a small set of
generic aliases (`func`, `f`, `fn`, `callee`, `impl`, `inner`, `body` —
`_GENERIC_INSTANCE_ALIASES`), `_elab_submodule_instance` labels the instance with the
callee's own canonical `func_name` instead — a factory's own pass-through parameter name
(`make_stream_auto_pipeline`'s `func`, etc., called as `func(x)` inside the framework's own
source) says nothing about what's actually instantiated, and was the 6th most common
instance label in a real build's `module_instances.log` (4247 occurrences, all bare
`func`). The call-site location suffix still pins the exact call either way.

**Named AUTO_PIPELINE groups:** `name=` identifies a latency group in keys,
reports, hints and `name_index.log`. Instance labels remain callee-derived (with
call-site locations), identical to an unnamed tag. A group name never changes
emitted hierarchy or path attribution. Duplicate-call collapse preserves distinct
groups, even when both instantiate the same function's entity.

**Duplicate calls.** `LOGIC.TRIM_COLLAPSE_FUNC_DEFS_RECURSIVE` collapses identical
calls (same function, same input drivers) into one `_DUPLICATE_<hash>` instance. The
calls' AUTO_PIPELINE key and constraint and AUTO_FSM key are part of what must match.
Two latency groups, or a tagged and an untagged call, are never merged. A collapsed
instance keeps its group's tags (`Logic.COPY_SUBMODULE_INFO`).

`<loc_str>` (`_loc_str`) is `<file_base>_l<line>_c<col>` (`<file_base>` as in
[Source Location String](#source-location-string)), plus `_el<end_line>` only when
the node spans more than one line (omitted for the common single-line case, since it would
otherwise always equal `l<line>` — pure repetition), plus `_ec<end_col>` unconditionally.

Example: calling `adder(a, b)` at `my_design_py_l10_c4`:
```
adder[my_design_py_l10_c4]
```

Inside a for-loop body, iterations are distinguished by `loop_instance_prefix`, which
accumulates the loop target's name(s) and the iteration's **ordinal** — never the
iterator value itself (see [Why Naming Stays Unique Across Iterations](#why-naming-stays-unique-across-iterations)
for why: a value can be any Python object, an ordinal is always a legal, unique,
deterministic VHDL fragment). This prefix is applied to **both submodule instance names
and alias wire names**, ensuring every wire and instance produced inside an unrolled loop
body is unique:

```
FOR_<safe_target>_ITER_<n>_<func_name>[<loc_str>]    ← submodule instance
FOR_<safe_target>_ITER_<n>_<var_name>_<loc_str>      ← alias wire (_write_ref)
FOR_<safe_target>_ITER_<n>_<key>_if_mux_<loc_str>    ← MUX alias wire (_elab_if)
```

`<safe_target>` is the loop target's leaf name(s) after VHDL sanitization (see
[VHDL Identifier Safety](#vhdl-identifier-safety--name-sanitization)), joined with `_` for
a tuple/list target (`for kind, a, b in OPS:` → `kind_a_b`) — truncated to `<first_leaf>_etc`
past 32 characters so a long unpack target can't blow up nested-loop prefix length. `<n>`
is the plain iteration ordinal (`enumerate(items)`'s index), starting at 0. Every leaf name
is also bound into `const_env` (via `_bind_const_target`) under its raw Python name each
iteration, so elaboration-time `eval()` still resolves it correctly.

`while` loop prefixes use only an integer iteration counter (`WHILE_<n>_`) and are always
VHDL-safe — the same ordinal idea `_elab_for` now shares via `MAX_LOOP_UNROLL`, the single
constant both loop kinds check their unroll count against.

Nested loops prefix left-to-right with the outermost loop first:
```python
for i in range(2):
    for j in range(3):
        foo(x)   # → FOR_i_ITER_0_FOR_j_ITER_0_foo[...], FOR_i_ITER_0_FOR_j_ITER_1_foo[...], ...
        result = val  # alias → FOR_i_ITER_0_FOR_j_ITER_0_result_..., ...
```

The same scheme extends to any iterable and any target shape, which is what makes it a
strict superset of the old value-based one — a tuple-valued or dict-valued loop, or a
nested-tuple target, elaborates exactly the same way an `int` `range(...)` loop always did:
```python
for op in OPS:                    # OPS a list of tuples — illegal to name by VALUE
    ...                            # (repr() has parens/commas/spaces); fine by ordinal
for kind, a, b in OPS:             # nested-tuple target
    ...                            # → FOR_kind_a_b_ITER_0_..., FOR_kind_a_b_ITER_1_..., ...
```

### Port Wire Names

Input and output wires of a submodule instance use the `____` (four underscores) separator:

```
<inst_name>____<port_name>
```

The return value port is always named `return_output`:
```
adder[my_design_py_l10_c4]____return_output
adder[my_design_py_l10_c4]____l
adder[my_design_py_l10_c4]____r
```

### Alias Wire Names

Every assignment to a hardware variable creates an alias wire:

```
<var_name>_<loc_str>
```

Example: `points[1].x = val` at `my_design_py_l20_c4`:
```
points_my_design_py_l20_c4
```

### Built-in Primitive Function Names

These are generated automatically by the elaborator and appear as submodule func_names
in `FuncLogicLookupTable` and as VHDL component entity names:

| Kind | Pattern | Example |
|---|---|---|
| Binary op | `BIN_OP_<op>_<lhs_type>_<rhs_type>` | `BIN_OP_PLUS_uint32_t_uint32_t`, `BIN_OP_EQ_uint1_t_16_uint1_t_16` |
| Unary op | `UNARY_OP_<op>_<type>` | `UNARY_OP_NOT_uint1_t`, `UNARY_OP_NOT_uint1_t_16` |
| MUX | `MUX_<type>` | `MUX_uint32_t`, `MUX_point_t_x_uint32_t_y_uint32_t` |
| Const wire | `CONST_<val>_<file>_l<l>_c<c>` | `CONST_1_my_design_py_l5_c12` |
| CONST_REF_RD | `CONST_REF_RD_<out_type>_<base_type>_<path_toks>_<hash>` | |
| VAR_REF_RD | `VAR_REF_RD_<out_type>_<base_type>_<path_toks>_<hash>` | |
| VAR_REF_ASSIGN | `VAR_REF_ASSIGN_<out_type>_<base_type>_<path_toks>_<hash>` | |
| Bit manipulation | `BIT_MANIP_<func>_<types>` | `BIT_MANIP_bit_dup_uint4_t_4` |
| Bit select | `<type>_<pos>_<pos>`, `_t` dropped | `uint32_15_15` |
| Bit slice | `<type>_<hi>_<lo>`, `_t` dropped | `uint32_15_0` |
| Bit store (`x[hi:lo] = y`, `x[i] = y`) | `<type>_<rhs_type>_<lo>`, `_t` dropped | `uint32_uint16_0` |

Array-typed operands sanitize the same way as `CONST_REF_RD`/`VAR_REF_RD`/`VAR_REF_ASSIGN`
below: array brackets in `<lhs_type>`/`<rhs_type>`/`<type>` are replaced with `_` before
interpolation (`_bin_func_name`/`_unary_func_name` in `PY_TO_LOGIC.py`, mirroring
`LOGIC.BUILD_FUNC_NAME`'s identical `.replace("[", "_").replace("]", "")` for the
classic C-dialect frontend) — e.g. comparing two `uint1_t[16]` arrays with `==` builds
`BIN_OP_EQ_uint1_t_16_uint1_t_16`, not the illegal `BIN_OP_EQ_uint1_t[16]_uint1_t[16]`.

A registered soft-operator-library implementation is a plain `@hw_func`, so it does **not**
follow the `BIN_OP_*`/`UNARY_OP_*`/`MUX_*` naming convention above — its entity name is
whatever `_canonical_func_name` derives from the factory (e.g.
`soft_cmp_sub_greater_True_l_t_uint8_t_r_t_uint8_t_..._1CLK_<hash>`). Two integration points
key off the built-in naming convention and were not updated as part of this library:
`SYN.PRIMITIVE_DELAY_SHAPE` (the primitive delay model estimates only built-in entities, so
a soft-op entity at a new width gets a synthesis run instead of an estimate: slower builds,
not incorrect ones) and the `cache/delay` (new entries accumulate under the new names; old
`BIN_OP_LT*`/`GT*`/etc. entries for int types simply stop being hit once a soft comparator is
registered for that scope). `AUTO.DECODE_OP` does **not** need updating — it already falls
back to `parser_state.pypeline_entity_callables` for any entity name it doesn't recognize as
one of the built-in prefixes, which is exactly how it already handles any live-callable
submodule instance; soft-op entities are instantiated the same way.

In `CONST_REF_RD`, `VAR_REF_RD`, and `VAR_REF_ASSIGN` names:
- Array brackets in type strings are replaced with `_`
- Path token integers appear as `_<n>`, variable index positions as `_VAR`
- A short MD5 hash suffix ensures uniqueness across different covering-input sets

### VHDL Identifier Safety — Name Sanitization

VHDL basic identifiers are more restrictive than Python identifiers:

- No leading underscores (`_foo` is illegal)
- No trailing underscores (`foo_` is illegal)
- No consecutive underscores (`foo__bar` is illegal)
- Case-insensitive (`foo` and `FOO` are the same identifier)
- Reserved words cannot be used as identifiers (`signal`, `process`, `begin`, etc.)

`sanitize_vhdl_name(name)` (in `pypeline.py`, which `PY_TO_LOGIC.py` imports as
`_sanitize_vhdl_name`) transforms a Python name into a legal VHDL identifier:

1. Strip leading underscores; prepend `v_` if any were removed (e.g. `_foo` → `v_foo`, `__init__` → `v_init`).
2. Strip trailing underscores (e.g. `foo_` → `foo`, `class_` → `class`).
3. Replace runs of 2+ consecutive underscores with a single `_` (e.g. `foo__bar` → `foo_bar`).
4. If the result is a VHDL-93/2008 reserved word (case-insensitive), append `_v` (e.g. `signal` → `signal_v`).
5. If empty after all stripping (e.g. `_`), return `v`.

**Where sanitization is applied:**

- **Function parameters** (`_setup_inputs`): `arg.arg` is passed through `_hw_name`.
  The resulting port name is recorded under the original Python name in
  `Logic.pypeline_input_ports`. `_elab_call` looks up the keyword in this mapping.
  A spelling such as `report_v` cannot address a parameter declared as `report`.
- **Annotated local variables** (`_elab_ann_assign`): `stmt.target.id` is passed through `_hw_name`.
- **Implicit local declarations** (`_elab_assign`): `base_var` from `_parse_ref_toks` is registered via `_hw_name`.
- **All path reads/writes** (`_parse_ref_toks`): the base `ast.Name.id` is passed through `_hw_name`, unless it is a global wire or a module whose wire the next attribute names. Those resolve by their Python names first, so a module named like a reserved word gets no rename and no warning.
- **Bare name reads** (`_elab_name`): sanitized before `env` lookup.
- **Bit-slice reads/assigns** (`_try_elab_bit_slice`, `_try_elab_bit_slice_assign`, through `_bit_base_key`): base name sanitized before `env` lookup.
- **For-loop prefix** (`_elab_for`): every loop-target leaf name sanitized for the `loop_instance_prefix` string (but each also kept raw in `const_env` so elaboration-time `eval()` still resolves it) — the iteration ordinal alongside it needs no sanitization, being already a plain non-negative int.
- **Global `Wire[T]`** (`_discover_global_wires`): auto-mangled with a stderr warning (internal wires have no constraint-file dependency).
- **Global `Input[T]` / `Output[T]`** (`_discover_global_wires`): **`ElaborationError`** — these names appear in VHDL entity ports that must match XDC/SDC constraint files exactly; silent renaming would break synthesis.
- **Submodule instance names** (`_inst_name`): the callee-derived component (e.g. a
  call-site alias `expr.func.id`, or a module-qualified `<module>_<attr>` name) is
  sanitized before the `[<loc_str>]` suffix is appended — see
  [Submodule Instance Names](#submodule-instance-names). Every other caller of
  `_inst`/`_inst_name` already passes a compiler-synthesized, already-legal tag
  (e.g. `UNARY_OP_...`, `mux_tag`), so this is a no-op for them.
- **VHDL entity names / `FuncLogicLookupTable` keys** (`HW_FUNC_NAME(mod_prefix, name)`):
  a single helper, defined next to `sanitize_vhdl_name` in `pypeline.py`
  (`_hw_func_name`), that sanitizes `name` and applies the `<mod_prefix>_` convention.
  It is the sole source of truth for this name — called identically from **eight**
  places that must all resolve to the same
  string for a given `(mod_prefix, name)` pair, or `FuncLogicLookupTable` lookups
  silently diverge (the same failure class as the closure-callable-collision bug —
  see [Closure Factory Pattern](#closure-factory-pattern) — regression-tested by
  `two_factory_wrappers_test.py`): `FuncElaborator.__init__` (`self.func_name`),
  `_elab_call`'s module-qualified-call lookup, bare-name lookup, and module-prefixed
  fallback lookup, `_top_level_func_key`, `PARSE_FILE` Step 6 and Step 7, and
  `pypeline._register_main`'s default MAIN name (`_module_prefix(fn.__module__)` is the
  prefix discovery gives that module). Never
  re-derive the `<mod_prefix>_<name>` f-string locally — always call `HW_FUNC_NAME`.
  Separately, `_canonical_func_name` (factory-closure names, whose result overwrites
  `Logic.func_name` directly and is never routed through `HW_FUNC_NAME`) sanitizes
  just its `inner_func_name` base (the innermost closure `def`'s own name) before
  composing the param/hash suffix, covering e.g. a factory whose inner function is
  itself named with a leading underscore.
- **Built-in operator entity names** (`_bin_func_name`, `_unary_func_name` in
  `PY_TO_LOGIC.py`): a narrower, separate mechanism from `_sanitize_vhdl_name` above --
  these never call it. Each operand's C type string is interpolated directly into the
  `BIN_OP_*`/`UNARY_OP_*` entity name (see [Built-in Primitive Function
  Names](#built-in-primitive-function-names)), and an array type's `[`/`]` are replaced
  with `_` first (e.g. `uint1_t[16]` -> `uint1_t_16`) so an array-typed comparison like
  `uint1_t[16] == uint1_t[16]` doesn't leave `[`/`]` in the generated VHDL entity name --
  mirrors `LOGIC.BUILD_FUNC_NAME`'s identical `.replace("[", "_").replace("]", "")`
  for the classic C-dialect frontend's built-in/library function names.
- **Struct field names**: sanitized at every point a field identifier becomes a
  `struct_to_field_type_dict` key or a ref_toks token — `_register_struct_recursive`,
  the closure-registered-struct block in
  `_elaborate_live_func`, `_parse_ref_toks` (`ast.Attribute`/`ast.Subscript` field access),
  and `_elab_compound_init`/`_elab_compound_init_from_pyval` (`ast.Call` keyword args,
  dict-style string keys, and `NamedTuple._fields` iteration) all route string field
  tokens through `_sanitize_ref_tok` (a thin `_sanitize_vhdl_name` wrapper that passes
  non-str tokens — array indices, variable-index AST nodes — through unchanged). Without
  this, a struct field literally named after a VHDL reserved word (e.g. `label`, `signal`,
  `type`) would compile through Pypeline's elaboration and VHDL-generation stages
  successfully but produce VHDL that fails downstream synthesis tooling — this was a
  latent, pre-existing gap (unrelated to any single type), only exposed by an actual test
  case using a reserved-word field name. Simulation is unaffected: sim-side struct
  construction/access uses the real, unsanitized Python attribute names throughout (a
  reserved-word-named field is perfectly valid Python), since collision risk exists only
  in generated VHDL identifiers.

**Case-insensitivity collision detection:**

`FuncElaborator._hw_name` maintains a per-function `_vhdl_names_lower` dict
(lowercase safe name → safe name). If two distinct Python names sanitize to
identifiers that differ only in case, it raises `ElaborationError`. For parameters
that sanitize to identical identifiers, `_setup_inputs` identifies both source
names and the shared port before declaring the second port.

Instance names get the same protection implicitly: `_inst_name` always appends a
per-AST-node `[<loc_str>]` suffix *after* sanitizing the callee-derived component, so
two different call sites can never collide even if their raw names happen to sanitize
identically.

Top-level VHDL entity names have no such positional suffix, so `PARSE_FILE` Step 6
explicitly checks for this: while registering stub `Logic()`s, it tracks
`HW_FUNC_NAME(mod_prefix, name).lower() -> (mod_prefix, name)` for every top-level
function def, and raises `ElaborationError` if two distinct `(mod_prefix, name)` pairs
sanitize to the same `hw_name` (e.g. top-level `_foo` and `__foo` would otherwise both
mangle to `v_foo`). Factory-closure names (`_canonical_func_name`) are not covered by
this check. Instead they carry typed specialization digests and full identity/owner
guards during elaboration. After discovery, the emission registry groups all readable
base candidates case-insensitively and disambiguates collisions deterministically.

**`const_env` is exempt:**

Loop counters and elaboration-time constants stored in `const_env` use raw Python names. They feed `_try_eval_const`'s `eval()` namespace, where the Python source spelling must match. These names never become VHDL signals.

---

### Summary Table

| Artifact | Rule |
|---|---|
| Struct C type | `<class_name>_<f1>_<t1_mangled>_...` (canonical, set by `@struct`) |
| Array of struct | `<struct_canonical>[N]` in C type strings |
| Top-level function | sanitized Python `def` name (`HW_FUNC_NAME`) |
| Imported sub-file function | `<actual_module_name>_<sanitized_func_name>` (`HW_FUNC_NAME`; e.g. `file_a_main`) |
| Factory function logical key | `<inner_func>_<param>_<value>_..._s<identity12>` (128-character collapse) |
| Factory/type VHDL base | Source symbol, module/factory and parameter descriptions (192-character budget) |
| Composed VHDL identifier | Emitted fragments and role/location suffixes (240-character budget) |
| Top-file global Wire | sanitized Python name (auto-mangled if illegal; see VHDL Identifier Safety) |
| Imported sub-file Wire | `<actual_module_name>_<safe_bare_name>` |
| Input[T] / Output[T] (any file) | **bare Python name** — no module prefix; must be a legal VHDL identifier (error if not) |
| Local variable / function parameter | sanitized Python name (`_hw_name`) |
| Submodule instance | `<sanitized_func_name>[<loc_str>]` (`_inst_name`; + `FOR_<safe_v>_ITER_<n>_` prefix per loop level) |
| Port wire | `<inst>____<port>` (four underscores) |
| Return port | `<inst>____return_output` |
| Alias wire | `<safe_var_name>_<loc_str>` |
| Location string | `<file_base>_l<line>_c<col>[_el<end_line>][_ec<end_col>]` |

---

## End-to-End Flow Summary

```
top.py  (single-file or multi-file entry point)
  │
  ├─ sys.path.insert(design_dir)        Allow 'import file_a' to resolve relative to top.py
  │
  ├─ exec_module()                      Python runtime: 'import file_a' executes sub-files,
  │                                     registers all @MAIN (top + sub-files), runs factories,
  │                                     records PART(...) → _part_registry,
  │                                     records each MAIN's name and rate → _pypeline_main
  │
  ├─ _discover_structs_from_module()    Register struct field types from top file namespace
  │
  ├─ ast.parse(top.py)
  │
  ├─ _discover_global_wires(top.py)     Bare names — no prefix
  │
  ├─ _process_imports(top_file=top.py)  For each module-level 'import file_a' / 'import file_a as fa'
  │   │                                 (in an if/try block: only if _nested_import_ran):
  │   ├─ record 'fa' → 'file_a' in parser_state.module_alias_to_actual
  │   ├─ _discover_structs_from_module(file_a)
  │   ├─ _discover_global_wires(file_a.py, name_prefix='file_a')
  │   │     → registers 'file_a_i', 'file_a_o', … in parser_state.global_vars
  │   └─ queue (file_a.py, sub_tree, vars(file_a), 'file_a') for elaboration
  ├─ files_to_elaborate.append(top.py)  ← top file queued LAST
  │
  ├─ Collect all_func_defs from every queued file (sub-files first, top file last)
  │
  ├─ Register stubs: FuncLogicLookupTable[hw_name] = stub
  │   (hw_name = 'file_a_main' for sub-file, bare name for top-file)
  │
  ├─ _register_global_inst_mains()      Step 6.1: register each Inst[f]'s <key>_INST MAIN
  │
  ├─ infer_main_clocks()                ContextAnalysis: the clock of each bare MAIN reading context.clock
  │
  ├─ FuncElaborator ×N  (all files; sub-file elaborators carry module_prefix='file_a')
  │   ├─ _setup_inputs()
  │   ├─ _setup_outputs()
  │   └─ _elab_stmt() recursive:
  │       ├─ _elab_assign               const_env or hardware wire routing; _try_elab_bit_slice_assign for x[hi:lo]=y, x[i]=y
  │       │   ├─ IfExp RHS              x = body if test else orelse  →  synthetic ast.If  →  _elab_if MUX
  │       │   ├─ struct constructor RHS x = MyStruct(...)  →  _elab_compound_init (no annotation needed); _overwrite_compound for an existing x
  │       │   ├─ module-attr LHS        file_a.i = expr  →  _module_wire_key → 'file_a_i' (or bare name for I/O)
  │       │   └─ bare-name LHS (sub)    i = expr  →  _resolve_global_wire('i') → 'file_a_i'
  │       ├─ _elab_ann_assign           declare local variable wire; Reg[T] → register input/output; dict/list RHS → _elab_compound_init
  │       ├─ _elab_aug_assign           const_env update or hardware BinOp
  │       ├─ _elab_for                  unroll over constant iterable
  │       ├─ _elab_while                unroll while _try_eval_const(condition)
  │       ├─ _elab_match                bind subject once, lower cases to a priority if chain
  │       ├─ _elab_if                   eliminate (const) or snapshot+MUX (hardware)
  │       └─ _elab_return               error if void; error if bare return in non-void; error if already driven; connect result wire
  │           ├─ compound form          _elab_compound_init writes sub-field aliases; _connect_compound_return assembles via CONST_REF_RD → drives return_output
  │           └─ _elab_expr:
  │               ├─ _elab_python_value   _infer_const_ctype → CONST wire
  │               ├─ _elab_binop        BIN_OP built-in or registered binary operator submodule
  │               ├─ _elab_unary        registered unary overload (ret type from func) or UNARY_OP built-in
  │               ├─ module-attr RHS    file_a.o  →  _module_wire_key → 'file_a_o'
  │               ├─ _elab_ref_read     CONST_REF_RD or VAR_REF_RD
  │               │   └─ bare-name (sub)  _resolve_global_wire → prefixed name
  │               ├─ _elab_name (step 3) _resolve_global_wire → direct or prefixed global wire
  │               ├─ _try_elab_bit_slice  bit slice instance (scalar x[N], x[hi:lo] or s.field[hi:lo])
  │               ├─ _elab_tuple_concat TUPLE_CONCAT submodule ((a, b, c))
  │               └─ _elab_call         AUTO_PIPELINE tag call → elaborate func, tag inst + constraint
  │                                   ast.Name: FuncLogicLookupTable bare then prefixed (sub-file) key, each only if
  │                                     its registered callable is the module's binding; else _elaborate_live_func
  │                                   ast.Attribute: module-qualified call (mod.func(args)) →
  │                                     getattr lookup + FuncLogicLookupTable (sub-files pre-elaborated)
  │                   └─ bit_dup/rotl/rotr/bswap/bit_assign/array_uint/concat → BIT_MANIP submodules
  │
  ├─ Registered MAINs (Step 7.2)        every other @MAIN elaborated under its MAIN name;
  │                                     duplicate names and lost MAINs are ElaborationErrors
  │
  ├─ _build_inst_lookup()               Recursively populate LogicInstLookupTable
  │
  ├─ Apply pypeline pragmas:
  │   ├─ parser_state.part ← pypeline._part_registry   (from PART(...))
  │   └─ main_mhz / main_clk_group / main_syn_mhz ← fn._pypeline_main.clock  (_set_main_clock)
  │
  ├─ Trim/collapse logic (MAIN trees and AUTO_FSM measurement roots)
  │   + dangling logic check
  │
  ├─ _assign_clocks()                  clocks flow from named MAINs and stated-clock
  │                                     wires to bare MAINs through plain wires (BFS)
  │
  ├─ _check_global_insts()              check each Inst[f]'s / Fifo[T]'s users, add each
  │                                     FIFO's MAINs (_add_late_mains): <key>_FIFO, or
  │                                     an async FIFO's <key>_FIFO_wr / <key>_FIFO_rd
  │
  ├─ _check_clock_crossings()           leaf-by-leaf clock check; crossing report rows
  ├─ _check_clock_bindings()            every bound clock is some MAIN's clock
  │
  └─ ParserState → throughput placement → VHDL backend
                  (SWEEP_DESIGN.md)      (VHDL_DESIGN.md)
```

---

## Tests

`src/tests/pypeline_tests/` drives `pipelinec` against design files in `inst/` to exercise
the elaboration mechanics, pragmas, and syntax extensions described above end-to-end. Full
category breakdown: [pypeline_TESTS.md](pypeline_TESTS.md). The two most relevant here:

- **`elab_tests.py`** — runs `pipelinec --no_synth` (elaboration only, no auto-pipelining
  or synthesis tool invocation) against design files that exercise global wires, compound
  initializers, bit manipulation syntax, and multi-file imports (`global_wires_test.py`,
  `compound_init_test.py`, `bit_manip_test.py`, `import_test.py`, `func_wires_test.py`).
  Fast — useful for checking HDL generation/elaboration correctness without needing a
  synthesis toolchain installed. Exit code is the entire verdict; see
  `elab_introspect_tests.py` for tests that instead call `PY_TO_LOGIC.PARSE_FILE`
  in-process and assert on `parser_state`/`FuncLogicLookupTable`/a raised
  `ElaborationError`'s type and message. `field_by_name_test` checks diagnostics and
  write-only ownership. `loop_iter_naming_test` checks loop-bound callables and
  inline constructor names. The self-checking HDL tests also compare their values.
- **`synth_tests.py`** — runs `pipelinec` (with or without `--comb`, but without
  `--no_synth`) on the remaining design files, exercising the full pipeline: elaboration →
  `SWEEP.DO_THROUGHPUT_SWEEP` auto-pipelining → synthesis. Each entry names its synthesis
  tool, which picks its `run_all.py` category: `synth_device_models` (`--syn_tool device_models`,
  the default), `synth_vivado` (Vivado-specific features only) or `synth_pyrtl` (see
  [pypeline_TESTS.md](pypeline_TESTS.md#choosing-a-synthesis-tool)). Exit code is the
  entire verdict here too, plus the runner's tool check; see
  `build_report_tests.py` for wrapper scripts that instead assert on the build log/artifacts.

```
python3 src/tests/pypeline_tests/elab_tests.py            # elaboration only, fast
python3 src/tests/pypeline_tests/synth_tests.py            # full elaboration + synthesis
python3 src/tests/pypeline_tests/run_all.py --category elab --category synth_device_models
```

Each test gets an isolated `--out_dir` under a tmp directory (`common.run_test()` in
`src/tests/pypeline_tests/common.py`), so tests can run in parallel safely — unlike the old
`run_all.sh`, which serialized everything through one shared `~/pypeline_run_all` directory.
See [pypeline_TESTS.md](pypeline_TESTS.md) for the full category breakdown and
[pypeline_DESIGN.md § Tests](pypeline_DESIGN.md#tests) for the combined-suite runner.
