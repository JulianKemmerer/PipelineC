# Pypeline Byte-Stream & Struct Framing Library

The library source lives in `include/pypeline/stream/` (same directory as this guide)
and `include/pypeline/axi/type_axis.py`.

For memory-backed request/response streams, `stream_ram.make_stream_auto_pipeline_ram`
wraps an automatically pipelined BRAM in independent response FIFOs and registered
credits. Its port interfaces match `make_stream_ram`, while accepted requests keep
advancing during downstream stalls. See the [auto-pipelined RAM guide and bank-tree
diagram](../../../docs/AUTO_PIPELINE_DESIGN.md#8-auto-pipelined-ram).

For valid-only branches that complete independently, see
[Completion joins](#completion-joins-make_valid_join) below.

This is the pypeline answer to "I have a `@struct` on one side and bytes on the other."
It replaces old PipelineC's `include/stream/serializer.h`,
`include/stream/deserializer.h` and the conversion macros in `include/axi/axis.h`
(`type_byte_serializer`, `type_byte_deserializer`, `axis_packet_to_type`,
`axis_to_type`, `type_to_axis`, `axis_max_len_limiter`).

Four layers, each usable on its own:

| Layer | Module | Converts |
|---|---|---|
| Layout | `pypeline.make_type_to_bytes` / `make_type_from_bytes` | a value ↔ a fixed `uint8_t[N]`, combinationally |
| Element streams | `stream/serializer.py`, `stream/deserializer.py` | a value ↔ keep-tagged beats, with valid/ready |
| Typed streams | `stream/type_byte_stream.py` | a struct stream ↔ a byte stream |
| Framing | `axi/type_axis.py` | a struct stream ↔ AXI-Stream frames |

And the software side — `pypeline.type_to_bytes` / `type_from_bytes` — produces the
*same* bytes in plain Python, so a host program with `readStream`/`writeStream`
functions can build and parse whatever the hardware sends.

## The shortest useful example

```python
from typing import NamedTuple
from pypeline import MAIN, struct, uint8_t, uint16_t, uint32_t, type_to_bytes
from axi.type_axis import make_axis_to_type, make_type_to_axis

@struct
class hdr_t(NamedTuple):
    version: uint8_t
    length:  uint16_t
    flags:   uint32_t          # 7 bytes -- deliberately not a multiple of 4

rx = make_axis_to_type(hdr_t, 4)    # AXIS frames -> hdr_t values
tx = make_type_to_axis(hdr_t, 4)    # hdr_t values -> AXIS frames

@MAIN
def rx_top(axis_in_if: rx.axis_if_t.fwd_t, stream_out_if: rx.out_fb_t) -> rx.return_t:
    return rx(axis_in_if, stream_out_if)

@MAIN
def tx_top(stream_in_if: tx.in_if_t.fwd_t, axis_out_if: tx.axis_fb_t) -> tx.return_t:
    return tx(stream_in_if, axis_out_if)
```

On the software side, the exact bytes that design puts on the wire:

```python
raw = type_to_bytes(hdr_t, hdr_t(version=0xAB, length=0x1234, flags=0xDEADBEEF))
# b'\xab\x34\x12\xef\xbe\xad\xde'   -- 7 bytes, packed little-endian
```

## Layout

Packed and unpadded — **not** C's natural alignment. Each leaf scalar rounds up to a
whole byte (a `uint3_t` field takes one byte), fields and array elements pack
back-to-back in declaration order, and `endian` (default `"little"`) sets the byte order
*within* each multi-byte leaf. `byte_length(t)` is the "sizeof". `@enum` leaves are
supported; arrays *of* enums are not expressible in pypeline (wrap the enum in a struct).

This is the same layout old PipelineC's `C_TO_LOGIC.py` generated C headers for, so a design
ported from there stays wire-compatible.

## Choosing options

`align`, `padding` and `on_eod`/`on_runt` are the three knobs that matter. Short version:

| If you are... | Use |
|---|---|
| Sending one struct per Ethernet frame / packet | `frame="one_per_packet"` (the default) — the built-in length limiter drops the frame's min-size padding for you |
| Batching several structs into one frame | `frame="many_per_packet"`, plus either `structs_per_packet=k` or your own `eod[0]` on the last value |
| Worried about truncated/corrupt frames | leave `on_runt="discard"` (the default) and watch the `.runt` output |
| Sure your struct divides the bus width, and want that enforced | `padding="exact"` — it fails at build time if it ever stops being true |
| Hitting a combinational-loop problem through the ready path | `registered_ready=True` on the deserializer, at one bubble cycle per value |

`on_runt="ignore"` exists only to reproduce the old PipelineC behaviour, where a single
short frame permanently desynced the struct boundary for every frame after it. Do not
use it in new designs.

## Padding, and why nothing deadlocks any more

A struct whose byte length is not a multiple of the bus width ends in a **partial beat**,
whose `keep` gives the real byte count. Padding is expressed in `keep`, never written
into the data. So `byte_length(t) == 7` on a 4-byte bus is two beats, the second with
`keep == [1, 1, 1, 0]`.

The old macros had no such path: `deserializer.h:41` and `serializer.h:42` compared their
counters for *equality* with the target, so a non-divisible size stepped straight over it
and the stream wedged forever, silently. Here that case either works (`padding="pad"`,
the default) or raises `ValueError` while the design is being imported
(`padding="exact"`), naming both sizes and how to fix it.

## Throughput

Both the serializer and the deserializer are bubble-free: an output drains and an input
beat is accepted on the same cycle, so N values of B beats each stream in N·B cycles plus
one to fill. Worth knowing because the old deserializer was *not* — its `ready` was gated
on the output register being empty, costing one cycle per value, which halves throughput
whenever a value is a single beat wide (a 4-byte struct on a 4-byte bus, say).
`registered_ready=True` restores the old behaviour if a design needs the combinational
`ready` path broken.

## Handshaking and ports

Everything here uses the standard pypeline conventions: `@interface` port halves paired
by name (`stream_in_if`/`stream_out_if`, or `axis_in_if`/`axis_out_if`), `.fwd_t` on the
argument side for an input and `.fb_t` as its return-struct field; an output
reverses those roles. Every HDL factory returns the function itself, with its
complete result type at `.return_t`. Each returned function carries its interfaces as attributes
(`.in_if_t`, `.out_if_t`, `.axis_if_t`, `.in_fb_t`, `.out_fb_t`, `.axis_fb_t`, plus
`.t`, `.n_bytes` and the sizes), so a caller never has to rebuild a type to declare a
port.

**Resets.** Every block resets with its caller's `@MAIN`
([Resets](../../../docs/pypeline_guide.md#resets)): under `reset_registers="all"` a
reset returns it to its power-up state, with nothing valid on its output and its FIFOs
empty (a stream RAM keeps its contents and cancels its requests); under the default
`"requested"` nothing in it resets. A reset drops a transfer in its cycle. The native
AXI-Stream models in `axi/axis_sim.py` take the reset each cycle
(`ConvergedAxisSimSource.commit(ready, reset=)`, `ConvergedAxisSimSink.step(...,
reset=)`): no transfer counts during it, and a frame cut by it is sent again whole.
A reset also loses whatever the DUT held, so a testbench that resets mid-run sends
those frames again itself: `ConvergedAxisSimSource.in_frame()` says a frame is part way
in, `.clear()` forgets the frame in flight and the queue, and `Scoreboard.clear()` the
pending expectations, before the lost frames are sent and expected again in order.

## Tests

| File | Covers |
|---|---|
| `src/tests/pypeline_tests/inst/serdes_test.py` | base serializer/deserializer: sizing, handshake, keep, all three `on_eod` policies, bubble-free throughput |
| `type_byte_stream_test.py` | struct ↔ byte stream, and that the wire bytes equal `type_to_bytes` |
| `axis_max_len_limiter_test.py` | the length limiter, one named regression per old `axis.h` defect |
| `type_axis_test.py` | all four AXIS variants |
| `self_check_type_axis_test.py` | the whole path through real GHDL, cycle-diffed against native sim |
| `type_bytes_sw_test.py` | the software helpers, cross-checked against the generated hardware |
| `host_types_test.py`, `host_types_build_test.py` | the generated standalone host module, run where Pypeline cannot be imported |
| `valid_join_test.py` | named heterogeneous branches, homogeneous branch arrays, independent arrivals, sustained II=1, bounded overflow, clock-enable pauses and reset drain; native/GHDL cycle parity |

## Completion joins: `make_valid_join`

```python
from stream.valid_join import make_valid_join

join = make_valid_join({"metadata": metadata_t, "response": response_t}, depth=32)
# join(metadata=metadata, response=response, valids=[metadata_valid, response_valid], rst=rst)
# -> result_t{metadata, response, valid, overflow}

same_type_join = make_valid_join((sample_t, sample_t), depth=32)
# same_type_join(data=[sample0, sample1], valids=[valid0, valid1], rst=rst)
# -> result_t{data: sample_t[2], valid, overflow}
```

A mapping names each branch, for branches of different types; a sequence of one type
makes the branches the array `data`. Either way, `valids` holds one valid bit per branch
in declaration order, whatever order keyword arguments come in. A sequence's types may
come from separate calls of a type factory when their hardware type names match.
Branch names are distinct ASCII identifiers; the factory rejects a name that collides,
once converted to VHDL, with another branch or with its own signals (`valids`, `rst`, the
FIFO results, ...).

Each branch supplies one word per transaction, in the same order. The helper
queues each branch independently, emits when every head is valid, and pops all
heads on that clock, capturing the result into an output register. Queue
**responses as well as metadata**: a one-cycle ROM
can respond before a metadata FIFO exposes its first word. Two or more branches
may have different types and completion times. Sustained throughput is one joined
result per enabled clock; a conditional call freezes FIFO reads and writes too.
The output register cuts BRAM clock-to-output paths before downstream arithmetic;
joining adds three enabled clocks after the last arriving branch (two for the
FIFO head and one for the result register), independently of upstream latency.

This is a **valid-only** boundary: downstream always accepts, and upstream cannot
be stalled. `depth` is a capacity bound on unmatched words in each branch, not a
latency setting. FIFO memory rounds up to a power of two and has a separate
output word. Leave room for FIFO warm-up; a full memory cannot accept a write
on the same clock that a pop frees a location. Overflow latches `.overflow` and
asserts in simulation because losing a word destroys all later pairing.

Reset blocks input writes/output and drains each FIFO independently, including
an unmatched head; it does not add a FIFO flush/reset primitive. Hold reset
through upstream pipeline draining and queue emptying, then restart all branches
in the same transaction epoch. Feed `.overflow` into the design's error path.
The PDW example uses this helper for candidate/frequency pairing and its parallel
measurements; NCO, atan2 and logarithm ROMs use it for their sidebands/results.

To measure a stream design's throughput, latency and bottlenecks in simulation, see the
[stream performance library guide](pypeline_stream_perf_guide.md).

**See also:** [the main guide's Byte-Stream Serialization section](../../../docs/pypeline_guide.md#byte-stream-serialization-make_serializer--make_deserializer) ·
[Struct ↔ AXI-Stream](../../../docs/pypeline_guide.md#struct--axi-stream-make_axis_to_type--make_type_to_axis) ·
[Struct/type ↔ bytes conversion](../../../docs/pypeline_guide.md#structtype--bytes-conversion)

One thing that falls out of using any of these factories: because they all reach
`make_type_to_bytes`/`make_type_from_bytes` underneath, a design that streams a struct
also gets a standalone Python module for the host on the other end of the wire, written
to `<out_dir>/software/pypeline_host_types.py` by every build — no design change needed. See
[Host Type Export Declarations](../../../docs/pypeline_guide.md#host-type-export-declarations).
