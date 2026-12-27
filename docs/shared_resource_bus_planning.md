# Shared Resource Bus Planning

This is the plan for Pypeline's shared resource bus: a library that lets several hosts
share one device through valid/ready request and response streams, as PipelineC's
[shared resource bus](https://github.com/JulianKemmerer/PipelineC/wiki/Shared-Resource-Bus)
does. Its first user is StreamSoC's DDR3 memory, which six hosts share
([gap 2](pypeline_stream_soc_gaps.md#2-shared-resource-bus-and-axi-memory-mapped-library)
of the StreamSoC port). When a phase lands, its entry leaves [Phases](#phases), with any
text here that no later phase uses.

New names in the code below are proposals. Statements about current behavior come from
the source or from the [spikes](#spikes), small designs kept outside the repository. The
spikes ran in simulation, and three were synthesized with Yosys for their area. The DDR3's
rates are from a simulation of the MIG's own Verilog. Nothing was placed or ran on a board.

This document is temporary. The CPU's memory test ends the work on the bus alone, and
StreamSoC, with its several hosts, comes next. [Its document](pypeline_stream_soc_gaps.md)
then becomes the plan and takes over what is left here ([Phases](#phases)).

## Table of Contents

- [What a design looks like](#what-a-design-looks-like)
- [Goal and scope](#goal-and-scope)
- [Principles](#principles)
- [How the PipelineC bus works](#how-the-pipelinec-bus-works)
  - [Types and declaration](#types-and-declaration)
  - [Arbitration in C](#arbitration-in-c)
  - [Hosts and devices](#hosts-and-devices)
  - [StreamSoC's DDR3 bus](#streamsocs-ddr3-bus)
  - [What to keep and what to change](#what-to-keep-and-what-to-change)
- [Interfaces](#interfaces)
  - [Which way things run](#which-way-things-run)
  - [Which name goes where](#which-name-goes-where)
  - [Wires, instance ports and FIFO ends](#wires-instance-ports-and-fifo-ends)
- [The bus on one clock](#the-bus-on-one-clock)
  - [Bus types](#bus-types)
  - [The host table](#the-host-table)
  - [The arbiter](#the-arbiter)
  - [Slow hosts](#slow-hosts)
  - [Buffers for timing](#buffers-for-timing)
  - [Full rate](#full-rate)
  - [Whose response it is](#whose-response-it-is)
  - [Assembling a bus by hand](#assembling-a-bus-by-hand)
- [Several clocks](#several-clocks)
  - [With no change to the design](#with-no-change-to-the-design)
  - [Throughput or area](#throughput-or-area)
  - [By hand](#by-hand)
  - [Testing several clocks](#testing-several-clocks)
- [Devices](#devices)
  - [Inside or outside](#inside-or-outside)
  - [A shared RAM](#a-shared-ram)
  - [The MIG's AXI pins](#the-migs-axi-pins)
  - [The MIG's reset](#the-migs-reset)
  - [The memory test](#the-memory-test)
  - [The DDR3's rate](#the-ddr3s-rate)
  - [A pipeline shared as a resource](#a-pipeline-shared-as-a-resource)
- [Hosts](#hosts)
  - [The CPU window](#the-cpu-window)
  - [Sending requests and moving data](#sending-requests-and-moving-data)
- [Room for later](#room-for-later)
  - [AXI bursts as AXI-Stream](#axi-bursts-as-axi-stream)
- [Fix first](#fix-first)
  - [Code today and after each fix](#code-today-and-after-each-fix)
- [Compiler features](#compiler-features)
  - [Code today and after each feature](#code-today-and-after-each-feature)
- [Spikes](#spikes)
- [Phases](#phases)
- [Deferred](#deferred)

## What a design looks like

```text
             host_if_t   +--------------- the bus ----------------+   dev_if_t
 +-----+   requests      |                                        |
 | cpu |---------------->|--> next transfer --+                   |
 +-----+                 |                    |    +---------+    |   requests + host's id   +--------+
 +-----+                 |                    +--->| arbiter |----|------------------------->|        |
 | gpu |---------------->|--> next transfer --+    +---------+    |                          | device |
 +-----+                 |                                        |                          |        |
 +-----+   responses     |                         +---------+    |   responses + same id    | (RAM,  |
 | cpu |<----------------|<-- buffer <--------+----| route   |<---|--------------------------|  DDR3) |
 +-----+                 |                    |    | by id   |    |                          +--------+
 +-----+                 |                    |    +---------+    |
 | gpu |<----------------|<-- buffer <--------+                   |
 +-----+                 |                                        |
                         +----------------------------------------+
```

Each host is drawn twice here, for its requests and its responses. Reads and writes each have
an arbiter like this one.

Imports are left out of the code. The hosts are the fields of one port of the bus, `hosts_if`.
A device can be inside the bus, which then has no other port. A bus on one clock is a function
that a `@MAIN` calls, with the wires it connects:

```python
sqrt_bus_types = shared_bus.make_bus_types("sqrt", {"calc": channel({"x": float_t}, {"y": float_t})})

# Two hosts share one square root, which the bus pipelines
sqrt_bus = shared_bus.make_bus(
    sqrt_bus_types,
    {"power": sqrt_bus_types.host_calc_if_t, "gpu": sqrt_bus_types.host_calc_if_t},
    device=float_sqrt,
)

@MAIN(cpu_clk)
def shared_sqrt():
    sqrt_bus(hosts_if=sqrt_bus.hosts_if_t(power_if=power.sqrt_if, gpu_if=gpu.sqrt_if))
```

Or the design joins the device to the bus, as with StreamSoC's DDR3, whose controller is
an IP core outside the generated VHDL. Hosts on several clocks use this bus, so it is a
global instance:

```python
# ddr_types.py
ddr_bus_types = shared_bus.make_bus_types("ddr", {
    "write": channel({"req": axi_write_req_t, "data": axi_write_data_t}, {"resp": axi_write_resp_t}),
    "read": channel({"req": axi_read_req_t}, {"data": axi_read_data_t}),
})

# gpu.py: a host that owns its port and knows nothing else about the bus
ddr_if: Wire[ddr_types.ddr_bus_types.host_posted_write_if_t]

# shared_ddr.py: the SoC's DDR3 module
DDR_HOSTS = {
    "cpu": ddr_bus_types.host_if_t,              # reads and writes
    "gpu": ddr_bus_types.host_posted_write_if_t, # writes, and drops the responses
    # Reads, ahead of the others. Its FIFO has room for all it asks for
    "vga": host(ddr_bus_types.host_read_if_t, priority=1, always_ready=True),
}
ddr: Inst[shared_bus.make_bus(ddr_bus_types, DDR_HOSTS, dev_latency=mig.LATENCY, optimize="area")]

@MAIN(cpu_clk)
def connect_hosts():
    INTRF_ASSIGN(ddr.hosts_if.cpu_if, cpu.ddr_if)    # five streams in one line
    INTRF_ASSIGN(ddr.hosts_if.gpu_if, gpu.ddr_if)

@MAIN(ui_clk)
def vga_reader():                                    # a host can also use its port directly
    ddr.hosts_if.vga_if.req_if.stream.data.araddr = next_addr
    ddr.hosts_if.vga_if.req_if.stream.valid = fifo_has_room
    if ddr.hosts_if.vga_if.req_if.xfer():
        ...

@MAIN(ui_clk)
def connect_device():
    INTRF_ASSIGN(mig.mem_if, ddr.dev_if)             # the MIG's AXI pins, in a module of their own
```

`ddr` has `hosts_if`, with a port per host in it, and, for a device outside, `dev_if`. The
arbiters, response buffers and clock crossings are inside it, and none of them shows at a port.

The same source builds on one clock or on several:

| | One clock | Several clocks |
|---|---|---|
| The bus | `ddr: Inst[make_bus(...)]` | the same line |
| Host and device code | uses `ddr.hosts_if.cpu_if`, `ddr.dev_if` | the same code |
| What the user changes | | the clocks that the `@MAIN`s name |
| What the compiler adds | the bus's `@MAIN` | a `@MAIN` on each clock and async FIFOs between them |

By default each host port on another clock crosses by itself, so that crossings never limit
the hosts. With `optimize="area"`, as here, the bus has fewer FIFOs, and the hosts of one
clock share one transfer per cycle. That is enough for StreamSoC until its writers use bursts
([Throughput or area](#throughput-or-area)). The ports are the same.

The last row is a compiler feature, [CF4](#compiler-features). It lands before the first
design that puts the bus on two clocks. The call with whole ports in `shared_sqrt` is another,
[CF6](#compiler-features), and lands before the bus.

## Goal and scope

A shared resource bus connects several hosts to a device. Hosts send requests, an arbiter
passes them to the device one at a time, and each response goes back to the host that
asked.

The users, counted:

- **StreamSoC's DDR3:** six hosts in three clock domains and one device port, the Xilinx
  MIG's AXI port ([StreamSoC's DDR3 bus](#streamsocs-ddr3-bus)). No other design needs
  the bus yet.
- **A memory test** in hardware, C's
  [`axi_ddr_host_fsm_style.c`](../examples/shared_resource_bus/axi_ddr/axi_ddr_host_fsm_style.c),
  is the first user of the bus, on a block RAM and then on the DDR3. The RISC-V example's
  firmware tests the same memories after it.
- **A pipeline or RAM shared by several hosts** (`examples/shared_resource_bus/` in C).
  `device=` covers it. No Pypeline design needs it yet, so an example of a shared pipeline
  comes after StreamSoC's hosts.
- **StreamSoC's buttons** sit behind a small register device in C. The memory map's
  register banks replace it, so they need no bus.

The plan covers the language work that the bus and StreamSoC's port need first, the
generic bus with its device inside or outside, its use on one clock and on several, the
AXI payloads and MIG pins, and the CPU's window onto the bus. It describes what StreamSoC's
hosts need of the bus, and [their own port](pypeline_stream_soc_gaps.md) follows it.

Three things get a place in the API and no hardware: more than one device, channels with
more than one response, and bursts ([Room for later](#room-for-later)).

## Principles

- **No workarounds in the source.** A fix or a compiler feature that would change how the
  library, a host or a device is written lands before that code ([Fix first](#fix-first)),
  so that StreamSoC's port isn't revisited later.
- **One thing to drop in, made of parts.** A bus is one `@hw_func`. The arbiters and devices
  inside it are library functions that a design can also instantiate and join itself.
- **Functions in a `@MAIN` first, global instances where they are needed.** A `@MAIN` that
  calls functions on global wires shows the order of assignments and where data flows. An
  `Inst` is for what several modules or clocks must reach: a clock crossing, and StreamSoC's
  DDR3 bus, which is one from the start since it ends up on several clocks.
- **Ordinary Pypeline, that shows users how to write it.** No Pypeline source is generated from
  strings. Where a design chooses the ports, the factory varies their types: the hosts are the
  fields of one port, made from [the host table](#the-host-table).
- **Hosts use `host_if_t`, devices serve `dev_if_t`,** always
  ([Which way things run](#which-way-things-run)). So a device can be inside the bus or
  outside, and a RAM can stand in for the DDR3.
- **The device never waits for the bus.** Whenever some host has a transfer, the device is
  offered one ([Full rate](#full-rate)). Only an option that a design sets gives this up.
- **Wires, instance ports and FIFO ends are interchangeable.** All three hold a whole
  interface, have the same members and connect in the same ways. Code that
  uses a stream doesn't show whether a wire or a FIFO is behind it
  ([the table](#wires-instance-ports-and-fifo-ends)).
- **Any interface, not only streams.** The language features here work for every
  `@interface`: credits, plain fields and flags too. Only a clock crossing needs valid/ready
  streams, since it is made of FIFOs.
- **Clocks are not part of the design's shape.** Moving a host to another clock changes
  the clock its `@MAIN` names and nothing else. So the design that is tested on one clock, in
  simulation and on the board, is the one that then runs on several.
- **The bus is library code.** The compiler knows nothing about buses
  ([Compiler features](#compiler-features)).
- **Only what is used is built.** A bus has the channels its design declares, a host's
  port has the streams that host uses, and no field is there to be tied off.
- **Do as StreamSoC does unless this plan says otherwise**
  ([What to keep and what to change](#what-to-keep-and-what-to-change)).
- **Lead back to PipelineC.** The docstring of each library piece and ported host names and
  links the C function, macro or file it replaces. The library's guide has a table of C names
  and what became of them, and it and the examples' READMEs link the wiki's pages:
  - [Shared Resource Bus](https://github.com/JulianKemmerer/PipelineC/wiki/Shared-Resource-Bus)
    and its [old graphics demo](https://github.com/JulianKemmerer/PipelineC/wiki/Shared-Resource-Bus-Old-Graphics-Demo)
  - [Streams and Handshakes](https://github.com/JulianKemmerer/PipelineC/wiki/Streams-and-Handshakes)
  - [StreamSoC](https://github.com/JulianKemmerer/PipelineC/wiki/Example:-StreamSoC)
- **Tested like other libraries:** native simulation, GHDL for the generated VHDL, and a
  synthesis test for each reusable block and for the composed top
  ([library rules](../include/pypeline/AGENTS.md#writing-pypeline-designs-and-libraries)).

## How the PipelineC bus works

PipelineC's bus, described on the
[wiki](https://github.com/JulianKemmerer/PipelineC/wiki/Shared-Resource-Bus), is about 4,500
lines of C headers:
[`shared_resource_bus.h`](../include/shared_resource_bus.h) (types, arbiters, host
helpers), [`shared_resource_bus_decl.h`](../include/shared_resource_bus_decl.h) (one bus
instance), [`multi_host_clk_shared_resource_bus_decl.h`](../include/multi_host_clk_shared_resource_bus_decl.h),
[`shared_resource_bus_pipeline.h`](../include/shared_resource_bus_pipeline.h) and the
AXI library [`axi/axi_shared_bus.h`](../include/axi/axi_shared_bus.h).

### Types and declaration

The bus always has AXI's five channels, each with a payload, an `id`, a `valid` and a
`ready`. The payloads are the user's types; the AXI library's are:

| Channel | Driven by | AXI payload |
|---|---|---|
| Write request | host | `axi_write_req_t`: `awaddr`, `awlen`, `awsize`, `awburst` |
| Write data | host | `axi_write_data_t`: `wdata[4]`, `wstrb[4]`, and a `last` beside it |
| Write response | device | `axi_write_resp_t`: `bresp` |
| Read request | host | `axi_read_req_t`: `araddr`, `arlen`, `arsize`, `arburst` |
| Read data | device | `axi_read_data_t`: `rdata[4]`, `rresp`, and a `last` beside it |

`SHARED_BUS_TYPE_DEF` groups them by direction into two structs, `<name>_host_to_dev_t`
and `<name>_dev_to_host_t`. The header warns: "User cannot use IDs (only used internally
by arb), and bursts are not supported yet (1 cycle tlast=1 xfers only)".

A design declares a bus by `#define`-ing its name, types and port counts and including
`shared_resource_bus_decl.h`, which expands to:

- **One pair of wires for all hosts,** written as `host_to_dev(bus, domain)` and read as
  `dev_to_host(bus, domain)`. `#pragma INST_ARRAY` gives each function instance that
  writes the pair its own element of an array, so a host never names a port number.
- **Five clock-crossing FIFOs per host port,** 16 deep ("min is 16 due to Xilinx XPM
  FIFO"), with a wiring `@MAIN` on each side. They are declared by macros repeated for up
  to 128 ports, since "INST_ARRAY doesnt support async fifos". On one clock the same
  declarations build synchronous FIFOs.
- **In-flight limits.** `SHARED_BUS_ASYNC_FIFO_HOST_WIRING_PIPELINED` counts the transfers
  in flight of each request stream of a port, and stops that stream at the FIFO depth.
  Responses then always have room, and a slow host never stalls the device.

`multi_host_clk_shared_resource_bus_decl.h` repeats this for up to two host clock
domains.

### Arbitration in C

`SHARED_BUS_ARB_PIPELINED` instantiates `<bus>_dev_arb_pipelined(from_devs[], from_hosts[])`
in the design's device-side `@MAIN`. "Pipelined" means several transfers in flight.

- Each device port has a read selection and a write selection, both registers, in front of
  combinational muxes. Each moves round robin, one port per cycle, and stays on its host
  while no other host has a request.
- The selected host's request goes to the device with the host's port number as its `id`.
  Responses go back by id.
- A write holds one host for its request and its data word once either has gone through
  (`wr_req_done`, `wr_data_done`). If the data word is late, the device waits. These two
  flags are shared by all device ports, so they work for one device port only.
- The write selection looks only at `write.req.valid`. A host that sent its data word
  first and waited for it to be taken could wait forever; StreamSoC's hosts don't.
- The write selection, and `rd_pri_port_arb`'s, can move to another host after the device
  has seen a request and before it accepts it. AXI requires an offered request to stay.

### Hosts and devices

- **Per-cycle helpers:** `_write_start_logic`, `_write_finish_logic` and their read
  versions, small FSMs a host uses every cycle. A write's data word is offered once its
  address has been taken.
- **Blocking calls** `<bus>_read(addr)` and `<bus>_write(addr, data)`, for functions that
  wait with `__clk()`. StreamSoC doesn't use them.
- **Data movers:** `u32_stream_to_axi_writes` turns descriptors (`addr`, `num_words`) and
  a stream of 32-bit words into writes. `axi_reads_to_u32_stream` is the reverse; its only
  user, `i2s/hardware/i2s.c`, is no longer part of StreamSoC.
- **`rd_pri_port_arb`,** a 2:1 arbiter after the main one. Reads from the priority port
  (VGA) go first and carry id `0xFF`.
- **`axi_shared_bus_dev_ctrl_pipelined`** copies the bus's fields into the MIG's AXI
  structs. The top level has those structs as ports, and a process in
  [`board.vhd`](../examples/arty/board.vhd) converts each field again to the MIG's
  `std_logic_vector`s.
- **`xil_mem_rst_done`** says that the MIG is out of reset and calibrated. C's memory test
  waits for it ([The MIG's reset](#the-migs-reset)).
- **`shared_resource_bus_pipeline.h`** puts a pipeline behind a bus: arguments go out as
  read requests and results come back as read data. The write channels are `uint1_t`
  "Dummy write signals". It has an arbitration of its own, made for many hosts:
  - `_dev_multi_host_read_only_connect` is a "connection (not arb, no muxing)". A one-hot
    register, rotating one host per cycle, only gates valids and readys.
  - `GLOBAL_PIPELINE_INST_W_ARB`, in [`global_func_inst.h`](../include/global_func_inst.h),
    registers every host's data and valid. The one-hot mux, the function and the copy of its
    result for every host are then one function, which is pipelined whole.
  - Results can't wait: there is "no flow control ready to push back on into DEV pipeline
    device". It relies on the bus's response FIFOs, whose room the in-flight limits keep.

### StreamSoC's DDR3 bus

[`shared_ddr/hardware/device.c`](../examples/stream_soc/shared_ddr/hardware/device.c)
declares the bus on the MIG's 83.33 MHz user-interface clock, with a device-side `@MAIN`,
`axi_shared_bus_dev_arb_connect`, that chains the arbiter, `rd_pri_port_arb` and the AXI
adapter. The last two columns are this plan's, with `optimize="area"`:

| Host | Clock | Traffic | Port type here | Streams that cross |
|---|---|---|---|---|
| CPU window, [`cpu/hardware/devices.c`](../examples/stream_soc/cpu/hardware/devices.c) | CPU, 62.5 MHz | reads and writes, one at a time | `host_if_t` | 5, shared by the four hosts on this clock |
| Camera frame-buffer writer, [`fb_pos_main`](../examples/stream_soc/video/fb_pos/hardware/device.c) | CPU | writes, responses dropped | `host_posted_write_if_t` | the CPU's |
| GPU, [`gpu_main`](../examples/stream_soc/gpu/hardware/device.c) | CPU | writes, responses dropped | `host_posted_write_if_t` | the CPU's |
| Power-spectrum writer, [`power/hardware/device.c`](../examples/stream_soc/power/hardware/device.c) | CPU | writes, from a data mover | `host_write_if_t` | the CPU's |
| Ethernet audio writer, [`rx_main`](../examples/stream_soc/eth_to_i2s/hardware/device.c) | Ethernet receive, 25 MHz | writes, from a data mover | `host_write_if_t` | 3 |
| VGA reader, [`host_vga_reader`](../examples/stream_soc/vga/hardware/device.c) | MIG, 83.33 MHz | reads, as many in flight as its FIFO has room for | `host_read_if_t`, `priority=1`, `always_ready` | 0 |

### What to keep and what to change

Keep: AXI's five channels and the field names of its requests, so C hosts port line by line
(the data words take [AXI-Stream's](#axi-bursts-as-axi-stream)); round robin
with an equal share for each host port; independent reads and writes; responses routed by
id; in-flight limits and response buffers; and the write data mover.

| In C | Here | Why |
|---|---|---|
| Always five channels, with dummies for unused ones | The channels a design declares, and per host only the streams it uses | No unused hardware |
| Two flat structs per port, one per direction | One interface per port, made of stream interfaces ([Which way things run](#which-way-things-run)) | A stream meets a FIFO or stream module in one line |
| `INST_ARRAY` elements, picked by the compiler | A field per host in the port `hosts_if`, named or numbered ([The host table](#the-host-table)) | Needs no instance arrays, and a waveform shows which host it is |
| Macros that declare wires, FIFOs and `@MAIN`s | One function, called in a `@MAIN` or declared as an `Inst` | One line per bus |
| A second arbiter for VGA | `priority=` in the one arbiter | One set of ids, and nothing to chain |
| An offered request can be replaced; a write starts with its request, and the device waits for a late data word | The arbiter takes complete transfers, whose requests come in any order, and an offered one stays ([The arbiter](#the-arbiter)) | AXI's rule, no wait that never ends, and no cycle lost |
| Ids in every host's port, overwritten by the arbiter | Ids only in `dev_if_t`, and none with `in_order=True` ([Whose response it is](#whose-response-it-is)) | Nothing for a host to misuse, or for a simple device to carry along |
| The device's code is joined to the arbiter in a device-side `@MAIN` | `device=` puts it inside the bus, or the design joins it to `dev_if` ([Inside or outside](#inside-or-outside)) | A shared RAM or pipeline needs no wiring |
| Crossing FIFOs on all five channels of each port, on one clock too | FIFOs only for streams that exist and cross ([Throughput or area](#throughput-or-area)) | 8 FIFOs in StreamSoC instead of 25 |
| Response buffers always | On by default, off for a host that always takes its responses ([Slow hosts](#slow-hosts)) | Saves the buffer where it does nothing |
| Structs as top-level ports, converted in `board.vhd` | Flat pins ([The MIG's AXI pins](#the-migs-axi-pins)) | One conversion, in Pypeline |

## Interfaces

Every connection in this plan is an
[`@interface`](pypeline_guide.md#bidirectional-ports-interface): one type that holds both
directions of a port. A bus's port is an interface made of
[valid/ready streams](pypeline_guide.md#the-stream-interface-validready-handshaking), five of
them for the AXI-Lite-like DDR3 bus. Written by hand it is:

```python
@interface
class ddr_host_write_if_t(NamedTuple):
    req_if:  axi_write_req_if_t                # host to device
    data_if: axi_write_data_if_t               # host to device
    resp_if: Feedback[axi_write_resp_if_t]     # device to host: a stream the other way round

@interface
class ddr_host_read_if_t(NamedTuple):
    req_if:  axi_read_req_if_t
    data_if: Feedback[axi_read_data_if_t]

@interface
class ddr_host_if_t(NamedTuple):
    write_if: ddr_host_write_if_t
    read_if:  ddr_host_read_if_t
```

`axi_write_req_if_t` is `make_stream_interface(axi_write_req_t)`, and so on, so each of
the five has `.stream.data`, `.stream.valid`, `.ready` and `.xfer()`. `Feedback[...]`
around a whole interface is [CF1](#compiler-features), which lands before the library.

### Which way things run

A bus has two kinds of port, `host_if_t` between a host and the bus, and `dev_if_t` between
the bus and the device. Both hold both directions, so there is no type to choose per
direction as with C's `_host_to_dev_t` and `_dev_to_host_t`:

```text
                    host_if_t                                  dev_if_t

 +------+   req.data, req.valid     +-----+   req.data + id, req.valid     +--------+
 |      | ------------------------> |     | -----------------------------> |        |
 |      |   req.ready               |     |   req.ready                    |        |
 |      | <------------------------ |     | <----------------------------- |        |
 | host |                           | bus |                                | device |
 |      |   resp.data, resp.valid   |     |   resp.data + id, resp.valid   |        |
 |      | <------------------------ |     | <----------------------------- |        |
 |      |   resp.ready              |     |   resp.ready                   |        |
 |      | ------------------------> |     | -----------------------------> |        |
 +------+                           +-----+                                +--------+

   -->  .fwd_t, host to device                  <--  .fb_t, device to host
```

- **A field is declared as the host sees it, in both types.** A plain field is a stream from
  host to device, and a `Feedback[...]` field is one from device to host. `Feedback` never
  means that the whole port is turned round for the device.
- **The two types differ only in the ids:** `dev_if_t` carries them, unless the bus is
  [`in_order`](#whose-response-it-is). A host always uses `host_if_t` and a device always
  serves `dev_if_t`, with or without ids.
- **Who drives what follows from the side.** A host drives the `.fwd_t` half of its port and
  the bus the `.fb_t` half. On `dev_if` the bus takes the host's place: it drives the
  `.fwd_t` half and the device the `.fb_t` half.

| C | Here |
|---|---|
| `<name>_host_to_dev_t`, which has the ids | `dev_if_t.fwd_t` |
| `<name>_dev_to_host_t` | `dev_if_t.fb_t` |
| The same two at a host's port, ids unused | `host_if_t.fwd_t`, `host_if_t.fb_t` |

### Which name goes where

| Name | What it is | Where a design writes it |
|---|---|---|
| `x_bus_types` | All the types of one bus, from `make_bus_types` | `ddr_bus_types.host_if_t` |
| `X_if_t` | A whole port, both directions | `Wire[X_if_t]`, a field of another interface, the host table, `Fifo[X_if_t]` ([CF3](#compiler-features)) |
| `x_if` | Something that holds a whole port: a wire, an instance's port, a nested field | `ddr.hosts_if.cpu_if.write_if.req_if.stream` |
| `X_if_t.fwd_t`, `X_if_t.fb_t` | One direction of a port | Only in the signature of a `@hw_func`, which takes one half as an argument and returns the other under the same name, or built inline where that function is used |
| `X_if_t.stream_t` | A stream's `{data, valid}`, without its ready | Registers and locals |

So SoC code names `_if_t` types only. The two halves appear in the signatures of modules
with a bus port: the library's, a device's and a host's. `Wire[X_if_t]` is one wire holding
both directions: the host drives some of its leaves and the bus the others.

A bus's port has requests that run one way and responses that run the other. There are two
ways to join whole ports:

- **As arguments of a function called in a `@MAIN`:** `my_bus(hosts_if=..., dev_if=mig.mem_if)`.
  The call connects both directions of each port, as a VHDL port map does. A port made of
  others is built in the call, `my_bus.hosts_if_t(cpu_if=cpu.ddr_if, ...)`, as a struct
  argument is ([CF6](#compiler-features)).
- **`INTRF_ASSIGN(dst, src)`,** which takes any two things of one interface type, or one part
  of each. `dst` is the side that serves the port. This is how an `Inst` is joined.

[Interface functions](pypeline_guide.md#interface-functions-write-feedforward-get-the-reverse-wired)
are for pipelines of streams, where everything runs one way and only the forward `.stream`
needs thought. The bus doesn't use them.

A transfer is `x_if.xfer()`, and `hs_xfer(valid, ready)` for bare bits such as pins.

### Wires, instance ports and FIFO ends

All of these join with one line, on one clock or across two:

| Connection | Needs |
|---|---|
| A host's `Wire[X_if_t]`, or another instance's port, to an instance's port | works today |
| One part of a port to one part of another, on global wires: a host's, `ddr.hosts_if.cpu_if`, or a numbered host's, `ddr.hosts_if.tile_if[2]` | works today |
| The same inside a `@hw_func`, or with a part's name computed in a loop | [#470](issues_inventory.md#issue-470) |
| A whole port as an argument of a function called in a `@MAIN` | CF6: today both halves are connected leaf by leaf |
| A response stream to a `Fifo[T]` end | CF1: a reversed stream written out by hand is another type |
| A whole host port to a FIFO | CF3, `Fifo[X_if_t]` |
| A bus port used on another clock | CF4: the same code, with FIFOs implied |

An instance's port is itself a global wire, so a bus needs no layer of wires in front of it.

## The bus on one clock

The library goes in `include/pypeline/shared_bus/`, and the AXI payload types in
`include/pypeline/axi/`.

### Bus types

`make_bus_types(name, channels)` takes a name for each channel. A channel is a mapping of
named requests, host to device, and a mapping of named responses, device to host:

- **The set of requests is answered by the set of responses.** A write's address and data
  word get one response together. Each request is a stream of its own. A host may send them
  in any order and in different cycles.
- **Channels aren't ordered with each other,** as in AXI. A host that reads back what it
  wrote waits for the write's response first.

For a bus with the channels `write` and `read`, it returns:

| Type | Whose port it is |
|---|---|
| `host_if_t` | A host that reads and writes: `write_if` and `read_if` |
| `host_write_if_t`, `host_read_if_t` | A host that only writes, or only reads: one channel |
| `host_posted_write_if_t` | A host that drops its responses: the write channel without them. PCIe calls such a write posted |
| `dev_if_t` | The device's: every channel, with [ids](#whose-response-it-is) unless `in_order=True` |
| `dev_write_if_t`, `dev_read_if_t` | One channel of the device's port, where a design [joins the parts itself](#assembling-a-bus-by-hand) |

### The host table

`make_bus(bus_types, hosts)` returns a `@hw_func` with two ports: `hosts_if`, which has a field
per host, and the device's port, `dev_if`. Each channel's arbiter is an ordinary `@hw_func` that
loops over its hosts. The table's order is the order of arbitration.

The table decides the type of `hosts_if`, and nothing else about the function has to vary:

```python
hosts_if_t = interface(NamedTuple("hosts_if_t", [(f"{name}_if", h.port_t) for name, h in hosts.items()]))

@struct
class bus_t(NamedTuple):
    hosts_if: hosts_if_t.fb_t
    dev_if: bus_types.dev_if_t.fwd_t

@hw_func
def bus(hosts_if: hosts_if_t.fwd_t, dev_if: bus_types.dev_if_t.fb_t) -> bus_t:
    for name in hosts:
        ...hosts_if[f"{name}_if"]...             # cpu_if, gpu_if, ...

bus.hosts_if_t = hosts_if_t                      # for a call that builds the port, or a Wire
```

Hosts are named or numbered, like the ports of
[`make_ram`](pypeline_guide.md#rams-make_ram--make_stream_ram):

- **Named:** the entry `"gpu"` is `ddr.hosts_if.gpu_if`.
- **Numbered:** an entry with an array type, `"tile": ddr_bus_types.host_read_if_t[8]`, is
  `ddr.hosts_if.tile_if[0]` to `ddr.hosts_if.tile_if[7]`. Copies of one host pick theirs with a
  factory's argument or an unrolled loop's index. A call takes them as one array wire or as a
  list of ports, `tile_if=[a.ddr_if, b.ddr_if]`.

Neither needs instance arrays. A host's index is a constant, and Pypeline already splits a
wire between writers by field and constant index.

`host(port_t, ...)` adds options to an entry:

| Option | Default | Meaning |
|---|---|---|
| `priority` | 0 | The highest priority that is asking goes next; equal priorities share |
| `weight` | 1 | How many transfers in a row the host may make in its turn |
| `max_in_flight` | the round trip to the device | How many transfers may wait for a response, and the depth of the host's response buffer ([Slow hosts](#slow-hosts)) |
| `always_ready` | `False` | The host takes every response the cycle it comes: no buffer, no limit, and its `ready` isn't connected |
| `buffer` | none | `"skid"` or a depth: registers or a FIFO on the port's streams ([Buffers for timing](#buffers-for-timing)) |
| `domain` | the host's clock | A name for the clock domain the host belongs to, so that a one-clock build of the design keeps its crossings, as one-clock FIFOs ([Testing several clocks](#testing-several-clocks)) |

### The arbiter

`make_arbiter(bus_types, "write", hosts)` is C's `_dev_arb_pipelined` for one channel and one
device port. A bus has one per channel, so reads and writes are independent. Each arbiter has
only the hosts that use its channel.

- **Complete transfers only.** A host asks once every request of its next transfer is there,
  such as a write's address and data word. They leave the arbiter together. So the device
  never waits for a host's late data word, and no transfer mixes hosts.
- **A host may send a transfer's requests in any order,** or wait for the address to be taken
  before it offers the data word, as C's `_write_start_logic` does. A register per request
  stream keeps what came first. On a port that crosses clocks, the FIFOs keep it.
- **Equal shares.** Round robin among the hosts that ask, as in C. The turn goes straight to
  the next host that asks, where C steps one port per cycle.
- **Priority.** StreamSoC's VGA reader has `priority=1`, which replaces
  `rd_pri_port_arb`. In the bus it waits at most for the read already offered. The MIG then
  chooses between reads and writes itself ([its pins](#the-migs-axi-pins)). A priority host
  that never stops asking starves the others, as in C, where the VGA reader limits itself
  to the room in its FIFO.
- **Weight.** A host keeps its turn for up to `weight` transfers while it keeps asking. Equal
  weights are equal shares, whatever their value, and longer turns can suit a DRAM better
  ([The DDR3's rate](#the-ddr3s-rate)). A priority whose weights are all 1 has no turn
  counter.
- **An offered request stays.** The chosen transfer goes into an output register, one per
  request stream, and the device sees only that.

The choice is combinational, from the hosts' valids to the output register. Phase 2's
synthesis test compares its delay with the 12 ns of the MIG's clock.

An unrolled loop over streams or hosts whose types differ keeps each result in a field of a
struct, `queues[name] = fifos[name](...)`, as the memory map does: a local has one type
([#425](issues_inventory.md#issue-425)).

### Slow hosts

- **By default a slow host never stalls the device.** Each host has a response buffer per
  channel, `max_in_flight` deep, and each of its request streams stops while that many of
  its transfers wait for a response. `make_host_buffer(channel_if_t, max_in_flight)` is
  this piece, C's `SHARED_BUS_ASYNC_FIFO_HOST_WIRING_PIPELINED`.
- **Each request stream has a count of its own,** as in C. One count for the channel would
  stop the data word of an address it has just let through. With `max_in_flight=1` the host
  would then wait forever.
- **On a port that crosses clocks by itself,** the crossing's response FIFO is the buffer,
  `max_in_flight` deep, and the counts run on the host's clock, as in C. Hosts that share a
  crossing each have a buffer behind it, so none can block the others' responses.
- **A posted port needs neither.** The bus takes its responses.

**The default `max_in_flight` is the fewest that never limits a host:** the round trip, in
cycles of the host's clock, since a host that asks in every cycle has one transfer in flight
for each. On one clock that is the device's latency and the 5 cycles that a transfer spends in
the bus. With one fewer, a reader that never pauses loses rate ([S30](#spikes)):

| Device answers after | 1 cycle | 4 | 10 | 20 |
|---|---|---|---|---|
| Reads in 300 cycles, `max_in_flight` = latency + 5 | 300 | 300 | 300 | 300 |
| The same, latency + 4 | 250 | 266 | 280 | 288 |

- **A device inside** tells the bus its latency: a pipeline has `.latency`, as everywhere.
- **A device outside** is described by the design, `make_bus(..., dev_latency=)`, best from a
  constant beside the device's port such as `mig.LATENCY`. A bus that needs it and doesn't
  have it is an error that asks for it.
- **A port that crosses clocks** adds its two crossings. In [S16](#spikes) a 62.5 MHz host's
  round trip was 44 cycles of the 83.33 MHz bus, which is 33 of its own.
- **C's limit is 16.** That is enough for the MIG, which answers after 21 cycles on average and
  takes a word at most every other cycle: a reader that never pauses has 14 in flight. The
  default gives 26 there, and a buffer of 32-bit words takes about 40 LUTs at 16 or at 32.
- **Setting a lower limit saves the buffer** of a host that is slower anyway, such as a CPU
  with one access in flight.

**`always_ready=True` is for a host that takes every response the cycle it comes.** The
buffer, the counts and the limit are left out, and the response goes straight to the host.
Its `ready` isn't connected to any hardware, so there is no path from the host's logic back to
the device. If the host isn't ready after all, the response is lost, and a `sim_assert`, the
only reader of that `ready`, reports it. A port that crosses clocks keeps its counts, since the
host's clock may be slower than the device's.

So on a bus with ids, the `ready` that the device sees for its responses is a constant 1: every
response goes to a buffer with room for it, to an `always_ready` host, or to a posted one.

StreamSoC's VGA reader is `always_ready`, as in C, where it joins after the FIFOs: it asks only
for what its own FIFO can hold. The GPU and the frame-buffer writer drop their responses. The
CPU has one access in flight, and the data movers carry audio and spectrum data, a small part
of the memory's rate.

### Buffers for timing

On one clock no port needs a FIFO, and none gets one by itself. A design can still ask for
one, for a long path or a host that sends in spurts:

- **`host(port_t, buffer="skid")`** puts a register slice,
  [`make_skid_buffer`](pypeline_guide.md#skid-buffers-make_skid_buffer), on each stream of that
  port, so neither a data nor a ready path runs through it.
- **`host(port_t, buffer=16)`** puts a 16-deep FIFO on each stream instead.
- **`make_bus(..., dev_buffer=)`** is the same for the device's port.

A port that crosses clocks has a FIFO already, its crossing. Buffers add to the round trip,
and the default `max_in_flight` counts them.

### Full rate

StreamSoC's hosts must be able to use all that the DDR3 can take: for now, single words
on the MIG's 32-bit port. So whenever some host has a transfer, the device is offered one. Four
things could break that. The rates are transfers per 1,000 device cycles, measured in
[spikes](#spikes):

| What would make the device wait | Rate then | What the bus does | Rate with that |
|---|---|---|---|
| One of four hosts offers its data word 8 cycles late, and the arbiter holds the channel for it, as C's does | 442 | takes complete transfers only | 999 |
| The device takes addresses and data words in different cycles, as AXI allows (each ready 3 cycles in 4, at random, so 750 at best) | 621 | has a FIFO for each request stream at the device, 16 deep | 747 |
| Two hosts on a 62.5 MHz clock share one crossing to an 83.33 MHz device | 750 | crosses at each host port | 1,000 |
| A reader may have 16 transfers in flight, as in C, and the device answers after 30 cycles | 478 | allows as many as the round trip, or any number for an `always_ready` host | 1,000 |

- **The MIG needs the FIFOs at the device.** Its 32-bit port doesn't take a write's address
  and data word in one cycle when both are offered at once. A writer then gets 249 single
  words per 1,000 cycles, and 475 with the FIFOs, which is all that the port takes. For the
  MIG, 4 words would be deep enough.
- **What it costs:** the third remedy costs LUTs
  ([Throughput or area](#throughput-or-area)). The first two cost cycles: on an idle bus on
  one clock, a write reaches the device four cycles after the host offers it, two of them
  in the device's FIFO. A read, with one request stream, takes one.
- **What the bus can't change:** a host sends at most one transfer per cycle of its own
  clock, and the MIG's port takes a single word at most every other cycle
  ([The DDR3's rate](#the-ddr3s-rate)).

### Whose response it is

A host never sees an id. The device's port has them: the arbiter sends the host's number with
the first request of each transfer, and the device returns it with the response, as in C.
Those two streams carry C's pair, `.stream.data.user`, the payload, and `.stream.data.id`. A
write's data word follows its address in order and needs no id, as in AXI4.

- **A device may answer different hosts in any order.** A host's requests all carry one id,
  so by AXI's rule its own responses come back in order ([S27](#spikes)).
- **Ids are `uint16_t`, as in C,** which is also the width of the MIG's.
  `make_bus_types(..., id_t=)` sets another type, and a bus with more hosts than ids is an
  error.
- **`make_bus_types(..., in_order=True)` is for a simpler device,** one that answers each
  channel in the order of its requests, as RAMs and state machines do. `dev_if_t` then has no
  ids, and a device that serves it needs no other change. The arbiter puts the number of each
  request's host in a FIFO, and the next response belongs to the host at its end.
- **A device made of plain streams has no ids either,** such as a RAM given with
  [`connect=`](#inside-or-outside). The bus keeps its order in the same way, with no option to
  set.

`in_order=True` has a cost and a limit:

- **The FIFO holds 64 numbers,** which is how many transfers of a channel can be at the device
  at once. At one per cycle that covers a device that answers within 64 cycles. With one that
  answers after 30, two hosts that always ask got a transfer in every cycle.
- **A device that answers within a cycle or two** waits that long for its first number. The
  rate stays one per cycle.
- **It is larger,** by 38 LUTs and 34 flip-flops on a bus with four hosts that read and write:
  529 LUTs against 491 with ids ([S25](#spikes)).

StreamSoC's DDR3 uses ids, as in C. The 7-series MIG doesn't need them to go faster: its
controller does reorder reads, but its user interface puts their data back in the order of
the requests before the AXI port, which only stores each id and returns it. The ids cost
less than the FIFO, let the display read in bursts with no change to the bus
([The DDR3's rate](#the-ddr3s-rate)), and suit a controller that does answer out of order.

### Assembling a bus by hand

`make_bus` is only the parts, joined. A design can join them itself, in one `@MAIN`:

```python
write_arbiter = shared_bus.make_arbiter(ddr_bus_types, "write", {
    "cpu": ddr_bus_types.host_write_if_t,
    "gpu": ddr_bus_types.host_posted_write_if_t,
})
read_arbiter = shared_bus.make_arbiter(ddr_bus_types, "read", {
    "cpu": ddr_bus_types.host_read_if_t,
    "vga": host(ddr_bus_types.host_read_if_t, priority=1, always_ready=True),
})

@MAIN(ui_clk)
def shared_ddr():
    write_arbiter(
        hosts_if=write_arbiter.hosts_if_t(cpu_if=cpu.ddr_if.write_if, gpu_if=gpu.ddr_if),
        dev_if=mig.mem_if.write_if,
    )
    read_arbiter(
        hosts_if=read_arbiter.hosts_if_t(cpu_if=cpu.ddr_if.read_if, vga_if=vga.ddr_if),
        dev_if=mig.mem_if.read_if,
    )
```

An argument is a whole port, one part of one, or a port built from these
([CF6](#compiler-features)). Joined by hand, the parts have the same outputs as `make_bus` in
every cycle ([S24](#spikes)), and one test runs both and compares them. It is documented in the
library's own guide, not in the language guide ([Phases](#phases)).

## Several clocks

### With no change to the design

With [CF4](#compiler-features), each host's part of `hosts_if` may be used on another clock than
the device's. The bus must then be an `Inst`:

- The bus runs on the clock of the `@MAIN` that uses `dev_if`. With the device inside, there
  is no such `@MAIN`, and `make_bus(..., clock=)` names the clock. It is needed only when the
  hosts are on several.
- The bus is then built in parts: one for the device's clock, and one or more for each other
  clock. Each part has a `@MAIN` on its clock. Every stream between two parts crosses
  through its own async FIFO, built like a
  [global FIFO](pypeline_guide.md#clock-crossing-fifos) with ends on two clocks. It is 16
  deep as in C, or `max_in_flight` deep for responses.
- A port on the device's clock gets no FIFO, unless it asks for a
  [buffer](#buffers-for-timing) or names another `domain`.
- The [crossing report](pypeline_guide.md#the-crossing-report) lists every stream that
  crosses, such as `ddr.hosts_if.cpu_if.write_if.req_if: cpu_clk -> ui_clk`.

Shares, weights and priorities don't depend on the clocks. Between the parts of a bus, a
request carries its host's number, and every arbiter goes by that number.

### Throughput or area

`make_bus(..., optimize=)` chooses where hosts on other clocks cross. The ports, the shares
and the priorities are the same either way. In StreamSoC, where `[X]` is an async FIFO for each
stream:

```text
 one clock                  several, "throughput"             several, "area"

 cpu   --+                  cpu   -[X]-+                      cpu   --+
 fb    --+                  fb    -[X]-+                      fb    --+
 gpu   --+                  gpu   -[X]-+                      gpu   --+-> arbiter -[X]-+
 power --+-> arbiter -> MIG power -[X]-+-> arbiter -> MIG     power --+                |
 audio --+                  audio -[X]-+                      audio --------------[X]-+-> arbiter -> MIG
 vga   --+                  vga   -----+                      vga   ------------------+
```

| | `"throughput"`, the default | `"area"` |
|---|---|---|
| One crossing carries | one host port | the hosts of one clock and one priority, behind an arbiter on their clock |
| Async FIFOs in StreamSoC (C has 25) | 15 | 8 |
| Two 62.5 MHz hosts writing without pause to an 83.33 MHz device that takes a transfer per cycle, transfers per 1,000 device cycles | 1,000 | 750 |
| Longest wait of a CPU write beside four hosts that write without pause to such a device | 9 cycles | 33 cycles |
| At the MIG with single words ([S20](#spikes)): all writes beside the display, per 1,000 cycles | 259 | 264 |
| At the MIG with single words: the CPU's longest wait for an access, in 62.5 MHz cycles | 118 | 185 |
| StreamSoC's bus, LUTs and flip-flops | 1,126 and 1,280 | 673 and 1,126 |

- **`"throughput"`** never limits the hosts, whatever the device takes.
- **`"area"`** suits hosts that together never need more than one transfer per cycle of their
  own clock. StreamSoC uses it.
- **With single words, StreamSoC's hosts get the same rate from both,** since the MIG's port
  takes fewer than either version carries. Only the CPU waits longer. That ends with write
  bursts, when the port takes 984 words from two writers beside the display
  ([The DDR3's rate](#the-ddr3s-rate)), and one crossing carries 750. StreamSoC then changes
  to `"throughput"`.
- **On one clock the two are the same,** unless hosts name a
  [`domain`](#testing-several-clocks).

The waits of 9 and 33 cycles were measured on one clock, with one-clock FIFOs in place of the
crossings. The LUT counts, LUT RAM included, are Yosys's for the Arty's xc7a100t, with response
buffers of 64 for `"throughput"` and 32 for `"area"`. The difference is 0.7% of the part.

### By hand

A design can also declare the FIFOs itself, with a `@MAIN` for each clock and one crossing
per host port, as in the throughput version. With `Fifo[X_if_t]`
([CF3](#compiler-features)) that is one FIFO and one line per host port:

```python
cpu_ddr: Fifo[ddr_bus_types.host_if_t] = global_fifo(16)   # a FIFO for each of its five streams

@MAIN(ui_clk)
def shared_ddr():
    ddr_bus(
        hosts_if=ddr_bus.hosts_if_t(cpu_if=cpu_ddr.rd, vga_if=vga.ddr_if),
        dev_if=mig.mem_if,
    )

@MAIN(cpu_clk)
def cpu_side():
    INTRF_ASSIGN(cpu_ddr.wr, cpu.ddr_if)             # or use cpu_ddr.wr as the port itself
```

`.wr` is the host's end and `.rd` the bus's; response streams run from `.rd` to `.wr`. This
too belongs in the library's guide.

### Testing several clocks

The design that is tested on one clock is the one that runs on several. It names its clocks
from the start, and a `param()` makes them one:

```python
# clocks.py
ui_clk = make_clock(83.33, name="ui")
host_clk = make_clock(62.5, name="host") if param("TWO_CLOCKS", False) else ui_clk

# the bus: these hosts belong to the host clock, also in the build where that is ui_clk
HOSTS = {"tester": host(mem_bus_types.host_if_t[NUM_HOSTS], domain="host")}
```

- **On one clock,** native simulation and GHDL run the whole design, and so does the board. A
  host with a `domain` keeps its crossing, made of one-clock FIFOs, and with `optimize="area"`
  the hosts of one domain share theirs, behind their arbiter ([S13](#spikes)). So the two builds
  differ in the clocks and in the kind of FIFO, and in nothing else.
- **A domain is only a name for what the clocks already say.** Hosts of one domain on
  different clocks are an error.
- **On its real clocks:** elaboration and its crossing report, and then the board.
- **No simulation of several clocks is planned.** The async FIFOs are the ones that `Fifo[T]`
  makes today, with their own tests. If a design works on one clock and fails on the board
  with several, a hand-written VHDL testbench that drives `top` with unrelated clocks, as
  `multi_clock_ghdl_test` does, is the way to look inside.

## Devices

A device serves `dev_if_t`. So a RAM can stand in for the DDR3.

### Inside or outside

```text
 inside, device=                     outside, the design joins dev_if

 hosts ==> +--------------+          hosts ==> +-----+  dev_if   +--------+  pins   +----------+
           | bus          |                    | bus | ========> | mig.py | ------> | MIG, an  |
           |  +--------+  |                    +-----+           +--------+         | IP core  |
           |  | device |  |                                                         +----------+
           |  +--------+  |          \__________ generated VHDL __________/         \_ wrapper _/
           +--------------+
```

`make_bus(..., device=)` builds the device into the bus, which then has no `dev_if`. The
design instantiates and connects nothing but the bus and its hosts. These are the forms it
takes, and the library's guide has the same table:

| The device | How it is given | How the bus uses it |
|---|---|---|
| A module that serves the bus's `dev_if_t`: `make_bus_ram`, or a design's own state machine | `device=module` | Joined as it is, on any bus |
| A plain function, `f(x: req_t) -> resp_t`, with no registers | `device=f` | Pipelined together with the arbitration ([A pipeline shared as a resource](#a-pipeline-shared-as-a-resource)). For a bus with one channel, one request and one response |
| A module with one stream in and one stream out, such as `make_stream_auto_fsm(f)` | `device=module` | Answers in order. For the same buses |
| A module with other stream ports, or other payloads, such as `make_stream_ram` | `device=module, connect={...}` | Answers in order. Each of the bus's streams is mapped to a port |
| Pins, an IP core in the wrapper project, or hardware that the design also uses otherwise | no `device=` | The design joins `dev_if` |

The bus tells the first three apart by their arguments. Anything else is an error that names
the forms above: a function with several arguments or with registers, one stream module on a
bus with two channels, or an `Inst` or a wire, which is joined to `dev_if` instead.

A module that serves `dev_if_t` takes the half that the bus drives and returns the other
under the same name, like any module with an interface port:

```python
@struct
class my_device_t(NamedTuple):
    dev_if: mem_bus_types.dev_if_t.fb_t          # request readys, responses

@hw_func
def my_device(dev_if: mem_bus_types.dev_if_t.fwd_t) -> my_device_t:
    o: my_device_t
    ...                                          # reads dev_if.write_if.req_if.stream, and so on
    return o
```

`connect` names the device's port for each of the bus's streams, with a function if the
payload needs converting. Here hosts share a block RAM table, and address it in bytes:

```python
rom_bus_types = shared_bus.make_bus_types("rom", {"read": channel({"req": lookup_t}, {"data": uint16_t})})
table = make_stream_ram(uint16_t, 1024, ports=("r",), init=TABLE)

@hw_func
def to_word(req: lookup_t) -> table.r.req_t:
    return table.r.req_t(addr=req.byte_addr >> 1)

@hw_func
def to_data(resp: table.r.resp_t) -> uint16_t:
    return resp.rd_data

rom_bus = shared_bus.make_bus(rom_bus_types, HOSTS, device=table, connect={
    "read.req": ("r_req_if", to_word),           # bus stream: device port, converter
    "read.data": ("r_resp_if", to_data),
})
```

A stream that `connect` leaves out, a port the device doesn't have, and payload types that
don't match are errors that name both sides. A device that needs more than this, such as a
write's address and data word in one stream, gets a small module of its own that serves
`dev_if_t`.

### A shared RAM

`make_bus_ram(bus_types, words)` is a RAM that serves a bus with the write and read channels of
[Bus types](#bus-types). It is made of
[`make_stream_ram`](pypeline_guide.md#stream-ram-make_stream_ram) and takes a write once its
address and data word are both there. It returns ids if the bus's `dev_if_t` has them. An option
delays its responses at random, for tests. In C this device is
[`shared_axi_bram.c`](../examples/shared_resource_bus/shared_axi_bram.c).

### The MIG's AXI pins

The MIG stays in the wrapper project, outside the generated VHDL. One module declares its
AXI signals as flat pins, with the MIG's names and widths, and serves a port with them:

```python
# mig.py
LATENCY = 21                                     # cycles to answer a read, on average

mem_if: Wire[ddr_bus_types.dev_if_t]             # what the bus is joined to
ddr_ui_clk: Input[uint1_t] = ui_clk
ddr_s_axi_awid: Output[uint16_t]
ddr_s_axi_awaddr: Output[uint28_t]
ddr_s_axi_awvalid: Output[uint1_t]
ddr_s_axi_awready: Input[uint1_t]
ddr_s_axi_wdata: Output[uint32_t]
...

@MAIN(ui_clk)
def write_pins():
    ddr_s_axi_awid = mem_if.write_if.req_if.stream.data.id
    ddr_s_axi_awaddr = mem_if.write_if.req_if.stream.data.user.awaddr
    ddr_s_axi_awvalid = mem_if.write_if.req_if.stream.valid
    mem_if.write_if.req_if.ready = ddr_s_axi_awready
    ddr_s_axi_wdata = array_to_uint_le(mem_if.write_if.data_if.stream.data.data)
    ddr_s_axi_wstrb = array_to_uint_le(mem_if.write_if.data_if.stream.data.keep)
    ddr_s_axi_wlast = 1                          # one word per request
    ...

@MAIN(ui_clk)
def read_pins():
    ddr_s_axi_arqos = 1                          # the MIG takes waiting reads before writes
    ...
```

- This is the only conversion. It replaces `axi_shared_bus_dev_ctrl_pipelined`, the
  `axi32_*` and `app_to_xil_mem_t` structs, `xil_mem_module` in
  [`ddr/hardware/device.c`](../examples/stream_soc/ddr/hardware/device.c), and the process in
  `board.vhd`.
- The generated entity has plain vectors, such as
  `ddr_s_axi_wdata : out unsigned(31 downto 0)`. `board.vhd` maps each by name with a cast
  in the port map, as it maps `led` and `sw`, and ties off the MIG inputs that the design
  doesn't use, as the C design's wrapper does.
- **`arqos` carries the display's priority into the MIG,** which keeps to writes while they
  come, up to about 250 in a row, unless a waiting read's `arqos` is above 0. C's wrapper
  ties it to 0.
- The pins are used in the module that declares them, or as `module.pin`.
  `from module import *` doesn't bring them in.

### The MIG's reset

Part of this is in StreamSoC's wrapper and part in PipelineC. The port keeps the split, with the
CPU's reset now made in Pypeline:

```text
 wrapper, board.vhd               |  generated VHDL
                                  |
 rst, clock wizard not locked     |
      |                           |
      v                           |
 MIG sys_rst, aresetn             |   mig.py                            clock of the reader
      |                           |  +-------------------------------+
 MIG ui_clk_sync_rst -------------|->| xil_mem_rst_done =            |    +---------------+
 MIG init_calib_complete ---------|->|  ~ui_clk_sync_rst & calibrated|--->| two registers |--+
                                  |  +-------------------------------+    +---------------+  |
                                  |                                                          |
                                  |        StreamSoC: the CPU's reset, released when done <--+
                                  |        the memory test: starts when done, shown on an LED
```

- **The wrapper resets the MIG,** from the board's reset and the clock wizard's lock, as
  StreamSoC's does. That can't be made in logic on `ui_clk`, which the MIG itself makes.
- **`mig.py` takes the MIG's two status bits as input pins,** `ddr_ui_clk_sync_rst` and
  `ddr_init_calib_complete`, and drives `xil_mem_rst_done: Wire[uint1_t, ASYNC]`, C's name and
  logic. It is synchronized where it is
  read, by two registers, C's `xil_cdc2_bit`.
- **StreamSoC's CPU stays in reset until the MIG is calibrated.** In C the wrapper combines
  `init_calib_complete`, the MIG's reset and the I2S clock's into `cpu_top`'s `areset`, which
  [`top.c`](../examples/stream_soc/cpu/hardware/top.c) synchronizes. In Pypeline the CPU's
  [reset wire](pypeline_guide.md#resets-and-clocks) reads `xil_mem_rst_done` instead, and the
  wrapper adds nothing for the DDR3.
- **The memory test waits for it,** as C's does (`while(!xil_mem_rst_done)`).
- **The other hosts need no reset.** The MIG holds its whole AXI port in reset, all readys low,
  until it is calibrated (`aresetn_int` in its `axi_mc` Verilog). A host that asks earlier waits
  with its request, and nothing is lost.

### The memory test

The first design on the bus tests a memory: hosts write a pattern to all of it, read it
back, compare, and repeat with another pattern. It is C's
[`axi_ddr_host_fsm_style.c`](../examples/shared_resource_bus/axi_ddr/axi_ddr_host_fsm_style.c)
with any number of hosts and two memories:

```text
 host_clk                                         ui_clk

 tester 0: words 0 to N/2 - 1    == host_if ==> +-----+            +---------------------+
                                                | mem | == dev_if => block_ram.py, or    |
 tester 1: words N/2 to N - 1    == host_if ==> +-----+            | mig.py and the DDR3 |
    |                                                              +---------------------+
    +--> LEDs: writing, reading, passes, failed
```

Which memory is one parameter, and so is the number of hosts:

```python
if param("DEVICE", "ram") == "ram":
    import block_ram as device                   # a RAM that serves its mem_if
else:
    import mig as device                         # the MIG's pins, which serve its mem_if

NUM_HOSTS = param("NUM_HOSTS", 2)                # each tests an equal part of the memory
HOSTS = {"tester": host(mem_bus_types.host_if_t[NUM_HOSTS], domain="host")}
mem: Inst[shared_bus.make_bus(mem_bus_types, HOSTS, dev_latency=device.LATENCY)]

@MAIN(host_clk)
def connect_hosts():
    for i in range(NUM_HOSTS):
        INTRF_ASSIGN(mem.hosts_if.tester_if[i], testers_if[i])

@MAIN(ui_clk)
def connect_device():
    INTRF_ASSIGN(device.mem_if, mem.dev_if)
```

- **It is an `Inst`** because its hosts and its device get clocks of their own
  ([Testing several clocks](#testing-several-clocks)).
- **The Arty's LEDs** show writing, reading, passes and a failure, which stays lit. The pass
  LED is one bit of a count of passes, chosen for the memory's size. On the DDR3 another shows
  [`xil_mem_rst_done`](#the-migs-reset).
- **On the RAM** it runs in both simulators and then on the board.
- **On the DDR3** it runs only on the board, first all on the MIG's clock. A pass over the 256 MB
  takes about 3.3 s at the rates below, so the pass LED also checks the rate by eye.
- **If only the DDR3 fails,** the RAM's result has already cleared the bus and the hosts, and
  what is left is the pins module, the wrapper and the MIG's settings. One host
  (`NUM_HOSTS=1`), and then a logic analyzer on the pins, come next. The MIG's Verilog is
  simulated only if those don't find it.

### The DDR3's rate

With single words, the MIG's AXI port is the limit, not the bus. The port is 32 bits wide and
a DRAM burst is 16 bytes, so each word uses up a burst of its own. The port takes a word at
most every other cycle, as a note in
[StreamSoC's VGA reader](../examples/stream_soc/vga/hardware/device.c) says too, and reads
and writes share one path to the controller. Per 1,000 cycles of the MIG's 83.33 MHz clock, a
writer alone gets 475 words, a reader alone 488, and the two together 470.

The display takes 240 of these while it draws. The table shows what is left for two hosts that
write without pause, such as the GPU and the camera, each to a buffer of its own. They take
turns, and a host's `weight` is how many transfers it makes in its turn:

| MIG and bus settings | Display, of 240 | Both writers | Display FIFO's lowest level, of 512 |
|---|---|---|---|
| Turns of 1 and `arqos` 0, as in C | 239 | 288 | empty, for 214 of 16,000 cycles |
| `arqos` 1, turns of 1 | 240 | 211 | 414 |
| `arqos` 1, turns of 8 | 240 | 259 | 487 |
| The last, and the display reads in bursts of 16 words | 240 | 442 | 482 |
| The last, and the writers write in bursts of 16 words too | 240 | 984 | 479 |
| `arqos` 1, turns of 8, address order `BANK_ROW_COLUMN` | 240 | 99 | 373 |

- **`arqos` 1 comes before longer turns.** With `arqos` 0 and turns of 8, the writers get 428
  and the display only 72.
- **Address order:** all rows but the last have `ROW_BANK_COLUMN`, StreamSoC's setting of the
  MIG, which puts neighboring 2 KB rows in different banks. With `BANK_ROW_COLUMN`, two hosts
  that write to different rows of one DRAM bank make the controller change rows at every turn.
  Without the display, two writers then get 118 words with turns of 1, 432 with turns of 8 and
  468 with 32, against 473 with turns of 1.
- **Read bursts need nothing from the bus.** The request's payload has the length (`arlen`),
  each word of the answer is routed by its id, and the display, being `always_ready`, has no
  count to keep ([S18](#spikes)). Only its request logic changes. Write bursts, and reads by
  hosts with a response buffer, need the [burst types](#room-for-later). StreamSoC starts
  with single words, as in C, and all bursts are [deferred](#deferred).

These are results of a simulation ([S19](#spikes)): the MIG's own Verilog, with traffic as
this plan's bus offers it, not as the C design does. Rows 2, 3 and 4 were repeated with
the generated bus itself and all six hosts, and agree within 7% ([S20](#spikes)). Phase 5
measures the rates on the board.

**The MIG's settings** are StreamSoC's: the IP core `ddr_axi_32b` with a 32-bit AXI port,
28-bit addresses, 16-bit ids, `RD_PRI_REG` arbitration and no narrow bursts, for the Arty's
100T part. It takes a 166.67 MHz clock from the `ddr_clks_sys_clk_100` clock wizard and a
200 MHz reference from `clks_sys_clk_100`, which are both in the
[Arty project](../examples/arty). The core itself isn't: its `ddr_axi_32b.xci` and the
`mig_b.prj` that this names are in the checkout that StreamSoC was last built from, and phase 3
adds them. The `mig_a.prj` beside them, and the
[other MIG](../examples/arty/arty.srcs/sources_1/ip/ddr3_0/mig_a.prj) in the repository, have
the address order `BANK_ROW_COLUMN` and aren't the ones to use.

### A pipeline shared as a resource

A pipeline is a device with one channel, inside the bus, and is given as a plain function. It
replaces `shared_resource_bus_pipeline.h` and keeps the arrangement that lets C's scale to many
hosts ([Hosts and devices](#hosts-and-devices)): the muxes from and to the hosts are in the
pipeline.

```text
                  register          AUTO_PIPELINE                                  register

 host 0's data ----->|--->+-------------------------------------------------+-------->|--> host 0's buffer
 host 1's data ----->|--->|  mux by the valid bits -> float_sqrt -> copies  |-------->|--> host 1's buffer
 host n's data ----->|--->|                                                 |-------->|--> host n's buffer
                     |    |                                                 |         |
 round robin ------->|--->|  one valid bit per host ----------------------->|-------->|--> which buffer takes it
                          +-------------------------------------------------+
```

```python
sqrt_bus = shared_bus.make_bus(
    sqrt_bus_types,
    {"user": sqrt_bus_types.host_calc_if_t[4]},  # four numbered hosts
    device=float_sqrt,
)
```

- **Choosing a host only sets a valid bit.** Each host's data goes straight to a register, so
  the round robin has no data mux behind it. The mux, the function and the fan-out of its
  result are one function under `AUTO_PIPELINE`, which puts registers in the mux too when many
  hosts make it slow.
- **No ids and no order to keep.** The valid bits travel through the pipeline and say whose
  result comes out.
- **Results always have room.** The hosts' buffers and counts are those of any bus, as in C, so
  a host may be slow and the pipeline never stops. An `always_ready` host has none.
- **`float_sqrt` stays a plain function** that knows nothing about sharing. The pipeline's
  latency sets the default `max_in_flight`.
- With hosts on several clocks the bus is an `Inst`, with `clock=pipe_clk`.
- Two hosts that never pause each got a call in every other cycle, in both simulators
  ([S31](#spikes)).

## Hosts

### The CPU window

StreamSoC's CPU reaches the DDR3 through a range of addresses. An access there becomes one
bus read or write, and the CPU waits for its response (`my_mem_map_module`'s START and END
states in [`devices.c`](../examples/stream_soc/cpu/hardware/devices.c)).

Both multi-cycle RISC-V cores can already wait on a device that is slow to accept and slow
to answer ([`riscv_stalled_load_test`](../src/tests/pypeline_tests/inst/riscv_stalled_load_test.py)).
What is missing is the piece in front of the
[memory map](../include/pypeline/riscv/pypeline_riscv_guide.md#memory-map) that sends some
addresses to a bus. `make_mem_map_stream` answers every access after a fixed one or two
cycles.

- `make_cpu_window(host_if_t, base, size)` has C's two states. It takes the core's request
  and response streams, sends accesses inside the range to a bus port, and passes the rest
  to the memory map.
- `make_mapped_core` (in [`multi_cycle.py`](../include/pypeline/riscv/multi_cycle.py))
  takes it as `window=`, and its module then has a bus port, `bus_if`. It joins
  `ddr.hosts_if.cpu_if` like any host's. The spike used the existing `map_stream=` argument
  instead, which needs no change to that file.
- `MemoryMap.add_window(name, base, size)` reserves the range, checks it for overlaps and
  puts its address in `mem_map.h`.
- The CPU waits for a write's response before its next access, so it reads back what it
  wrote. It takes every response, so on the bus's clock its port can be `always_ready`.

### Sending requests and moving data

- **`make_start_logic(bus_types, "write")`** is C's `_write_start_logic`. It takes one stream
  whose data has a field per request, `{req, data}`, and offers each to its own stream until it
  is taken. It can send a transfer every cycle, as C's does. The GPU and the frame-buffer
  writer then only produce one stream. C's `_finish_logic` functions become the response
  stream's `.xfer()`.
- **`make_stream_to_writes(bus_types)`** is the data mover, C's
  [`u32_stream_to_axi_writes`](../include/axi/axi_shared_bus.h). It takes a stream of words and
  a stream of descriptors, and has a bus port and a stream of finished descriptors. A
  descriptor, C's `axi_descriptor_t`, is an address and a number of words:

```text
 CPU's memory map                    make_stream_to_writes                   the bus

 desc_to_write {addr, num_words} --> +----------------------------+
                                     | take a descriptor          |
 words, from the device -----------> | write num_words words      | == host_write_if ==> DDR3
                                     | hand the descriptor back   |
 desc_written {addr, num_words} <--- +----------------------------+
```

Power and audio use it. The software gives it a buffer through one handshake register, and
gets it back, filled, through another
([descriptors and data movers](pypeline_stream_soc_gaps.md#descriptors-and-data-movers)).

A host's wiring is one `@MAIN` that calls its functions in the order the data flows, as C's
`power_to_ddr_connect` does. Only the port of the global bus comes from outside:

```python
power_mover = shared_bus.make_stream_to_writes(ddr_bus_types)

@MAIN(cpu_clk)
def power_to_ddr():
    words_ready: Feedback[uint1_t]
    # Power values to 32-bit words
    to_words = power_to_words(
        samples_if=power_pipeline.out_if, words_if=word_if_t.fb_t(ready=words_ready)
    )
    # Words to DDR3, into the buffers the CPU hands over
    mover = power_mover(
        words_if=word_if_t.fwd_t(stream=to_words.words_if.stream),
        desc_to_write_if=power_desc_to_write_if,
        desc_written_if=power_desc_written_if,
        ddr_if=ddr.hosts_if.power_if,
    )
    words_ready = mover.words_if.ready
```

`samples_if`, the descriptors' two ports and `ddr_if` are whole ports, on global wires
([CF6](#compiler-features)). `words_if` runs between two calls, so its two halves are written
out, as in any `@MAIN` today.

## Room for later

No user needs these yet. Each has its place in the API, and asking for one raises
`NotImplementedError` naming it, so a design that uses single words and one device doesn't
change when they come.

- **Several devices:** `make_bus(bus_types, hosts, devices=2)`. The device ports are then
  numbered inside one port, as hosts can be, and any free one takes the next request, as with
  C's `NUM_DEV_PORTS`. A mapping of names to address ranges can follow for devices that
  differ. It adds a selection and output registers per device port, and for each host a FIFO
  of which device answers it next.
- **Several responses:** `channel({...}, {"data": ..., "status": ...})`. Each response
  stream is routed by the same id and has its own buffer. A transfer counts as finished
  when all of its responses have been delivered.
- **Bursts:** `shared_bus.burst(axi_write_data_t)` as a request or response type
  ([AXI bursts as AXI-Stream](#axi-bursts-as-axi-stream)). The arbiter's turn ends on the last
  word of each burst request, crossings pass bursts word by word, and in-flight limits count
  words, from a function of the request (`arlen + 1`). With `in_order=True`, a host's number
  leaves the FIFO on the last word of its response. For the full rate, a host asks once its
  FIFO holds the whole burst. This comes first if StreamSoC's writers need more of the DDR3
  ([The DDR3's rate](#the-ddr3s-rate)), together with `optimize="throughput"` for its bus.

A 128-bit MIG port needs nothing new from the bus or its hosts: the pins' module puts each
word in its lane, and picks it out again on a read. It gives less than bursts do. A writer
alone gets 881 single words per 1,000 cycles, but two of them beside the display 330, where
the 32-bit port gives 259.

### AXI bursts as AXI-Stream

A write's data words and a read's data words are packets, as AXI-Stream's are. So the AXI
payloads use the types that `make_axis_interface` is made of, from the first version on:

| AXI | Payload of a single word | Payload in a burst |
|---|---|---|
| `wdata`, `wstrb` | `make_kept_data_bus_t(uint8_t, 4)`: `.data`, `.keep` | `.frag.data`, `.frag.keep` |
| `wlast` | no field: `mig.py` drives the pin to 1 | `.eod[0]`, as AXI-Stream's `tlast` |
| `rdata`, `rresp` | a struct of `.data` and `.resp` | `.frag.data`, `.frag.resp` |
| `rlast` | no field | `.eod[0]` |

`burst(T)` is `make_ndarray_fragment_t(T, 1)`. A write burst's data stream is then the very
stream that a 32-bit `make_axis_interface(4)` is, and an AXI-Stream joins it with one
`INTRF_ASSIGN` ([S32](#spikes)), with the width converters and FIFOs that exist for those. One
difference stays: a CPU's byte write has holes in its `keep`, which AXI allows in `wstrb` and
the AXI-Stream blocks don't expect.

## Fix first

Each of these would otherwise shape the source of the library, a device or a host, and leave
it to be revisited. So they land before the code that needs them, each with its own tests and
guide text. They are in the order to work through. None is in the repository. All but #146,
#405 and #443 were tried together in a scratch copy of the compiler. There, native simulation
still refuses #470's part named in a loop.

| # | What | Without it | Size | Before |
|---|---|---|---|---|
| 1 | [#469](issues_inventory.md#issue-469): `x: Inst[make_x(...)]` runs `make_x` again and again from Python 3.14 | Every factory needs a name first, `my_x = make_x(...)`. One line with a bus ran `make_bus` 153 times | about 35 lines | the bus |
| 2 | [#470](issues_inventory.md#issue-470): one part of a port in `INTRF_ASSIGN` inside a `@hw_func`, or a part named in a loop | Two assignments for each part, one per direction, in the library and in each host that joins parts | about 50 lines | the bus |
| 3 | [#146](issues_inventory.md#issue-146), its Pypeline half: native simulation misses a declaration inside a compile-time `if`, or a type that an unrolled loop binds. A register declared in a loop becomes an error | The arbiter declares the registers and `Feedback`s of every option at its top, used or not | S | the bus |
| 4 | [CF1](#compiler-features): a reversed interface as a part of another | The library writes each response stream out by hand, with a type that joins no other | S | the bus |
| 5 | [CF6](#compiler-features): a whole port as an argument of a function | A `@MAIN` connects each of a bus's streams twice, once per direction, or the design uses a global `Inst` where a local call would do. Today the form is accepted and connects nothing ([#478](issues_inventory.md#issue-478)) | S to M | the bus |
| 6 | [CF3, then CF4](#compiler-features): crossings | A FIFO per stream and a `@MAIN` per clock in the design | M | the first design on two clocks |
| 7 | [#405](issues_inventory.md#issue-405) and [#443](issues_inventory.md#issue-443): reversed bit slices, and shift amounts of any width | The FFT's `rev()` and `uint16_t(1) << s` are written another way | XS each | the FFT |

#470, CF1 and CF6 walk the leaves of an interface in the same way, so they share one walker.
[Code today and after each fix](#code-today-and-after-each-fix) shows each item.

These known issues are not in the way. Code in the usual style doesn't meet them, and fixing
them wouldn't change it:

- [#425](issues_inventory.md#issue-425), [#411](issues_inventory.md#issue-411),
  [#353](issues_inventory.md#issue-353) and [#460](issues_inventory.md#issue-460): one type
  per local, locals declared before an `if`, and one line for each use of a stateful
  function, outside `if`s and ternaries.
- [#410](issues_inventory.md#issue-410): the VHDL leaves out a function whose result is
  unused, with its `sim_assert`s. The library uses the result of its `always_ready` check.
- [#441](issues_inventory.md#issue-441): a name bound in the top design replaces the same name
  in a function that a factory made. The library's names are ones a design is unlikely to
  bind, and it has no generated source, which is exposed in the same way.
- [#455](issues_inventory.md#issue-455) and [#454](issues_inventory.md#issue-454): interface
  functions with two objects for one stream type, or a plain value fed back. The stream
  library's blocks join as they are.
- [#475](issues_inventory.md#issue-475): a struct method that reads `context.clock`, used on
  two clocks. `.xfer()` doesn't read it.
- [#477](issues_inventory.md#issue-477): native simulation doesn't see a name that is bound
  below a function with registers. Files are written in the order of use.
- [#476](issues_inventory.md#issue-476): strings in raw mode. The bus has none.
- [#358](issues_inventory.md#issue-358): `@enum` members that match a VHDL reserved word or a
  port. None of StreamSoC's state names does.
- [#457](issues_inventory.md#issue-457): Vivado can keep registers that only simulation checks
  use. Area is measured without them.

Native simulation runs a design in which a wire's writer function has two instances, and
elaboration rejects it with a clear error. So new wiring is elaborated before a native run is
trusted.

### Code today and after each fix

Code under "Today" runs on the repository's compiler. Code under "After" needs that item and
those above it in the table ([S34](#spikes)). Items 4 to 6 are under
[Compiler features](#code-today-and-after-each-feature).

**1. [#469](issues_inventory.md#issue-469):** a factory called in the declaration of an instance.

```python
# Today
ddr_bus = shared_bus.make_bus(ddr_bus_types, DDR_HOSTS)
ddr: Inst[ddr_bus]

# After
ddr: Inst[shared_bus.make_bus(ddr_bus_types, DDR_HOSTS)]
```

**2. [#470](issues_inventory.md#issue-470):** parts of a port joined inside a `@hw_func`, by name
and in a loop. Here `o` is the function's result.

```python
# Today: one assignment per direction
o.ddr_if.write_if = writer_if
o.writer_if = ddr_if.write_if
for part in host_if_t._fields:
    o.out_if[part] = in_if[part]
    o.in_if[part] = out_if[part]

# After
INTRF_ASSIGN(o.ddr_if.write_if, writer_if)
for part in host_if_t._fields:
    INTRF_ASSIGN(o.out_if[part], in_if[part])
```

**3. [#146](issues_inventory.md#issue-146):** a register that only one option of a factory uses.

```python
# Today: declared for every bus, used or not
turn: Reg[num_t]
if in_order:
    turn += 1

# After
if in_order:
    turn: Reg[num_t]
    turn += 1
```

**7. [#405](issues_inventory.md#issue-405) and [#443](issues_inventory.md#issue-443):** the FFT's
bit-reversed index and its butterfly size, with a `uint16_t` `s`. The `1` has a type in both,
as in C: a bare `1` is one bit wide in the hardware ([#480](issues_inventory.md#issue-480)).

```python
# Today
bits: uint1_t[LOG2_NFFT] = uint_to_array_le(j, 1)
reversed_bits: uint1_t[LOG2_NFFT]
for k in range(LOG2_NFFT):
    reversed_bits[k] = bits[LOG2_NFFT - 1 - k]
array_index: index_t = array_to_uint_le(reversed_bits)
amount: uint4_t = s                       # the shifter's own width for a uint16_t
m: uint16_t = uint16_t(1) << amount

# After
array_index: index_t = j[0:LOG2_NFFT - 1]
m: uint16_t = uint16_t(1) << s
```

## Compiler features

None of these knows about buses. All but CF3 and CF4 work for any `@interface`, with or without
valid/ready ([S21](#spikes)). CF3 and CF4 make FIFOs, so every part of the port must be a
stream; any other part is an error that names it.

| # | Feature | What it removes | Where | Size |
|---|---|---|---|---|
| CF1 | `Feedback[X_if_t]` as an interface field: a nested interface the other way round | The library's own reversed stream type, and the tuple form for responses | `_split_field` in [`interface.py`](../include/pypeline/interface.py), and `INTRF_ASSIGN` in `pypeline.py` and `PY_TO_LOGIC.py` | S |
| CF3 | `Fifo[X_if_t]`: a FIFO per stream of an interface | A declaration and a line per stream in hand-made crossings | `_FifoType` and `_make_global_fifo_async_parts` in `pypeline.py`, `GlobalFifoDecl._realize_async` in `PY_TO_LOGIC.py`, and a one-clock `make_interface_fifo` in the stream library | S to M |
| CF4 | `Inst` ports that cross clocks | The FIFOs and the `@MAIN` per clock: moving a host to another clock changes only that clock | A `GlobalInstDecl` for modules with a `split` that, like `GlobalFifoDecl`, adds its `@MAIN`s after clock assignment (`_add_late_mains`), one per part, with CF3's crossings between them | M |
| CF6 | A whole port as an argument: `Wire[X_if_t]`, a part of one, or `X_if_t(a_if=..., b_if=...)` built from these. The call connects both halves | Global instances and per-leaf wiring where a `@MAIN` calls a module | `_elab_call` and the scan for written wires in `PY_TO_LOGIC.py`, `_GlobalWireRewriter` in `pypeline.py` | S to M |

- **CF1 comes first.** CF3 and CF4 tell by it which of a port's streams run from the device
  to the host.
- **CF4 is opt-in.** `make_bus` gives its module two attributes: `clock_port`, the port whose
  clock the bus takes (or `clock`, with the device inside), and `split`. Once clocks
  are assigned, the compiler passes `split` the hosts used on each other clock, which are parts
  of `hosts_if`, and gets back one module per part, and how many words each crossing must hold.
  `optimize=` only changes what `split` returns: a host's own streams, or an arbiter for
  several. On one clock, `make_bus` uses the same `split` for its hosts' `domain`s and joins the
  parts with one-clock FIFOs. Any other `Inst` used on two clocks stays the error it is.
- **CF6 has rules to settle, with tests:**
  - The call connects a port's two directions as `INTRF_ASSIGN` would, and what the module
    drives counts as a write by the `@MAIN` that calls it.
  - A call may give some ports whole and others as halves. Its result has every returned half,
    as today.
  - A port made of others takes each of them in one of these forms, to any depth. An array of
    ports, for numbered hosts, is a `Wire[X_if_t[n]]` or a list.
  - It works in a `@MAIN` and in any other function that may write global wires. A port that a
    function got as an argument is passed on as its halves, as today.
- **CF4 has a second user:** the C VGA library declares its own 256-word pixel FIFO, which
  a Pypeline library can't do
  ([gap 3](pypeline_stream_soc_gaps.md#3-generating-module-level-hardware-from-python-code)).
- **CF4 has rules to settle, with tests:**
  - Each host is on one clock of its own choice, though all are in `hosts_if`. A second clock
    on one host's part is an error that names both users.
  - A bare host `@MAIN` should take the bus's clock, as through any `Inst`. Only a host
    with a clock of its own crosses.
  - A bus with its device inside, hosts on several clocks and no `clock=` is an error that
    asks for it.
  - An async FIFO isn't reset, so a reset of the bus's clock must not lose or repeat what
    is in the crossings.
- CF3 and CF4 also need rows in the crossing report, the design diagram and the sweep's
  timing attribution, and changes to the guide's
  [limitations](pypeline_guide.md#limitations--not-yet-supported).

### Code today and after each feature

"Today" and "After" mean the same as [for the fixes](#code-today-and-after-each-fix).

**CF1:** a host's port whose responses go to a FIFO, `words: Fifo[axi_read_data_t]`.

```python
# Today: a type of its own for a response stream, which joins no other stream
@interface
class read_data_if_t(NamedTuple):
    stream: Feedback[make_stream_t(axi_read_data_t)]
    ready:  uint1_t

@interface
class host_read_if_t(NamedTuple):
    req_if:  axi_read_req_if_t
    data_if: read_data_if_t

# ... in the host's @MAIN
words.wr.stream = ddr_if.data_if.stream
ddr_if.data_if.ready = words.wr.ready
if ddr_if.data_if.stream.xfer(ddr_if.data_if.ready):
    ...

# After
@interface
class host_read_if_t(NamedTuple):
    req_if:  axi_read_req_if_t
    data_if: Feedback[axi_read_data_if_t]

# ... in the host's @MAIN
INTRF_ASSIGN(words.wr, ddr_if.data_if)
if ddr_if.data_if.xfer():
    ...
```

**CF6:** two hosts of a bus that a `@MAIN` calls.

```python
# Today: every stream twice, once per direction. y_if_t is a response type as in CF1
@MAIN(cpu_clk)
def shared_sqrt():
    o = sqrt_bus(hosts_if=sqrt_bus.hosts_if_t.fwd_t(
        power_if=host_calc_if_t.fwd_t(
            x_if=x_if_t.fwd_t(stream=power.sqrt_if.x_if.stream),
            y_if=y_if_t.fwd_t(ready=power.sqrt_if.y_if.ready),
        ),
        gpu_if=host_calc_if_t.fwd_t(
            x_if=x_if_t.fwd_t(stream=gpu.sqrt_if.x_if.stream),
            y_if=y_if_t.fwd_t(ready=gpu.sqrt_if.y_if.ready),
        ),
    ))
    power.sqrt_if.x_if.ready = o.hosts_if.power_if.x_if.ready
    power.sqrt_if.y_if.stream = o.hosts_if.power_if.y_if.stream
    gpu.sqrt_if.x_if.ready = o.hosts_if.gpu_if.x_if.ready
    gpu.sqrt_if.y_if.stream = o.hosts_if.gpu_if.y_if.stream

# After
@MAIN(cpu_clk)
def shared_sqrt():
    sqrt_bus(hosts_if=sqrt_bus.hosts_if_t(power_if=power.sqrt_if, gpu_if=gpu.sqrt_if))
```

The other way today is a global instance, `sqrt: Inst[sqrt_bus]`, with an `INTRF_ASSIGN` for each
host.

**CF3, then CF4:** a host that only reads, on another clock than the bus. A host that also writes
has five streams, so five FIFOs today.

```python
# Today: a FIFO for each stream, and a @MAIN on each clock
cpu_req:  Fifo[axi_read_req_t] = global_fifo(16)
cpu_data: Fifo[axi_read_data_t] = global_fifo(16)

@MAIN(cpu_clk)
def cpu_side():
    INTRF_ASSIGN(cpu_req.wr, cpu.ddr_if.req_if)
    cpu.ddr_if.data_if.stream = cpu_data.rd.stream
    cpu_data.rd.ready = cpu.ddr_if.data_if.ready

@MAIN(ui_clk)
def ddr_side():
    INTRF_ASSIGN(ddr.hosts_if.cpu_if.req_if, cpu_req.rd)
    cpu_data.wr.stream = ddr.hosts_if.cpu_if.data_if.stream
    ddr.hosts_if.cpu_if.data_if.ready = cpu_data.wr.ready

# After CF3: a FIFO for each port
cpu_ddr: Fifo[host_read_if_t] = global_fifo(16)

@MAIN(cpu_clk)
def cpu_side():
    INTRF_ASSIGN(cpu_ddr.wr, cpu.ddr_if)

@MAIN(ui_clk)
def ddr_side():
    INTRF_ASSIGN(ddr.hosts_if.cpu_if, cpu_ddr.rd)

# After CF4: the same line as on one clock
@MAIN(cpu_clk)
def connect_cpu():
    INTRF_ASSIGN(ddr.hosts_if.cpu_if, cpu.ddr_if)
```

## Spikes

Each ran with Python 3.14.4 and GHDL 5.0.1, as `--comb` builds: S1 to S20 on commit `3a3d411e`,
S21 to S27 on `5becb04e`, S28 to S33 on `613accad`, S34 on `f7f9cc7e`. "Both simulators" means native simulation
and the generated cocotb testbench in GHDL. "Four clocks" and "three clocks" are the same
source with unrelated clocks, built with `--no_synth` and run in GHDL from a hand-written
testbench. *Prototype* marks a run on the scratch compiler. S1 to S8 used an earlier arbiter,
which held a host until its transfer was done.

Not tried yet: CF4 with several hosts as parts of one port (its prototype had a port for each host),
`buffer=`, `dev_buffer=` and `domain=` as options of `make_bus`, the default `max_in_flight` of a
port that crosses clocks, the shared pipeline's rate at a real clock, and
`make_stream_to_writes`.

| Spike | What it tries | Result |
|---|---|---|
| S1 | The whole bus as one `Inst`: a CPU-like, a posted-write and a slow read host, a RAM | Works. Both simulators agree cycle by cycle, whether a host uses its port directly or through a `Wire` of its own. `.xfer()` works on requests and responses |
| S2 | S1 with a hand-declared `Fifo[T]` for each stream | Works in both simulators, and on four clocks with all data correct. Response streams need the tuple form |
| S3 | *Prototype CF1:* S2 with `Feedback[X_if_t]` responses | Every connection is an `INTRF_ASSIGN`. Same output as S2 |
| S4 | *Prototype CF3:* S2 with one `Fifo[X_if_t]` per host port | Same output as S2, and all data correct on four clocks |
| S5 | Numbered hosts | An array inside a port's interface works in both simulators |
| S6 | The FSM core and a second host share a RAM through the bus. C firmware writes and reads words, stores a byte, and waits for a word from the other host | Passes in both simulators. The staged core passes natively |
| S7 | The bus's device port joined to the MIG's 28 AXI signals that the design uses, as flat pins | Elaborates. The top entity has plain vectors and no records |
| S8 | One transfer in flight per host | One count per channel hangs a writing host. A count per request stream works in both simulators |
| S10 | One arbiter with four hosts that always ask, natively | The first two rows of [Full rate](#full-rate). Device FIFOs 2, 4 and 8 deep give 687, 722 and 744. A priority host never waits while the device is ready. Every address arrives with its own data word |
| S12 | *Prototype CF4:* StreamSoC's six hosts on one clock and, with only the clock module changed, on three (83.33, 62.5 and 25 MHz) | No crossing on one clock. On three clocks 15, or 8 for area, with every word right in both, and the two rates of [Throughput or area](#throughput-or-area) |
| S13 | *Prototype CF3:* both versions on one clock, with one-clock FIFOs as the crossings | Five busy hosts share equally: 79 or 80 transfers each in 400 cycles, and 79 to 82 for area. A weight of 2 doubles a host's share in both |
| S14 | StreamSoC's hosts and widths, every stream on pins, in Yosys | The LUTs and flip-flops of [Throughput or area](#throughput-or-area) |
| S15 | A reader that asks every cycle from a device that answers after 30, and single accesses on an idle bus, natively | The reader gets 478 words per 1,000 cycles with a limit of 16, 942 with 32 and 1,000 with 64. The cycles are in [Full rate](#full-rate) |
| S16 | *Prototype CF4:* three clocks, with the counts on each host's clock and the crossing's response FIFO as the only buffer. Two hosts stop taking responses for 600 cycles | Every word is right with limits of 16, 32 and 64, and for area. The device never waits. A 62.5 MHz writer sends 367, 727 and 750 transfers per 1,000 bus cycles, and its clock allows 750 |
| S17 | Four hosts share a pipeline of eight adders, fixed at 5 stages, with a device module that passes the ids along. *Prototype CF4:* three of them on another clock | Every result is right in both simulators and on two clocks, also for a slow host and for one with a single call in flight |
| S18 | A display reads in bursts of 16 through the bus as it is, beside a slow host that reads single words | Both get every word in order, in both simulators, and the display's FIFO never runs empty |
| S19 | The MIG's own Verilog (version 4.2: AXI port, user interface and controller), with a model of the PHY and the DRAM that answers each read with its address, in Icarus Verilog. Runs of 5,000 to 16,000 cycles, with StreamSoC's MIG settings and with the other address order | The rates of [The DDR3's rate](#the-ddr3s-rate), and the 249 and 475 of [Full rate](#full-rate). All read data is right |
| S20 | *Prototype CF4:* the generated bus in front of S19's MIG, as a netlist from Yosys: StreamSoC's six hosts on three clocks, in both versions. The GPU and the frame-buffer writer never pause, the display reads for 25 MHz pixels, and the CPU makes one access at a time. Runs of 8,000 cycles | The MIG rows of [Throughput or area](#throughput-or-area). Each address arrives with its own word, all read data is right, and the MIG is never ready for a write without one offered |
| S21 | *Prototype CF1 and #470:* an interface with credits and plain fields and no valid/ready, with a reversed part, and parts joined one by one | Both simulators print the same values in every cycle. The compiler without them refuses the reversed part |
| S22 | *Prototype:* [the memory test](#the-memory-test) with the RAM inside the bus and in order, with the RAM in a module of its own and ids, and with the MIG's pins and ids | The two with a RAM pass, with the same output in every cycle, in both simulators. The one with pins elaborates and its VHDL is written. It wasn't simulated |
| S23 | *Prototype:* `device=make_stream_auto_pipeline(f)`, and a block RAM table through `connect=` with converters | All results are right: the pipeline's natively, with a fast host and a slow one, and the table's in both simulators |
| S24 | *Prototype:* the memory test's bus joined by hand from one `Inst` per channel | The same output as `make_bus` for 90 cycles, natively |
| S25 | *Prototype:* `in_order=True`: two hosts that always ask, with a device that answers after 30 cycles, natively. Then a bus with four hosts that read and write, `max_in_flight=16`, in Yosys for the xc7a100t, both ways | 500 transfers in 500 cycles, none lost. 529 LUTs, LUT RAM included, and 941 flip-flops, against 491 and 907 with ids |
| S26 | `mem: Inst[make_bus(...)]` on Python 3.14, without and with the fix of #469 | `make_bus` runs 153 times and elaboration takes 92 s before it stops at another missing feature. With the fix it runs 3 times, and the whole build takes 15 s |
| S27 | *Prototype:* a device that answers one host after 4 cycles and the other after 20, so out of order, by id | In both simulators, 100 of the first 208 answers come after the answer to a later request, each host gets its own words in order, and the device answers in every cycle |
| S28 | A whole `Wire[X_if_t]` as a port's argument. *Prototype CF6:* the same with the feature, for a port with parts in both directions | Without the feature: with the results connected leaf by leaf, native simulation is right and GHDL rejects the VHDL. With the results unused, nothing is connected, and neither simulator nor the build says so. With it, one line connects the port, both simulators agree, and the `whole_port_argument` reproducers pass |
| S29 | *Prototype CF1 and CF6:* the bus library with one `hosts_if` port and no generated source, with readers that always ask. The port is built in the call from named hosts' wires, a list or an array wire, given as one wire, or an `Inst`'s. With ids, with `in_order=True`, and with `always_ready` hosts | Every word is right in both simulators, and the device takes a request in each of 300 cycles |
| S30 | *Prototype:* S29's arbiter with a single reader, which never pauses, with limits of latency + 3 to latency + 6 and a device that answers after 1, 4, 10 or 20 cycles, natively | Full rate from latency + 5 on, for each latency. The table is in [Slow hosts](#slow-hosts) |
| S31 | *Prototype:* a plain function as `device=`, with the muxes from and to two hosts inside its `AUTO_PIPELINE`, at 2 stages. One host pauses at times | All results are right in both simulators. Each host gets 96 or 97 results in the first 199 cycles, and also with `always_ready` hosts, natively |
| S32 | A stream of `make_ndarray_fragment_t(make_kept_data_bus_t(uint8_t, 4), 1)` in a port, joined to a `make_axis_interface(4)` wire with `INTRF_ASSIGN` | The same words and last flags in both simulators, on the compiler as it is |
| S33 | An `Inst` whose one port has a named port and an array of ports in it, each joined with `INTRF_ASSIGN`, the array's in a loop | The same values in both simulators, on the compiler as it is |
| S34 | The code [of each fix](#code-today-and-after-each-fix) and [of each feature](#code-today-and-after-each-feature), as small designs with plain integers for the AXI and float types. "After" is on the scratch compiler, so without #146, #405 and #443 | "Today" and "After" print the same values in both simulators, except #470's loop, whose "After" runs in GHDL only. The crossings also pass in GHDL with two unrelated clocks: 53 words read, all right, in each of the three forms |

S12's builds are the evidence that one source serves one clock and several. No spike measured
a clock rate, so phase 2's synthesis tests are the first to.

## Phases

Each phase passes its own tests and updates its own docs. No phase leaves a workaround for a
later one to remove.

```text
 1. language --> 2. bus, and memory --> 3. the DDR3, --> 4. several --> 5. the CPU's
    fixes           test on a RAM          one clock        clocks         memory test
                                                                                |
                                         StreamSoC's plan: its hosts <----------+
```

1. **The language first:** rows 1 to 5 of [Fix first](#fix-first), in that order. The
   known-issue tests become ordinary ones. CF1 and CF6 are tested with an interface that isn't a
   stream, too.
2. **The bus on one clock, and the memory test on a block RAM.**
   - `include/pypeline/shared_bus/`: the types, `make_arbiter`, `make_host_buffer`,
     `make_bus` with [each form of `device=`](#inside-or-outside) and with `domain=` on one
     clock, `make_bus_ram` and `make_start_logic`.
   - `examples/pypeline/shared_bus/`: [the memory test](#the-memory-test), in both simulators
     and on the Arty.
   - Tests, in both simulators: each response reaches its host with the right data; named
     and numbered hosts; equal shares, weights and priority; requests in any order; an
     offered request stays; a stopped host doesn't stall the others; `always_ready` and
     posted hosts; `max_in_flight=1`; each `buffer=`; `domain=` with both `optimize`
     versions; a read-only bus; a single host; each way to give a device; one that answers
     out of order, by id, and one with `in_order=True`; by hand against `make_bus`.
     Errors: a device in a form that isn't supported, a wrong `connect`, a missing
     `dev_latency`, more hosts than ids, a response that an `always_ready` host doesn't take
     (its `sim_assert`), and two devices, two responses and bursts name themselves.
   - Full-rate tests: hosts that always have a transfer keep an always-ready device busy in
     every cycle, also when one host's data word is late, and reach the rates of
     [Full rate](#full-rate) with a random device and one with a long latency. The default
     `max_in_flight` keeps the full rate, and one less doesn't, for each kind of buffer.
   - Synthesis tests of the arbiter, of a pipeline shared by many hosts, and of the example's
     top. They measure the arbiter's delay and what the default response buffers cost. They
     also show that no path starts at an `always_ready` host's `ready`.
   - The library's guide, `pypeline_shared_bus_guide.md` beside its code, as the RISC-V
     library has. It holds the diagrams of this plan;
     [which way things run](#which-way-things-run); hosts and their options; the table of
     devices that `device=` takes and an example of each; a bus by hand; the C names and links
     to the wiki; and later several clocks. The language guide shows only the simplest use, a
     few hosts and a device inside, and links to it.
3. **The memory test on the DDR3, on one clock, in hardware only.**
   - The AXI payload types, the module with the MIG's pins and
     [its reset](#the-migs-reset), and the MIG in the Arty's
     [`board.vhd`](../examples/arty/board.vhd). An instance is there, commented out, with
     `arqos` tied to 0. StreamSoC's IP core for it is added to the repository
     ([the MIG's settings](#the-ddr3s-rate)).
   - The hosts, the bus and the MIG's port all run on the MIG's 83.33 MHz clock. Only the
     device changes from phase 2.
   - The build and its timing are checked before the board. There is no simulation of the MIG
     unless [the steps for a failure](#the-memory-test) come to it.
4. **Several clocks with no change to the design:** CF3, then CF4 with both `optimize`
   versions and `clock=`. The memory test of phase 3 is built with `TWO_CLOCKS`, with nothing
   else changed, and runs on the board again ([How it is tested](#testing-several-clocks)).
5. **The CPU tests both memories.**
   - `make_cpu_window`, `MemoryMap.add_window` and `make_mapped_core`'s `window=`.
   - Firmware writes a memory, reads it back and checks it while another host writes: the
     shared RAM on both multi-cycle cores and in both simulators, then the DDR3 on the board,
     where the CPU's reset waits for the MIG.
   - On the board, more hosts, on the MIG's clock, write and read without pause, alone and
     together. The CPU prints the transfers the MIG takes per 1,000 cycles, the cycles in
     which it was ready and the bus offered nothing (there should be none), and how long a
     read takes. That checks [The DDR3's rate](#the-ddr3s-rate), `mig.LATENCY` and the default
     `max_in_flight`, and picks the hosts' `weight`.

**Then StreamSoC takes over.** Its [document](pypeline_stream_soc_gaps.md) becomes the plan and
this one is deleted. What the library's guide and design notes don't hold by then moves there:

- **StreamSoC's hosts,** one at a time as each
  [gap 5](pypeline_stream_soc_gaps.md#5-dataflow-device-libraries) device lands: the VGA
  reader with its priority, the GPU, the frame-buffer writer, then
  [`make_stream_to_writes`](#sending-requests-and-moving-data) with power and audio. All
  use single words, as in C, and the bus has `optimize="area"`. Phase 5's counters show that
  the MIG never waits for the bus with all of them running, and that the display's FIFO never
  runs empty. If it does, `arqos` and `weight` are the settings to try.
- **An example of a shared pipeline,** with several numbered hosts, on one clock and on two.
- **What is deferred here.**

## Deferred

- **Several devices and several responses** ([Room for later](#room-for-later)).
- **Bursts.** The display's reads can use them with no change to the bus. Write bursts need
  the [burst types](#axi-bursts-as-axi-stream), and StreamSoC's bus then changes to
  `optimize="throughput"` ([Throughput or area](#throughput-or-area)).
- **A 128-bit MIG port** ([Room for later](#room-for-later)).
- **`axi_reads_to_u32_stream`:** no StreamSoC device uses it.
- **Blocking reads and writes.** A helper FSM can do them: it holds its input stream's
  `ready` at 0 until the response comes, as the CPU window does. No other StreamSoC host
  works that way.
