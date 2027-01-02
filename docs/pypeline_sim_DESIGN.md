# Pypeline Simulation — Design Document

This document covers the simulation infrastructure for pypeline designs — both the
in-process sim layer embedded in `pypeline.py` (`@hw_func`, `sim_call`, `Reg[T]`/`Feedback[T]`
simulation, bit-accurate arithmetic) and the multi-MAIN CLI runner in `pypeline_sim.py`.
For the shared pypeline.py type system and `SimVal` foundations, see
[`pypeline_DESIGN.md`](pypeline_DESIGN.md). For the hardware elaborator, see
[`PY_TO_LOGIC_DESIGN.md`](PY_TO_LOGIC_DESIGN.md).

> **Reference, not a logbook.** Describe the system as it is now, in the present
> tense. No dated entries, no session write-ups — `git log` is the change record.
> When behavior changes, edit the affected section in place; when the *reason* is
> worth keeping, revise the matching entry in this file's `History` section rather
> than appending a new one. See
> [documentation conventions](pypeline_DESIGN.md#documentation-conventions).

## Table of Contents

- [Overview](#overview)
- [`_sim_cast(val, ctype)`](#_sim_castval-ctype)
- [`@hw_func` / `_sim_type_wrap` — Per-Function Type Propagation](#hw_func--_sim_type_wrap--per-function-type-propagation)
  - [The Wrapper: an Instance Frame on Every Call](#the-wrapper-an-instance-frame-on-every-call)
  - [Context-dependent simulation bodies](#context-dependent-simulation-bodies)
  - [Hardware Transparency](#hardware-transparency)
  - [Usage in Factory Functions](#usage-in-factory-functions)
- [`_sim_active` Guard — Elaborator-Probing Protection](#_sim_active-guard--elaborator-probing-protection)
- [`sim_call(func, *args)` — Simulation Entry Point](#sim_callfunc-args--simulation-entry-point)
  - [`sys.path` bootstrap — and the one case it doesn't cover](#syspath-bootstrap--and-the-one-case-it-doesnt-cover)
- [Bit-Accurate Arithmetic](#bit-accurate-arithmetic)
  - [`SIM_STRICT_ARITH` — Typed Arithmetic Promotion](#sim_strict_arith--typed-arithmetic-promotion)
  - [Bitwise Operators (`&`, `|`, `^`) — `_ctype` Preservation and Masking](#bitwise-operators-----_ctype-preservation-and-masking)
  - [`_TypedAnnAssignRewriter` — Truncation at Every Typed Assignment](#_typedannassignrewriter--truncation-at-every-typed-assignment)
  - [`_sim_cast_deep(value, ctype)` — Typed Casting Through Arrays](#_sim_cast_deepvalue-ctype--typed-casting-through-arrays)
  - [Char Arrays — `CharArray` and Unified Deep Casting](#char-arrays--chararray-and-unified-deep-casting)
  - [Named field writes in native simulation](#named-field-writes-in-native-simulation)
  - [`_sim_lens_set(obj, path, value)` — Immutable-Aware Deep Set](#_sim_lens_setobj-path-value--immutable-aware-deep-set)
- [`_build_reg_sim_func` — AST Transformation at Decoration Time](#_build_reg_sim_func--ast-transformation-at-decoration-time)
  - [Which declarations a function reaches](#which-declarations-a-function-reaches)
  - [Struct method calls](#struct-method-calls)
  - [Transformed Function Body Pattern](#transformed-function-body-pattern)
  - [Closure Variable Caveat](#closure-variable-caveat)
  - [Traceback Line Numbers](#traceback-line-numbers)
- [`_GlobalWireRewriter` — Wire Read/Write Interception](#_globalwirerewriter--wire-readwrite-interception)
  - [Field/index lens writes: `_sim_wire_lens_write` / `_sim_wire_lens_read`](#fieldindex-lens-writes-_sim_wire_lens_write--_sim_wire_lens_read)
  - [Per-invocation zero-reset via runtime claim tracking](#per-invocation-zero-reset-via-runtime-claim-tracking)
  - [Module wire references](#module-wire-references)
- [`Reg[T]` Simulation — Stateful Registers Across Clock Cycles](#regt-simulation--stateful-registers-across-clock-cycles)
  - [Instance Path Stack](#instance-path-stack)
  - [Per-Instance Register State](#per-instance-register-state)
  - [Multi-Instance Trace Example](#multi-instance-trace-example)
- [`Feedback[T]` Simulation — Combinatorial Convergence](#feedbackt-simulation--combinatorial-convergence)
  - [Transformation](#transformation)
  - [Interaction with `Reg[T]`](#interaction-with-regt)
- [`sim_model` — Python Simulation Models](#sim_model--python-simulation-models)
  - [Model Routing Cell](#model-routing-cell)
  - [Evaluation Semantics (`_call_sim_model`)](#evaluation-semantics-_call_sim_model)
- [`make_fifo` Simulation Model (`_FifoFwftModel`)](#make_fifo-simulation-model-_fifofwftmodel)
- [`make_ram` / `make_stream_ram` Simulation Model](#make_ram--make_stream_ram-simulation-model)
- [`Wire[T]` / `Input[T]` / `Output[T]` Global Wire Simulation](#wiret--inputt--outputt-global-wire-simulation)
  - [Global Wire State](#global-wire-state)
- [`pypeline_sim.py` — Multi-MAIN Clock-Cycle Simulation](#pypeline_simpy--multi-main-clock-cycle-simulation)
  - [The MAINs that run: global instances, root frames, refusals](#the-mains-that-run-global-instances-root-frames-refusals)
  - [Per Clock Cycle](#per-clock-cycle)
  - [Delta-Cycle Convergence Queue](#delta-cycle-convergence-queue)
  - [Register Commit Timing](#register-commit-timing)
  - [`@sim_output` — Controlled Side Effects](#sim_output--controlled-side-effects)
  - [`@sim_input` — Driving Simulation Inputs](#sim_input--driving-simulation-inputs)
  - [Simulation-only `@MAIN`s](#simulation-only-mains)
  - [`sim_print` — printf-style Console + Hardware Output](#sim_print--printf-style-console--hardware-output)
  - [`sim_print(..., debug=True)` — tagged prints for `pypeline_sim_debug.py`](#sim_print-debugtrue--tagged-prints-for-pypeline_sim_debugpy)
  - [`sim_wave` — signals in the simulation's waveform](#sim_wave--signals-in-the-simulations-waveform)
  - [`sim_assert` / `sim_finish` — simulation control builtins](#sim_assert--sim_finish--simulation-control-builtins)
  - [`@initial` / `@final` — start/end-of-run hooks](#initial--final--startend-of-run-hooks)
  - [Invocation via `pipelinec --sim --run N`](#invocation-via-pipelinec---sim---run-n)
  - [Pipelined native sim (non-`--comb` `pipelinec --sim`)](#pipelined-native-sim-non---comb-pipelinec---sim)
- [Fixed User Pipelines](#fixed-user-pipelines)
  - [Activation and compatibility](#activation-and-compatibility)
  - [Preparation and timing sources](#preparation-and-timing-sources)
  - [Stage execution](#stage-execution)
  - [Limitations of the existing output-delay model](#limitations-of-the-existing-output-delay-model)
- [Simulation Modes](#simulation-modes)
  - [Raw Mode Detail](#raw-mode-detail)
- [Software-Side Byte Conversion in Testbenches](#software-side-byte-conversion-in-testbenches)
- [Limitations](#limitations)
- [Simulation Performance — Hot Paths and Key Optimizations](#simulation-performance--hot-paths-and-key-optimizations)
  - [1. `_sim_cast` Hot Path (~6 M calls / 1000 cycles)](#1-_sim_cast-hot-path-6-m-calls--1000-cycles)
  - [2. `SimVal` Arithmetic Operators](#2-simval-arithmetic-operators)
  - [3. Operator Dispatch Bypass](#3-operator-dispatch-bypass)
  - [4. `_push_scoped_registrations` Short-Circuit](#4-_push_scoped_registrations-short-circuit)
  - [5. One Wrapper per Mode](#5-one-wrapper-per-mode)
  - [6. Raw Mode Path (`SIM_RAW_INTS=True`)](#6-raw-mode-path-sim_raw_intstrue)
  - [Summary](#summary)
- [Tests](#tests)
- [History](#history)
  - [Feedback convergence passes](#feedback-convergence-passes)
  - [A frame for stateless calls](#a-frame-for-stateless-calls)
  - [Bitwise operator ctype preservation and masking](#bitwise-operator-ctype-preservation-and-masking)

---

## Overview

Pypeline simulation has two layers:

**Layer 1 — In-process sim (`pypeline.py`):**
The `@hw_func` decorator (`_sim_type_wrap`) transforms hardware functions at decoration time
using AST rewriting (`_build_reg_sim_func`). This enables single-function simulation via
`sim_call(func, *args)`: registers are kept in `_sim_reg_state`, feedback wires converge
iteratively, and all arithmetic can be made bit-accurate via `SimVal` + `SIM_STRICT_ARITH`.

**Layer 2 — Multi-MAIN runner (`pypeline_sim.py`):**
Designs that use `Wire[T]` global signals require running multiple `@MAIN` functions
together. The `pypeline_sim.py` CLI handles this with a delta-cycle convergence queue and
atomic register commit timing to match hardware clock-edge semantics.

The two layers share state (`_sim_reg_state`, `_sim_wire_state`, `_sim_active`) and are
designed so that a design file's simulation behaviour is identical whether driven by
`sim_call` or `pypeline_sim.py`.

---

## `_sim_cast(val, ctype)`

Converts a Python `int` / `SimVal` to a typed `SimVal` with the correct hardware value:

1. Mask to `len(ctype)` bits (implements unsigned wrap-on-overflow)
2. Two's-complement sign extension for signed types (`int…_t`)
3. Set `_ctype` to `ctype`

**Enum types:** `_sim_cast_params(ctype)` checks `getattr(ctype, "_pypeline_is_enum", False)`
first and computes `(mask, sign_bit=0, is_signed=False)` from `_enum_bit_width(ctype)` —
the minimum bit width derived from the largest member value.  This path is hit for
`@enum`-decorated `IntEnum` types.  Since `IntEnum` members are int subclasses (`isinstance(m,
int)` is True), `_run_body` in `_sim_type_wrap` casts them correctly without any special
casing beyond the `_sim_cast_params` update.

**Identity fast-path:** if `type(val) is SimVal and val._ctype is ctype`, return `val`
immediately with no work.

**Pre-computed parameters:** `_sim_cast_param_cache: dict` caches `(mask, sign_bit, is_signed)`
per ctype. Populated lazily by `_sim_type_init(ctype)` on first use; inline `try/except KeyError`
avoids the per-hit overhead of an `lru_cache` function call frame.

**Call sites:**
1. By `@hw_func` / `_sim_type_wrap` to cast function inputs and outputs at call boundaries.
2. By `SimVal._dispatch_unary`/`_dispatch_binary` as a fallback when a dispatched function
   returns an untyped value.
3. By `_TypedAnnAssignRewriter`-generated code to truncate typed local variable assignments
   inside `@hw_func` bodies.
4. By `_CTypeMeta.__call__` for a scalar-destination cast (`T(x)`, one positional
   argument, no keywords — see `pypeline_DESIGN.md`'s Casting section) after a registry
   miss — this is exactly what makes `y = type2_t(x)` and `y: type2_t = x` identical:
   both eventually call `_sim_cast` with the same `(val, ctype)`. A compound-destination
   cast dispatches through the registry instead, in `_CastDispatchMeta.__call__` (a
   metaclass, not `_typed_new` — see Casting for why), never touching `_sim_cast` itself.

---

## `@hw_func` / `_sim_type_wrap` — Per-Function Type Propagation

The `@hw_func` decorator delegates to `_sim_type_wrap`, which wraps a pypeline
hardware function to propagate type information through the simulation call graph.

At **decoration time**, `_sim_type_wrap` calls `_build_reg_sim_func(fn)`, which returns the
simulation body (or `None`) and whether the function has `Reg[T]`/`Feedback[T]` state (the
`has_state` flag). It then emits one wrapper, chosen by arithmetic mode: the strict and
loose modes share one that casts, and raw mode has its own that doesn't
([Raw Mode Detail](#raw-mode-detail)).

### The Wrapper: an Instance Frame on Every Call

Every active call pushes its own instance frame, stateful or not:

```python
def wrapper(*args, **kwargs):
    if not _sim_active:
        if has_state:   # elaborator probe of a stateful function
            raise TypeError(f"{fn.__qualname__!r} has Reg[T]/Feedback[T] state and "
                            f"cannot be called outside sim_call()")
        return fn(*args, **kwargs)   # elaborator probe → fall through to raw fn
    # _call_site_depth: 1, or 2 under @sim_input/@sim_output's own wrapper
    _sim_inst_stack.append(
        (fn.__qualname__, _sim_capture_call_loc(sys._getframe(_call_site_depth)))
    )
    try:
        new_args = [_sim_cast_call_arg(param_type, a) for ...]   # strict and loose only
        return _run_body(new_args, kwargs)   # scoped registrations, model or body, result cast
    finally:
        _sim_inst_stack.pop()
```

`has_state` matters only outside an active simulation. The frame does not depend on it,
because a stateless function's frame is what tells apart two stateful instances below it:
a stateless `wrapper()` called twice, each call reaching its own `Reg`, or two
`make_stream_fifo` FIFOs, whose `make_fifo` models are all called from the same line of
`stream_fifo`. Every kind of state is keyed by the resulting path
([Instance Path Stack](#instance-path-stack)), so one frame rule covers all of them.

`_sim_capture_call_loc` is the one call-site rule. `SIM_TRACE_LOCATIONS=False` (default)
captures only `(filename, lineno)`, which tells apart calls on different source lines.
`SIM_TRACE_LOCATIONS=True` also captures column offsets with `frame.f_code.co_positions()`
(Python 3.11+), which tells apart two calls on one line. The `co_positions()` call is
expensive (it allocates per-bytecode tuples), so it is off by default, and two calls on one
line share state ([#353](issues_inventory.md#issue-353)).
The frame costs every hardware-function call a `sys._getframe` and a push and pop
([5. One Wrapper per Mode](#5-one-wrapper-per-mode)).

### Context-dependent simulation bodies

Ordinary reads of `pypeline.context` use the current binding when the body runs.
If evaluating a local type, register initializer or helper requires context during
decoration, `_build_reg_sim_func` propagates `ContextAccessError`. `_sim_type_wrap`
then defers rewriting until a call under `BIND_CONTEXT` and caches each rewritten
body by clock identity, part, backend and simulation mode. This keeps, for example,
the register widths of two specializations separate. Reading context outside a
bound hardware body raises `ContextAccessError`.

`sim_call` binds an explicit MAIN's context when it is the outermost call, and binds
simulation mode without a clock for a direct hardware-function call
(`NATIVE_SIM_CONTEXT_VALUES`). It calls the function from one line either way: that line
names a top-level call's instance frame
([The Wrapper](#the-wrapper-an-instance-frame-on-every-call)), so a call under an outer
binding and one without reach the same state. The pipeline alignment of
[Fixed User Pipelines](#fixed-user-pipelines) elaborates its roots with these same values,
so its graph takes the same `context` branches as the bodies it aligns. The multi-MAIN
runner infers clocks for bare context-reading MAINs from independent plain-wire
connections, using the same single-clock and circular/ambiguous rules as elaboration.
Native replay of built hardware loads each MAIN's recorded context, while newly imported
testbench MAINs use the current simulation context. On return or exception,
`_simulation_context` restores build options, inferred clocks and replay bindings. See
[`context` in the user guide](pypeline_guide.md#elaboration-context-clock-and-target-information)
and [built-hardware replay](SIM_DESIGN.md#simulating-built-hardware).

### Hardware Transparency

`_elaborate_live_func` calls `inspect.unwrap(func)` before `inspect.getsource` and closure
extraction, so `@hw_func`-wrapped functions elaborate from the original source code, not the
wrapper body. Elaboration uses `func_for_source.__globals__` (the unwrapped function's
imports) rather than the wrapper's globals in `pypeline.py`.

**`functools.wraps`** preserves `__name__`, `__annotations__`, and merges `__dict__`, so
custom metadata and the standard `.return_t` attribute survive wrapping.

`_sim_type_wrap` sets `.return_t` on the original function before constructing
the wrapper. The strict and raw wrappers therefore expose
the same complete return annotation; absent or void annotations yield `None`.
This metadata is assigned at decoration time and adds no per-cycle work.
Factories return the callable directly, including generated and modeled RAM
functions; simulation models and interface pairing still consume the declared
annotations. Cache hits return that same callable and its `.return_t` type.

### Usage in Factory Functions

```python
def make_negate(value_t, out_t):
    @hw_func
    def negate(a: value_t) -> out_t:
        a_signed: out_t = a
        return ~a_signed + 1
    return negate

def make_clz(value_t):
    n_bits = len(value_t)
    out_t = make_uint_t(n_bits.bit_length())
    @hw_func
    def clz(v: value_t) -> out_t:
        result: out_t = n_bits
        for i in range(n_bits):
            if v[i]:
                result = n_bits - 1 - i
        return result
    # @hw_func supplies clz.return_t from the return annotation.
    return clz
```

---

## `_sim_active` Guard — Elaborator-Probing Protection

`_sim_active` is `False` by default. It is set to `True` in two places:

- `pypeline_sim.py` sets `pypeline._sim_active = True` before the first clock cycle.
- `sim_call` sets `_sim_active = True` for the duration of each call.

The hardware elaborator never calls `sim_call` and never sets this flag.

**Why it's needed:** `_elab_assign` calls `_try_eval_const(stmt.value)` on every assignment
RHS to test whether it is a plain Python constant. `_try_eval_const` evaluates the
expression in `{**module_globals, **const_env}` — which includes live callables like
`vga_timing`. (That namespace also omits hardware locals entirely, which is a separate
hazard handled by `_refs_hw_local` — see
[`PY_TO_LOGIC_DESIGN.md`](PY_TO_LOGIC_DESIGN.md#hardware-locals-shadow-python-names).) Without the guard, the elaborator would probe `vga_timing()`, the wrapper
would run the simulation body, return a concrete `vga_timing_signals_t`, and `_try_eval_const`
would cache it as a constant — causing an elaboration error later when hardware wires derived
from it are not in `self.env`.

**`has_state` split:**

- **`has_state=False`** (pure combinational): `if not _sim_active: return fn(*args)` — the raw
  function body is called. This is intentional: a pure function called by the elaborator may
  return a useful constant (used as compound init), or raise `NameError`/`TypeError` from
  touching a hardware wire (causing `_try_eval_const` to return `None`).

- **`has_state=True`** (has `Reg[T]` or `Feedback[T]`): `if not _sim_active: raise TypeError(...)`.
  An explicit error is raised rather than calling `fn()`. The reason: `Reg[T] = init_val`
  syntax is a Python annotated assignment **with a value**, which Python executes
  unconditionally — `h_cntr` would be bound to `H_START` in the local scope. Calling the
  raw function body would **succeed** and return a real value, causing `_try_eval_const`
  to cache it as a constant and bypass hardware elaboration.

---

## `sim_call(func, *args)` — Simulation Entry Point

```python
# sim_call(), omitting fixed-pipeline preparation
def sim_call(func, *args, **kwargs):
    global _sim_active, _sim_finish_requested, _sim_reg_write_buffer
    prev_active = _sim_active
    if not prev_active:
        _sim_input_cache.clear()
        _sim_reg_begin_buffer()
    _sim_active = True
    saved = _push_scoped_registrations(func)
    if not prev_active:
        _sim_finish_requested = False
    try:
        result = func(*args, **kwargs)
        if not prev_active and _sim_finish_requested:
            raise SimFinish()
        return result
    finally:
        _pop_scoped_registrations(saved)
        _sim_active = prev_active
        if not prev_active:
            if _sim_finish_requested:
                _sim_reg_write_buffer = None
            else:
                _sim_reg_flush_buffer()
            _sim_finish_requested = None
```

Sets `_sim_active = True` so `@hw_func` wrappers with `has_state=True` run their sim bodies
rather than raising `TypeError`. Pushes scoped operator registrations keyed on `id(func)` so
that custom operators (e.g. float adder) are active during the call.

**Key design choice:** `func` is used directly (not `inspect.unwrap`) to look up scoped
registrations. When `@hw_func` is applied to `float_add`, scoped operators are registered
under `id(wrapped_float_add)` (since `scope=float_add` refers to the wrapped name). Using
`func` as-is ensures the correct `id` is used.

`sim_reset()` clears all `_sim_reg_state` and `_sim_wire_state`. After the reset, each
`_sim_reg_read` returns the per-register `default` — the declared init value (which may be
non-zero from `Reg[T] = val`) or zero when no initializer was given. This models hardware
power-on reset that applies VHDL signal initial values.

**Outermost-call register buffer.** `prev_active` (already used to
gate the once-per-cycle `_sim_input_cache` reset) also gates a register-write buffer: the
outermost `sim_call()` opens one via `_sim_reg_begin_buffer()` before running `func`, and
flushes it via `_sim_reg_flush_buffer()` in `finally` unless the call requested a finish.
This is the same buffered-commit machinery
`pypeline_sim.py` opens once per clock cycle (see below). This makes one top-level
`sim_call()` behave like one atomic hardware clock edge for every `Reg[T]`/`@sim_model`
write in the whole call tree, no matter how deep: without it, a `Feedback[T]` convergence
loop (see below) re-invoking a *stateful child* `@hw_func` multiple times per call would let
a later convergence pass observe the child's `Reg` value as already written by an earlier
pass, since an unbuffered `_sim_reg_write` commits immediately — unlike the parent's own
`Reg` locals, which reset from a local `__reg_init_<name>` snapshot each pass and never
re-commit until final convergence. Because `_sim_reg_read` only ever reads committed
`_sim_reg_state` (see [`Reg[T]`
Simulation](#regt-simulation--stateful-registers-across-clock-cycles) below), buffering every
write for the whole outer call is sufficient: every convergence pass, at any nesting depth,
sees the same true cycle-start state, and only the last pass's write survives once the
outermost call's buffer flushes. `pypeline_sim.py` is never at risk of the corresponding
failure mode — it already brackets an entire clock cycle (every MAIN, every convergence
re-evaluation) with its own single `_sim_reg_begin_buffer()`/`_sim_reg_flush_buffer()` pair,
and never resets `_sim_active` between cycles, so `sim_call(main_fn)` always sees
`prev_active == True` there and skips this branch — no double-buffering conflict.

### `sys.path` bootstrap — and the one case it doesn't cover

Both `pypelinec` (real builds, via `PY_TO_LOGIC.py`) and `pypelinec --sim` (native sim, via
`pypeline_sim.py`'s `import_design`) insert two directories onto `sys.path` before importing
the design file: the design file's own directory (so its local sibling imports work) and the
repo's `include/pypeline` directory (so `from stream import ...`, `from dsp.fir import ...`,
etc. resolve without any manual setup). This means a normal install only needs the repo's
`src/` directory on `PATH` for the `pypelinec` command — see the [Quick Start](README.md).
Invoking `pypeline_sim.py` directly (`python3 src/pypeline_sim.py my_design.py --run 1000`)
goes through the same `import_design` bootstrap and needs no separate setup either.

**The one case that does need manual `PYTHONPATH`** is `sim_call`-style usage as described
above: running a design file itself as a plain script (`python3 my_design.py`), calling
`sim_call(func, ...)` directly rather than going through `pypelinec`/`pypeline_sim.py`.
There's no bootstrap step in that path, so the design file never gets `include/pypeline`
added to `sys.path` on its own. If you do this, set:
```
export PYTHONPATH=$PYTHONPATH:$(pwd)/src:$(pwd)/include/pypeline
```
first, or add an equivalent `sys.path.insert(...)` at the top of the design file.

---

## Bit-Accurate Arithmetic

Python's arbitrary-precision integers cause two classes of hardware divergence:

1. **Arithmetic overflow** — `int16_t(20000) + int16_t(20000)` produces `40000` in Python
   but wraps to `-25536` in hardware (int17_t intermediate, truncated to int16_t).
2. **Typed-assignment truncation** — `vxi14: int16_t = big_expr` is a no-op Python type
   hint; hardware truncates `big_expr` to 16 bits at that assignment.

Two complementary mechanisms close these gaps:

### `SIM_STRICT_ARITH` — Typed Arithmetic Promotion

When `SIM_STRICT_ARITH = True` (default), `SimVal.__add__`, `__sub__`, and `__mul__` apply
hardware type-promotion when **both** operands carry a known `_ctype`. The masking is inlined
in each operator (no extra `_sim_cast` call):

```python
# int16_t + int16_t:
SimVal(20000, int16_t) + SimVal(20000, int16_t)
# → _arith_output_ctype("add", int16_t, int16_t, ...) → int17_t
# → result & mask → 40000 & 0x1FFFF = 40000; no sign flip (< sign_bit)
# → SimVal(40000, int17_t)

# int16_t * int16_t:
SimVal(-25536, int16_t) * SimVal(-25536, int16_t)
# → _arith_output_ctype("mul", ...) → int32_t
# → SimVal(652_087_296, int32_t)
```

`_arith_promote` and `_arith_output_ctype` are defined in `pypeline.py` and shared with the
elaborator (see `pypeline_DESIGN.md`).

**When strict arith doesn't fire:** if either operand has no `_ctype` (plain int literal,
shift result, `__radd__`/`__rsub__` where left is plain int), the result is a bare `SimVal`
with no `_ctype`. Chain integrity requires typed operands on both sides; `@hw_func` input
casts and `_TypedAnnAssignRewriter` re-inject ctypes at assignment points.

Set `pypeline.SIM_STRICT_ARITH = False` to disable (useful for performance testing).

### Bitwise Operators (`&`, `|`, `^`) — `_ctype` Preservation and Masking

Unlike `+`/`-` (which can change width via carry/borrow and so need `_arith_promote`),
hardware `and`/`or`/`xor` require matching-width operands and the result simply *keeps*
that width — no promotion table needed. `SimVal.__and__`/`__or__`/`__xor__` implement this
via a small `_bitwise_ctype(self, o)` helper: `self._ctype` if set, else `o._ctype` if `o`
is a `SimVal`, else `None` (bare, untyped result — same as arithmetic ops with no typed
operand). When a ctype is resolved, the result is also masked to that ctype's width/
signedness under `SIM_STRICT_ARITH` (mirroring `__invert__`/`__lshift__` and every
arithmetic dunder) — tagging without masking is unsound, since `_sim_cast`'s fast path
(`if type(val) is SimVal and val._ctype is ctype: return val`, used by every struct-field/
typed-local assignment) trusts an existing matching ctype tag without re-checking the
value's range; see History for the real bug this class of gap once caused.

`__rand__`/`__ror__`/`__rxor__` (plain-int `op` `SimVal`, e.g. `0xFF & some_uint32`) mirror
`__radd__`/`__rsub__`: `o` is always a non-`SimVal` int here (Python only calls the reflected
method when the left operand isn't a `SimVal` subclass instance), so they just reuse
`self._ctype` directly (and mask against it) — AND/OR/XOR are commutative, so no promotion
logic is needed.

**Struct constructor kwargs are always re-cast to the field's declared type**, not trusted
from an existing ctype tag. `_typed_new` (struct constructor kwargs, see
[pypeline_DESIGN.md](pypeline_DESIGN.md#struct-decorator)) unconditionally calls
`_sim_cast(v, ftype)` on every kwarg — it must not skip the cast merely because `v` already
arrives as a typed `SimVal`, since an already-typed value is not necessarily typed *to this
field*: arithmetic promotion can widen a ctype (`uint4_t + int` yields a `SimVal` tagged
`uint5_t`, not `uint4_t`), so `p_t(c=a.c+1)` at `uint4_t` max (`a.c=15`) must still wrap to
`0`, matching what the corresponding field-assignment form (`o.c = a.c+1`, which always
recasts unconditionally via `_sim_cast_deep`) computes. `_sim_cast`'s own fast path already
no-ops when the ctype matches `ftype` exactly, so the unconditional call costs nothing in
the common already-correctly-typed case. Native-sim-only: VHDL elaboration
(`PY_TO_LOGIC.py`) never calls `_typed_new` — it detects struct-construction call nodes
structurally and generates per-field VHDL assignments directly from annotated types.
Regression test: `src/tests/pypeline_tests/inst/struct_ctor_narrow_test.py`.

`NamedTuple._make` builds its tuple with `tuple.__new__`, and `_replace` builds its result
with `_make`, so `@struct` also gives each class a `_make` that calls `_typed_new` (directly,
as `deepcopy` does, so a one-field struct is never taken for a cast). `s._replace(a=300)` on a
`uint8_t` field therefore holds 44, as `pair_t(a=300, ...)` does, and a list set that way
packs at the field's element width. As with the constructor, a list field of the result is
a new list, not the one the original holds. A wrong number of values to `_make` raises
`NamedTuple`'s own `TypeError`. A field write does not go through this `_make`:
`_sim_lens_set` copies the struct with `_untyped_replace` (see below), so it does not re-cast
every field the struct already holds on each write. Regression test:
`src/tests/pypeline_tests/inst/native_struct_replace_cast_test.py`.

### `_TypedAnnAssignRewriter` — Truncation at Every Typed Assignment

An `ast.NodeTransformer` applied by `_build_reg_sim_func` to the function body AST.
Rules 1–2 cast typed writes, Rule 3 zeroes locals declared without a value, Rules 3b–4
handle struct/array locals and registers, Rule 5 lowers augmented assignment onto Rules 2/4
and Rule 6 tracks typed parameters like locals.
Rule 7 rewrites integer bit stores and stores through untyped locals. Rule 8 handles field names supplied by an expression.

**Rule 1 — Annotated assignment** (`AnnAssign` with value, scalar int type):
```python
var: uint16_t = expr    →    var = _sim_cast(expr, uint16_t)
```

**Rule 2 — Plain re-assignment to a previously-declared typed variable** (`Assign` node
with a declared integer or char/byte array target):
```python
scalar = expr    →    scalar = _sim_cast(expr, declared_type)
array = expr     →    array = _sim_cast_deep(expr, declared_type)
```

Rule 2 covers loop-body re-assignments like `t = t + d` where `t: int16_t` was declared
earlier — matching hardware where a signal's type is fixed at declaration and every write
truncates. Bare declarations (`var: T` with no RHS) register `var`'s type for Rule 2, and
Rule 3 binds them to zero.

**This is the simulation-side mirror of the real elaborator's per-write width
reconciliation** — see [`PY_TO_LOGIC_DESIGN.md`'s "Reassigning a Different Width"
section](PY_TO_LOGIC_DESIGN.md#reassigning-a-different-width--one-vhdl-type-per-signal-not-a-type-changing-variable).
There, `_write_ref` gives every write its own freshly aliased VHDL wire declared at the
*target's* type, and `VHDL.TYPE_RESOLVE_ASSIGNMENT_RHS` inserts a `resize()` wrapper at
render time if the incoming wire's width/signedness differs. Here, `_sim_cast(expr,
declared_type)` does the equivalent job in one step at rewrite time: both make the
**declared type win**, with the actual value zero-extended or bit-truncated to fit —
matching real unsigned VHDL truncation, not raising or silently widening the type. A
narrower-into-wider reassignment (`x: uint2_t = 0` then, in some branch, `x = narrow_u1`)
elaborates and simulates identically for exactly this reason: both backends resolve it to
"the declared width wins, value reinterpreted to fit," independently of which branch or
loop iteration produced the narrower value.

Like the elaborator side, **this free reassignment-across-widths behavior is specific to
scalar int/uint locals**. A whole-value write to an array local, parameter, register or
feedback variable (at any nesting depth: Rule 2 finds the name in `_compound_declared`
and gates on `_array_elem_ctype`) goes through `_sim_cast_deep`. Each element takes the
element type, and a `char_t` or `uint8_t` string is zero-padded to the declared length,
so a later element store finds every slot. Whole-value writes to structs are not cast.
The separate Rule 3/3b/4 lens machinery below (`_sim_lens_set` +
`_sim_cast_deep`) casts only the specific *leaf* ctype it can statically resolve. Neither
path resizes a whole compound value to a differently-shaped declared type: a list of
another length keeps its length
([#359](issues_inventory.md#issue-359)).
A soft-operator author relying on "reassign a differently-sized value, the
runtime/backend will reconcile it" — as `include/pypeline/operators/soft_mult.py`'s
carry-save multiplier does throughout its per-level reduction loop — should keep that
pattern to plain unsigned integers on both sides of the sim/elaborate boundary.

The rewriter traverses the entire function body recursively; `_declared_types` is populated
top-to-bottom so declarations always precede uses in well-structured hardware code.

`__sim_ann_{lineno}_{col_offset}_{serial}__` (incremented via `_ann_serial`, so
expanded unpacking or `INTRF_ASSIGN` assignments sharing one source line never collide)
is a unique name per rewrite site; the ctype object is injected into the compiled
function's `__globals__` at decoration time.

**Rule 3 — Bare local declarations** (`AnnAssign`, no value, scalar, struct or array type):

```python
count: uint8_t     →    count = _make_sim_zero(uint8_t)
rv: my_struct_t    →    rv = _make_sim_zero(my_struct_t)
rv: keep_t          →    rv = _make_sim_zero(keep_t)        # keep_t = uint1_t[n]
```

A bare declaration with no value binds no name in plain Python (`x: T` alone is
annotation-only), so the canonical PipelineC idiom carried over into pypeline —
`rv: T` then field/index writes — raised `UnboundLocalError` on first use under simulation,
even though the same source elaborates fine through the real AST elaborator
(`PY_TO_LOGIC.py`, whose `FuncElaborator._declare_var` drives a declared local from a zero
constant; see [`PY_TO_LOGIC_DESIGN.md`](PY_TO_LOGIC_DESIGN.md)). A scalar read before any
write raised the same error, and a scalar declared again (in a later iteration of a loop, or
by a second annotation) kept its earlier value, where the hardware reads zero.
Rule 3 closes that gap by zero-initializing the variable each time the declaration runs,
exactly mirroring how `Reg[T]` bare declarations are zero-initialized (see
[`Reg[T]` Simulation](#regt-simulation--stateful-registers-across-clock-cycles)
below). `var: T = value` deep-casts the initializer and tracks the variable for
later writes (Rules 2 and 4).

`_is_compound_pypeline_type(ctype)` distinguishes struct (`hasattr(ctype, "_fields")`) and
array (`hasattr(ctype, "_ctype_name") and "[" in ctype._ctype_name`) annotations, and
`_is_scalar_pypeline_int(ctype)` scalar integer and `@enum` annotations, from
`Wire[T]`/`Input[T]`/`Output[T]` descriptor objects, which match neither, so
those continue to fall through to their own dedicated handling untouched. Annotations that
are not Pypeline types (`x: int`) also match neither and are left as written. `Reg[T]`/`Feedback[T]`
are also wrapper objects with neither attribute, but their `inner_ctype` is checked separately —
see Rule 3b below — so a compound-typed register/feedback wire is tracked too.

**Rule 3b — `Reg[T]`/`Feedback[T]` locals where `T` is compound** (`AnnAssign`, annotation
evaluates to a `_RegType`/`_FeedbackType` instance whose `inner_ctype` is a struct/array):

```python
reg: Reg[my_struct_t]              # tracked in _compound_declared; AnnAssign left untouched
reg.field = expr                   # → reg = _sim_lens_set(reg, ["field"], expr)   (Rule 4)
```

`ann_val` for a `Reg[T]`/`Feedback[T]` annotation is the wrapper object itself (`_RegType`/
`_FeedbackType`), not `T` — so `_is_compound_pypeline_type(ann_val)` (Rule 3's check) is always
`False` for these, even when `T` is a struct/array. Rule 3b checks `ann_val.inner_ctype` instead:
when it's compound, the variable name is added to `_compound_declared` exactly as Rule 3 does,
but **the `AnnAssign` node itself is left untouched** — `reg`'s read/zero-init is handled
separately by `_build_reg_sim_func` step 6 below (`_sim_reg_read`/`__reg_zero_<name>__`), not by
`_make_sim_zero` at the rewrite site. Rule 3b enables Rule 4 for nested writes and
Rule 2 for whole char/byte array writes through `reg`.

Before this rule existed, `reg.field = expr` (any nesting depth, scalar **or** array-typed field)
fell through untouched, then ran as plain Python attribute assignment on the immutable
`NamedTuple` returned by `_sim_reg_read` — raising `AttributeError: can't set attribute` at
runtime. Single-element index writes on an already-reachable list (`reg.arr[i] = x`) did not
raise, since mutating a list in place needs no `NamedTuple.__setattr__` call. They were still
wrong: the in-place write edited the committed register object itself (see Rule 5). That made
the bug easy to miss until a whole-field write (`reg.arr = [...]`) was attempted. The
`PY_TO_LOGIC.py` elaborator has an analogous gap for the same `obj.field = [...]` pattern; see
[`PY_TO_LOGIC_DESIGN.md`](PY_TO_LOGIC_DESIGN.md#compound-initializer-syntax).

**Rule 4 — Partial writes to a tracked compound local** (`Assign` with an `Attribute` or
`Subscript` target, chain rooted at a name from Rule 3 or 3b):

```python
rv.field = expr        →    rv = _sim_lens_set(rv, ["field"], expr)
rv.dim[i] = expr        →    rv = _sim_lens_set(rv, ["dim", i], expr)
```

Structs are immutable `NamedTuple`s (see [Struct Support](pypeline_DESIGN.md#struct-support)
in `pypeline_DESIGN.md`), so `rv.field = expr` cannot mutate in place — it must rebuild `rv`
as a copy with that field replaced. `_sim_lens_set` (below) does this generically for arbitrarily
nested `.field`/`[i]` chains, rewritten by walking the assignment target's `Attribute`/
`Subscript` chain back to its root `Name` (`_chain_to_path`). Only chains rooted at a name
tracked by Rule 3/3b are rewritten — an untracked object's `.attr = x` is left as plain Python
attribute assignment, so arbitrary non-Pypeline objects used as locals are unaffected.

**Leaf-ctype casting (`_sim_cast_deep`):** `_compound_declared` stores the root variable's
*ctype*, not just a membership flag, specifically so Rule 4 can resolve the statically-known
type of the leaf being written. `_chain_to_path` returns a parallel `kinds` list alongside the
runtime path nodes — `('attr', field_name)` for each `.field` step (the name is already a
plain Python string on the AST node, no eval needed). A string literal subscript
also encodes a field. Other subscripts use `('idx', None)`. The value of an array
index is irrelevant to the type because every element shares the same declared ctype.
`_sim_store_leaf_ctype(root_ctype, kinds)` walks `root_ctype` through `kinds` —
`'attr'` steps look up `ctype.__annotations__[field_name]`; `'idx'` steps move to
`_array_elem_ctype(ctype)` (the same `_elem_ctype`-preferred / leftmost-`[N]`-stripping
helper `_make_sim_zero` uses below). Its result includes the leaf ctype and a flag
for whether it needs the name from the runtime path. An unresolved type falls back
to the uncast behavior. When a leaf ctype *is* resolved, the
rewriter wraps `node.value` in `_sim_cast_deep(value, leaf_ctype)` before it reaches
`_sim_lens_set`:

```python
rv.field = expr        →    rv = _sim_lens_set(rv, ["field"], _sim_cast_deep(expr, field_ctype))
wide_reg.frag.keep = [0]*n  →  wide_reg = _sim_lens_set(wide_reg, ["frag", "keep"],
                                              _sim_cast_deep([0]*n, uint1_t_n_ctype))
```

Without this, a value with no `_ctype` flowing through a partial write — a raw Python list
literal (`wide_reg.frag.keep = [0,0,1,1]`), or a read of an already-untyped element elsewhere
— stayed an untyped plain `int`/`list` indefinitely, since `_sim_lens_set` itself just stores
whatever it's given. Plain-int bitwise ops then silently diverge from hardware: Python
`~0 == -1` and `~1 == -2` are **both truthy**, so an `if ~field:` idiom on an untyped 1-bit
value was always-true regardless of the real bit — a real (non-cosmetic) correctness bug,
not just a typing nicety, since it breaks the extremely common
`valid_or_ready: uint1_t = ~some.field` hardware pattern. Found while building `dwidth_widen`/
`dwidth_narrow` in `include/pypeline/axi/axis.py`, where `chunks[c].valid = wide.frag.keep[...]`
(reading an array-of-scalar `keep` field) and `wide_out_reg.data.frag.keep = [0] * wide_n`
(writing one) both fed an `if ~chunks[0].valid:` realignment loop.

**Rule 5 — Augmented assignment to a tracked target** (`AugAssign` whose target is a Name
tracked by Rule 2 or 3/3b/6, or an `Attribute`/`Subscript` chain rooted at a Rule 3/3b/6
compound name):

```python
x += d            →    x = _sim_cast(x + d, declared_type)                       (Rule 2)
reg.arr[i] += 3   →    reg = _sim_lens_set(reg, ["arr", i],
                                           _sim_cast_deep(reg.arr[i] + 3, uint8_t))   (Rule 4)
```

`visit_AugAssign` builds `target = target op value`, using a copy of the target with
`ctx=Load` as the read side, and hands it to `visit_Assign`. This is exactly
`PY_TO_LOGIC._elab_aug_assign`'s desugaring. Index expressions are therefore evaluated on both
the read side and the write side, as in hardware. Every operator works the same way. A target
that isn't tracked (a plain Python loop counter, say) keeps Python semantics.

Without this rule, `+=` ran as plain Python, which went wrong in three ways:

- **Register state changed before the clock edge.** `reg_arr[i] += 1` edited the list returned
  by `_sim_reg_read`. That list *is* the committed state. On cycle 0 it is the
  `__reg_zero_<name>__` power-on object, shared by every instance of the function. Nothing
  outside the body is supposed to see a write until the commit, but a body can run several
  times per clock: `pypeline_sim._run_clock_cycle` runs every MAIN in the convergence loop and
  again in the final pass, and Feedback convergence resets `reg = __reg_init_reg` (the same
  object) each pass. So later evaluations saw the write early. One instance's cycle-0
  increment also reached a second instance through the shared zero object, and it survived
  `sim_reset()`.
- **Struct fields crashed.** `reg_struct.field += 1` raised `AttributeError: can't set
  attribute`.
- **Scalars never wrapped.** Scalar `x += 1` skipped the declared-width cast, so a
  `Reg[uint8_t]` counted 254, 255, 256 where hardware wraps to 0.

`inst/reg_aug_assign_test.py` is the regression for all of these.

**Rule 6 — Typed parameters are tracked like locals.** `track_params(func_def, sig_anns)` runs
before the visit. It seeds `_compound_declared` (struct/array) and `_declared_types` (scalar
int/enum) from the function's resolved `__annotations__`, the same objects step 9's annotation
rebinding uses, so factory-local types resolve. Hardware ports are pass-by-value. Without this
rule, `arr_param[i] = x` edited the caller's list in place, which could be a caller's
committed `Reg` value. `struct_param.field = x` raised `AttributeError`, and a scalar parameter
write skipped the cast.

**Rule 7 — Bit stores into an integer** (`Assign` with a `Subscript` target on a bare name
that Rule 2 tracks — a typed local, a scalar `Reg`/`Feedback`, a parameter — or on an untyped
local):

```python
x[15:8] = b    →    x = _sim_cast(_sim_bit_store(x, slice(15, 8), b), declared_type)
x[3] = 0       →    x = _sim_cast(_sim_bit_store(x, 3, 0), declared_type)
u[3:0] = b     →    u = _sim_bit_store(u, slice(3, 0), b)                 (untyped local)
```

A `SimVal` is an immutable `int`, so `x[15:8] = b` cannot change `x` in place: without this
rule it raised `TypeError: 'SimVal' object does not support item assignment`. The rule
synthesizes `x = _sim_bit_store(x, key, value)` and hands it to `visit_Assign`, so Rule 2 casts
it for a typed name. `_bit_store_key_node` makes the key: the index expression of `x[i]`, or a
`slice(hi, lo)` call for `x[hi:lo]` (an `ast.Slice` is only legal inside a subscript). An
extended subscript (`x[a:b, c]`) is left alone. `_sim_bit_store(base, key, value)` reads the key
as `SimVal.__getitem__` does. An int selects one bit, high-first slices keep their order,
and a low-first slice reverses the selected bits before storing. The helper truncates the
value to the slice's width, keeps the base's ctype, and normalizes a signed result with
`_sim_cast`. Elaboration accepts only a value exactly as wide as the slice
(`PY_TO_LOGIC._try_elab_bit_slice_assign`).

An untyped local is a name that a plain `name = ...` (or a tuple/list target)
earlier in the same function binds, and the function does not declare `global` or `nonlocal`.
Its value is only known at run time, so `_sim_bit_store` hands a non-integer value to `_sim_local_store`
(see [Stores through untyped locals](#stores-through-untyped-locals)), except in a
`@sim_input`/`@sim_output` body, where it stores into the value in place. The set of
untyped locals is per function (`visit_FunctionDef` saves and restores it): a nested `def`
that stores into a list of the enclosing function must not rebind the name, which would make
it local to the nested `def`. A `global` name is left out (`visit_Global`) so its store stays
plain Python and does not, by itself, make the function exec-built. Chains rooted at a Rule 3
compound name (`s.f[0] = v`, `a[1][3:0] = v`) go to Rule 4, which does not support a bit
store, and elaboration rejects these forms too
([#362](https://github.com/JulianKemmerer/PipelineC/issues/362)). A single bit reaches
`_sim_lens_set`, which raises a `TypeError` naming the form (see below). A slice puts its
`ast.Slice` node in Rule 4's path list, so the rewritten body fails to compile and
`_build_reg_sim_func` runs the function unrewritten, where the store raises `TypeError`.

#### Stores through untyped locals

Hardware copies a struct or array when a local is bound to it, whatever the binding says about
its type. A binding without an annotation gives the rewriter no type, so every other store or
`op=` rooted at an untyped local is resolved at run time:

```python
copy[0][1] = v      →    copy = _sim_local_store(copy, [(False, 0), (False, 1)], v)
s.value += 1        →    s = _sim_local_store(s, [(True, "value")], 1, "iadd")
```

`_sim_local_store` walks the path. A struct, or a list whose first leaf is a `SimVal` or a
struct, is copied along the path, so the value it was bound from keeps its
contents. The value written is cast to the field's type, or to the type read from the element it
replaces (`_sim_ctype_of`), with `_sim_cast_deep` as a typed local's store is: a string fills a
`char_t` or `uint8_t` row, and a string written to a scalar raises `TypeError`. A slice of a
struct or array at any step raises `TypeError`: elaboration has no array slice store. Anything
else (a `dict`, an object, a list of plain Python values) is stored into in place, as Python
would.

Elaboration reads only the first target of a chained `x = y = ...`, so chained assignment is
not a supported way to bind a local.

A `@sim_input`/`@sim_output` body is not hardware, so these stores are not rewritten there:
a store into a list bound to a local changes that list, as in any Python code.

**Unpacking onto fields or elements** (`Assign` with a tuple/list target holding an
`Attribute` or `Subscript`, and no starred target): `o.out_if.stream, o.in_if.ready = a, b`
becomes `_sim_unpack_tmp_..._0, _sim_unpack_tmp_..._1 = a, b`, then one assignment per
target, which `visit_Assign` rewrites like any other (Rule 2's cast, Rule 4's lens write). A
struct value is an immutable `NamedTuple`, so Python's own unpacking onto `o.out_if.stream`
raised `AttributeError`. Python still does the unpacking into the temporaries, so any iterable
works and a count mismatch raises `ValueError`, which elaboration rejects too
(`_elab_unpack_assign`).

**Handshake and interface helpers.** `visit_Call` uses `_hs_short_ports(a, b, a_name, b_name)`
only for `hs_wave(prefix, a, b)`, preserving its diagnostic shorthand
`hs_wave(prefix, o, X_if)`. The public `hs_*` predicates accept raw bit pairs; structured
handshake calls are recognized separately as receiver methods. For port-only
`INTRF_ASSIGN`, `visit_Expr` uses `_declared_type` to resolve fields and indices of
declared locals and parameters. Both native entry points use
[`_sim_intrf_assign` and the shared planner](pypeline_DESIGN.md#interface-assignment-planner).
An instance output whose type is unknown can be the source of a forward-only
assignment. A source with feedback must be an input port argument or a global end.

### Rule 9 — Plain integers in variable shifts

When the left operand may be a plain integer and the amount depends on hardware,
`_TypedAnnAssignRewriter.visit_BinOp` emits
`_sim_const_shift(left, right, shift_left, constant)` for `<<` and `>>`. If the right
operand has a hardware type, the helper gives a plain `int` or `bool` on the left its
minimum width. It then uses ordinary shift dispatch.

An `int` gets that width only if elaboration evaluates the left operand to a plain value
too, which `_elab_constant_test` decides from the source and passes as `constant`. Native
simulation also holds a plain `int` where the hardware has a wider typed value: an omitted
argument's default, a value unpacked onto typed locals, or what a plain helper called
inside an expression returns. So an expression that reads a typed name or calls such a
helper keeps all its bits, and so does one the test doesn't recognize. An untyped local is
a constant if every value bound to it is, and a loop's index always is.

A shift amount that folds without hardware locals keeps the ordinary constant-amount path.
Raw mode and simulation-only bodies keep Python's operators.

### `_sim_cast_deep(value, ctype)` — Typed Casting Through Arrays

```python
def _sim_cast_deep(value, ctype):
    if hasattr(ctype, "_fields"):
        return value                                    # struct: self-types via _typed_new
    elem_ctype = _array_elem_ctype(ctype)
    if elem_ctype is not None:
        return [_sim_cast_deep(v, elem_ctype) for v in value]   # array: recurse per element
    return _sim_cast(value, ctype)                       # scalar: mask/sign-extend
```

Used by Rule 4 above (with a statically-resolved leaf ctype) and conceptually mirrors what
`_typed_new` does for struct constructor kwargs (see
[Struct Support](pypeline_DESIGN.md#struct-support) in `pypeline_DESIGN.md`) — both now
recurse through array-of-scalar values element-wise rather than only handling top-level
scalars. Struct-typed values are passed through unchanged: a struct instance reaching this
point either already went through its own `_typed_new` (already typed) or isn't a pypeline
value at all, so no further action is needed at this level.

`_array_elem_ctype(ctype)` (a small shared helper, also used by `_make_sim_zero` below) returns
an array ctype's element ctype — preferring `_elem_ctype` (set at array-type-creation time,
see [C Type System](pypeline_DESIGN.md#c-type-system) in `pypeline_DESIGN.md`) over re-deriving
it from `_ctype_name`'s *leftmost* `[N]` — or `None` if `ctype` isn't an array. Its sibling
`_array_len(ctype)` returns that same array's own outer/first dimension (`_arr_len`, or the
leftmost `[N]` as a fallback). The leftmost bracket is always the outer/first dimension —
matching C's `T x[A][B]` and `PY_TO_LOGIC.py`'s elaboration-side `_array_first_dim`/
`_array_elem_type` (`PY_TO_LOGIC_DESIGN.md`) — for any chain of dimensions, not just one.

**What is NOT rewritten:**
- `Wire[T]`, `Input[T]`, `Output[T]` descriptor annotations
- The `Reg[T]`/`Feedback[T]` `AnnAssign`, for either scalar or compound inner types: no
  zero-init or cast takes its place. The rewriter collects it (`state_declarations`) and
  leaves a `pass`, and `_build_reg_sim_func` injects the actual read/zero-init separately.
  A scalar inner type (e.g. `have: Reg[uint1_t]`) is exempt from Rule 4 (no nested `.field=`/
  `[i]=` chain to rewrite), but **is** tracked into `_declared_types` (Rule 2's dict) so a
  later bare `have = expr` reassignment in the same body is still auto-cast, exactly like a
  non-`Reg` scalar local — without this tracking, a plain reassignment could commit an
  untyped/unmasked raw Python int as the register's persisted state
- Tuple-unpack targets that are all names (`a, b = f()`), and any with a starred target
- Whole-variable reassignment of a compound local (`rv = some_full_value`) — no cast or
  lens rewrite applies; plain Python rebinding is already correct
- Global wire `AnnAssign` nodes (already converted to `Expr(Call)` by `_GlobalWireRewriter`)

**`@hw_func` is required.** The rewriter runs at decoration time inside `_build_reg_sim_func`,
itself only invoked from inside the wrapper `_sim_type_wrap` builds. `sim_call(func, ...)`
calls `func(*args, **kwargs)` directly with **no** wrapping, so an undecorated function —
including one called as a plain nested call from inside another hardware function's body —
never goes through this rewriter at all, regardless of whether its body needs Rule 1-4. Inner
hardware functions (including `make_*` factory-produced ones) must carry `@hw_func` to opt in.

**`is_hw_func(func)` — validating caller-supplied functions at factory entry.** Factories
that accept a caller-supplied `func` and then *call* it from inside their own `@hw_func`
body — `make_auto_pipeline`, `make_stream_multi_cycle`, `make_stream_auto_pipeline` — must have
`func` itself already `@hw_func`-decorated, or `func`'s own `Reg[T]`/`Feedback[T]`/bare
locals silently fall through the gap above and raise `UnboundLocalError`
deep inside `sim_call` (a confusing failure far from its cause). `_sim_type_wrap`/`hw_func`
sets `wrapper._is_hw_func = True` on the wrapper it returns; `is_hw_func(func)` reads that
marker (`pypeline.py`, next to `hw_arg_types`/`hw_return_type`). Each of these three
factories calls `is_hw_func(func)` right after its `hw_arg_types`/`hw_return_type`
introspection and raises `TypeError` immediately if it's `False`, surfacing the problem at
the factory call site (elaboration/import time) instead of inside a later `sim_call`.

This was deliberately chosen over having the factories silently call `hw_func(func)`
themselves when `func` isn't yet decorated. It matches the convention
(`make_negate`/`make_clz` factory examples above) of writing `@hw_func` on every inner
hardware function definition. And on Python 3.14+, or under `from __future__ import
annotations`, decoration records the factory variables `func` uses only in local annotations
(see the "Closure Variable Caveat" below) only while `func`'s own factory is still running; a
late `hw_func(func)` inside `make_auto_pipeline`, after that factory returned, could not.

**Combined effect:** with all four rules active, simulation accurately models hardware at
every typed arithmetic operation, every typed scalar variable assignment, AND the canonical
bare-declare-then-fill idiom for structs and arrays — including loop-body re-assignments
that lack an explicit type annotation.

### Char Arrays — `CharArray` and Unified Deep Casting

A `char_t[N]` simulation value is a **`CharArray`** (`pypeline.py`) — a `list` subclass of
`char_t`-typed `SimVal`s that also behaves like the Python string it represents:

```python
class CharArray(list):
    def __str__(self): ...   # stops at the first NUL (0) element
    def __eq__(self, other): ...  # compares equal to a plain Python str via str(self)
```

Call arguments and return values, register initializers, struct fields, annotated
initializers and whole-value assignments use deep casting to produce `CharArray`
values. A bare Python `str` can supply the value at these boundaries. Zero
initialization also produces a `CharArray`, and element stores preserve it in
`_sim_lens_set`. Each row of a nested character array is a `CharArray` in an
outer list. VHDL's `to_string` uses the same first-NUL rule as `CharArray.__str__`.

`CharArray`'s `__str__` is deliberately distinct from `strlen()`, which returns the array's
*declared capacity* (see [pypeline_DESIGN.md](pypeline_DESIGN.md#char-array-support)), not
the NUL-terminated content length `str()` stops at — conflating the two would hide a real
semantic difference behind one overloaded name. `uint8_t[N]` arrays are deliberately **not**
wrapped in `CharArray` — they're raw byte arrays, not display strings.

**`_sim_cast_deep(value, ctype)`** accepts a bare `str` for an array whose element
is `char` or `uint8_t`. It checks the string's length and pads it like the
elaboration-side `_elab_str_literal`. It shares `_sim_array_value` with
`_make_sim_zero` and `_sw_finish` to wrap each one-dimensional `char` array in
`CharArray`. A `char_t[3][3]` grid built from `["ab", "cd", "ef"]` has three
such rows. These call sites use the same deep cast:

1. **`_TypedAnnAssignRewriter`** emits the cast through `_make_deep_cast` for
   annotated initializers, whole assignments (Rule 2) and partial writes
   such as `.field = "literal"` or `[i] = "literal"` (Rule 4).
2. **Call-argument casting** (`_sim_cast_call_arg` for positional args, `_run_body`'s kwarg
   loop) — gated by `_array_elem_ctype(pt)` (not `None` for any array) rather than
   `isinstance(v, str)`, so a list of numbers, a bare string *and* a nested list-of-strings
   (2D grid) are handled uniformly. This covers
   a string literal passed directly as a call argument (e.g. `echo_name("Current:")`) and
   `sim_call(fn, s="hello")`.
3. **Return-value casting** (`_run_body`) — every returned value is cast, not just
   scalar-int returns: an array return type routes the result through
   `_sim_cast_deep` too, which is what makes `sim_call(some_char_returning_fn)` produce a
   `CharArray` (comparable to `str`) rather than a plain list.
4. **`_typed_new`** (struct construction) — the array-of-scalar field-casting branch now
   also accepts a bare `str` kwarg (e.g. `packet_t(name="sensor_1", ...)`), routed through
   `_sim_cast_deep` the same way.

`_build_reg_sim_func`'s per-register init-value evaluation routes **every** `Reg[T] = <literal>`
init value through `_sim_cast_deep(init_val, T)` before storing it in `reg_zeros` — not just
the `str` case above, but every scalar or array-of-scalar literal init (e.g.
`have: Reg[uint1_t] = 1`), so an unmasked bare Python value can never become a register's
persisted state, from cycle 0 onward. This is
safe/idempotent for every shape `_sim_cast_deep` accepts: struct dict/ctor values pass
through its `_fields` fast path unchanged, arrays recurse element-wise, and scalars get
cast/masked.

`Reg[T] = "literal"` power-on-reset values are also supported **in simulation only**, as one
case of the above: a `str` init value for a char-like array target. This has **no** corresponding
hardware-elaboration support — `Reg[T]` where `T`'s leaf element type is `"char"` raises
`ElaborationError` for any initializer at all (see
[pypeline_DESIGN.md](pypeline_DESIGN.md#char-array-support) for why: a pre-existing
`VHDL.py` bug in the Python-value register-init path, out of scope to fix here). This is a
deliberate, documented sim/hardware asymmetry, not an oversight — useful for pure-Python
prototyping of a design before its register-init strategy is finalized, but such a
function cannot be elaborated to hardware as written.

### Named field writes in native simulation

Rule 8 rewrites `record[name] = value` into the same copy-on-write
operation as Rule 4 for a tracked compound parameter, local, register or feedback
value. Both native rewriters use `_sim_store_path_step` for attribute and
subscript steps. A literal string gives the same static leaf type as an
attribute. If the path indexes a record with an expression such as a loop
variable, `_sim_typed_lens_set` resolves the concrete leaf through
`_sim_ctype_at_path` and casts with `_sim_cast_at_path` before updating the value.
Ordinary array indices still share one leaf type.

Reads use the struct class's `__getitem__`. A global wire read first goes
through `_sim_wire_read`, which tracks the reader.

### `_sim_lens_set(obj, path, value)` — Immutable-Aware Deep Set

A small free function (not part of the rewriter class) used by the code Rule 4 generates:

```python
def _sim_lens_set(obj, path, value):
    if not path:
        return value
    head, rest = path[0], path[1:]
    if isinstance(head, str):                     # struct field
        child = getattr(obj, head)
        return _untyped_replace(obj, **{head: _sim_lens_set(child, rest, value)})
    new_list = list(obj)                            # array index
    new_list[int(head)] = _sim_lens_set(new_list[int(head)], rest, value)
    return new_list
```

`path` is a list of field-name strings (`.field`) or indices (`[i]`), root-to-leaf order,
covering arbitrarily nested chains (`rv.a[i].b = x`, `rv[i].field = x`) with no special-casing
per shape: structs reconstruct via `_untyped_replace` at each level, arrays copy-and-set via
`list(obj)`. `_untyped_replace` is `NamedTuple._replace` built with `tuple.__new__`, as
`NamedTuple`'s own `_make` builds it, instead of `@struct`'s typed `_make`, which would re-cast
every field on every field write; a name that is not a field goes to `obj._replace` for the
error that Python version raises.
Each call returns a new top-level value; the rewritten `Assign` rebinds the root variable name
to it, matching the existing per-statement alias semantics the rest of the simulator already
uses for hardware variables.

An index step into an integer is a bit store into a field or element (`a[1][0] = v`), which
neither layer supports ([#362](https://github.com/JulianKemmerer/PipelineC/issues/362)):
`list(obj)` raises, and `_sim_lens_set` re-raises a `TypeError` that names the form and the
workaround. `SimVal.__iter__ = None` is what makes `list(obj)` raise: without it, Python's
iteration fallback calls `__getitem__(0)`, `__getitem__(1)`, ... and never stops, since a bit
past the width reads 0.

---

## `_build_reg_sim_func` — AST Transformation at Decoration Time

Called once when `@hw_func` (or `@MAIN`) is applied to a function. Builds a transformed
function body and compiles it via `exec`. Returns `(transformed_fn_or_None, has_state)`.

**8-step pipeline:**

1. **Retrieve source** — `inspect.getsourcelines(inspect.unwrap(fn))` returns
   the original lines and the function's real starting line number in its file.

2. **Parse** — [`parse_func_source`](pypeline_DESIGN.md#reference-pypelinepy-public-api)
   parses the lines, and `ast.increment_lineno(tree, first_lineno - 1)` moves them to
   the file's before the top-level `FunctionDef` is selected. See
   [Traceback Line Numbers](#traceback-line-numbers) below.

3. **Discover global wire names** — scan the defining module's annotations
   (`_module_annotations(fn.__globals__)`, the declarations executed so far; see
   [Lazy annotations](pypeline_DESIGN.md#lazy-annotations-python-314)) for
   `Wire[T]`/`Input[T]`/`Output[T]` names. Also find the wires of other modules the body
   reaches (`board_vga.vga_pmod`, a closure variable, `MODULES[0]`, a loop over modules):
   `_ModuleWireRefs`, [Module wire references](#module-wire-references).

4. **Apply the method and wire rewriters** — [`_StructMethodCalls`](#struct-method-calls)
   uses the original receiver path before `_GlobalWireRewriter` rewrites wire reads/writes to
   `_sim_wire_read(name)` / `_sim_wire_write(name, value)` calls.

5. **Apply `_TypedAnnAssignRewriter`** — seeds typed parameters (Rule 6), then rewrites typed
   local, register and parameter writes, including augmented assignment (Rules 1–5 above).
   Before it, [`_sim_nested_declarations`](#which-declarations-a-function-reaches) finds
   the type of each declaration that the build reaches. The rewriter leaves the others as
   they are, and collects the `Reg` and `Feedback` ones for step 7. It also runs when
   `SIM_RAW_INTS=True`, with `casts=False`: zero-inits and compound writes (`+=` included)
   are still rewritten, without width casts.

6. **Apply `_SimLoopInstanceRewriter`** — wraps each source `for`/`while` iteration in an
   exception-safe `_sim_loop_enter`/`_sim_loop_exit` pair. The frame contains the source-loop
   span and zero-based ordinal (plus a readable `FOR_<target>`/`WHILE` label), matching
   PY_TO_LOGIC's value-independent unrolled-loop identity. `for` uses an injected
   `enumerate(iterable)` ordinal; `while` maintains an injected ordinal incremented from its
   `finally` block, so `continue`, `break`, `return`, and exceptions cannot leak a frame.
   Nested loop frames compose. The rewriter runs even for an otherwise stateless function so a
   stateful descendant reached through a pure helper gets the correct path.

7. **Build the `Reg[T]`/`Feedback[T]` state** from the declarations collected in step 5.
   For `Reg[T]` nodes with an init expression, evaluates the init, with the build-time locals
   known at the declaration, to get the `__reg_init_<name>__` default.

8. **If no Reg/Feedback/wires found and no method, typed or loop rewriter changes:** return
   `(None, False)`,
   meaning the original undecorated `fn` runs as-is. "No typed-rewriter changes" means
   `ann_ctypes_out` is empty (Rule 1/2 scalar casts) **and** `_typed_rewriter.modified` is
   `False` (Rule 3/4 compound zero-init/lens rewrites — tracked separately since Rule 4 lens
   rewrites don't add to `ann_ctypes_out`, having no ctype to inject). Otherwise build the
   **transformed function body** (see below), compile via `exec` into a new globals dict
   (which must also expose `_make_sim_zero`/`_sim_lens_set` and the typed lens helpers alongside `_sim_cast` and the
   register/wire helpers for Rule 3/4's generated calls to resolve), and return
   `(sim_body_fn, has_state)`.

### Which declarations a function reaches

Python never stores local annotations in `fn.__annotations__`, so the only way to find a
register or a local's type without running the hardware elaborator is to evaluate each
`AnnAssign` annotation, against `_eval_ns` = `fn.__globals__` + closure variables. That
isn't enough for:

- a type that a **local** names: `MC = MULTI_CYCLE[32]` then
  `data0: Reg[my_struct_t, MC.start]`, or `for t in TYPES:` then `word: t = x`. Missing the
  local would skip the register silently, and leave its reads an `UnboundLocalError`;
- a declaration that the build doesn't reach. In a compile-time `if`, each branch can declare
  the same name with another type, and only one of them holds.

`_sim_nested_declarations` therefore follows `build_time_statements`, the walk that
elaboration's [pre-scan](PY_TO_LOGIC_DESIGN.md#pre-scan-_prescan_written_globals) also uses, through the declarations and only
those other statements that can change a branch, a type or a register's initial value.
A function whose ordinary locals name fixed types has nothing to follow. It returns each
declaration's type, or None for one that isn't reached.

- **What counts as constant:** an expression that reads a parameter, a declared local or a
  wire doesn't, like in the elaborator's `_try_eval_const`. A name that a comprehension or a
  lambda in the expression binds is its own (`names_bound_inside`). From Python 3.12 such a
  name can be in the function's `co_varnames`.
- **A constant that a runtime branch assigned** decides no later test, since native
  simulation follows the condition: both branches of `if mode == 0:` count as reached. The
  elaborator takes the last constant ([#411](issues_inventory.md#issue-411)).
- **`@sim_input`/`@sim_output` bodies** run as Python, with `break`, `return` and `try`. A
  test of any of their locals is a runtime one, and a `while` body is followed once. So is
  the body of a `for` whose loop variable no declaration needs, without evaluating the
  iterable: the scan runs at import, where a testbench's loop may not end and a call may
  read a file or take an item from a scoreboard.
- **A register or feedback in a loop, in a runtime branch or declared again** is a
  `StateDeclarationError`, with the message that elaboration gives. The function that
  `_build_reg_sim_func` returns raises it when it is called, not at import. It counts as
  having state, so constant folding never runs the original function instead.
- **Nothing new fails at import,** since a hardware build imports the module too, and
  hardware can read a name that the module defines further down
  ([#477](issues_inventory.md#issue-477)). If a test reads such a name, both branches are
  followed, no declaration is reported, and the body's own `NameError` appears when it runs.
- A local that gets another type in each iteration ([#425](issues_inventory.md#issue-425))
  keeps its values uncast.
- A missing context defers the whole rewrite
  ([Context-dependent simulation bodies](#context-dependent-simulation-bodies)).

### Struct method calls

`@struct` records the owner and whether the method writes `self`. In typed
simulation the ordinary parameter rewriter treats `self` as a compound value.
The wrapper casts the visible result to the declared type independently of
the returned receiver.

`_StructMethodCalls` runs before the wire rewriter. It uses a method name to
find potential writes, then `_sim_struct_method_invoke` checks the bound method
at run time. This also handles unannotated locals holding an instance result.
Assignment expressions save each dynamic index once and write back at the
call's exact position, so earlier operands keep their old values and skipped
branches have no effect. A nested local uses `_sim_lens_set` and a wire uses
the existing wire write and ownership machinery. `_SimMethodReceiver` carries
the source span through the helper so each invocation has its own register
state, including two uses on one line. A receiver with nothing to store into
(a temporary, a module constant) gets `_sim_struct_method_invoke(None, ...)`,
which rejects a method that writes it; a call through the struct class
(`point_t.move(p, 1)`) passes on to the method's wrapper.

The rewriter only knows the names in `_mutating_method_names` when it
decorates the calling function. A call from a function decorated before the
struct, or a method used other than as `value.method(...)`, reaches the
method's wrapper without a `_SimMethodReceiver`, and `_sim_method_args` raises
an error naming the struct (the guide's
[ordering rule](pypeline_guide.md#struct-types)).

### Transformed Function Body Pattern

**Registers + Feedback:**

```python
def accum_func(data_in: uint32_t) -> uint32_t:
    __ip__ = _sim_current_inst_path()
    acc = _sim_reg_read(__ip__, "acc", __reg_init_acc__)   # init default injected
    (f,) = _sim_fb_settled.get(__ip__) or (__fb_zero_f__,)  # last settled, else zero
    __fb_iters = 0
    try:
        while True:    # only present if Feedback[T] exists
            __fb_iters += 1
            if __fb_iters > _SIM_FEEDBACK_MAX_ITER: raise RuntimeError(...)
            __reg_init_acc_snap = acc   # for per-iteration reset
            __fb_snap_f = f
            # original body (Reg/Feedback AnnAssign nodes removed):
            acc = acc + data_in
            f = acc & 1
            if f == __fb_snap_f: break  # simplified: see Feedback[T] Simulation
    finally:
        _sim_reg_write(__ip__, "acc", acc)
    return acc
```

Decorator nodes are stripped before `compile`/`exec` to prevent re-wrapping. The compiled
function's `__globals__` is a copy of `fn.__globals__` augmented with the sim helpers and
per-register defaults. The copy is made at decoration, so a name the module binds later
is missing from it, and one it binds again keeps the old value
([#477](issues_inventory.md#issue-477)). Closure variables are merged in via
`_closure_values` of the unwrapped function.

### Closure Variable Caveat

A name a function uses only in its parameter or return annotations (`def f(a: value_t)`)
is never a closure cell, and on Python 3.14+, or under `from __future__ import annotations`,
neither is one it uses only in local annotations (`a: value_t`). The local-annotation names
come from `_closure_values`, which
adds what `_capture_annotation_closure` recorded at decoration
([Lazy annotations](pypeline_DESIGN.md#lazy-annotations-python-314)). The signature's
annotations are already-evaluated objects in `orig_fn.__annotations__`
([also under the future import](pypeline_DESIGN.md#annotations-that-are-strings)): before `exec`,
each parameter's and the return's annotation is replaced by a generated name
(`__ann_arg_<param>__`, `__ann_return__`) bound to that object in `new_globals`. That works
for every annotation form (`x: some_fb_t[n]`), not just bare names.

### Traceback Line Numbers

`compile(tree, src_file, "exec")` (step 8) passes the **real** file path as `src_file`, so that
errors raised from the exec'd body show real, navigable file/line references rather than a
synthetic name. But `ast.parse` numbers any standalone source snippet starting from line 1,
regardless of where in the real file that snippet actually starts — and `inspect.getsource`
returns only the function's own snippet. Left uncorrected, a node at snippet-line 3 (say) would
be compiled with `lineno=3`, then an exception there would print a traceback pointing at line 3
of the *real* file — typically an unrelated `import` or `sys.path.insert` near the top — not the
line that actually failed.

Step 1 uses `inspect.getsourcelines` instead of `inspect.getsource` to additionally capture
`first_lineno` (the snippet's real starting line), and step 2 applies
`ast.increment_lineno(tree, first_lineno - 1)` immediately after parsing — before any further
rewriting — so every node's `lineno` (original statements and anything `copy_location`d from
them) matches its true position in the real file. New synthetic statements introduced later
(register read/write boilerplate, etc.) inherit a correct `lineno` too, via
`ast.fix_missing_locations` copying down from the now-correctly-numbered `FunctionDef`.

---

## `_GlobalWireRewriter` — Wire Read/Write Interception

An `ast.NodeTransformer` applied as step 4 of `_build_reg_sim_func`. Rewrites all accesses
to module-level `Wire[T]`/`Input[T]`/`Output[T]` names to call the sim wire state helpers:

| Original AST | Transformed AST |
|---|---|
| `Name(id='wire', ctx=Load)` | `_sim_wire_read('wire')` |
| `wire = expr` (Assign, whole-wire) | `_sim_wire_write('wire', _sim_cast_deep(expr, <wire ctype>))` (Expr stmt, no local binding) |
| `wire, x = a, b` (Tuple/List target with any wire-rooted leaf, any nesting) | `__wire_unpack_…__ = (a, b)` then `wire = __wire_unpack_…__[0]`, `x = __wire_unpack_…__[1]`, each leaf Assign rewritten by the rows above/below (`_lower_unpack`) |
| `module_alias.wire` (Attribute, Load; any holder [resolved statically](#module-wire-references): a closure variable, `MODULES[0]`) | `_sim_wire_read('wire')` |
| `module_alias.wire = expr` (Attribute, Store, whole-wire) | `_sim_wire_write('wire', _sim_cast_deep(expr, <wire ctype>))` |
| `holder.wire...` read or written where the module is [known only at run time](#module-wire-references) (`for m in MODULES: m.wire`, `MODULES[i].wire`) | `_sim_module_wire_read(holder, 'wire', [path...])` / `_sim_module_wire_store(holder, 'wire', [path...], expr, claim_key)` (Expr stmt) |
| `wire.field = expr` / `wire[i] = expr` (any nesting, incl. `module_alias.wire.field = expr`) | `_sim_wire_lens_write('wire', [path...], _sim_cast_deep(expr, <leaf ctype>))` |
| `wire[name] = expr` (including a nested wire field) | Claimed lens write. An expression in the path uses `_sim_wire_typed_lens_write` to cast the value using the resolved field type |
| `wire[hi:lo] = expr` / `wire[i] = expr` on a scalar integer wire (incl. `module_alias.wire[hi:lo]`) | `_sim_wire_bit_store('wire', slice(hi, lo) or i, expr)` (Expr stmt, a whole-wire write) |
| `wire += expr` (AugAssign, whole-wire) | `_sim_wire_write('wire', _sim_cast_deep(_sim_wire_read('wire') + expr, <wire ctype>))` |
| `wire.field += expr` (AugAssign, field/index) | `_sim_wire_lens_write('wire', [path...], _sim_cast_deep(_sim_wire_lens_read('wire', [path...]) + expr, <leaf ctype>))` |
| `INTRF_ASSIGN(dst, src)` with a global wire, `Inst` port or `Fifo[T]` end | `_sim_intrf_assign` plans the leaf assigns ([shared planner](pypeline_DESIGN.md#interface-assignment-planner)), including nested `Feedback[...]` direction flips, and each becomes the wire store above. A leaf stored into a local is left to the typed pass. `_intrf_type` types a wire by its path, a parameter by the function's evaluated signature and a local by its annotation |

**Every write is cast to the type it stores into** (`_cast_to_wire_type`): the wire's type for
a whole-wire write, the leaf type for a field/index write. A named field expression
uses the concrete path supplied to `_sim_cast_at_path`. The hardware
wire has that width, so a comparison written to a `Wire[uint1_t]` is a one-bit value (`~q` is
the one-bit NOT, not `~True == -2`), a list of ints written to a `Wire[uint8_t[2]]` packs at
8 bits per element (`array_to_uint_le` gives `0x0201`, not `5`), and a value wider than the
wire (or the result of `wire += x`) is truncated to the wire's width. A struct-typed write is
not wrapped: `_sim_cast_deep` leaves structs as they are, because struct construction
already types the scalar and array-of-scalar fields, whether the struct is built with its
constructor, `_make()` or `_replace()` (see the struct constructor paragraph under
[Bit-Accurate Arithmetic](#bit-accurate-arithmetic)). A wire whose ctype could not be
resolved is not wrapped either.
Under `SIM_RAW_INTS` `_sim_cast` is a no-op, so raw mode is unchanged.

**A bit store into a scalar wire is a whole-wire write**, as elaboration builds it:
`_try_elab_bit_slice_assign` stores into the function's own value of the wire and writes the
whole wire. `_sim_wire_bit_store` takes this invocation's own value (the pipelined region's
overlay, else `_sim_wire_current_or_zero`, so the writer is not recorded as a reader of its
own wire), replaces the bits with `_sim_bit_store` (see
[Rule 7](#_typedannassignrewriter--truncation-at-every-typed-assignment)) and calls
`_sim_wire_write`, which claims the whole wire. A lens write cannot do this: an integer has
no elements to claim, and its path would hold the slice. `_bit_store_key_node` builds the key
for both rewriters.

Module-level wire declarations (`wire: Wire[T]` with no value) are `AnnAssign` nodes with
`value=None` and are left untouched.

**Unpacking** (`_lower_unpack`) evaluates the RHS once into a temporary, before any
target, as Python and `_elab_unpack_assign` both do. It then emits one `Assign` per
leaf and visits each one. A wire leaf becomes a *claimed* `_sim_wire_write` or lens
write, so the per-invocation claim reset below covers it too. A plain local leaf stays
an `Assign`, so `_TypedAnnAssignRewriter` still casts it to its declared type. Before
this, only a single non-tuple target was recognised: `acc, b = x, y` was an ordinary
Python local store of `acc` that elaboration built as a wire write. A starred target
containing a wire raises `NotImplementedError`. Elaboration itself only accepts a flat
all-`Name` target when the RHS is hardware.

**Local bindings of wire names are rejected before the rewrite.** Just before the rewriter
runs, `_check_no_local_binds_wire_name(fn, func_def, src_file, wire_names,
wire_module_aliases)` raises `GlobalWireNameError` (defined in `pypeline.py`) if the
body binds a wire name, or the alias of a wire-declaring module, as a local. A binding
is a parameter, an annotated declaration, a `for`/comprehension variable, a lambda
parameter, a `:=`, `with`/`except ... as` target, a nested `def`/`class`, or an import;
the list comes from `_local_name_bindings`. The rewriter resolves names without any
scope tracking, so such a local would silently be the wire here. PY_TO_LOGIC read a
parameter or loop variable as the local, and re-declared the wire for
`wire: T = expr`. The error fires at decoration (import) time, names the file and line,
and uses the same wording as PY_TO_LOGIC's `ElaborationError` for the same set.
There used to be an `AnnAssign` → `_sim_wire_write` rewrite here; it is gone, because
that form can no longer reach the rewriter.

For cross-module wire access (`board_vga.vga_pmod = ...`), `_build_reg_sim_func` builds
the function's `_ModuleWireRefs` ([Module wire references](#module-wire-references)) and
passes it to `_GlobalWireRewriter` alongside the bare `global_wire_names`/`wire_ctypes`
maps. Every wire of a module it reaches has its `inner_ctype` (read straight off the
`_WireType`/`_InputType`/`_OutputType` annotation object) registered globally in
`_sim_wire_ctype` (keyed by the qualified `<module>.<wire>` sim name) so
`_sim_wire_lens_read`/`_sim_wire_lens_write` can build a typed zero value for a compound
wire before any whole-wire write has ever landed in `_sim_wire_state`.

### Field/index lens writes: `_sim_wire_lens_write` / `_sim_wire_lens_read`

A target chain rooted at a wire (`wire.field`, `wire[i].field`, `module.wire.field`, at any
nesting depth) is detected by `_wire_chain_to_path`, which walks the `Attribute`/`Subscript`
chain down to its base and — if the base resolves to a global wire — returns the root (the
qualified sim key and the wire's declared ctype), the root-to-leaf path (as AST nodes:
`Constant(field_name)` for attribute and string-literal subscript steps, the raw slice node
for other subscript steps, so a dynamic index expression is evaluated at sim runtime exactly
as written), and the parallel `kinds` list. `_build_lens_write` resolves the leaf ctype from
them with the same `_sim_store_leaf_ctype` as Rule 4: statically, or at run time through
`_sim_wire_typed_lens_write` when a subscript names a struct field by a Python expression.
Both walkers take their steps from `_sim_store_path_step`. This mirrors
`_TypedAnnAssignRewriter._chain_to_path`, except the root is resolved against
`wire_names`/`_ModuleWireRefs` instead of a
local `_compound_declared` map — the two rewriters compose in sequence (`_GlobalWireRewriter`
runs first) without conflict, since each only ever rewrites chains rooted in its own kind of
name.

```python
def _sim_wire_lens_read(name: str, path: list)                      # lens-get into the wire's current (or zero-default) value; records reader dependency
def _sim_wire_lens_write(name: str, path: list, value, claim_key)   # lens-set: _sim_wire_state[name] = _sim_lens_set(current_or_zero, path, value); records the concrete path under claim_key
```

Both reuse `_sim_lens_set` (the same struct-`_replace`/list-copy mechanism
`_TypedAnnAssignRewriter` uses for local compound variables — see below) and
`_sim_wire_current_or_zero`, which returns `_sim_wire_state[name]` if present, else a fresh
`_make_sim_zero(ctype)` built from the registered `_sim_wire_ctype[name]`. A leaf write is
`_sim_cast_deep`-wrapped when the leaf ctype was statically resolvable, exactly like a local
compound variable's field write — but since a ctype object can't be embedded directly as an
`ast.Constant` value (Python's compiler only accepts literal types there), the rewriter stashes
it in a `leaf_ctypes_out` out-dict under a synthetic `__wire_leaf_ctype_<n>__` name and
references that name instead, like `_TypedAnnAssignRewriter`'s `__sim_ann_<line>_<col>__`
mechanism (see below); the decoration site merges `leaf_ctypes_out` into the rewritten
function's exec namespace alongside `ann_ctypes_out`. The wire's `<n>` is a per-rewriter serial,
not a source position: `_lower_unpack` gives every leaf of one unpacking statement the
statement's position, so a position-keyed name made `s.wide, s.narrow = ...` cast every leaf to
the type registered last. Whole-wire writes use the same names and the same helper.

### Per-invocation zero-reset via runtime claim tracking

`_sim_wire_state` is one persistent module-level dict shared across *every* invocation of a
function within a simulated clock cycle — not just across cycles. In particular, `_run_clock_cycle`
runs each `@MAIN` at least twice per cycle: once (or more) during the convergence pass, then once
more in the final `@sim_output`-enabling pass. Without correction, a function that both reads and
writes the same wire would see, on its second invocation, the *first* invocation's already-written
value as if it were "read before write", and a conditionally-skipped write would leave last
cycle's value latched — the opposite of the zero default elaboration gives an undriven leaf
(see `PY_TO_LOGIC_DESIGN.md`'s Global Wires section).

The reset is scoped by **runtime claim tracking**, not static analysis. Every rewritten write
call carries a key for the writing function as `claim_key`
(`f"{fn.__module__}.{fn.__qualname__}#<serial>"`, one serial per decorated function from
`_wire_claim_serial`, because closures of one def share a qualified name but write their
own leaves: lanes made by one factory each drive their own element; baked in as an
`ast.Constant` by
`_GlobalWireRewriter`): `_sim_wire_write(name, value, claim_key)` records a whole-wire `()`
claim, `_sim_wire_lens_write(name, path, value, claim_key)` records the **concrete** path
written this call (field strs, indices normalized to ints) into the module-level
`_sim_wire_claims[claim_key][name]` set. When the rewriter saw any write in the body
(`written_wire_names` non-empty), the decoration site injects a single
`_sim_wire_reset_claims(claim_key)` statement at the very top of the rewritten body: it zeros
exactly the claimed leaves — the whole wire for a `()` claim, else one
`_sim_lens_set(..., _make_sim_zero(leaf_ctype))` per claimed path (leaf ctype resolved by
walking `_sim_wire_ctype[name]` along the path via `_sim_ctype_at_path`).

Runtime claims are what make the reset exact for every write shape elaboration supports
statically *and* the ones it can't: static nested paths, unrolled `for i in range(...)` loops
(a real Python loop with a variable index at sim time — the claims accumulate the concrete
indices actually touched), and genuinely dynamic indices. Claims grow monotonically and are
never dropped between cycles, matching hardware, where the mux-to-zero structure exists for
every leaf the function ever writes, every cycle; they are cleared with the rest of the wire
state by `sim_reset()`/`sim_wire_reset()`. Resetting only the invoking function's own claimed
leaves — never the whole wire — is what lets multiple writer functions share one compound wire:
a whole-wire reset would transiently clobber a different writer's already-committed leaves
within the same cycle's convergence loop. (Cross-writer readback needs no extra sim machinery
at all: a writer's read of a foreign leaf is an ordinary `_sim_wire_read`/`_sim_wire_lens_read`
of the shared state, which also registers the reader for convergence re-queueing when the
foreign writer's value changes.)

### Module wire references

A wire of another module is reached through an expression holding the module.
`_ModuleWireRefs(func_def, eval_ns)`, built once per decorated function, decides which
`holder.attr` in the body is one. `eval_ns` is the function's globals plus
`_closure_values`, so a factory's closure variable counts:

- **Static:** a name bound to a module (`ports.port`, an `import ... as` alias, a closure
  variable), or a chain of attributes and constant subscripts from a global or closure
  name (`MODULES[0].port`, `holder.mod.port`), evaluated once at decoration. The access
  gets the wire's sim key and is rewritten like a wire of the function's own module.
- **Dynamic:** a local bound by a `for` loop or by an assignment whose value reads a
  global, a closure value or another such local that holds modules (`for m in MODULES`,
  `m = MODULES[0]`, `(a, b) = MODULES`, `m2 = m`, `m = pa if c else pb`), or a chain with
  a hardware subscript of such a value (`MODULES[i].port`). The module is known only at
  run time, so a read becomes `_sim_module_wire_read(holder, 'attr', path)` and a write
  `_sim_module_wire_store(holder, 'attr', path, value, claim_key)`. Each finds the sim key
  from the module (`_sim_module_wire_key`) and does what the static rewrite would: a read
  or lens read; a whole-wire write cast to the wire's type, a bit store into a scalar
  integer wire, or a typed lens write. A read through a holder that isn't a module falls
  back to plain attribute access; a write through one raises `TypeError`.

Only an attribute that some reachable module declares as a wire is dynamic, so other
attribute accesses on those names (a struct local's `.valid`) stay plain Python. A value
holds the modules `_wire_modules_in` finds in it: its tuple, list, set and dict elements
and an object's attributes, without entering modules, classes, functions or struct
values. Body nodes are not visited in source order, so bindings are re-applied until none
adds a name (`m2 = m` before or after `m = MODULES[0]`).

Every reachable module's wire types and volatility are registered at decoration
(`_sim_wire_ctype`, `_sim_wire_volatile`), so a dynamic write is cast and claimed like a
static one: it records its run-time key under the function's `claim_key`, and
`_sim_wire_reset_claims` zeroes it. At decoration a dynamic write counts as a write of
`?.<attr>` in `written_wire_names`, which is what injects that reset prologue.

Native simulation follows Python, so it also runs a module picked by a runtime `if` or
ternary. Elaboration rejects that binding, since hardware can't pick a module at run time
([wire access](PY_TO_LOGIC_DESIGN.md#wire-access-in-hardware-function-bodies)); it uses
the same `_wire_modules_in` walk.

---

## `Reg[T]` Simulation — Stateful Registers Across Clock Cycles

Two problems must be solved:

**Problem 1 — `NameError` before assignment.** `acc: Reg[uint32_t]` inside a function body
is an annotation-only statement and creates no local variable. Any subsequent read of `acc`
raises `NameError`.

**Problem 2 — Multiple hardware instances.** Each call site of `accum_func` is a distinct
flip-flop in hardware. The simulator must route reads/writes to the correct per-instance copy.

Both are solved by **`_build_reg_sim_func`** + the **instance path stack** in `_sim_type_wrap`.

### Instance Path Stack

`_sim_inst_stack` is a module-level list. Every `@hw_func`/`@MAIN` wrapper, stateless ones
included, pushes `(func_qualname, (filename, lineno, col_offset, end_col_offset))` before
calling and pops in `finally` ([The Wrapper](#the-wrapper-an-instance-frame-on-every-call)).
The `call_loc` tuple is read from the **caller's** frame (`sys._getframe(1)`, or the
frame past a simulation-only decorator's wrapper as below, through
`_sim_capture_call_loc`) so that two calls to the same function at different source lines
produce different entries — as the hardware elaborator produces distinct instance names
from `_loc_str`. So a stateful instance's path names every hardware call above it, and two
instances that only a stateless caller tells apart get different paths.

The call site is the **immediate Python caller**, which is not always the user's line.
A call made from pypeline's own code takes that code's line: every registered operator
implementation is called from the same line of `SimVal._dispatch_binary`, so all uses of a
stateful implementation share one state
([#414](issues_inventory.md#issue-414)).
Library hardware functions are unaffected: their calls come from their callers' own
lines, and the frames above them tell their instances apart. The `@sim_output` and
`@sim_input` decorators put a wrapper of their own between the user's call and the
`_sim_type_wrap` wrapper, so for those functions (`_pypeline_sim_only`) the wrapper reads
its call site one frame further out, `sys._getframe(_call_site_depth)` with a depth of
2, set at decoration time. Reading the decorator's line instead would give every call of
the function under one enclosing instance the same frame, and two call sites in one body
would share one `Reg`.

Other code pushes frames of its own on the same stack: AUTO_PIPELINE
(`AUTO_PIPELINE:<key>`, for its delay line), AUTO_FSM, the fixed-pipeline graph
(`PIPELINE:<inst>`, [Fixed User Pipelines](#fixed-user-pipelines)) and the MAIN root
frames below.

`_SimLoopInstanceRewriter` adds a second, temporary entry shape while a source loop body is
executing: `(FOR_<target>_ITER_<n> | WHILE_ITER_<n>, loop_source_span)`. `n` is the zero-based
iteration ordinal, never the iterator value or the count of stateful calls that happened to
execute. Thus duplicate iterable values, nested loops, and an input-gated call in only one
iteration still select the same register bank that elaboration assigned to that unrolled
hardware copy. The generated `try/finally` always removes the loop frame before control leaves
the body; the ordinary wrapper frames remain unchanged.

`_sim_current_inst_path()` returns `tuple(_sim_inst_stack)` — an immutable snapshot used
as the dict key for register state, and for every other per-instance state: `@sim_model`
state (`_call_sim_model`), AUTO_PIPELINE delay lines, AUTO_FSM state, fixed-pipeline graph
state and `stream_perf_probe` occupancy.

`pypeline_sim._call_main` gives every MAIN a root frame of its own
([Root frames](#the-mains-that-run-global-instances-root-frames-refusals)). Two MAINs made
by one factory share every qualname and source line, so their own frames are the same, and
only the root frame tells their state apart.

### Per-Instance Register State

```python
_sim_reg_state: dict[tuple, dict[str, object]]
# _sim_reg_state[inst_path][reg_name] = current value
```

Three helpers:

```python
def _sim_reg_read(inst_path, reg_name, default=0): ...
# Returns stored value, or `default` if never written.
# default = _make_sim_zero(inner_ctype) (no init) or evaluated init expression.

def _sim_reg_write(inst_path, reg_name, value): ...
# Stores value as-is — struct/array instances preserved without int() coercion.

def _make_sim_zero(ctype, zero_bits=False): ...
# a typed zero SimVal (_sim_cast(0, ctype)) for scalar; an @enum's first member, as VHDL's
# null of it, even when its value isn't 0; recursively zero-initialised
# NamedTuple for @struct types; recursively zero-initialised list for array types (each
# element zeroed the same way, so arrays of structs and multi-dimensional arrays both work).
# With zero_bits, an @enum in it is 0 instead: sim_zero_bits(ctype), what a RAM holds until
# written, and what storage that starts undefined in VHDL prints as (a FIFO's output, a
# pipeline stage, an undriven input, a Feedback).
```

Array element type resolution (`_array_elem_ctype`, also used by `_sim_cast_deep` above)
prefers `ctype._elem_ctype` (set by `_CTypeMeta.__getitem__` / `_struct_class_getitem` at
array-type-creation time — see [C Type System](pypeline_DESIGN.md#c-type-system) in
`pypeline_DESIGN.md`) over re-deriving it by stripping the trailing `[N]` from
`ctype._ctype_name`: the string-only path can't recover a struct element type's field layout,
only its name, so `_elem_ctype` is what makes `point_t[10]` zero-initialize to ten real
zero-valued `point_t` instances rather than ten bare `0`s. The string-derived fallback remains
for array ctypes built without `__getitem__`.

**Scalar leaf typing:** the scalar fallback returns `_sim_cast(0, ctype)` — a properly typed
`SimVal` — rather than a bare Python `0`. This matters most for **arrays of scalar ints**
(e.g. `keep: uint1_t[n]`): a struct field's scalar zero gets retyped anyway when the recursive
call's result is passed through the struct's own constructor (`_typed_new` wraps it — see
[Struct Support](pypeline_DESIGN.md#struct-support) in `pypeline_DESIGN.md`), but a *list*
built by the array branch here has no constructor to route through, so each element needed to
already be typed coming out of the recursive `_make_sim_zero(elem_ctype)` call. Before this
fix, `_make_sim_zero(uint1_t[4])` produced `[0, 0, 0, 0]` with every element a plain `int` —
combined with the Rule 4 gap above, this was the root cause of `if ~chunks[0].valid:`-style
conditionals always evaluating true regardless of the real bit (Python `~0`/`~1` are both
truthy on plain ints; only a 1-bit-masked `SimVal` alternates correctly).

`_make_sim_zero` is also used directly by `_TypedAnnAssignRewriter` Rule 3 (above) to
zero-initialize bare **local variables**, not just `Reg[T]` defaults — the two
share one implementation since both need the same "default value for this ctype" behavior.

`sim_reset()` clears `_sim_reg_state`. The first `_sim_reg_read` after reset returns the
per-register default — the declared init value (non-zero when `Reg[T] = val`) or zero.

### Multi-Instance Trace Example

```python
@hw_func
def accum_func(data_in: uint32_t) -> uint32_t:
    acc: Reg[uint32_t]
    acc = acc + data_in
    return acc

@MAIN
def regs_multi_inst(sel: uint1_t, data_in: uint32_t) -> uint32_t:
    rv: uint32_t
    if sel:
        rv = accum_func(data_in)  # line 71 → instance 1
    else:
        rv = accum_func(data_in)  # line 73 → instance 0
    return rv
```

```
sim_reset()
sim_call(regs_multi_inst, sel=1, data_in=1)
  → inst_path includes (accum_func, (test.py, 71, …)) → acc reads 0 → writes 1
sim_call(regs_multi_inst, sel=0, data_in=1)
  → inst_path includes (accum_func, (test.py, 73, …)) → acc reads 0 → writes 1  (different instance!)
sim_call(regs_multi_inst, sel=1, data_in=1)
  → inst_path includes (accum_func, (test.py, 71, …)) → acc reads 1 → writes 2  ✓
```

---

## `Feedback[T]` Simulation — Combinatorial Convergence

Functions with `Feedback[T]` are wrapped in a convergence loop. Two problems:

1. **`NameError` before assignment** — `f: Feedback[uint1_t]` creates no local variable.
2. **Combinatorial convergence** — feedback wires have no meaningful initial value within a
   clock cycle; the stable value emerges iteratively.

### Transformation

`_build_reg_sim_func` wraps the original body in a convergence loop:

```python
def feedback_test(a: uint1_t, b: uint1_t) -> uint1_t:
    __ip__ = _sim_current_inst_path()
    # last settled values of this instance, else zero bits (sim_zero_bits(inner_ctype))
    (f,) = _sim_fb_settled.get(__ip__) or (__fb_zero_f__,)
    __fb_iters = 0
    __fb_final_pass = False
    __fb_entry_converging = _sim_set_converging(True)  # suppress side effects
    try:
        while True:
            __fb_iters += 1
            if __fb_iters > _SIM_FEEDBACK_MAX_ITER:
                raise RuntimeError("Feedback[T] sim: convergence failed in 'feedback_test'")
            __fb_snap_f = f    # snapshot before this pass
            if __fb_final_pass: _sim_set_converging(__fb_entry_converging)
            rv = f | a
            f = ~b
            if __fb_final_pass: break
            if f == __fb_snap_f:   # all feedback vars must match snapshot
                _sim_fb_settled[__ip__] = (f,)
                if __fb_entry_converging: break  # entered suppressed: no final pass
                __fb_final_pass = True
    finally:
        _sim_set_converging(__fb_entry_converging)
    return rv           # trailing return moved outside the loop
```

`_SIM_FEEDBACK_MAX_ITER = 1000` is the safety limit; valid combinatorial feedback converges
in 1–2 iterations.

- **Side effects run once, with settled values:** until the feedback settles, the loop
  suppresses `sim_print`, `sim_assert`, `sim_finish`, `sim_wave` and `@sim_output` calls
  through `_sim_converging`. It then runs the body once more with the caller's flag. A call
  entered with the flag already set (from a caller's suppressed pass, or a `@MAIN`'s
  [delta-cycle convergence](#delta-cycle-convergence-queue)) stops at its settled pass: a
  final pass would repeat it exactly, flag included.
- **Each call starts from the last settled values:** `_sim_fb_settled[inst_path]` holds an
  instance's Feedback values from its last settled pass, and `sim_reset()` clears it; an
  instance's first call starts from zero bits. Wiring with no loop through a Feedback
  value has one fixed point, reached from any start, so the start only saves passes: with
  unchanged inputs a call settles in its first pass. (A loop is a latch, which designs
  don't use.)
- **Nesting multiplies passes:** a Feedback function called from another one's body runs
  in each of the caller's passes. Each generated interface function is a Feedback level
  of its own, so a core built from stages made that way nests several levels. With unchanged
  inputs, three nested levels run their bodies 2, 3 and 4 times per call (outermost
  first): a level entered unsuppressed runs its settled pass and its final pass, one
  entered suppressed its settled pass only ([History](#feedback-convergence-passes)).
  `inst/feedback_reeval_test.py` (`test_nested_feedback_passes`) asserts the counts.

`__fb_zero_f__` is precomputed once at decoration time (`feedback_zeros[name] =
sim_zero_bits(ann_val.inner_ctype)`, mirroring `reg_zeros`) and injected into `new_globals`
alongside `__reg_zero_<name>__`. This matters for `Feedback[struct_t]`: the bootstrap value on
an instance's first pass must be a real zeroed struct instance, not a bare `int 0` — a body that
reads a field off the feedback var before its own later assignment (the documented "declare
before use" idiom) would otherwise hit `AttributeError: 'int' object has no attribute '...'`
on iteration 1, before convergence ever gets a chance to settle it.

### Interaction with `Reg[T]`

When a function contains both `Reg[T]` and `Feedback[T]`, registers are read once before
the convergence loop and reset to their initial value at the start of each iteration — so
they act as constant combinatorial inputs throughout the loop, matching hardware semantics
where combinatorial feedback resolves before the clock edge latches any state:

```python
def fb_reg_accumulate(load: uint1_t, data: uint8_t) -> uint8_t:
    __ip__ = _sim_current_inst_path()
    acc = _sim_reg_read(__ip__, "acc")   # read once
    __reg_init_acc = acc                 # snapshot for per-iteration reset
    f = __fb_zero_f__
    __fb_iters = 0
    try:
        while True:
            __fb_iters += 1
            if __fb_iters > _SIM_FEEDBACK_MAX_ITER: raise RuntimeError(...)
            acc = __reg_init_acc         # reset register to initial each pass
            __fb_snap_f = f
            out = acc + f
            f = acc & 1
            acc = data if load else out
            if f == __fb_snap_f: break
    finally:
        _sim_reg_write(__ip__, "acc", acc)   # commit after convergence
    return out
```

This per-pass reset only covers a function's *own* `Reg[T]` locals — it has no reach into a
*nested* `@hw_func` call's registers, which live in `_sim_reg_state` under that child's own
instance path and are read/committed independently by the child's own wrapper each time the
parent's convergence loop re-invokes it. Correctness for that case (a `Feedback[T]` wire
driven from, or consumed by, a stateful child) instead comes from the outermost `sim_call`'s
register-write buffer described above — every convergence pass's writes to *any* descendant
register land in that one shared buffer, and `_sim_reg_read` never observes them until the
whole outer call finishes and the buffer flushes, so a child re-invoked mid-convergence always
reads the true cycle-start value regardless of what earlier passes wrote.

Both the per-pass reset and the write buffer assume the body never edits the object
`_sim_reg_read` returned. `__reg_init_<name>` and the committed state are the *same* object as
the register's local, so an in-place write would leak into the next pass and past the buffer.
`_TypedAnnAssignRewriter` guarantees this for every write to a tracked register, local or
parameter, including augmented assignment. Struct writes go through `_replace` and array writes
through a copy in `_sim_lens_set`, so each write rebinds the local to a new object (Rules 4–6).

**Without the outermost-call buffer, a `Feedback[T]` wire driven from a *stateful child's*
`Reg`-backed output would corrupt values** on cycles where that child's old and new `Reg`
value differ. Concretely:

```python
@hw_func
def producer_child(x: uint1_t) -> uint1_t:
    r: Reg[uint1_t]
    out: uint1_t = r      # Reg-driven output (previous cycle's x)
    r = x
    return out

@hw_func
def parent(x: uint1_t) -> p2_t:
    fb: Feedback[uint1_t]
    cnt: uint8_t = consumer_child(fb)   # fb consumed by a second stateful child
    prod: uint1_t = producer_child(x)   # fb produced by a stateful child
    fb = prod
    ...
```

`consumer_child`'s presence (any consumer of `fb`, stateful or not, forces at least one extra
convergence pass) means `producer_child` is re-invoked more than once per outer call. Without
the buffer, each invocation's `finally`-block commit (`_sim_reg_write(__ip__, "r", r)`) would
write straight to `_sim_reg_state` with no buffer active, so the *second* pass's read of `r`
would return the *first* pass's freshly-written value instead of the true previous-cycle
value — one cycle's output ending up a mix of two convergence passes. This is the composition
`inst/feedback_reeval_test.py` (`native_sim_tests.py`) regression-tests, transcribed from a
real corruption in `include/pypeline/dsp/fir_interp.py`'s window state
(`fir_ready: Feedback[uint1_t]` driven from `make_stream_auto_pipeline`'s `Reg`-backed ready
signal): the wrong composition produces `[15, 75, 45, 0, 0]` instead of the correct impulse
response `[15, 30, 45, 30, 15]`.

**Interface-function-generated instances simulate through this exact path.** A function annotated
with a whole `@interface` (see `docs/PY_TO_LOGIC_DESIGN.md`) compiles to an ordinary `@hw_func`
whose body threads each backward edge through a `Feedback[T]` — so the generated function needs no
sim-specific handling: it is `_build_reg_sim_func`-wrapped and converges like any hand-written
`Feedback` design. This includes *feedforward* loops (an FSM consuming a value produced by a call
emitted after it), which become a `Feedback` on the forward value and converge the same way.
Because the same generated artifact is what elaborates, native sim and VHDL stay in lockstep by
construction. An **array** interface port (fan-out) is no different: each element's reverse value
gets its own `Feedback`, and they are assembled into a local array immediately before the call.
Coverage: `inst/interface_func_test.py`, `inst/interface_func_loop_test.py`,
`inst/interface_boundary_test.py` (both style crossings, plus plain non-interface signals
crossing them) and `inst/interface_array_port_test.py` (`native_sim_tests.py`), all checked
against hand-written explicit twins.

**Annotation re-evaluation.** `_build_reg_sim_func` re-`exec`s the function definition, so its
parameter and return annotations are re-evaluated in a rebuilt namespace. A name used *only* in
an annotation is not captured as a free variable — naively, that would make factory-local types
invisible here (`x: some_fb_t[n]` → `NameError` on `some_fb_t`, even though `n`, used in the body,
resolves). Each parameter's already-resolved annotation object is instead bound to a generated
name and substituted into the AST, which works for every annotation form rather than bare names
only. The hardware elaborator takes port types from the same resolved objects (see **Port
types** under [Specialised Functions](PY_TO_LOGIC_DESIGN.md#specialised-functions)).

Note the limit of that guarantee: it covers the *wiring*, not port **types**. Native sim is
duck-typed, so passing a bare `uint1_t` where a module expects an interface's `{ready}` struct
simulates fine and is caught only by VHDL type-checking — run the synth/vhdl_sim tiers after a
port-shape change.

---

## `sim_model` — Python Simulation Models

`sim_model(target, copy_state=True)` (public API, defined next to `vhdl()`) attaches a
Python model to any `@hw_func`/`@MAIN` function: in simulation the model runs instead of
the function's own body. This is the hook that makes `vhdl(...)`-bodied functions
simulable, and it works equally as a fast-model override for ordinary hardware functions.
Elaboration is untouched — the elaborator never sees models.

### Model Routing Cell

`_sim_type_wrap` creates a two-item closure list `_model_cell = [None, False]` per decorated
function and exposes it as `wrapper._sim_model_cell`. `sim_model(target)` validates and
stores `(model, kind, copy_state)` into its first item, where `kind` is `"hw_func"`
(delegate), `"class"`, or `"callable"` (pre-constructed instance), and into its second
whether the model keeps its state across a reset (`_raw_vhdl_keeps_state`). Exactly one model per target —
a second attachment raises `ValueError`; a non-`@hw_func` target raises `TypeError`, as
does an `@hw_func` delegate whose arg/return types differ from the target's.

Both wrappers check the cell per call — a call with no model pays one
`is not None` test:

- `_run_body` (used by the strict-mode wrapper) routes to
  `_call_sim_model(...)` before the `sim_body_fn`/`fn` dispatch, so **arg and return
  casting are shared with normal calls** (model outputs wrap to the declared return
  width for free).
- Both run the model under the call's own instance frame, which every call pushes
  ([The Wrapper](#the-wrapper-an-instance-frame-on-every-call)), because class models key
  their state by instance path.
- The `SIM_RAW_INTS` wrapper routes to the model with **no casting**, consistent with
  raw mode.
- The `if not _sim_active:` elaborator-probe fallbacks are unchanged — models never run
  outside simulation.

### Evaluation Semantics (`_call_sim_model`)

**hw_func delegates** are simply called: the delegate's own wrapper manages its
`Reg[T]`/`Feedback[T]` state and pushes its own stack entry *on top of the target's*, so
two call sites of the target keep independent delegate state. Double arg/return casting
through both wrappers is idempotent.

**Class/callable models** get Reg-like commit timing. Per evaluation:

```python
inst_path = _sim_current_inst_path()
committed = _sim_reg_read(inst_path, "__sim_model__", None)   # reserved key
if committed is None:
    committed = model()          # lazy per-instance creation (fresh power-on state)
working = copy.deepcopy(committed)
result  = working(*args, **kwargs)
_sim_reg_write(inst_path, "__sim_model__", working)           # buffer-aware commit
```

Storing the instance under the reserved `"__sim_model__"` key in `_sim_reg_state` means
buffered commit, `_sim_reg_flush_buffer`, and `sim_reset()` (models re-`__init__`) all
come for free from the existing register machinery.

The invariant this buys: **every evaluation computes outputs from a deepcopy of the
state committed at the last clock edge** — outputs are a pure function of (cycle-start
state, current inputs), which is exactly "combinational logic + registered state".
Consequences per context:

- **Plain `sim_call`** — the outermost call opens a register-write buffer for its whole
  duration (see [`sim_call`](#sim_callfunc-args--simulation-entry-point) above), so state
  advances exactly once per top-level call, computed from converged inputs — the same
  invariant as the `pypeline_sim.py` case below, including through nested `Feedback[T]`
  convergence loops.
- **`pypeline_sim.py` wire convergence** — the model may re-evaluate many times per
  cycle with changing input wire values; committed state never moves mid-cycle, so each
  re-evaluation recomputes fresh and a combinational input→output path through the model
  converges exactly like ordinary comb logic. The final post-convergence pass's buffered
  copy is what `_sim_reg_flush_buffer` commits — state advances exactly once per cycle,
  computed from converged inputs.
- **`Feedback[T]` loops in Layer 1** — a model called inside a feedback convergence loop
  commits once per outermost `sim_call`, not once per convergence iteration, since the
  outermost call's write buffer covers the whole call tree the same way `pypeline_sim.py`'s
  per-cycle buffer does. This is the same mechanism that makes nested `Reg[T]` hw_funcs
  inside feedback loops convergence-safe — both write through the identical
  `_sim_reg_write` buffered-commit path (a `sim_model` instance is just another
  `_sim_reg_state` entry, keyed by `"__sim_model__"`).
- **Side effects** — model `__call__` bodies multi-fire during convergence; keep them
  side-effect-free or check `pypeline._sim_converging` (the rule `@sim_output` encodes).

`copy_state=False` opts out of the deepcopy for heavy state: the instance is created
once (written directly to `_sim_reg_state`, bypassing the buffer — otherwise re-
evaluations in the creation cycle would re-instantiate) and mutated in place. Faster,
but not convergence-safe; only sound when inputs are final the first time the model runs
each cycle.

---

## `make_fifo` Simulation Model (`_FifoFwftModel`)

`include/pypeline/fifo.py`'s `make_fifo` attaches a `collections.deque`-based FWFT model
to its inner `vhdl(...)`-bodied `fifo` function via `@sim_model(fifo)` — a `class`-form
model, `copy_state=True` (the default), so it gets the same Reg-like deepcopy/
buffered-commit timing described above. `make_stream_fifo` and `make_stream_auto_pipeline`
need no changes of their own: both call `make_fifo` from inside their own `@hw_func`
bodies, so the attached model is picked up automatically.

**Capacity rounding.** Real hardware always rounds a requested `depth` up to a power of
two (`DEPTH_LOG2 = ceil(log2(depth))` in the spliced VHDL). The model computes
`capacity = 2 ** ceil(log2(depth))` in Python and enforces exactly that limit, so
`data_in_ready` deasserts at the same fill level as real hardware — not at the raw
requested `depth`.

**Entry-state/registered-output contract.** `data_out`/`data_out_valid`/`data_in_ready`
are computed from `self.q`'s state as of entry to `__call__` — i.e. as committed at the
last clock edge — before any push/pop for this cycle is applied. Push/pop only mutate
`self.q` for the *next* commit. Consequences:
- A same-cycle push is never visible via `data_out` that same cycle.
- A same-cycle pop never frees capacity for a same-cycle push (the `data_in_ready`
  returned this cycle was already computed from the pre-pop occupancy).

This mirrors the real FIFO's independent read/write pointers into the same memory,
without needing to model pointers or a memory array directly.

**Output register.** Like the real `pipelinec_fifo_fwft` entity, the model keeps a
separate one-word output register (`out_valid`/`out_data`, the VHDL's
`valid_out_pipe_reg`/`data_out_pipe_reg`) between `self.q` and the
`data_out`/`data_out_valid` pins. It reloads whenever the consumer takes its word or it
is empty. This reproduces two properties of the hardware:
- **2-cycle push-to-valid latency:** one edge for the push to land in memory, one more
  to load the output register.
- **`capacity + 1` words of storage:** the output register holds one word beyond the
  `2**DEPTH_LOG2` memory, and `data_in_ready` does not count it.

`make_stream_auto_pipeline` relies on both. Its in-flight limit of L+5 includes the
FIFO's two cycles, and its FIFO of depth L+4 holds L+5 words. `fifo_test.py` checks the
`capacity + 1` storage. `self_check_fifo_test` and
`self_check_stream_auto_pipeline_ii1_test` compare the timing against GHDL cycle by
cycle (`native_vs_vhdl_sim`).

**Empty placeholder.** `data_out` when the output register is empty is `sim_zero_bits(data_t)` — a
correctly-typed but otherwise arbitrary value. Real hardware gives no guarantee about
`data_out`'s content when `data_out_valid` is 0 either; consumers must always gate on
`data_out_valid`, never read `data_out` directly.

---

## `make_ram` / `make_stream_ram` Simulation Model

The automatic variants, `make_auto_pipeline_ram` and
`make_stream_auto_pipeline_ram`, reuse the memory/stage model with a selected bank
plan and a conservative write-to-read contract. `SIM` passes complete RAM plans to
`run_sim(auto_pipeline_ram_plans=...)` before design import. Equal-depth bank paths
are modeled with their actual write stage; the stream controller executes as a
native clock boundary and uses real FIFO/credit state. Native checks and
simulation-only VHDL assertions diagnose undefined collisions. See
[auto-pipelined RAM simulation and streaming](AUTO_PIPELINE_DESIGN.md#ram-compiler-sweep-and-simulation).

`include/pypeline/ram.py`'s `make_ram_model_class(cfg, handshake, ...)` builds one class-form
`@sim_model` per RAM configuration. It is attached to `make_ram`'s generated function and to
`make_stream_ram`'s raw handshake core. Unlike `make_fifo`'s model, it is **cycle-exact**. It
walks the same per-port stage structure as the generated VHDL (`ram_vhdl_text(cfg, handshake)`),
and one `RamConfig` drives both. `inst/self_check_ram_test.py` diffs the two against GHDL.

**Evaluation.** For each port, in index order:

- **Outputs** come from the committed stage registers.
  - At latency 0 they come combinationally from the inputs.
  - When the last stage is the RAM stage (combinational read, no output registers), `rd_data`
    is a live read of the committed memory.
- **When the stage enable is set**, the stages shift. The enable is always set for `make_ram`;
  for the stream core it is `resp_ready | ~last_valid`.
  - The RAM stage's read is taken from the committed memory.
  - Its write is appended to `pending` as `(index, value, byte_mask)`.

Reads never see `pending`. That is what makes every read read-first. It is also why the
highest-numbered port wins a same-address collision: pending writes are applied in order.

**Shared memory, lazy writes.** `_call_sim_model` deep-copies the committed instance before
every evaluation, which for a list-backed memory would copy the whole RAM every cycle.
`RamModel.__deepcopy__` instead:

1. applies the committed instance's `pending` writes to the memory list, in order, merging
   bytes for byte write enables, then clears `pending`;
2. returns a new instance that shares that list, with an empty `pending` and a copy of the
   small stage state.

So the shared list changes exactly once per clock edge: when the first evaluation of the next
cycle copies the state committed at that edge. Two kinds of evaluation only ever append to
their own `pending` and never touch it:

- evaluations re-run during wire convergence;
- evaluations whose writes are discarded, such as a disabled instance in the fixed-pipeline
  stage evaluator.

`sim_reset()` discards instances, and `__init__` copies the normalized `init` template. The
scheme relies on nothing copying `_sim_reg_state` wholesale; the fixed-pipeline stage evaluator
copies only values. `ram_sim_model_convergence_test` checks it, and is mutation-checked: a model
that writes from re-run evaluations never converges.

**Fixed latency.** `make_ram`'s function is `@pipeline_latency(latency)`. The model supplies
the register delay itself, because the runtime never adds an output queue for a tagged
function (see [Fixed User Pipelines](#fixed-user-pipelines)). The stream core is untagged.

**Addresses and values.**

- An address `>= size`, possible when `size` is not a power of two, is taken modulo `size`.
  This matches the `mod RAM_SIZE` the VHDL applies under `translate_off`.
- Written compound values are deep-copied in, and returned ones deep-copied out, so a caller
  mutating a list cannot reach into the memory.

---

## `Wire[T]` / `Input[T]` / `Output[T]` Global Wire Simulation

`Wire[T]` declarations at module level create `__annotations__` entries but no Python variable.
Inside `@MAIN` bodies, bare assignments like `main_a_out = r` would silently create local
variables, and `r = ~main_a_in` would raise `NameError`. The `_GlobalWireRewriter` step in
`_build_reg_sim_func` resolves this at decoration time.

### Global Wire State

```python
_sim_wire_state: dict[str, ...]   # wire name → current value (int or struct/array instance)
```

Wire names are singletons — not keyed by instance path. Every wire discovered by
`_discover_wire_names` (see below) is pre-seeded to a correctly-typed zero
(`_make_sim_zero(inner_ctype)`, recursing into struct/array fields; `sim_zero_bits` for an
`Input[T]`, which nothing initializes in hardware) before any `@MAIN` runs,
so reading a wire that simply hasn't been driven yet this cycle returns that zero — never a
bare `0` for a struct/array-typed wire. Reading a wire name that was never discovered at all
(an actual bug, not a normal "not yet driven" state) raises `RuntimeError` rather than
silently returning `0` — a bare `int 0` fallback would instead crash confusingly several
frames away, the first time a caller accessed a field on it. See `_discover_wire_names`
below for how wire names are discovered.

```python
def _sim_wire_read(name: str)               # returns current value; records reader dependency; raises if name was never discovered
def _sim_wire_write(name: str, value)       # stores value (already cast to the wire's type by _GlobalWireRewriter; struct types preserved)
```

`sim_reset()` clears both `_sim_reg_state` and `_sim_wire_state`.
`sim_wire_reset()` clears only `_sim_wire_state`.

Multi-MAIN simulation via `pypeline_sim.py` is required when global wires are used, since
all MAINs sharing wires must converge together each clock cycle.

---

## `pypeline_sim.py` — Multi-MAIN Clock-Cycle Simulation

CLI tool for running multi-MAIN designs. Normal usage goes through the `pypelinec` wrapper:

```
pypelinec my_design.py --sim --comb --run 1000
```

Imports the design file (triggering all `@MAIN`/`@hw_func` decorations and `MAIN()` calls,
populating `_main_registry`), discovers global wire names recursively using
`pypeline._module_annotations`, and runs N simulated clock cycles bracketed by the
design's `@initial`/`@final(sim)`
hooks (see [Start/end-of-run hooks](#initial--final--startend-of-run-hooks) below).

`-D NAME=VALUE` sets design parameters, as for `pypelinec` (see
[Build Parameters](pypeline_guide.md#build-parameters-param-and--d)). `main` installs
the table with `pypeline.SET_DESIGN_PARAMS` before the import. `import_design` resets
the `param()` declarations, then runs the same post-import `-D` checks as `PARSE_FILE`
and prints the parameter table once per process. In the `pypelinec --sim` flow the
table is the one the build installed, so the simulation sees the build's values.

For a `pypelinec` native run with a software output directory, `run_sim`
exports the software from its final design import before simulation starts.
Replay on built hardware omits that output directory, preserving the built
top's artifacts. The cycle comparison driver exports through its compiler
children into their separate native and VHDL directories.

### The MAINs that run: global instances, root frames, refusals

**The MAINs.** `run_sim` runs every registered `@MAIN` (`_main_registry`): `@MAIN` defs,
MAINs made in code with `MAIN(fn, name=...)` and global instances' and FIFOs' MAINs, each a
wrapper carrying its `_MainInfo` as `_pypeline_main`
([`pypeline_DESIGN.md`](pypeline_DESIGN.md#main--mainfn--registering-mains)).
From its `@initial(sim)` hooks to the end of its `@final(sim)` hooks it sets
`pypeline._sim_run_in_progress`, and `MAIN()` refuses then: the MAINs are already collected.

**Multi-clock refusal.** After the import, `_refuse_multi_clock` groups the registered
`@MAIN`s by the identity of their clock (`_pypeline_main.clock.identity`: rate, then name).
When they name more than one clock, `run_sim` exits non-zero with a message naming each
clock's port name and its `@MAIN`s by MAIN name: stepping every MAIN once per cycle would
run different clocks in lockstep
([#354](https://github.com/JulianKemmerer/PipelineC/issues/354)). Two named clocks of one
rate are two clocks. A bare MAIN reading `context.clock` also counts if its clock
was inferred from independent wires. Other bare MAINs, including generated FIFO MAINs,
add no clock. Clock markers can supply a clock for inference. ASYNC wires and FIFO ends
do not join domains, so an async global FIFO between two clocked MAINs still cannot run
natively. Both `pypeline_sim.py` and `pypelinec --sim` stop here.

**Global instances and FIFOs.** `_discover_wire_names` returns the `Inst[f]` and
`Fifo[T]` declarations (`_GlobalInstType`) next to the wires: each is a compound wire, so
its state is seeded like any other. Before reading the registry, `run_sim` builds each
one's MAIN with the compiler's own generator, `pypeline._make_global_inst_main`, from
`ann.hardware(name, initializer)`, and registers it with `pypeline._register_main` under
`pypeline._global_inst_main_name`: `<name>_INST` or `<name>_FIFO`, module-prefixed outside
the top file, as the compiler names it. Its origin is `"global instance <name>"` or
`"global FIFO <name>"`. Native sim runs one clock, so a FIFO's MAIN is always the
single-clock one. The MAIN is an ordinary `@hw_func`, so the wire rewriter, claim tracking
and reader re-queueing apply to it unchanged, and its root frame gives it its own state:
two instances of one stateful function keep separate registers. The library FIFO's class
`@sim_model` (`_FifoFwftModel`) works on a deep copy of its committed state, so the
convergence loop may call it repeatedly in a cycle. An instance's MAIN takes no added
latency, so when a `pipeline_latency` function is reachable from it (a `make_ram`
instance), `PREPARE_PIPELINE_LATENCY_SIM` builds no alignment model for it: its body runs
natively, as its hardware adds no registers around the function
([`PY_TO_LOGIC_DESIGN.md`](PY_TO_LOGIC_DESIGN.md#pipelines-func_no_added_latency)).

**Duplicate-name refusal.** Then `pypeline._duplicate_main_names` runs over every MAIN,
instance and FIFO MAINs included: two with one name, ignoring case, stop the run with
`ERROR:` and both names' origins, as they would share a root frame.

**Root frames.** `_call_main` pushes an instance frame
`(pypeline._SIM_MAIN_FRAME_PREFIX + <MAIN name>, None)` around every MAIN, on both its plain
and its pipelined-region path. Every state below it is that MAIN's own: registers,
`@sim_model` state, AUTO_PIPELINE delay lines, AUTO_FSM state and fixed-pipeline graph
state. Without it, two MAINs made by one factory share every qualname and call-site line,
so even each MAIN's own frame (its qualname at `sim_call`'s line) is the same for both, and
they would share all of it (see [Instance Path Stack](#instance-path-stack)). The
fixed-pipeline dispatch reads
the root frame to pick the running MAIN's graph
([`PY_TO_LOGIC_DESIGN.md`](PY_TO_LOGIC_DESIGN.md#fixed-user-pipelines)).

### Per Clock Cycle

(Once per run, before cycle 0: the `@initial(sim)` hooks; once after the last cycle,
however the run ended: the `@final(sim)` hooks. See
[Start/end-of-run hooks](#initial--final--startend-of-run-hooks).)

```
1. _sim_reg_begin_buffer()           ← register writes go to buffer, not _sim_reg_state
2. _sim_converging = True
   delta-cycle convergence queue runs (see below)
3. _sim_converging = False
   all MAINs run once more — the **final pass**:
     @sim_output functions fire; print/side-effects execute with converged wire values
     with --wave: MAIN returns go to the waveform recorder, then end_cycle() writes the cycle
     if a finish was requested, raise SimFinish and skip step 4
4. _sim_reg_flush_buffer()           ← simulated clock edge: all flip-flops update
```

Step 3 is the waveform's sample point: `_sim_wire_state` then holds the cycle's converged
wires, which register commits do not change (see
[Waveforms](SIM_DESIGN.md#6-waveforms)).

### Delta-Cycle Convergence Queue

Each convergence iteration uses a queue (not round-robin) to avoid re-executing MAINs whose
inputs haven't changed, mirroring VHDL delta-cycle / Verilog event-driven simulation:

```
queue = all MAINs                    ← start of each cycle
wire_readers = {}                    ← built lazily; persists across cycles

while queue not empty:
    main = dequeue()
    snapshot wire state
    set _sim_current_main = main
    sim_call(main)                   ← _sim_wire_read records main as reader of each wire it reads
    _sim_current_main = None

    for each wire whose value changed:
        for each MAIN that has read that wire (from wire_readers):
            if not already queued: enqueue it
```

After the first clock cycle, the dependency graph is fully built and only affected MAINs are
re-queued. Safety limit: 10 000 total MAIN executions per cycle; error lists wires still changing.

### Register Commit Timing

Registers must not commit until all MAINs have converged — matching hardware flip-flops that
all latch simultaneously at the clock edge.

1. **Buffered writes:** `_sim_reg_write` checks `_sim_reg_write_buffer`. When active, writes
   accumulate in the buffer; each MAIN re-run overwrites its own buffer entries with the
   final converged value.
2. **Simultaneous flush:** `_sim_reg_flush_buffer()` copies all buffered entries to
   `_sim_reg_state` in one operation after the final pass.
3. **Synchronous resets:** `_sim_apply_resets()` runs right after the flush: the resets
   of the same clock edge ([guide](pypeline_guide.md#resets)). `pypeline_sim._sim_reset_table`
   fills `_sim_root_resets` (root frame → reset wire, `reset_registers` policy) by the
   rules elaboration uses (`pypeline._resolve_main_reset`, and
   `_global_inst_main_reset` for global instances' MAINs, bare, so on the run's one
   clock). For each root whose reset wire converged to 1, the entries below it that reset
   are deleted, so the next read returns the register's initializer: a `Reg[T, RESET]`
   always, a plain register and the simulator's own state (AUTO_PIPELINE delay lines,
   AUTO_FSM state, sim models) only under `"all"`, and a `"no_reset"` entry never. `_sim_reg_modes` holds the modes that are not the policy's:
   `_build_reg_sim_func` passes `"reset"`/`"no_reset"` for marked registers to
   `_sim_reg_write`, and `_call_sim_model` passes `"no_reset"` for the model of a raw
   `vhdl()` function without `reset=` (its cell's second item, from
   `_raw_vhdl_keeps_state`). A model with an `on_reset()` method (the RAM models) has it
   called instead of being deleted. The stage registers of a pipeline
   (`SIM_STAGE_KEY_PREFIX`) are emptied instead of deleted: they restart from
   `sim_zero`, their type's null, whereas at power-on they hold zero bits. A pipelined
   region's delayed global writes are replaced, under `"all"`, by a write-set of typed
   zeros for every (wire, lens path) they write (`sim_zero_write_set`), because
   hardware's stage registers hold null after the edge. For an AUTO_PIPELINE call site, every entry of its committed write line is
   replaced. For a pipelined pure MAIN, its queue gets N-1 zero sets and this cycle's
   collector becomes the Nth, which step 4 of the
   [pipelined-MAIN sequence](#mechanism-b--naturally-pipelined-pure-mains-write-side-delay) pushes. So the next N cycles
   publish zeros, and the reset cycle's own writes never appear. A `Reg[T, RESET]`
   written in a run whose MAIN has no reset raises.
4. **The reset pulse:** `pypeline_sim._drive_reset_pulse` sets every reset `Input` to 1
   before cycle 0 and to 0 before cycle 1, unless Python code wrote it in cycle 0
   (`_sim_wire_write` marks `_sim_reset_inputs`). After cycle 0,
   `_check_global_inst_resets` holds a `"all"` MAIN reading a global instance's or FIFO's
   wire to that instance's reset. `sim_call` has no roots, so every reset is inactive.

### `@sim_output` — Controlled Side Effects

Functions decorated with `@sim_output` are called normally in the final pass but are no-ops
(returning `SimVal(0)`) during convergence iterations. This prevents `print`, file writes,
and matplotlib updates from firing multiple times with intermediate wire values.

```python
@sim_output
def capture_pixel(sig, px):
    plt.update(...)   # fires once per cycle in final pass only
```

The `_is_sim_output = True` attribute set by `@sim_output` is checked by
`FuncElaborator._elab_stmt` in the hardware elaborator to silently skip such calls in
hardware function bodies, and `@sim_output`/`@sim_input` functions are also excluded from
`PARSE_FILE`'s unconditional top-level "elaborate every annotated function" sweep (so a
`@sim_input` function with a `-> T` return annotation — the return-value form's natural
signature — is never independently elaborated as an orphan function either). See
`PY_TO_LOGIC_DESIGN.md` for the elaborator side.

**Direct global-wire access.** `sim_output(fn)` routes `fn` through `_sim_type_wrap` (the
same machinery `@hw_func`/`@MAIN` use), so a `@sim_output` function's body may reference a
module-level `Wire[T]`/`Input[T]`/`Output[T]` directly by bare name (or `module.attr` for a
cross-module wire), not only receive values as passed-in arguments:

```python
out0: Wire[uint32_t]

@sim_output
def check_direct_read():
    print(int(out0))   # bare-name read, not passed in as an argument
```

This works from anywhere in the design — a top-level `@MAIN` body or a nested non-MAIN
helper — not just one fixed call site.

`_build_reg_sim_func`'s bailout check (whether to run `fn` unmodified vs. a rewritten body)
is keyed on whether *this function's own body* actually references a wire
(`_GlobalWireRewriter.modified`), not merely whether the defining *module* declares any
wire — so an ordinary `@sim_output` usage that never references a wire directly always runs
the unmodified body, unaffected by this capability.

**Caveat:** a `@sim_output` function that *does* reference a wire directly, and *also* uses
`global x; x = ...` to mutate an unrelated plain Python module-level variable, only sees
that mutation on its own subsequent calls — its rewritten body runs `exec`'d against a
detached snapshot of the module's globals dict, not the live module `__dict__`, so other
code reading the true module attribute externally (e.g. an `atexit`-registered cleanup
function) won't observe the change. Functions that don't reference a wire directly (the
common case) are unaffected — they always run unmodified, sharing the real live globals.

**`Reg` state.** `_sim_type_wrap` builds the body through `_build_reg_sim_func`, as for
any hardware function, so a `@sim_output` body may declare `Reg[T]` registers
(`console.print_byte` in `include/pypeline/cpu/console.py` keeps its line buffer in them).
The wrapper's `_sim_converging` check returns before it calls the `_sim_type_wrap`
wrapper, so the body, with its register reads and writes, runs only in the final pass.
The registers are keyed by the call's instance path like any others: the call's own frame,
at the user's call site ([Instance Path Stack](#instance-path-stack)), below the frames of
the `@hw_func` instances, loop iterations and MAIN root that make the call. Their writes go
to the cycle's `_sim_reg_write_buffer` and commit at the edge
([Register Commit Timing](#register-commit-timing)). The buffer alone keeps the state to
one update per cycle, since every run of the body in a cycle reads the committed value;
the convergence check is what keeps the body's other side effects (prints, Python state)
to one per cycle. A call skipped in a cycle writes nothing, so its registers hold.
`_sim_apply_resets` resets them under the MAIN of their root frame, so they follow the
policy of the MAIN that makes the call. A simulation-only MAIN is its own root
([Simulation-only `@MAIN`s](#simulation-only-mains)). The elaborator deletes the call
([`PY_TO_LOGIC_DESIGN.md`](PY_TO_LOGIC_DESIGN.md#sim_output--sim_input-calls--elaborator-skip)),
so these registers exist only in native simulation.

### `@sim_input` — Driving Simulation Inputs

`@sim_input` is the temporal/directional mirror of `@sim_output`: instead of firing once at
the *end* of a cycle (after convergence) to observe values, it fires once near the *start*
of a cycle, so its driven `Input[T]` value is available and stable throughout that cycle's
convergence rather than only after it.

Two call forms, usable interchangeably or together:

```python
in0: Input[uint32_t]

@sim_input
def in_global():
    in0 = python_stuff()          # direct-write form: body writes the wire itself

@sim_input
def in_return() -> uint32_t:
    return python_stuff()          # return-value form: caller assigns the return value

in1: Input[uint32_t]

@MAIN
def tb_inputs():
    in_global()
    in1 = in_return()
```

Like `@sim_output`, both forms may be called from anywhere in the design — not restricted
to one fixed location — though a dedicated testbench `@MAIN` (as above) is the typical
usage.

**Once-per-cycle caching.** The real body runs at most once per simulated clock cycle: the
first call anywhere (during delta-cycle convergence or the final pass) computes for real and
caches the result (keyed by function identity); every later call the same cycle is a pure
cache hit. This is required, not just an optimization — without it, a non-idempotent driving
value (a counter, a queue pop) would appear to change on every re-invocation (a `@MAIN` is
called at least twice per cycle: during convergence and again, unconditionally, in the final
pass), which both gives the wrong per-cycle value and can destabilize delta-cycle
convergence (or trip its 10,000-execution safety limit).

The cache (`pypeline._sim_input_cache`) is reset once per cycle: at the top of
`pypeline_sim.py`'s `_run_clock_cycle` for Layer 2, and on the outermost (non-reentrant)
`sim_call()` invocation for Layer 1, where each top-level call represents one clock cycle.
`sim_reset()` also clears it.

**`Reg` state** works as in [`@sim_output`](#sim_output--controlled-side-effects), with
the same call-site frame and buffered writes, but the body runs at the cycle's first call,
often in a convergence pass, and the cache answers the rest. So the registers that advance
are those of the call site that ran the body. With one call site (normally a
simulation-only MAIN) they behave as a hardware call's registers do.

**Known limitation:** the cache key is the function identity only (no args/kwargs or
call-site awareness) — a `@sim_input` function called with different arguments within the
same cycle returns the first call's cached result regardless of the later call's own
arguments, and a stateful one called from several sites advances each site's registers
only in the cycles that site's call comes first
([#355](issues_inventory.md#issue-355)).

### Simulation-only `@MAIN`s

A `@MAIN` over `@sim_output` or `@sim_input` is a process of the simulation with no hardware:
a testbench's stimulus or checker. `_register_main` sees the function's `_is_sim_output` /
`_is_sim_input` tag (`_sim_only_kind`), registers that wrapper itself instead of calling
`_sim_type_wrap` again (a second wrap rebuilds the body from `pypeline.py`'s globals, the
bug `_sim_type_wrap`'s docstring describes), and records the tag as `_MainInfo.sim_only`
(`"@sim_output"`, `"@sim_input"`, or None for hardware). `_check_sim_only_main` refuses what
a process with no ports cannot have: a parameter, a return annotation, a clock, `reset=` or
`reset_registers=`. The decorators refuse the reverse stacking (`@sim_output` over a
registered `@MAIN`) and a function of both kinds (`_check_sim_only_stack`).

Native simulation runs it like any other MAIN: one root instance frame named after it,
a call when the cycle's convergence loop starts (every MAIN starts queued), again whenever
a wire it read changes, and one in the final pass, in `_main_registry` order. The tag
decides what the call does:

- a `@sim_output` MAIN returns at once while `_sim_converging` and runs its body in the final
  pass;
- a `@sim_input` MAIN runs its body at its first call of the cycle, in the convergence
  loop, and answers every later call from `_sim_input_cache`. Its body therefore runs before
  the cycle's wires have converged, and a check belongs in a `@sim_output` MAIN (a
  testbench with both writes its stimulus in one and its checks in the other).

Either kind may call `sim_finish()` anywhere in its body: the body runs to its end, and
so do the cycle's other MAINs
([`sim_assert` / `sim_finish`](#sim_assert--sim_finish--simulation-control-builtins)).
`_sim_converging` would silence `sim_print`, `sim_assert`, `sim_finish()` and
`@sim_output` calls in a `@sim_input` body, which runs from a convergence pass, so the
`sim_input` wrapper clears the flag (`_sim_set_converging(False)`) while the body runs:
the body runs once per cycle, so nothing in it needs the gating
(`inst/sim_input_sim_statements_test.py`). The HDL build omits both kinds of MAIN, so
only native simulation runs them.

The final pass still runs the MAINs in `_main_registry` order, so a `@sim_output` MAIN
that reads a count another one updates in the same final pass (`sim_only_main_test.py`'s
finisher reads the checker's) is registered after it.

Its reset comes from `pypeline_sim._sim_reset_table` as a bare hardware MAIN's does:
`_resolve_main_reset` with no `MAIN(reset=)` and the `"requested"` policy, since
`_check_sim_only_main` allows neither, on the run's one clock (the clock the hardware
MAINs name). So the `Reg[T, RESET]` registers below its root frame reset with that clock's
primary reset, and its plain ones never do. Without such a reset, `_sim_note_reset_mode`
raises for a `Reg[T, RESET]` there. For a simulation-only MAIN (found in `_main_registry`
by its root frame's name) the message asks for that clock's `make_clock(..., reset=)`, not
the `MAIN(reset=)` it cannot take.

What a simulation-only MAIN is left out of:

- `HARDWARE_MAINS()`, `_main_registry` without the sim-only MAINs, is what
  `PY_TO_LOGIC` reads (see
  [`PY_TO_LOGIC_DESIGN.md`](PY_TO_LOGIC_DESIGN.md#sim_output--sim_input-calls--elaborator-skip)):
  elaboration, clock inference, the registered-MAIN step and resets never see it, so its
  body may hold any Python and no entity exists for it;
- `_main_needs_build`: replaying another top's built hardware needs no latency for it;
- `run_sim`'s pipeline-latency candidates (`PREPARE_PIPELINE_LATENCY_SIM` elaborates its
  candidates as live roots).

`_refuse_multi_clock` and the run's clock goal (`_run_goal_text`) see it too. A sim-only
MAIN never names a clock in `_MainInfo.clock`. The refusal check also counts inferred
clocks of bare clock readers.

### `sim_print` — printf-style Console + Hardware Output

`sim_print(...)` looks like `@sim_output` (same once-per-cycle/final-pass firing) but is
**dual-mode**, not sim-only: it also elaborates to a real VHDL `write(output, ...)`
statement in hardware, reusing PipelineC's C-frontend printf backend
(`LOGIC.py`/`VHDL.py`) unmodified. Where `@sim_output`-decorated calls are invisible to
the hardware compiler (skipped entirely by the elaborator), `sim_print(...)` calls produce a
real submodule instance — see `PY_TO_LOGIC_DESIGN.md`'s "`sim_print` — printf-style Console
Output" section for the elaboration side.

```python
n: Reg[uint8_t]
sim_print(f"n={n} hex={hex(n)}")   # prints once per cycle, final pass only, AND
                                    # elaborates to hardware console output
```

Simulation-side, `sim_print` is intentionally trivial — a plain `print(s)` gated by
`_sim_converging`, since Python already evaluates the f-string into a final string *before*
`sim_print` is ever called:

```python
def sim_print(s):
    if _sim_converging:
        return SimVal(0)
    print(s)
    return SimVal(0)

sim_print._is_sim_print = True   # distinct from _is_sim_output -- see PY_TO_LOGIC_DESIGN.md
```

Correctness under both simulation layers follows directly from the existing
`_sim_converging` semantics documented above for `@sim_output`: always fires under plain
`sim_call()` (`_sim_converging` stays `False` there), fires only in the final pass under
`pypeline_sim.py`.

The printed text equals the VHDL simulation's because elaboration
(`PY_TO_LOGIC._build_sim_fmt_string`) accepts only interpolations whose Python rendering is
the generated VHDL's:
- a bare integer prints `str(int)`, which VHDL prints with `integer'image`, or with
  `to_dec_string` for a type wider than VHDL's 32-bit `integer`;
- Pypeline's `hex()` prints the value's bits, sign-extended to whole digits, as `to_hstring`
  does;
- `chr()` prints one character. A `char_t[N]` array (`CharArray`) prints
  characters up to the first NUL, or all `N` when there is no NUL.

Format specs (`{n:x}`) and a bare `char_t` are elaboration errors.

### `sim_print(..., debug=True)` — tagged prints for `pypeline_sim_debug.py`

`sim_print`'s optional `debug` keyword (default `False`) is not a distinct dual-mode builtin
mechanism of its own — when `debug=True`, it prefixes the message with a
`[SIM DEBUG PRINT: <abs path>:<N>]` tag (using the caller's frame, `sys._getframe(1)`) before
falling through to the same `print(s)`. The path is made absolute (`os.path.abspath`, not just a
basename) so the tag reads as clickable `path:line` text in terminals/editors that recognize
that shape:

`debug` is keyword-only. Elaboration already rejects a second positional argument, and
before that rule existed native sim bound C-printf-style `sim_print("n", n)` to `debug=n`:

```python
def sim_print(s, *, debug=False):
    if _sim_converging:
        return SimVal(0)
    if debug:
        frame = sys._getframe(1)
        tag = f"[SIM DEBUG PRINT: {os.path.abspath(frame.f_code.co_filename)}:{frame.f_lineno}]"
        s = f"{tag}: {s}"
    print(s)
    return SimVal(0)

sim_print._is_sim_print = True
```

It inherits `sim_print`'s own `_sim_converging` gating and hex/format behavior for free. The
elaboration side (`PY_TO_LOGIC_DESIGN.md`'s "`sim_print(..., debug=True)`" section) builds the
*same* tag text from `stmt.lineno`/`self.src_file` at elaboration time, rather than from a
runtime frame — both sides read line/file off the same source, so the tag is guaranteed
byte-identical between native and VHDL sim. That byte-identical tagging (plus `sim_print`'s
pre-existing format-string-sharing between native and VHDL rendering) is what lets
`pypeline_sim_debug.py` (`src/pypeline_sim_debug.py`) diff `debug=True` lines between the two
sims as plain strings, with no per-value normalization needed. See `docs/pypeline_guide.md`'s
`sim_print(..., debug=True)` section for usage.

### `sim_wave` — signals in the simulation's waveform

`sim_wave(name, value)` (or `sim_wave(value)`) shows a value as a signal of the waveform
`pypelinec --sim --wave FILE` records ([guide](pypeline_guide.md#waveforms)). Like
`sim_print`, it is a plain function in `pypeline.py`, gated by `_sim_converging`, so it
records once per cycle in the final pass. Unlike `sim_print`, hardware never sees it:
`sim_wave._is_sim_output = True`, so `FuncElaborator._elab_stmt` deletes the call, arguments
included, and `_check_sim_only_call_sites` allows it only as a statement. Under
`_const_folding` it raises `SimOnlyCallInElab`, as an `@sim_output` wrapper does.

- **The recorder.** It records into `_sim_wave_recorder`, which
  `SIM.START_NATIVE_WAVES` installs through `SET_SIM_WAVE_RECORDER` for a `run_sim` with a
  `wave` file, and `SIM.STOP_NATIVE_WAVES` removes. `pypeline` only calls its `tap(name,
  value, main)` method and never imports `SIM`; with no recorder (`sim_call` loops, runs
  without `--wave`) `sim_wave` returns at once. `sim_wave_enabled()` answers whether a call
  would record now, so a library (the stream perf probes) skips building names nothing
  records. Naming, layout and timing are the recorder's:
  [SIM_DESIGN.md](SIM_DESIGN.md#6-waveforms).
- **Names from source.** With one argument the name is the argument's source text with its
  whitespace removed (`sim_wave(o.axis_in_if.ready)` is `o.axis_in_if.ready`, the scopes
  `o/axis_in_if/ready`). `_sim_wave_source_name` takes the caller frame's file and line
  (the original source's, as for `sim_print(debug=True)`) and finds the one-argument
  `sim_wave` call spanning that line among those `_sim_wave_one_arg_calls` parsed from the
  file (`ast.get_source_segment`), cached per file in `_sim_wave_calls`. No call there, or
  more than one, is a `ValueError` asking for a name.
- **Pipelined regions.** A tap's cycle must be the hardware's, so, like
  `sim_print(debug=True)`, `sim_wave` calls `_sim_check_debug_probe_not_in_pipeline(frame,
  what)`, which raises inside a pipelined pure MAIN or an AUTO_PIPELINE core: native sim
  evaluates those at stage 0.
- **`hs_wave(prefix, ...)`.** Uses the same `_is_sim_output = True` marker,
  `_sim_converging` gate, and pipeline check as `sim_wave`; extracts `(valid, ready)` via
  `_hs_extract_valid_ready` from a whole wire, paired interface halves, a split stream and
  ready bit, or a raw bit pair (supporting shorter `hs_wave(prefix, o, X_if)` via
  `_TypedAnnAssignRewriter.visit_Call`) and calls
  `_sim_wave_recorder.tap(prefix + "_valid"/"_ready", ...)`.

### `sim_assert` / `sim_finish` — simulation control builtins

Two more dual-mode builtins alongside `sim_print`, same `_sim_converging`-gated shape and same
"real Python function stamped with a marker attribute" pattern — see `PY_TO_LOGIC_DESIGN.md`'s
"`sim_assert` / `sim_finish` — simulation control builtins" section for the elaboration/VHDL
side.

```python
def sim_assert(cond, msg=None):
    if _sim_converging:
        return SimVal(0)
    assert cond, (msg if msg is not None else "sim_assert failed")
    return SimVal(0)

sim_assert._is_sim_assert = True


class SimFinish(Exception):
    """Ends a native simulation: raised once the cycle (or outermost sim_call())
    in which sim_finish() was called has run to its end, or at the call outside
    a cycle."""


def sim_finish():
    global _sim_finish_requested
    if not _sim_converging:
        if _sim_finish_requested is None:
            raise SimFinish()
        _sim_finish_requested = True
    return SimVal(0)

sim_finish._is_sim_finish = True
```

A failing `sim_assert` raises `AssertionError` immediately, with its optional
message. In the final pass, `sim_finish()` records the request in
`_sim_finish_requested` and returns `SimVal(0)`. Convergence calls leave it unset, apart
from a `@sim_input` body's, which runs with the gating cleared
([Simulation-only `@MAIN`s](#simulation-only-mains)). The request is shared across the
cycle's MAINs and nested calls.

After the final pass and waveform sample, `_run_clock_cycle` raises
`SimFinish` before flushing registers, applying resets or queuing delayed
writes. `run_sim` catches it and prints the early-stop message and timing
summary. An outermost `sim_call()` likewise raises after its call tree returns
and drops the buffered writes. `SimFinish` is a dedicated exception, not `sys.exit`, so
`run_sim` tells a requested stop from a crash and `sim_call()` tests can catch it
(`inst/sim_assert_finish_test.py`). Other exceptions propagate immediately, including
a failing assertion after a finish request. Outside a cycle, `_sim_finish_requested` is
None and `sim_finish()` raises at the call, which lets `_call_hook` report it as a hook
error.

### `@initial` / `@final` — start/end-of-run hooks

`pypeline.initial` / `pypeline.final` (user-facing reference: `pypeline_guide.md`) are
plain decorators, not `_sim_type_wrap`ped: the function is returned unchanged, marked
`_is_pypeline_hook = True`, and appended as `(fn, when)` to
`pypeline._hook_registry`. That registry is cleared together with `_main_registry` on
every design (re)import (`pypeline_sim.import_design`, `PY_TO_LOGIC.PARSE_FILE`), so it
always holds exactly the current import's hooks. Decoration rejects a hook with required
parameters, `syn=True`, and a disabled simulation hook.

`pypeline.RUN_INITIAL_HOOKS()` and `RUN_FINAL_HOOKS(pending_exc=None)` dispatch each
phase from the live registry. Both turn a `SimFinish` escaping a hook into a
`RuntimeError`. `RUN_FINAL_HOOKS` runs every hook even if one raises; with `pending_exc`
(the error that ended the run) it only prints hook errors, so the original error is what
propagates, and otherwise re-raises the first hook error after the rest have run.

Where the sim hooks run:

- **Native** — inside `run_sim`, after `sim_reset()` and the wire initialisation (and
  after the "no `@MAIN` functions" early return), just before the cycle loop. The loop
  through the timing summary sits in a `try`/`finally`; the `finally` first clears
  `_sim_converging` (an error raised mid-convergence would otherwise leave `sim_print`
  silenced inside the hooks) and drops any half-cycle `_sim_reg_write_buffer`, then runs
  `RUN_FINAL_HOOKS(pending_exc=...)`. So finals follow `sim_finish()`, the end of
  `--run N`, an exception, and the `--run all` cap alike. `run_sim` owns this for every
  native path: the `pypeline_sim.py` CLI, `pypelinec --sim --comb`, and the pipelined
  native sim after a build.
- **External simulators** — `SIM.DO_OPTIONAL_SIM` wraps the non-native branches (cocotb,
  Verilator, CXXRTL, ModelSim, EDAPlay) the same way, around the tool run in the
  `pypelinec` process, catching the `SystemExit` of a failed cocotb run too. It uses the
  registry of the driver's latest parse; the native branch is left to `run_sim`, so hooks
  never run twice.

Layer 1 `sim_call` never runs hooks: each top-level call is one cycle, with no run start or
end to attach them to. Hardware values come from the design's import instead, which
runs no hooks ([Code that runs during design import](pypeline_guide.md#code-that-runs-during-design-import)).

### Invocation via `pipelinec --sim --run N`

`pypeline_sim.py`'s multi-MAIN runner is also reachable through the main compiler driver:
`python3 src/pipelinec my_design.py --sim --run 1000` selects it by default for a `.py`
design and runs it in-process, with no build for `--comb` and after the full build
otherwise. Simulator selection, when the run happens, and what the build hands
`run_sim` are documented in [`SIM_DESIGN.md`](SIM_DESIGN.md#3-when-simulation-runs).
Explicitly requesting `--cocotb --ghdl` (or any other backend) on a `.py` design still goes
through the full elaboration → VHDL → HDL simulator path; the two simulation systems remain
independent.

### Pipelined native sim (non-`--comb` `pipelinec --sim`)

Without `@pipeline_latency`, plain native sim runs the design's combinational Python at zero
pipeline latency (only explicit `Reg[T]`/FIFO state advances). Fixed user pipelines use the
selective alignment path described under [Fixed User Pipelines](#fixed-user-pipelines).
A non-`--comb` `pipelinec --sim` run does the **full
build first** — path-delay measurement, the throughput sweep, and the AUTO_PIPELINE
pin-and-confirm loop ([`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md#5-latency-pin-and-confirm-loop-pypeline-designs-only)) — and then launches native sim with the discovered
per-instance pipeline latencies **emulated by delay lines wrapped around the unchanged
combinational Python**. Because the sliced/auto-pipelined logic is purely combinational, delaying
its outputs by N cycles is an exact model of the N register stages the sweep inserted — so the
native run stays cycle-accurate against the generated VHDL. This is verified end-to-end by
`src/pypeline_sim_debug.py` (which no longer needs `--comb`); the wireguard-fpga
encrypt/decrypt/shared syn testbenches all `MATCH` their pipelined GHDL builds cycle-for-cycle.

This section documents **how it is implemented**. Everything below lives in `src/pypeline.py`,
`src/pypeline_sim.py`, `src/SIM.py`, `src/AUTO_PIPELINE.py`, `src/AUTO_MULTI_CYCLE.py`, and `src/pipelinec`.

#### End-to-end control flow

1. `src/pipelinec`: the native-sim short-circuit (`SIM.NATIVE_SIM_SKIPS_BUILD`, which normally
   runs the sim and exits before any elaboration) is gated on `args.comb or args.no_synth`. A
   non-`--comb` `--sim` run therefore *falls through* to the full build path, exactly like a
   cocotb build would.
2. The build runs to completion, ending at `SYN.WRITE_FINAL_FILES` with the converged
   `multimain_timing_params`.
3. `SIM.DO_OPTIONAL_SIM(args.sim, parser_state, args, multimain_timing_params, ...)` dispatches
   to the `pypeline_sim` branch, which builds two latency maps and hands them to `run_sim`:
   - `main_latencies = SIM.GET_MAIN_FUNC_LATENCIES(parser_state, multimain_timing_params)` —
     `{main hw name → GET_TOTAL_LATENCY}` for every `@MAIN`.
   - `auto_pipeline_latencies, _ = AUTO_PIPELINE.HARVEST_AUTO_PIPELINE_LATENCIES(parser_state, tpl)` —
     `{AUTO_PIPELINE canonical_key → stage count}`. Harvested here (not read from
     `pypeline._auto_pipeline_latency_cache`) so it is populated even for designs whose Python
     never read `.latency`, where the pin-and-confirm loop never ran. Divergences are already a
     fatal driver error for any non-`--comb` `.py` build, so they are ignored here.
   - `auto_multi_cycle_latencies = AUTO_MULTI_CYCLE.HARVEST_AUTO_MULTI_CYCLE_NCYCLES(parser_state, multimain_timing_params)` —
     `{AUTO_MULTI_CYCLE canonical_key → multi-cycle count constrained}`, so an `AUTO_MULTI_CYCLE`'s `.latency`
     (e.g. `make_stream_auto_multi_cycle`'s handshake) counts the same cycles as the VHDL.
4. `run_sim(source_file, args.run, main_latencies=…, auto_pipeline_latencies=…)` installs the
   AUTO_PIPELINE cache, re-imports the design fresh in sim mode, wires up the two emulation
   mechanisms, and runs the ordinary multi-MAIN cycle loop.

#### Cache install + module eviction (`run_sim`, `pypeline_sim.py`)

Before importing the design, `run_sim`:
- calls `pypeline.SET_AUTO_PIPELINE_LATENCY_CACHE(auto_pipeline_latencies)` — so every
  `AUTO_PIPELINE(func)` object *constructed during the import* captures its real `._latency` (set
  in `__init__` from the cache). This is what makes `.latency`-derived structure — most
  importantly `make_stream_auto_pipeline`'s FIFO depth (`latency + 4`) and in-flight limit (`latency + 5`) — elaborate to the
  *same* shape the VHDL build's pin-and-confirm final pass produced. Get this wrong and the
  native FIFO would be a different depth than the hardware and diverge immediately.
- calls `_evict_design_modules()`, which deletes from `sys.modules` every module imported since
  `PY_TO_LOGIC._modules_before_first_parse` (the snapshot taken at the first `PARSE_FILE`). The
  build already imported the design's submodules **in non-sim mode** (with `_sim_active` False
  and an empty/older cache); without eviction, `import_design`'s re-import would silently reuse
  those stale modules and the `@hw_func` decorators would never rebuild their sim bodies. The
  helper is a self-guarding no-op in every other context (pure native runs never import
  `PY_TO_LOGIC`; the comb short-circuit runs before any parse, leaving the snapshot `None`).

#### Mechanism A — AUTO_PIPELINE call sites (`AUTO_PIPELINE._sim_delay_line`, `pypeline.py`)

`self._latency` is nonzero after a build installs a harvested stage count, and in *any*
context for a fixed `AUTO_PIPELINE(func, latency=N)`, plain `pypeline_sim.py` runs included
(the fixed latency is a functional contract, and every build places exactly N registers).
When `_sim_active and self._latency > 0`, `AUTO_PIPELINE.__call__` stops being an identity
passthrough and routes through a per-call-site output **delay line** modelling
`out(t) = func(in(t − N))`, N = `self._latency`:

```
inst_path = _sim_current_inst_path()
committed  = _sim_reg_read(inst_path, _SIM_AP_DELAY_KEY, None)
if not committed:                           # empty pipeline: None at power-on, [] after a reset
    stage_zero = sim_zero_bits if committed is None else sim_zero
    committed = [stage_zero(hw_return_type(self.func)) for _ in range(N)]
now = self.func(*args, **kwargs)            # the ordinary comb result, this cycle's inputs
_sim_reg_write(inst_path, _SIM_AP_DELAY_KEY, committed[1:] + [deepcopy(now)])
return deepcopy(committed[0])               # value pushed N cycles ago
```

Key implementation points:
- **Instance identity.** `__call__` pushes `("AUTO_PIPELINE:" + self._sim_key(), call_loc)`
  onto `_sim_inst_stack`, the same stack `Reg[T]` and `@sim_model` use. Each call site
  therefore gets its own delay line, keyed by `_sim_current_inst_path()`. Two
  *different* AUTO_PIPELINE objects called from the same source line must still get
  separate delay lines (for example a loop over factory-produced pipelines whose inner
  funcs share a `__qualname__`). `_sim_key()` covers that case two ways:
  - When the compiler is loaded, or a harvested cache is installed, it is the
    `canonical_key`.
  - In plain native sim of a fixed latency, where importing the compiler is
    forbidden, it is `module.qualname#serial`, with a per-construction serial.
- **Convergence safety.** The read (`_sim_reg_read`) always returns the state committed at the
  last clock edge, never the write buffer; the write (`_sim_reg_write`) goes into the buffer
  while the per-cycle buffer is open. So during a cycle's delta-convergence the output
  (`committed[0]`) is input-independent — it cannot cause churn — and re-evaluations only rewrite
  the buffered shift, last-write-wins. `_sim_reg_flush_buffer` commits the **final pass's** shift
  as the clock edge. This is the identical discipline `_call_sim_model` uses for class models.
- **Warm-up.** The first N outputs, and the global writes published with them, are zero bits of
  their type (`sim_zero_bits`), matching hardware's empty pipeline: its stage registers have no
  initial value. After a reset they are typed zeros (`sim_zero`), the null the registers reset to.
- **Aliasing.** Both the pushed `now` and the returned `committed[0]` are `deepcopy`d: `func` may
  return an object aliasing its input, and `committed[0]` is handed to every re-evaluation in the
  cycle, so caller mutation must not corrupt the committed line.
- **Global wires in the body.** In hardware a pipelined function treats the globals in its own
  body like arguments and return values. Reads are sampled with the arguments; writes are
  published with the return value (see the guide's
  [Global wires in pipelined code](pypeline_guide.md#global-wires-in-pipelined-code)). So
  `_sim_delay_line` evaluates `func` inside a **region context**
  (`_sim_run_in_region`; see "Region contexts" below):
  - Reads see this cycle's values, which are the entry sample.
  - `_sim_wire_write`/`_sim_wire_lens_write`/`_sim_wire_reset_claims` divert into the
    region's collector.
  - The collector is pushed onto a second committed line, `_SIM_AP_WRITES_KEY`, next to
    the return line.
  - `_sim_apply_ap_delayed_writes` replays that line's oldest set at each cycle start:
    in `pypeline_sim._run_clock_cycle`, and for Layer 1 at the outermost `sim_call`. The
    writes therefore appear with the N-cycles-old return value. Call sites holding such
    a line are listed in `_sim_ap_write_sites`.
- The surrounding elastic handshake of `make_stream_auto_pipeline` (its `ready`/in-flight `Reg[T]` and
  output FIFO) is **not** emulated here — those are ordinary stateful sim constructs that native
  sim already models exactly. Only the feed-forward AUTO_PIPELINE core inside gets the delay line.

#### Mechanism B — naturally-pipelined pure MAINs (write-side delay)

A **pure** `@MAIN` (no `Reg[T]`/`Feedback[T]` — checked via the `wrapper._pypeline_has_state`
flag set in `_sim_type_wrap`) that the sweep sliced to latency N > 0 gets *write-side* delay
emulation. `run_sim` maps each final MAIN name back to its registry function by the
MAIN's own name, `fn._pypeline_main.name` (`_mains_by_name`): the build and the
re-imported design name each MAIN the same way, whether it is a `@MAIN` def or made in
code. It fills:

```
pypeline._sim_pipelined_main_info[fn] = {"latency": N, "queue": deque(), "collector": []}
```

(An empty dict = feature off, one truthiness test on the wire-write hot paths. Stateful MAINs
are skipped — see Limitations.) The delay is applied to the MAIN's **global-wire writes**:

- While a pipelined MAIN executes (`_sim_current_main` is it), `_sim_wire_write` /
  `_sim_wire_lens_write` append `(wire_name, lens_path, value)` to that MAIN's `collector`
  instead of touching `_sim_wire_state`. The lens path is preserved so partial/field writes
  replay leaf-wise later without clobbering another writer's leaves of the same wire.
- `_sim_wire_reset_claims` (the per-invocation zeroing that models hardware's implicit
  mux-to-zero for every leaf a function drives) **also** diverts into the collector as
  zero-valued entries. This is essential: it must **not** touch `_sim_wire_state`, or it would
  wipe the N-cycles-old values `_sim_apply_delayed_writes` placed there this cycle.
- Claim *recording* (`_sim_wire_claims`) stays live even when diverted, because the diverted
  reset path reads it to know which leaves to zero.

The per-cycle sequence in `_run_clock_cycle` (`pypeline_sim.py`):

1. **Apply** — for each pipelined MAIN whose queue holds ≥ N sets, `popleft()` the oldest and
   replay it onto `_sim_wire_state` via `_sim_apply_delayed_writes` (ordered lens-sets). During
   warm-up (queue shorter than N) nothing is applied, so the wires hold the zero bits
   `_convergence_loop` gave them in cycle 0 — hardware's empty pipeline. This runs *before*
   convergence; the delayed values are cycle-constant and every MAIN starts queued each
   cycle, so no requeue is needed.
2. Convergence loop and final pass run as usual. Reads of the pipelined MAIN's output wires see
   the step-1 delayed values; the MAIN's own writes this cycle go into its collector.
   `_sim_current_main` is set around the **final pass** too, not just the convergence loop, so
   final-pass writes divert correctly.
3. `_sim_reg_flush_buffer()` — the clock edge for ordinary `Reg[T]`.
4. **Push** — append `deepcopy(collector)` to each pipelined MAIN's queue and clear the
   collector. The deepcopy prevents later-cycle mutation from aliasing queued values.

Ordered replay makes conditional/partial writes exact: within a cycle the collector accumulates
`[reset-zeros, writes]` from every convergence iteration and the final pass, in order, so the
last (final-pass) `[reset-all-claimed-leaves, then-actual-writes]` fully determines the replayed
state — a leaf whose write condition ended up false is left at its reset zero, matching the
hardware mux.

**Why write-side, not read-side.** Delaying writes (rather than shadowing each reader N cycles
back) needs no read-set discovery or snapshotting, and it keeps `sim_assert`s *inside* the
pipelined MAIN evaluating on real current values (no spurious warm-up failures). Hardware
publishes every global write of the MAIN with its return value: aligned writes are held to the
last stage, through the output registers. So one delay N per MAIN is exact for every wire it
writes.

#### Region contexts (`_sim_regions`, `pypeline.py`)

The pipelined MAIN's `_sim_pipelined_main_info` entry, which carries `"root"` and `"name"`, and
each AUTO_PIPELINE call with latency are **region contexts**. `pypeline_sim._call_main` and
`_sim_delay_line` enter one with `_sim_run_in_region(region, func, ...)`. Region entry resets a
per-invocation `"overlay"`. `_sim_regions` is a stack; when it is empty, the wire hot paths pay
one truthiness test.

- **Own view.** While writes divert into the collector, `_sim_wire_state` still holds the
  published, N-cycles-old values. The overlay holds this invocation's own view of the wires
  it writes:
  - `_sim_wire_reset_claims` zeroes the claimed paths in it;
  - writes update it;
  - `_sim_wire_read`/`_sim_wire_lens_read` read it first.

  Read-before-write is therefore zero and read-after-write is the new value, like the
  hardware's alias chain. Foreign leaves come from the published state.
- **Whose body is running.** While a region is active, the `_sim_type_wrap` wrappers call each
  rewritten sim body (and each `sim_model`) through `_sim_owned_body_call`, recording the
  `hw_func` wrapper as `_sim_body_owner`. `@sim_input`/`@sim_output` bodies record
  `_SIM_ONLY_BODY`.
- **Refusal (`_sim_region_for`).** The model is exact only for non-`VOLATILE` wires used in
  the region root's own body, with no pipelined region around it. Any other access raises
  `SimPipelineModelError`, naming the wire, the function and the reason:
  - a global used by a function called inside the region;
  - a `VOLATILE` wire;
  - a region nested in another.

  In hardware those are read at stages native sim does not model.
  `SIM.CHECK_PIPELINED_NATIVE_SIM_SUPPORTED` makes the same refusal statically before a
  post-build native run, listing every offender. The runtime check also covers plain native
  runs with no build.

#### Latency invariants the driver depends on

Two invariants in the build make the latency the native sim emulates provably equal the
latency the VHDL was built with:

- **`HARVEST_AUTO_PIPELINE_LATENCIES` invalidates every `TimingParams` memo first.** The sweep
  planner mutates submodule `_slices` *after* container totals were first memoized, so a stale
  memoized `GET_TOTAL_LATENCY` could otherwise report e.g. 10 while the entity actually written
  (and confirmed by synthesis) is 26 clocks. The harvest clears all caches before walking.
- **The pin-and-confirm loop does not stop on "timing met" alone.** It stops only when the
  post-confirmation harvest *equals* the latencies this pass's Python consumed. Realizing the
  seeded fractional slices hierarchically (into pipelined built-in `div`/`mult` entities with
  their own stage granularity) can change an instance's total latency even on a *passing*
  confirmation; stopping then would emit VHDL whose real depth contradicts every
  `.latency`-derived constant baked into it — and desync this emulation. An extra pass (typically
  pass 3) re-elaborates with the realized numbers and converges.

#### Simulating another top's built hardware

A testbench runs on the hardware built for the design's real top, recorded in that build's
`built_hardware.json` ([Simulating built hardware](SIM_DESIGN.md#simulating-built-hardware)).
`SIM.SIMULATE_BUILT_HARDWARE` calls `run_sim` with the recorded arguments plus
`built_hardware_from=` (the build directory), `design_params=` and
`unbuilt_latency_reads=`. Nothing is elaborated, so
the testbench's tags must find the build's decisions by key alone, and `run_sim` refuses
what the build did not decide:

- **Every cache is installed, even an empty one.** No earlier in-process run's results can
  stand in for a decision this build never made.
- **`pypeline.SET_BUILT_HARDWARE_SOURCE`** turns on `_require_built`. An AUTO_PIPELINE,
  AUTO_FSM or AUTO_MULTI_CYCLE whose key the build did not harvest (`_built_decided`)
  raises `BuiltHardwareError` when its `.latency` is read or, in simulation, when it is
  called. The tag computes its key even with an empty cache. Checking on use rather than
  at construction lets a module construct a tag its MAINs never use. `ram.py` refuses an
  auto-pipelined RAM with no recorded plan the same way.
- **Tags the build only read.** `SET_BUILT_HARDWARE_SOURCE` also installs the build's
  `unbuilt_latency_reads` as `_built_unbuilt_reads`. An AUTO_PIPELINE or AUTO_MULTI_CYCLE
  listed there takes the recorded value at construction, and `_require_built(...,
  read=True)` lets its `.latency` through, so the testbench computes what the built
  design computed from it. Calling it is still an error: the build has no hardware for
  it.
- **Design parameters.** After the import, `_check_built_design_params` compares every
  parameter both runs declare with the build's value.
- **MAINs.** `_check_built_mains` refuses a `@MAIN` the build never built when the sweep
  could have pipelined it: hardware (not a [simulation-only `@MAIN`](#simulation-only-mains)),
  not `@wires`, not stateful and without `@pipeline_latency` (`_main_needs_build`). A built
  MAIN the testbench does not run, such as the top's port wiring, is skipped.

Keys match across the two tops because they never name the top: a named tag's key is its
name, and an unnamed tag's is `CANONICAL_CALLABLE_KEY` of its function.

- **Results per clock goal.** A build records the results of an AUTO key used at several
  clock goals once per goal (`key@50p0mhz`, `pypeline.GOAL_BINDING`). When the record holds
  such entries (`_per_goal_results`), `run_sim` first imports the design with no results
  and no built-hardware checks, only to learn the one clock its MAINs run on
  (`_refuse_multi_clock` allows one), and installs that clock's goal
  (`_run_goal_text`: its rate, or its `syn_mhz` when the record's `goal_mode` is `"syn"`)
  with `pypeline.SET_AUTO_RUN_GOAL`. In the import that runs, every AUTO_PIPELINE /
  AUTO_FSM takes its key's own entry when there is one, else its key at the run's goal,
  at construction, so `.latency` reads during import see it too. A testbench at a goal
  the build has no entry for gets `BuiltHardwareError`. The run goal is cleared at the
  start of every `run_sim` and by `SIM.SIMULATE_BUILT_HARDWARE` afterwards. `SIM.SIMULATE_BUILT_HARDWARE`
resets the source to `None` afterwards; every `run_sim` call also sets it from its own
argument.

## Fixed User Pipelines

`@pipeline_latency(N)` declares that the function's implementation already supplies
N cycles. The runtime executes that function's existing register-aware body or its
attached `sim_model`; it does not add an N-cycle output queue. The declaration is
trusted, including when the implementation is literal VHDL with a Python model.

The difficult case is a caller such as `delay_one(x) + x`. Hardware aligns the
bypass with the one-cycle result, so native simulation must add the same alignment:
after warm-up the result is twice the previous cycle's input. Delaying the entire
Python result would instead combine samples from different cycles.

### Activation and compatibility

| Design or region | Native execution |
|---|---|
| No `@pipeline_latency` declarations | Existing path; no pipeline model import or preparation |
| Only zero-cycle declarations | Existing path |
| Unused imported declaration or unrelated root | Existing path |
| Direct call to a tagged function | Existing register-aware body |
| Caller needing alignment around a user pipeline | Selective stage model |
| Compiler-added stages interacting with a user pipeline | Selective model using final placements |

`pypeline.py` keeps a cheap declaration gate. When it is open,
`_pipeline_latency_reachable` follows referenced live callables, closures, module
attributes and callable containers; it does not elaborate unrelated roots.
`_prepare_pipeline_latency_sim` imports `PY_TO_LOGIC` and calls
`PREPARE_PIPELINE_LATENCY_SIM` only for a reachable nonzero pipeline in an untagged caller
(`pypeline_sim.py` gates its MAINs the same way), so ordinary native sim never loads the
compiler. AUTO_PIPELINE and AUTO_FSM alone do not enable
this path. A fixed `AUTO_PIPELINE(func, latency=N)` whose `func` reaches a
`@pipeline_latency` function cannot be emulated by plain native sim, because where the
tool places its N registers relative to the fixed pipeline is only known after a build.
It raises a `RuntimeError` pointing to `pypelinec <design> --sim`. A `func` that is
itself `pipeline_latency(N)` needs no delay line. The existing native `--comb` shortcut in `SIM.NATIVE_SIM_SKIPS_BUILD`
remains intact.

### Preparation and timing sources

`PY_TO_LOGIC.ELABORATE_LIVE_ROOTS` supplies types, globals, canonical function names
and reachable Logic instances from callables already imported by the simulator.
It neither reexecutes the source module nor requires a root to be `@MAIN`.
Each elaborated callable's port types come from its own resolved `__annotations__`, so a
parameter typed through a factory argument (`p: src.pair_t`, `src` never a closure cell)
elaborates here exactly as in a build (see **Port types** under
[Specialised Functions](PY_TO_LOGIC_DESIGN.md#specialised-functions)).
Each root is elaborated with the context native simulation runs it with
(`pypeline.NATIVE_SIM_CONTEXT_VALUES`: the active binding, else a MAIN's own values as
`BIND_MAIN_CONTEXT` binds them, recorded ones on replay, else the resolved target with
no clock, simulating), never the default context a fresh `ParserState` holds.
Integer compares, NEGATE, DIV, MOD and variable shifts get the default soft lowerings a
build gets, installed for the elaboration only, so native-sim operator dispatch is the same
afterwards as before (see
[Default replacements for C-generated operators](pypeline_DESIGN.md#default-replacements-for-c-generated-operators)).
Standalone `sim_call()` and CLI simulations construct zero-added-clock timing
parameters: those still include user latency and the caller's alignment registers.
No synthesis executable is needed for this preparation.

Build-backed native simulation receives a snapshot of the final per-instance
register placements (slices, held submodules, empty stages, I/O registers) and delays through `SIM` and
`run_sim(pipeline_timing=...)`. Preparation binds these placements to fresh native
callables after the normal design reimport. A function's instances can have
different surrounding placements, so models use hardware instance paths rather
than only function names. A function with several graphs picks the one for the
current call: first those under the running MAIN, named by its root frame (MAINs
made by one factory share every call-site location), then by call-site location.
A MAIN root is elaborated under its MAIN name (`PY_TO_LOGIC._elaborate_main`), as in
the build, so its placements are found. Inside a MAIN of an imported module, a call
to a same-module function is labeled without the module prefix the build gives it,
so that instance's placement is not found (known issue
[#379](https://github.com/JulianKemmerer/PipelineC/issues/379),
`live_root_submodule_labels_test.py`). Prepared models are cached for the current group of
live roots. Switching standalone roots rebuilds dispatch for the new hierarchy,
including shared helpers; each root's state remains in the ordinary simulation
register store and is cleared by `sim_reset()`.

### Stage execution

The selective evaluator, `_SimPipelineGraph` in `PY_TO_LOGIC.py`'s pipeline-latency
native-sim section, consumes `AUTO_PIPELINE.GET_PIPELINE_MAP` and
`AUTO_PIPELINE.PiplineHDLParams.wire_to_reg_stage_start_end`, the execution order and
register lifetimes used by VHDL emission. It evaluates constant/global networks,
wire assignments and submodule calls at their assigned stages, reading earlier
stages from committed register values. VHDL expression/function input aliases are
resolved through their drivers at the consuming operation's stage; treating those
aliases as ordinary early assignments would lose compound-field alignment.

Typed casts apply at graph wire assignments. Operation decoding and type
reconstruction reuse AUTO_FSM helpers; dynamic reference operations execute their
existing elaborated mux/assembly graphs. Pure arithmetic leaves use output queues
for their compiler-added latency. Tagged bodies execute their own state instead.
The evaluator accounts for caller I/O registers and translates hardware global
wire names back to the simulator's module-qualified wire keys.

Global wires follow the emitter's timing (`AUTO_PIPELINE.GLOBAL_WIRE_TIMING`):
- **Aligned reads** come from the register lifetimes. They pass through the input
  registers when the entity has them (`ALIGNED_GLOBAL_READS`).
- **Aligned writes** are taken at the last stage and delayed by the output register
  (`ALIGNED_GLOBAL_WRITES`).
- **`VOLATILE` writes** are taken at their drive stage.

A readback input, or a wire whose regions several functions write, would need the
top level's per-region masking. `_SimPipelineGraph` refuses those with a `RuntimeError` instead of
writing the whole base.

All state changes use `_sim_reg_write` and the existing per-cycle buffer. Repeated
convergence evaluations read the same cycle-start state; only the final pending
writes commit. A disabled submodule still computes combinational outputs but its
register writes are discarded. Values crossing register boundaries are copied to
prevent aliasing with mutable compound inputs or outputs.

Only affected sliceable regions receive dispatch through the existing simulation
model cell. Other regions retain their existing execution. MAIN write-delay and
AUTO_PIPELINE output-delay emulation are bypassed where this evaluator already
supplies the timing. Inside a tagged boundary, the original implementation remains
self-timed, including when one of its helpers also has a model installed elsewhere.
Stateful and fixed Python bodies consume a child pipeline's physical output in
the current clock, matching their stage-zero VHDL implementation. Alignment is
added within their sliceable helper regions.

Explicit register initializers remain observable. Compiler-added registers use
native zero bits during warm-up, whereas GHDL may expose undefined values;
valid-gate comparisons until the pipeline contains real samples.

`pipeline_latency_test.py` covers the import/preparation gate, standalone alignment,
factories, alternating roots, conditional enables, dynamic references, reset and
convergence.
`pipeline_latency_sim_test.py` checks independent data and sequence expectations
and compares native/GHDL cycle traces with and without added pipeline stages,
including register initialization, synchronous reset and conditional clock enables.

### Limitations of the existing output-delay model

The existing MAIN/AUTO_PIPELINE emulation uses a **black-box output-delay** model of a feed-forward, initiation-interval-1
pipeline. It is exact within that model, but the following are genuine boundaries. Two of them
are **detected and turned into hard errors** (loud `sys.exit`/`RuntimeError` — the design is
refused rather than silently mis-simulated); the rest are constraints on how you write probes:

- **Feed-forward II=1 only.** The model assumes the sliced/auto-pipelined logic accepts one input
  per cycle with no internal stall. This is exactly what AUTO_PIPELINE and the sweep produce
  (combinational logic cut into register stages), so it always holds for their output — but the
  delay line is not a general model of a hand-built multi-cycle or back-pressured pipeline.
  (An `AUTO_FSM` call site has initiation interval N, not 1, and is deliberately *not* modelled
  by this delay line — it gets its own register-level model instead; see below.)
- **Warm-up data is not comparable.** VHDL's added pipeline registers are declared with no
  initializer and read `'U'` in GHDL during the first N cycles; native delay lines start at zero
  bits. Any `sim_print(debug=True)` used for a pipelined cycle diff must be **valid-gated** — a
  valid bit carried through the same pipeline gates false in both sims during warm-up (`'U'` in
  VHDL, `0` in native), so gated probes agree from the first meaningful cycle; an un-gated data
  print matches during warm-up only when it shows the registers themselves (`'U'` prints as 0),
  not something computed from them.
- **[HARD ERROR] Global wires native sim cannot place in time.** Hardware connects a global
  wire directly to the function that uses it. The function sees the wire aligned with its own
  arguments/return, at whatever stage of the enclosing pipeline it sits. A `VOLATILE` wire is
  read at each consumer's stage.

  The output-delay model evaluates the whole region at entry, so it is exact only for
  non-`VOLATILE` wires used in the body of the pipelined `@MAIN` or `AUTO_PIPELINE` function
  itself. Everything else raises `SimPipelineModelError` (see "Region contexts" above), and
  `SIM.CHECK_PIPELINED_NATIVE_SIM_SUPPORTED` exits before a post-build run.

  Use cocotb/GHDL for such designs, or move the wire access into the pipelined function.
  Modeling them natively would need a stage-by-stage evaluator: future work. The fixed
  user pipelines' `_SimPipelineGraph` already evaluates stage by stage, but it is not activated for these
  regions.

  (This replaced a refusal of any pipelined MAIN writing more than one wire. Hardware used to
  drive each separate wire when ready rather than with the return value.)
- **[HARD ERROR] `sim_print(debug=True)` inside a pipelined comb region.** A `debug=True` print
  fires in native sim at the cycle its inputs arrive (stage 0), but in VHDL at whatever pipeline
  stage the retiming placed that logic — so it cannot be cycle-compared. If such a print executes
  inside a naturally-pipelined pure MAIN or an AUTO_PIPELINE core, native sim raises a
  `RuntimeError` (`_sim_check_debug_probe_not_in_pipeline`) naming the call site, rather than
  emit a line that would silently mis-compare. **Cycle-accurate probes must live in stateful
  (0-latency) MAINs** reading the pipeline's output wires. (`sim_assert` inside pipelined comb is
  *not* an error — it checks content, which is correct in both sims, not cycle alignment; and
  plain `sim_print(...)` without `debug=True` is fine anywhere, since it is never cycle-compared.)
- **Stateful MAINs are not delayed.** A MAIN with `Reg[T]`/`Feedback[T]` is never sliced by the
  sweep (its state fixes its own cycle timing); if the build ever reports a nonzero latency for
  one, `run_sim` ignores it with a warning rather than stacking a write delay on top of the
  MAIN's explicit registers. `@sim_input`/`@sim_output` stimulus should likewise be driven from
  stateful MAINs or [simulation-only `@MAIN`s](#simulation-only-mains), which are never
  delayed — inside a pipelined MAIN it would be delayed with everything else.
- **Same source line, multiple AUTO_PIPELINE instances.** Two calls of the *same* AUTO_PIPELINE
  object on one physical source line share one delay line (identical `_sim_inst_stack` key)
  unless `SIM_TRACE_LOCATIONS=True` restores column-level call identity — the same pre-existing
  limitation multi-instance `Reg[T]` designs already carry ([#353](https://github.com/JulianKemmerer/PipelineC/issues/353)).
- **Prints and checks around a simulation stop.** Native simulation completes the
  final pass after `sim_finish()`, including the prints after the finish request in
  `inst/sim_finish_print_test.py`. A failing `sim_assert` stops native simulation at
  the call, as exercised by `inst/sim_assert_fail_print_test.py`. In VHDL both stops
  come from postponed processes after the edge's other processes. A failing
  assertion on the finishing cycle fails either simulator, as in
  `inst/sim_assert_on_finish_cycle_design.py`. Every failing assertion of the
  finishing cycle in VHDL reports before the finish
  ([PY_TO_LOGIC_DESIGN.md](PY_TO_LOGIC_DESIGN.md#vhdl-codegen-get_sim_assert_module_text--get_sim_finish_module_text)).
- **cocotb verdicts and long file lists.** How cocotb's PASS/FAIL is read from
  `results.xml` after `sim_finish()` and why `VHDL_SOURCES` is a GHDL `@file` response file
  are in [`SIM_DESIGN.md`](SIM_DESIGN.md#cocotb-cocotbpy).

#### AUTO_COMB_AREA_OPT call sites

`AUTO_COMB_AREA_OPT(func)` forwards native calls to the original `@hw_func`, with
the original argument/return types and zero added latency. A direct native run
does not import `AUTO_COMB_OPT.py` or `AUTO.py`; no optimizer-specific state,
latency cache or simulator evaluator is necessary. The compiled replacement
must be bit-exact, so pipeline delay lines and FSM transaction models can keep
evaluating the original computation.

`make_stream_auto_comb_area_opt` is ordinary simulated hardware with input and
output elastic registers: two unstalled cycles, II=1, stable output under
backpressure. Its occupancy ready path is combinational. The wrapper's two
cycles must not be confused with its underlying AUTO_COMB_AREA_OPT tag's `.latency == 0`.
Native/GHDL tests cover this wrapper and AUTO_COMB_AREA_OPT composition with fixed/discovered
pipelines, MCP and scheduled FSMs; see
[`AUTO_COMB_OPT_DESIGN.md`](AUTO_COMB_OPT_DESIGN.md#7-stream-wrappers-and-simulation).

`AUTO_COMB_DELAY_OPT` has exactly the same native forwarding and zero-latency
semantics. It needs no new evaluator or simulation state; native runs do not
import `AUTO`. `make_stream_auto_comb_delay_opt` reuses the same
elastic register shell, exposes `.comb_opt`, and retains latency 2, II=1 and stall
stability. Mixed AUTO_COMB_AREA_OPT/AUTO_COMB_DELAY_OPT nesting changes compiled implementation order,
not the native mathematical result. Its native/GHDL composition tests cover
pipeline, FSM and MCP wrappers as well. See
[`AUTO_COMB_OPT_DESIGN.md`](AUTO_COMB_OPT_DESIGN.md).

#### AUTO_FSM call sites (non-`--comb` `--sim`)

`AUTO_FSM(func)` produces a resource-shared state machine with initiation interval
N and a fixed N-cycle latency (see [`AUTO_FSM_DESIGN.md`](AUTO_FSM_DESIGN.md)),
which the output-delay model above cannot represent. It is emulated separately by
`AUTO_FSM._sim_fsm` in `pypeline.py`.

Rather than modelling the FSM's *behaviour* abstractly, the emulation models the
generated hardware's **registers** — the same state register, input latch and
output registers the code generator declares — and steps them the same way:

```python
out = out_stream_t(data=st["out_data"], valid=st["out_valid"])   # committed regs
nxt = {"st": st["st"], "in": st["in"], "out_data": st["out_data"], "out_valid": 0}
if st["st"] == 0:
    if valid:                       # accept only while idle => II == latency
        nxt["in"] = deepcopy(data)
        nxt["st"] = 1
elif st["st"] >= n_states:          # last execution state: result lands in the regs
    nxt["out_data"] = deepcopy(self.func(st["in"]))
    nxt["out_valid"] = 1
    nxt["st"] = 0
else:
    nxt["st"] = st["st"] + 1
```

Cycle accuracy against the VHDL is therefore structural rather than an argument
to be checked separately. The commit discipline is the same as
`_sim_delay_line`'s and `_call_sim_model`'s: the returned value comes only from
state committed at the last clock edge (so repeated evaluation during
convergence cannot churn), the next state is written into the buffer (last write
wins, only the final pass lands at `_sim_reg_flush_buffer`), warm-up is typed
zeros from `sim_zero`, and both directions are deep-copied against aliasing.

The whole function is evaluated in one go in the last state rather than
per-state: the FSM's decomposition into states is a hardware implementation
detail, invisible at the call-site boundary this model has to match.

Schedules reach the simulator exactly the way AUTO_PIPELINE latencies do —
`SIM.DO_OPTIONAL_SIM` → `run_sim(auto_fsm_schedules=...)` →
`SET_AUTO_FSM_SCHEDULE_CACHE` **before** `import_design`, because the tag
captures its schedule at construction and any `.latency`-derived Python sizing
must elaborate the same way it did for the build. With no schedule installed
(plain native sim, `--comb`) the call site is a zero-latency passthrough.

Nothing in this model changed when AUTO_FSM gained its area search, latency cap
and finer decomposition, and that is by design: every one of those decides *what
hardware implements the function*, and this model deliberately does not describe
the hardware — it describes the boundary. The call site accepts while idle,
pulses `valid` `.latency` cycles later, and computes `func`. Which operations
share which unit, how many states that takes and how far down the operator
hierarchy the scheduler went are all invisible from here. The only thing the
simulator reads out of a schedule is `latency`, and a `max_latency=` cap changes
nothing except which number that is.

`self_check_auto_fsm_test.py` is run in both native and GHDL simulation, at
latency 0 and at real latency, which is what checks this model against the
hardware in practice.

#### `pypeline_sim_debug.py` under non-`--comb`

For non-`--comb` args, the tool first does a single build-only pass (no `--sim`) into
`<out_dir>/build`. That pass pays once for the full throughput sweep and the
AUTO_PIPELINE pin-and-confirm.

It then copies that warm directory to `<out_dir>/native` and `<out_dir>/vhdl`, and runs
the native and VHDL `--sim` invocations **concurrently**, each in its own copy.

- **Why this converges fast.** Each run re-runs `pypelinec`'s build path internally,
  but the sweep is already warm: the copied VHDL/log/timing-params results plus the
  repo-level path-delay and pipeline-min-period caches.
- **Why the latencies agree.** Both runs are guaranteed to reach the same discovered
  latencies as the build phase, which a meaningful cycle diff requires.
- **Why copies and not one shared directory.** Two `pypelinec` processes must never
  write one `out_dir`. Each pass rewrites shared files such as `c_structs_pkg.pkg.vhd`
  and `top/top.vhd`, and both processes synthesize the same leaves into the same
  artifact paths.
- **What keeps the copies warm.**
  - DEVICE_MODELS records its synthesis identity relative to the output directory
    (`DEVICE_MODELS_DESIGN.md` §2).
  - Generated VHDL is the same in every parse pass of a run (`VHDL_DESIGN.md`), so a
    run's early passes don't invalidate the leaves the build characterized.

The tool detects non-`--comb` mode by scanning the forwarded args for
`--comb`/`--sim_comb`/`--no_synth`. Comb runs skip the build-only pass and run both
sims concurrently in `<out_dir>/native` and `<out_dir>/vhdl` from the start.

---

## Simulation Modes

`pypeline_sim.py` exposes three accuracy/speed trade-offs via `--mode`:

| Mode | `SIM_STRICT_ARITH` | `SIM_RAW_INTS` | Description |
|---|---|---|---|
| `strict` (default) | `True` | `False` | Full hardware accuracy — integer widths masked at every typed operation |
| `loose` | `False` | `False` | `SimVal` objects preserved (bit-indexing works) but no bit-width masking on arithmetic |
| `raw` | `False` | `True` | Maximum speed — plain Python ints throughout; use for structural tests where overflow is not needed |

Both flags are set in `run_sim` **before** `import_design` is called, because `@hw_func`
decorators read them at decoration time to select which wrapper variant to emit.

### Raw Mode Detail

When `SIM_RAW_INTS=True`, three decoration-time changes are made:

1. **Raw `_sim_type_wrap` wrapper** — no arg-casting loop, no result cast; pushes the
   instance frame like the strict wrapper, then calls the model, `sim_body_fn` or `fn`
   directly. Eliminates per-call `isinstance` + `_is_scalar_pypeline_int` + `_sim_cast` for
   every typed parameter. A string argument or result isn't turned into its array's
   elements either, which is a bug ([#476](issues_inventory.md#issue-476)).

2. **No width casts** — `_TypedAnnAssignRewriter` still runs, so that a declaration without
   a value is zero-initialized and struct and array field and element writes become
   whole-value updates, but it injects no `_sim_cast(expr, T)` around assignments. A `char`
   or `uint8_t` array still goes through `_sim_cast_deep`, which turns a string into its
   elements and leaves their values as they are.

3. **`SimVal` arithmetic returns plain `int`** — all arithmetic dunder methods return a plain
   Python `int` immediately. After the first arithmetic on a struct-field `SimVal`, all
   subsequent values are plain `int` and bypass `SimVal` dispatch entirely.

`raw` mode limitation: bit-indexing on the *result of arithmetic* (`(a + b)[0]`) fails since
the result is plain `int`. Bit-indexing a struct field works on the value its constructor
gave it, since the `_RawField(int)` subclass has `__getitem__`; a field written since
(`o.lo = x`) holds what was written, a plain `int` included.
A bit store into a local (`x[7:0] = y`) works through
`_TypedAnnAssignRewriter`'s Rule 7, as does a bit store into a scalar wire.
An array's elements are plain `int`s here, so an array bound to an untyped local can't be told
from a plain Python list: `x = arr; x[0] = v` also changes `arr` in raw mode. A struct is copied.

---

## Software-Side Byte Conversion in Testbenches

`type_to_bytes(t, value)` / `type_from_bytes(t, data)` (and the `T.to_bytes` /
`T.from_bytes` classmethods) are elaboration-free: they walk the type in plain Python and
never touch `sim_call`. Two properties make them directly usable as testbench
scoreboards.

They produce and consume the *same value shapes* simulation does -- `type_from_bytes`
builds its result with `sim_zero()` + `_sim_lens_set()`, the very functions the simulator
uses for a struct-field write, so its return value is structurally indistinguishable from
a `sim_call` return and can be passed straight back in as an argument. And they are
layout-identical to the generated hardware by construction, sharing `_enumerate_leaves`
with `make_type_to_bytes`, so a testbench comparing hardware wire bytes against
`type_to_bytes(...)` is comparing against one source of truth rather than a parallel
implementation of the layout.

One trap when writing a design that will be diffed against real VHDL:

- **Zero unkept lanes explicitly.** A `Reg` element that is never written reads `'U'` in
  GHDL but `0` in native simulation. `stream/serializer.py` and `axi/type_axis.py` both
  zero the data on lanes they do not keep for exactly this reason; a module that leaves
  stale buffer contents there passes native simulation and then fails the cycle diff on
  the final beat of every packet.

## Limitations

- **`match` statements** — native simulation executes any `match` with Python
  semantics. A hardware build accepts only the
  [elaborator’s value patterns, alternatives, wildcard and guards](PY_TO_LOGIC_DESIGN.md#match-statements--lowered-to-if-chains).

- **Registers (`Reg[T]`)** — supported; functions must carry `@hw_func` (or `@MAIN`).
  `Reg[T, MULTI_CYCLE[...].start/.end]` tags are resolved even when the `MULTI_CYCLE[...]`
  call is assigned to a local (`MC = MULTI_CYCLE[32]`) earlier in the same body (`_sim_nested_declarations`).
- **Multi-cycle paths (`MULTI_CYCLE[...]` / `AUTO_MULTI_CYCLE(...)`)** — never modeled as settling
  time: the launch->capture logic is ready the same cycle, so only handshake timing is
  simulated. An `AUTO_MULTI_CYCLE`'s `.latency` resolves at construction (cache, else `latency=`,
  else `start_latency=`, else 1). After a non-`--comb` build, `run_sim(auto_multi_cycle_latencies=)`
  installs the built counts before the design import (and restarts construction ordinals,
  `pypeline.RESET_AUTO_MULTI_CYCLE_TRACKING`), so the handshake counts the constrained cycles.
- **Feedback wires (`Feedback[T]`)** — supported via convergence loop; functions must carry `@hw_func`.
- **Bare locals** (`count: uint8_t`, or `rv: my_struct_t` / `rv: uint1_t[n]` followed
  by `rv.field = ...` / `rv[i] = ...`, no initializer) — supported, starting at zero each
  time the declaration runs (`_TypedAnnAssignRewriter` Rules 3-4, `_make_sim_zero`,
  `_sim_lens_set` above); functions must carry `@hw_func` (or `@MAIN`), same
  as `Reg[T]`/`Feedback[T]`.
- **Global wires (`Wire[T]`, `Input[T]`, `Output[T]`)** — supported via `pypeline_sim.py`;
  multi-file designs supported (`_discover_wire_names` recursively scans *every* imported
  sub-module transitively, including "pass-through" modules that declare no `Wire[T]` of their
  own but import ones that do — e.g. a module whose only job is cross-module wiring between
  other modules' globals). It follows the module objects in a module's globals, so it misses a
  module imported only with `from module import name`
  ([#419](issues_inventory.md#issue-419)). Wire sim-keys are module-qualified (`<module>.<wire>`), so
  same-named wires in different modules stay distinct. HDL discovery reaches the same modules from the module-level
  import statements that ran, including those chosen by a module-level `if`/`try`.
  Both layers see the [global declarations that ran](PY_TO_LOGIC_DESIGN.md#conditional-global-declarations).
  A `@MAIN` that sim would run but HDL cannot reach is a build error, so the two layers
  agree on the MAIN set (see PY_TO_LOGIC_DESIGN.md, Conditional imports).
- **Closures from factory functions** — add `@hw_func` to the inner closure definition.
  `_build_reg_sim_func` resolves `Reg[T]` annotations using closure-captured variables.
  Factories that accept and then call a caller-supplied function
  (`make_auto_pipeline`/`make_stream_multi_cycle`/`make_stream_auto_pipeline`) require that
  function to already be `@hw_func`-decorated and raise `TypeError` at the factory call
  site otherwise — see `is_hw_func(func)` above.
- **Global variables** — only `Wire[T]`/`Input[T]`/`Output[T]` annotations are valid as
  shared cross-function globals. No other form of module-level mutable state is supported.
- **One clock ([#354](https://github.com/JulianKemmerer/PipelineC/issues/354))** — every
  `@MAIN` runs once per simulated cycle, so a design whose `@MAIN`s name more than one
  clock is refused (`_refuse_multi_clock`, above) rather than simulated in lockstep. The
  cocotb testbench generator refuses multi-clock designs too ("Only single clock designs
  supported").
- **Bit-accurate arithmetic** — `SIM_STRICT_ARITH=True` + `_TypedAnnAssignRewriter` together
  make simulation hardware-accurate for functions decorated with `@hw_func` or `@MAIN`. Inner
  functions must carry `@hw_func` to opt in. See Bit-Accurate Arithmetic section for ctype-chain
  limitations (plain int operands, shifts, `__radd__`).
- **`Input[T]` wires** — initialized to zero at `sim_reset()`; driving a per-cycle value is
  supported via `@sim_input` (see above).
- **`@MAIN` arguments** — top-level input ports with no driver: `pypeline_sim.py`
  (`_call_main`) passes a fresh `sim_zero_bits` of each `hw_arg_types` entry on every call and
  drops the return value (an output port), printing one notice per such MAIN at the start
  of the run. There is no way to drive them; use `Input[T]` + `@sim_input` instead.
- **Raw VHDL (`vhdl(...)`)** — simulable only with an attached `@sim_model`
  (see `sim_model` section above); without one, calling the function in simulation raises
  `NotImplementedError`. `make_fifo` attaches a `collections.deque`-based FWFT model (see
  `make_fifo` Simulation Model below), so it and, transitively, `make_stream_fifo`/
  `make_stream_auto_pipeline` are now simulable. `make_ram` and `make_stream_ram` attach a
  cycle-exact model (see `make_ram` / `make_stream_ram` Simulation Model below).
- **`sim_model` class models and nested `Reg[T]` hw_funcs inside Layer-1 `Feedback[T]`
  loops** — commit once per outermost `sim_call`, not once per convergence iteration, since
  the outermost `sim_call` opens a register-write buffer for its whole duration, the same
  machinery `pypeline_sim.py` uses per clock cycle (see `sim_call` above). Model side
  effects still multi-fire during convergence in both layers — keep model bodies
  side-effect-free or check `_sim_converging`.
- **Stateful calls in unrolled `for`/`while` loops have independent native register banks.**
  `_SimLoopInstanceRewriter` gives every executed iteration a source-span-plus-ordinal frame
  before the body runs, matching `PY_TO_LOGIC.loop_instance_prefix`'s independent hardware
  hierarchy. This also applies through a stateless helper, to nested loops, and to class
  `sim_model`/AUTO_PIPELINE state keyed by `_sim_inst_stack`. The ordinal is structural rather
  than value- or execution-count-based: duplicate values and runtime-gated iterations cannot
  swap state. `sim_loop_reg_state_test.py` verifies the chained two-call trajectory (0, 0, 10,
  30) with direct `sim_call`, all native arithmetic modes, and a native-vs-GHDL cycle diff.

---

## Simulation Performance — Hot Paths and Key Optimizations

Benchmark reference: `python3 src/pypeline_sim.py examples/pypeline/vga_donut.py --run 1000`
(1000 clock cycles of the VGA donut renderer; exercises the full hot path: `vga_donut` →
`render_pixel` → `donut` → `length_cordic` called ~32× per active pixel → fixed-point
arithmetic → `_sim_cast`).

Baselines:
- Before optimizations (1280×720): ~27.9 s
- Before Round 2 optimizations (1920×1080): ~26 s strict, ~21 s loose, ~3.3 s raw

### 1. `_sim_cast` Hot Path (~6 M calls / 1000 cycles)

`_sim_cast` is the single hottest function. Three complementary fixes:

**Pre-computed mask/sign parameters** (`_sim_cast_param_cache`): replaces per-call
`len(ctype)` + regex with a two-level inline dict cache (`try/except KeyError` avoids `lru_cache`
frame overhead on hits). First miss populates both `_sim_cast_param_cache` and `_SIM_CONST_CACHE`.

**Identity fast-path**: `if type(val) is SimVal and val._ctype is ctype: return val` — exits
immediately when the value is already the right type (common when the same typed value flows
through multiple typed assignments).

**`_sim_val_make` bypass**: calling `SimVal(v, ctype=ctype)` invokes Python `__new__` adding
~0.1 µs per allocation. Pre-binding the C-level constructors (`_int_new = int.__new__`,
`_obj_setattr = object.__setattr__`) and calling them directly eliminates that frame.
**~4.2 s saved.**

**`_SIM_CONST_CACHE` flyweight pool**: caches `SimVal` instances for values 0–15 per ctype,
keyed by `(int_value, ctype)`. VGA control signals and step counters produce heavy reuse of
0/1 for `uint1_t`. **~0.3–0.5 s saved.**

### 2. `SimVal` Arithmetic Operators

The hot path for `+`, `-`, `*`, `<<`, `>>`, `~`, `-` (unary):

**Inline masking**: the `_sim_cast_param_cache` lookup and masking are inlined directly in
each operator (rather than a separate `_sim_cast(result, out_ctype)` call), eliminating one
function-call frame per arithmetic operation. **~0.5 s saved.**

**Direct `._ctype_name` access**: replaced `str(self._ctype)` (Python method dispatch) with
`self._ctype._ctype_name` (direct slot access). The `r` operand from `_infer_literal_ctype`
is already a string, so an `isinstance` guard avoids an attribute lookup on the common literal
case. **~1.0 s saved.**

**`lru_cache` on type helpers**: `_ctype_is_int`, `_ctype_info`, `_arith_promote`,
`_arith_output_ctype`, `_is_scalar_pypeline_int`, `_ctype_str`, `_infer_literal_ctype` are
all cached. A side effect: the same `(op, types)` key in `_arith_output_ctype` always returns
the same class object, enabling `is`-comparison fast-paths. **~2.1 s saved.**

**`type(x) is SimVal` everywhere**: replaces `isinstance(x, SimVal)` — a C-level pointer
comparison vs MRO traversal. Also `o._ctype if type(o) is SimVal else None` replaces
`getattr(o, "_ctype", None)`. **~0.4 s saved.**

### 3. Operator Dispatch Bypass

Shift and negate operators (`__rshift__`, `__lshift__`, `__neg__`, `__invert__`) were
entering `_dispatch_binary`/`_dispatch_unary` (two dict lookups each) even when no custom
operators were registered.

**`_registered_binary_op_names`** and **`_registered_unary_op_names`** module-level sets
track which op names have any global registration. `__rshift__`, `__lshift__`, `__neg__`,
`__invert__` check the set and skip dispatch entirely when the op name is absent:

```python
def __rshift__(self, o):
    v = int(self) >> int(o)
    if self._ctype is None:
        return SimVal(v)
    if "SR" in _registered_binary_op_names and type(o) is SimVal and o._ctype is not None:
        return self._dispatch_binary("SR", o, v, preserve_ctype=True)
    return _sim_val_make(v, self._ctype)
```

`__rshift__` runs ~1.95 M times/1000 cycles in the CORDIC benchmark. **~3.3 s saved.**
Unary dispatch bypass: **~0.15 s saved.**

The same gate also covers `__lt__`/`__le__`/`__gt__`/`__ge__` (ops
`"LT"`/`"LTE"`/`"GT"`/`"GTE"`) and `__truediv__`/`__mod__` (ops `"DIV"`/`"MOD"`), added when
the soft-operator library made these dispatchable for the first time (see
`pypeline_DESIGN.md`'s The Native-Sim Dispatch Gate).

Note the `type(o) is SimVal and o._ctype is not None` condition on the shifts. A **constant**
shift amount is not a dispatch point at all: `PY_TO_LOGIC._elab_binop` sends it to the
`CONST_SL`/`CONST_SR_<n>_<type>` built-in and never consults the registry, and sim has to
make the same split. Without it, a registered barrel shifter recurses forever — its own
body shifts by a constant — and takes `DIV`/`MOD` down with it, since the divider shifts
internally.

**What actually dispatches, and when.** `PY_TO_LOGIC.PARSE_FILE` and `pypeline_sim.py`'s
`import_design` both register the default soft replacements for int
`NEGATE`/compare/`DIV`/`MOD`/variable-shift globally before the design is elaborated or
simulated. Those are all *matcher* (`any_integer_t`) registrations, and for a long time the
matcher branch of `register_*_operator` returned before recording the op name — so none of
them ever ran in native sim, despite this section previously claiming they did. Now they
do, governed by `SIM_SOFT_OPS` (`PYPELINE_SIM_SOFT_OPS` / `set_sim_soft_ops()`), which
defaults to dispatching everything.

That default is expensive, and deliberately so — it buys structural fidelity, not
correctness. Both paths compute the same value for every default soft family. Measured on
uint16 operands, steady state:

| op | built-in | dispatched | ratio |
|---|---|---|---|
| `DIV` | 1.55 µs | 41,842 µs | 27,000x |
| `LT` | 0.50 µs | 1,353 µs | 2,700x |
| `NEGATE` | 1.31 µs | 16.8 µs | 13x |

A sim-heavy run that does not care which structure produced a value should set
`PYPELINE_SIM_SOFT_OPS=none` (built-in fallbacks, which remain value- and ctype-faithful to
elaboration) or name just the cheap families, e.g.
`PYPELINE_SIM_SOFT_OPS=NEGATE,LT,LTE,GT,GTE`.

### 4. `_push_scoped_registrations` Short-Circuit

Called for every `@hw_func` invocation even when most functions have no scoped registrations.

`_scoped_funcs: set` tracks `id(func)` for any function with a scoped registration. Returns
module-level singleton `_EMPTY_SAVED = []` immediately for functions not in the set.
`_pop_scoped_registrations` uses a `_SCOPED_MISSING` sentinel object instead of creating
`object()` on each pop. **~0.2 s saved.**

### 5. One Wrapper per Mode

`_sim_type_wrap` builds one wrapper per arithmetic mode, and every active call pushes its
instance frame ([The Wrapper: an Instance Frame on Every Call](#the-wrapper-an-instance-frame-on-every-call)).
With `SIM_TRACE_LOCATIONS` off, the frame costs a `sys._getframe`, one tuple and a push and
pop. `co_positions()`, which allocates a tuple for every bytecode instruction of the caller,
runs only with `SIM_TRACE_LOCATIONS` on Python 3.11+.

Measured on the benchmark with Python 3.8.10 on a four-core machine, run alone, minimum of
three runs, against the same tree with the earlier stateless fast path
([History](#a-frame-for-stateless-calls)):

| Mode | Stateless fast path | Frame on every call |
|---|---|---|
| `strict` | 18.32 s | 18.44 s (+0.7%) |
| `raw` | 3.57 s | 3.64 s (+2.0%) |

### 6. Raw Mode Path (`SIM_RAW_INTS=True`)

Three decoration-time changes described in [Simulation Modes](#simulation-modes) together
achieve ~9× speedup vs. baseline in raw mode:

- **Raw-mode `_sim_type_wrap` wrapper**: no boundary casting. **~3 s saved.**
- **`_TypedAnnAssignRewriter` with `casts=False`**: no `_sim_cast` injected in body.
  **~3 s saved.**
- **`SimVal` arithmetic returns plain `int`**: breaks the `SimVal` chain after first op. **~3 s saved.**
- **`_RawField` for struct fields**: `int` subclass preserving `__getitem__`; C-level arithmetic.
  Eliminates `_typed_new` calling `_int_new(SimVal,…)` for every struct field access. **~0.75 s saved.**

### Summary

| Mode | Before optimizations (1280×720) | After optimizations |
|---|---|---|
| `strict` | ~27.9 s | ~15 s (~1.9×) |
| `loose` | ~27.9 s | ~12 s (~2.3×) |
| `raw` | ~27.9 s | ~3 s (~9×) |

| Mode | Before Round 2 (1920×1080) | After Round 2 |
|---|---|---|
| `strict` | ~26 s | ~25.3 s |
| `loose` | ~21 s | ~20.4 s |
| `raw` | ~3.3 s | ~2.5 s (1.3×) |

The remaining time in raw mode is dominated by Python function-call overhead across the sim
loop (`_run_clock_cycle`, `_convergence_loop`, `sim_call`) and `_sim_reg_read`/`_sim_reg_write`
dict lookups. Further speedup would require C extension code or a numpy-vectorised strategy.

## Tests

`src/tests/pypeline_tests/native_sim_tests.py` covers the simulation behaviors described in this
document directly — `Reg[T]`/`Feedback[T]`/`Wire[T]` simulation, bit-accurate arithmetic
(`SIM_STRICT_ARITH`), and `sim_call()` — by running the plain-`python3` test files under
`inst/` (e.g. `pypeline_test.py`, `bit_math_test.py`, `reg_init_test.py`), each of which
asserts on `sim_call()` results and exits non-zero on failure. It also covers the
multi-MAIN clock-cycle runner (`pypeline_sim.py` § above) via `global_wires_sim_test.py`,
invoked as `python3 src/pypeline_sim.py inst/global_wires_sim_test.py --run 10`.

`inst/sim_loop_reg_state_test.py` specifically covers loop-instance identity: chained stateful
calls in `for` and `while` loops, duplicate iterator values, nested loops, two lexical loops
reaching one stateful call through a pure helper, and runtime-gated iterations. It runs as direct
`sim_call` assertions, through the multi-MAIN runner in loose and raw modes, and through the
strict `native_vs_vhdl_sim` GHDL comparison.

`inst/stateless_caller_sim_state_test.py` covers instances that only a stateless caller tells
apart, inside one `@MAIN`: a stateless wrapper called twice, each call reaching its own `Reg`;
two `make_stream_fifo` FIFOs, whose `make_fifo` models are called from one line of
`stream_fifo`; and one fixed-latency AUTO_PIPELINE called from a stateless wrapper that is
called twice. Its checker asserts each instance's own values. It runs through the strict
`native_vs_vhdl_sim` GHDL comparison and through the multi-MAIN runner in loose and raw
modes.

`inst/self_check_field_by_name_test.py` compares native and GHDL values for
named field writes on parameters, locals, registers, feedback and wires. It
exercises nested paths, a field cast, conditional drivers and wire readback.

`inst/bit_store_test.py` covers bit stores (Rule 7 and the scalar wire bit store). Its
`@MAIN`s store into a typed, a signed and an untyped local, a parameter, a `Reg` and a wire,
with slices, single bits and a constant `slice` object, and are compared against GHDL cycle by
cycle (`native_vs_vhdl_sim`). Its `test_*` functions (`native_sim`) check that a list local
is stored into in place, that a nested `def`'s store into a list of the enclosing function
stays plain Python, and that a bit store into an array element is a `TypeError` naming the
form (the iteration it replaces never ended).

`@initial`/`@final` hooks are covered by `inst/hooks_test.py` (plain `python3`, `native_sim`),
which runs `inst/hooks_design.py` through `pypeline_sim.run_sim` in-process once per
`HOOKS_TEST_MODE` and checks its `EVENTS` log: sim initials before the first `@sim_input`,
sim finals after the last `@sim_output` for a `sim_finish()` end, a `--run N` cutoff, a
mid-run assert (still the error raised) and a failing final hook; rejection of
synthesis hooks; and the `sim_finish()`-in-a-hook and bad-decorator errors.
`inst/hooks_order_test.py` covers the driver flows (native `--sim --comb` here; the build
variants in `elab_tests.py` and `build_report_tests.py`).

Waveforms are covered by `inst/waves_test.py`. Its `unit` variant (`unit` category) checks
`sim_wave` itself: it records only with a recorder, in a final pass, outside constant
folding and outside pipelined MAINs, and names a one-argument call after its source text.
Its `native_vcd` and `native_fst` variants run `inst/waves_design.py` through `pipelinec
--sim --comb --wave` and check every signal at every cycle time; standalone
`pypeline_sim.py --wave` must write the same file. See
[SIM_DESIGN.md](SIM_DESIGN.md#8-tests) for the rest of its variants.

`sim_model` is covered by `inst/sim_model_test.py`, registered twice: as a plain-`python3`
run (both model forms on vhdl-bodied accumulators, two-call-site instance independence,
return-width casting, `sim_reset()` re-instantiation, `copy_state=False`, model override
of a normal hw_func, attachment error cases, model-less `vhdl(...)` still raising) and as
`sim_model_convergence_test` under the multi-MAIN runner (`--run 20`), where a checker
MAIN asserts a numpy class model's state advances exactly once per cycle despite being
re-evaluated with mid-cycle-changing wire inputs from a later-queued driver MAIN.

`make_fifo`'s `_FifoFwftModel` is covered by `inst/fifo_test.py` (plain `sim_call`: empty
behavior, FWFT push/pop order, backpressure and overflow-drop at the rounded-up capacity,
same-cycle push+pop ordering, and a multi-cycle reference-model soak against an
independent plain-Python `deque`), `inst/stream_fifo_test.py` and
`inst/stream_auto_pipeline_test.py` (integration through the `stream_t` wrappers — the latter
including a steady-drain and a stall-and-resume backpressure scenario, both checked
against `sim_call(div_inv, x)` as ground truth), `inst/stream_ii1_throughput_test.py`
(one word per cycle through `make_stream_auto_pipeline` at core latencies 0-8 and through
every elastic DSP factory, plus exactly L+5 words admitted against a stalled consumer),
`inst/self_check_stream_auto_pipeline_ii1_test.py` (the same rate and the exact `L+4`
latency, cycle-diffed against GHDL), and `fifo_sim_model_convergence_test`
(`inst/fifo_sim_model_test.py` under `--run 16`), which mirrors
`sim_model_convergence_test`'s pattern to prove the FIFO's deque state doesn't double-push
per cycle under wire convergence.

The RAM model (`ram.make_ram_model_class`) has four kinds of coverage:

- `inst/ram_test.py`: targeted `sim_call` checks, plus seeded soaks against a reference with
  no stage bookkeeping. The reference encodes only that a request's read sees exactly the
  writes of earlier requests.
- `inst/stream_ram_test.py`: the handshake core's stall hold, bubble fill, one write per
  accepted request, and a random-backpressure replay.
- `ram_sim_model_convergence_test` (`inst/ram_sim_model_test.py` under `--run 30`): RAM
  accumulators closed through wires, so every cycle re-evaluates them with stale inputs.
- `inst/self_check_ram_test.py`: the cycle diff against the generated VHDL.

The `pipelinec --sim --run N` § above is covered by `pipelinec_native_sim_test`, which reruns
`global_wires_sim_test.py` through `pipelinec`'s CLI (`pipelinec inst/global_wires_sim_test.py
--sim --comb --run 10`) instead of invoking `pypeline_sim.py` directly — this isolates the
`SIM.SET_SIM_TOOL`/`DO_OPTIONAL_SIM` dispatch wiring from the simulator itself, which the other
`global_wires_sim_test` entry already covers. (Every native_sim-category `pipelinec` invocation
passes `--comb` — without it, `--sim` now triggers a full build first.) The pipelined native
sim § is covered by `native_pipelined_sim_test` (`synth_device_models` in `synth_tests.py`: non-`--comb` build +
latency-emulated native self-checks of `self_check_stream_auto_pipeline_test.py`) and, in the
`native_vs_vhdl_sim` category, `pypeline_sim_debug.py` cycle-diff tests including
`native_vs_vhdl_ap_test` and `native_vs_vhdl_pipelined_main_test`, which MATCH-compare emulated
native sim against real pipelined GHDL for an AUTO_PIPELINE call site and a naturally-pipelined
pure MAIN respectively.

The opt-in Divider QoR harness adds a different end-to-end check: it compiles the exact final
`vhdl_files.txt` after auto-pipelining and verifies stream ordering, bubbles, divide-by-zero,
valid latency, input readiness, and pipeline flush under continuous traffic. It deliberately
does not claim output-backpressure coverage because that fixture has no output-ready port.
See [pypeline_TESTS.md](pypeline_TESTS.md) for its commands and acceptance limits. This is a
generated-VHDL verification tier, not evidence about the native delay-line simulator. The
accepted gate and arithmetic artifacts pass 141 ordered vectors at 31- and 32-cycle latency,
respectively; their timing/cell claims come from immutable remaps of those same VHDL bytes.

```
python3 src/tests/pypeline_tests/native_sim_tests.py            # just the sim tests
python3 src/tests/pypeline_tests/native_sim_tests.py -j 4
python3 src/tests/pypeline_tests/run_all.py --category native_sim
```

Aside from `pipelinec_native_sim_test` above (which exits before elaboration even though it
invokes `pipelinec`), no `pipelinec` elaboration/synthesis happens in this script. See
[pypeline_TESTS.md](pypeline_TESTS.md) for the full category breakdown (`elab`,
`elab_introspect`, `unit`, `synth_*`, `build_report_*`, `native_vs_vhdl_sim`, `known_issues`), the
`run_all.py` CLI, and the `native_vs_vhdl_sim` probe-placement rules.

## History

Why things are the way they are. Entries are keyed by **topic, not date** — when something
changes, revise the entry that owns that topic rather than adding a new one. Keep a fact
here only if it still changes a decision today: an alternative someone would otherwise
retry, or a measurement that is still a live regression reference.

### Feedback convergence passes

Every call once started its `Feedback[T]` values from zero, and every level ran a final
pass, suppressed or not. With unchanged inputs, three nested levels then ran their bodies
3, 8 and 20 times per call, against 2, 3 and 4. A multi-cycle RISC-V core whose stages
nest several levels, with soft comparators in each, simulated more than ten times slower
than with the start values and passes of
[`Feedback[T]` Simulation](#feedbackt-simulation--combinatorial-convergence).

Not done: skipping the final pass of an unsuppressed call whose settled pass suppressed no
side effect. It needs every suppressing call (`sim_print`, `sim_assert`, `sim_finish`,
`sim_wave`, `@sim_output`) to record that it was suppressed, and saves at most one pass of
the outermost level per call.

### A frame for stateless calls

`_sim_type_wrap` once had a stateless fast path. It skipped `sys._getframe`, the
`_sim_inst_stack` push and pop, and `co_positions()`, and it saved ~1.7 s on the vga_donut
benchmark, mostly in `co_positions()`. That figure was measured when every frame capture
called `co_positions()`. Without the frame, two stateful instances that only a stateless
caller told apart shared state
([#382](https://github.com/JulianKemmerer/PipelineC/issues/382)): a stateless function
called twice gave both calls one `Reg`, and two `make_stream_fifo` FIFOs shared one
`make_fifo` model. The fast path was removed for that bug. With `co_positions()` behind
`SIM_TRACE_LOCATIONS`, the frame costs 0.7% in strict mode and 2% in raw mode
([5. One Wrapper per Mode](#5-one-wrapper-per-mode)).

Pushing a frame only for functions that can reach state is not a cheaper fix. Callees
resolve at call time, and operator dispatch can reach a registered stateful
implementation, so decoration time can't decide it. Deciding on the first call that
reaches state gets that first access wrong. Its best case is the fast path's speed, so
the measurement above bounds what it could save.

### Bitwise operator ctype preservation and masking

`SimVal.__and__`/`__or__`/`__xor__` (and their reflected/inverted forms) must both
*preserve* a ctype tag when an operand has one, and *mask* the result to that ctype's
width/signedness — tagging without masking is unsound, because `_sim_cast`'s fast path
(`if type(val) is SimVal and val._ctype is ctype: return val`, used by every struct-field/
typed-local assignment) trusts an existing matching ctype tag without re-checking the
value's range. A `SimVal` combining an out-of-range operand with a correctly-typed sibling
can end up tagged with the *correct* target ctype but an out-of-range value, which then
passes through `_sim_cast` unmasked. Concretely: `o.field = ~some_reg | y` where
`some_reg: Reg[uint1_t]` and `y` is an ordinary correctly-typed `uint1_t` local can leave
`o.field` holding a raw two's-complement `int` instead of `0`/`1` — `~some_reg` is the
operand that loses its masking, `_bitwise_ctype` still picks up `y`'s ctype for the `|`
result (see `_bitwise_ctype`'s own docstring above), and `_sim_cast` trusts that tag
downstream without re-checking the value. This is unrelated to whether `some_reg`'s own
*write* is masked — `_TypedAnnAssignRewriter`'s [Rule 2 tracking of `Reg[T]`
scalars](#_typedannassignrewriter--truncation-at-every-typed-assignment) already
guards that side; this bug is entirely on the *read* side, at the bitwise combine. A
second, independent real instance of this same shape (found separately from the
wireguard one below) is `include/pypeline/dsp/fir_interp.py`'s output-ready computation,
`o.stream_in_if.ready = ~have | last_beat` with `have: Reg[uint1_t]`. This class of bug
produces a recognizable symptom:
native sim disagrees with GHDL only on a bit-manipulated value, because bit-manipulation
primitives (`rotl`, `rotr`, `bswap`, `bit_dup`, `bit_assign`) infer operand width via
`_bit_manip_width`, which falls back to `int(v).bit_length()` when `_ctype` is `None` —
silently narrower than the real type whenever the value has leading zero bits. Found via a
real native-sim-only ciphertext corruption in the wireguard-fpga ChaCha20 port
(`rotl(state[d] ^ a1, 16)` inside `quarter_round` losing its ctype at the `^`, corrupting
every round's output while `chacha20_init`, which uses no bitwise ops, matched GHDL
exactly). Bisecting with matched `sim_print` probes between `pypeline_sim.py` and
`pipelinec --comb --sim --cocotb --ghdl` at successively earlier points in the call chain is
the general technique for localizing this class of divergence.
