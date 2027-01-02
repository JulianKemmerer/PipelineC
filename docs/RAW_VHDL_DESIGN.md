# Raw VHDL leaf generation and split semantics

`src/RAW_VHDL.py` renders the built-in, leaf-most operations used by both the
C and Pypeline front ends. A raw leaf has no submodule instances: its VHDL
generator is the final authority on whether registers can divide its logic,
can only stand before or after the operation, or are illegal.

This document describes that lowering contract. The
[scheduler](AUTO_PIPELINE_DESIGN.md#9-registers-by-schedule) decides which leaves are
divided; how slices become stages and entities is documented in
[`AUTO_PIPELINE_DESIGN.md`](AUTO_PIPELINE_DESIGN.md) and
[`VHDL_DESIGN.md`](VHDL_DESIGN.md).

> **Reference, not a logbook.** Describe the system as it is now, in the present
> tense. No dated entries, no session write-ups — `git log` is the change record.
> When behavior changes, edit the affected section in place; when the *reason* is
> worth keeping, revise the matching entry in this file's `History` section, if it
> has one, rather than appending a new one. See
> [documentation conventions](pypeline_DESIGN.md#documentation-conventions).

## Table of Contents

- [Dispatch](#dispatch)
- [Slices and stages](#slices-and-stages)
- [Genuine bit-internal splits](#genuine-bit-internal-splits)
- [Packed MUX bit chunks and one-logic-level leaves](#packed-mux-bit-chunks-and-one-logic-level-leaves)
- [Operation-boundary lowering](#operation-boundary-lowering)
- [Invariants and tests](#invariants-and-tests)

---

## Dispatch

`GET_RAW_HDL_WIRES_DECL_TEXT` and
`GET_RAW_HDL_ENTITY_PROCESS_STAGES_TEXT` dispatch from a `Logic.func_name` to
the generator for unary and binary operators, accumulators, muxes, memories,
bit manipulation, constant references and shifts, and casts. The split-kind
classification deliberately mirrors this dispatch. A new raw operator is not
complete until its classification and generator agree.

Raw VHDL passthrough supplied by a user is a different feature. It is treated
as an opaque implementation boundary rather than one of the built-in leaves
described here.

## Slices and stages

`TimingParams._slices` contains register placements local to one entity. A
leaf with `N` slices has latency `N` clocks and `N + 1` combinational stages.
The floating-point values identify relative positions for entity
hashing, but their exact meaning depends on the split kind below.

`GET_LEAF_SPLIT_KIND` is the shared legality source for the scheduler and the
generators:

| kind | current operations | generated structure |
|---|---|---|
| `SPLIT_KIND_BITS` | `PLUS`, `MINUS`, `EQ`, `NEQ`, `GT`, `GTE`, `LT`, `LTE`, accumulator | genuinely partitions the operator's bit work across stages |
| `SPLIT_KIND_MUX_BITS` | every built-in mux | partitions the packed output bits across stages |
| `SPLIT_KIND_1LL` | bitwise `AND`/`OR`/`XOR`, `NOT`, `NEGATE`, multiply | keeps the whole operation in one stage and moves registers to its boundaries |
| `SPLIT_KIND_NONE` | zero-delay bit manipulation, casts and other unsupported interiors | accepts no pipeline slice |

These are implementation facts, not estimates. Timing measurements may
change what the scheduler prefers, but may not override a
generator's legal structure.

## Genuine bit-internal splits

`GET_BITS_PER_STAGE_DICT` divides the operator width as evenly as possible
across `len(_slices) + 1` chunks; the values in `_slices` select no bits.
`GET_EQUAL_WIDTH_BIT_BOUNDARIES` is the shared, side-effect-free source for
those emitted boundaries: the scheduler prices the pieces it gives, and writes
them into `_slices` as fractions of the width. Equal-width chunks minimize the widest
stage for the current carry/comparison generators.

`GET_LEAF_BIT_WIDTH` gives the scheduler the same effective packed width the
generators use. Binary arithmetic is sized from its inputs, so a widened carry
output is not mistaken for another splittable operand bit. An `N`-bit
operation has at most `N - 1` useful internal registers. The scheduler
never uses more pieces than bits, and
`GET_BITS_PER_STAGE_DICT` raises an error for an interior
zero-bit stage. Leading or trailing zero-bit work can be meaningful when it
represents an operation-boundary register; an empty stage in the interior is
padding and is not legal.

The two-stage, two-input-bit unsigned `PLUS` case uses a carry-prefix lowering.
Stage 0 registers both bits' propagate/generate values and the low result bit;
stage 1 combines the registered upper prefix with the registered low carry.
The ordinary one-bit-at-a-time lowering left a complete full-adder path in the
second stage, so splitting the leaf did not shorten its critical path. This
specialization changes neither the arithmetic nor the requested latency and
is independent of the target clock, device, and multiplier source shape.
Unsplit additions and all wider/chunkier additions retain the existing
inferred-add lowering. The additional prefix fields are part of the normal raw
leaf pipeline record, so hashing and stage transfer include them exactly like
the existing carry and partial-result fields.

A split `MINUS` takes the carry of the bits below a piece in one of two forms
(`_MINUS_PIECE_TEXT`), decided by `SYN.TOOL_USES_YOSYS()`. Yosys builds the third
operand of `left - right - carry` as a full row of logic in front of the carry
chain, so in its flows the carry is one extra low bit of a single subtract:
`(left & '0') - (right & carry)`, halved. A small design around one 32-bit
subtract split in two takes 76 instead of 88 LUTs on an iCE40 that way, 44
instead of 59 on an XC7 part and 11 instead of 41 on an ECP5; on sky130 the
longest stage falls from 3.66 to 3.11 ns with 2% less logic area. Vivado folds
the third operand into the carry chain itself, so the other tools keep it. A
piece with no bits below it has no carry and is the same in both forms, which
keeps unsplit subtracts and their cached delays unchanged. Split `PLUS` leaves
and the accumulator need neither: Yosys folds an unsigned carry in.

## Packed MUX bit chunks and one-logic-level leaves

Every built-in MUX uses `SPLIT_KIND_MUX_BITS`. Its width is the packed width
defined by `c_structs_pkg`, recursively covering integers, floats, enums,
arrays, structs, and nested combinations. A MUX with one or more local slices
emits only the selected packed bit chunk in each stage and carries the partial
result through the normal leaf pipeline record. This is a genuine logic split:
each stage's one-bit select drives only its chunk rather than the complete
output bank.

Unsigned, signed, and plain `std_logic_vector` data retain the direct vector
lowering. For a composite or named user type, stage 0 converts both alternatives
with the generated `<type>_to_slv` function, the stages select their assigned
SLV ranges, and the final stage reconstructs the result with
`slv_to_<type>`. The condition, packed alternatives, and partial packed result
are ordinary pipeline-record fields, so the normal wire-alignment machinery
carries them across the leaf stages. The conversion preserves the canonical
`c_structs_pkg` field/element packing order; the splitter does not invent a
second type layout.

The scheduler splits a MUX, of any data type, only where the tool's delays depend on
its width ([Limits of the scheduler](AUTO_PIPELINE_DESIGN.md#limits-of-the-scheduler)).

The repeated `stage_for_1ll`/`stage_for_op` generators put all of a 1LL
operation in exactly one stage. With one slice, the fraction chooses which
side of the operation is registered. With two slices, the operation sits
between input and output registers. A third slice cannot shorten the logic. The
scheduler gives these leaves no slices at all: it registers between two operators by
starting the second one a stage later. MUXes do not use this generator
path once pipelined; they use the packed-bit lowering above.

## Operation-boundary lowering

A register between two operators is no leaf's business. The caller holds the second
operator until the next stage (`TimingParams._submodule_to_start_stage`), and the
pipeline map registers what drives it, along with any other live wire that has to
stay aligned.

This distinction is important for ordinary user code. A user need not write
helper functions that are approximately one stage long: elaboration already
turns operations in a flat expression or statement sequence into instances,
and any of them can be the first of a stage. Source hierarchy is not a requirement
for finding stages.

## Invariants and tests

Fast tests under `src/tests/pypeline_tests/inst/` cover leaf split
classification, width caps, equal-width allocation, composite SLV
conversion/reconstruction, the two-stage two-bit carry-prefix structure, and
the absence of padding-only interior stages. `split_minus_test.py` compares split
and unsplit subtracts in GHDL, in both forms of the carry. Any
new generator or classification change should add both structure assertions
and a generated-VHDL elaboration/simulation case. Real sky130 comparisons are
opt-in benchmarks because they are too expensive for the normal unit suite.
