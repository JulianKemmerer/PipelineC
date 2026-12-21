# Shared Resource Bus Planning

This is the plan for Pypeline's shared resource bus: a library that lets several hosts,
each in its own `@MAIN`, share one device through valid/ready request and response
channels, as PipelineC's [shared resource bus](https://github.com/JulianKemmerer/PipelineC/wiki/Shared-Resource-Bus)
does with its read and write channels. Its first user is StreamSoC's DDR3 memory, which six hosts share
([gap 2](pypeline_stream_soc_gaps.md#2-shared-resource-bus-and-axi-memory-mapped-library)
of the StreamSoC port). The plan describes how the C bus works, small experiments
(spikes) with Pypeline's features, how hosts connect to a bus (compiler instance arrays
compared with plain wires), the bus on one clock, the bus across clocks, the compiler
features that would make it easier, and phases in order. Keep the plan current: when a
phase lands, change its section to say what was built and where.

Statements about current behavior say how they were checked. The spikes, small designs
kept outside the repository and described in [Spikes](#spikes), ran against commit
`9724e1e5` with Python 3.14, in native simulation, in elaboration (`--comb --no_synth`)
and in GHDL through the generated cocotb testbench. The known-issue reproducers of the
bugs they found ([Known issues on the path](#known-issues-on-the-path)) ran against commit
`95e6cb50`. Nothing was synthesized and nothing ran on a board.

## Table of Contents

- [Goal and scope](#goal-and-scope)
- [Principles](#principles)
- [How the PipelineC bus works](#how-the-pipelinec-bus-works)
  - [Channels and types](#channels-and-types)
  - [Declaring a bus](#declaring-a-bus)
  - [Arbitration](#arbitration)
  - [Hosts](#hosts)
  - [Devices](#devices)
  - [Several host clock domains](#several-host-clock-domains)
  - [StreamSoC's DDR3 bus](#streamsocs-ddr3-bus)
  - [What to keep and what to change](#what-to-keep-and-what-to-change)
- [Spikes](#spikes)
- [Connecting hosts to a bus](#connecting-hosts-to-a-bus)
  - [1. Instance arrays in the compiler](#1-instance-arrays-in-the-compiler)
  - [2. A plain array wire](#2-a-plain-array-wire)
  - [3. A struct of named ports](#3-a-struct-of-named-ports)
  - [4. Ports owned by the hosts](#4-ports-owned-by-the-hosts)
  - [5. The arbiter as a global instance](#5-the-arbiter-as-a-global-instance)
  - [Comparison](#comparison)
  - [Recommendation](#recommendation)
- [The bus on one clock](#the-bus-on-one-clock)
  - [Types](#types)
  - [The arbiter](#the-arbiter)
  - [Host helpers](#host-helpers)
  - [Wiring a bus](#wiring-a-bus)
  - [Example and tests](#example-and-tests)
- [Several clock domains](#several-clock-domains)
  - [Where to cross](#where-to-cross)
  - [Shares across levels](#shares-across-levels)
  - [The crossing](#the-crossing)
  - [Ids across levels](#ids-across-levels)
  - [Testing several clocks](#testing-several-clocks)
- [Bursts and several responses](#bursts-and-several-responses)
- [The CPU window](#the-cpu-window)
- [Compiler features](#compiler-features)
- [Known issues on the path](#known-issues-on-the-path)
- [Phases](#phases)
- [Deferred](#deferred)

## Goal and scope

A shared resource bus connects several hosts to one device. Hosts send requests, an
arbiter passes one request at a time to the device, and each response goes back to the
host that asked. A bus has the channels its design declares, each with requests and a
response named by the design: AXI's read and write for the DDR3, one generic
request/response channel for a shared pipeline, or a read channel alone for a read-only
device ([Types](#types)). Each host's port has only the channels that host uses.

The users, counted:

- **StreamSoC's DDR3:** six hosts in three clock domains and one device port, the Xilinx
  MIG's AXI port ([StreamSoC's DDR3 bus](#streamsocs-ddr3-bus)). This is the only user the
  port needs.
- **StreamSoC's buttons** sit behind an AXI-Lite register device. The memory map's
  register banks replace it, so it needs no bus (gap 2).
- **PipelineC's bus examples** (`examples/shared_resource_bus/`: graphics demos and a
  pipeline shared as a resource) are demos that no port needs.
- No Pypeline design uses a shared bus yet.

So the plan covers the generic bus with the parts StreamSoC uses: the bus types with
their declared channels and the round-robin arbiter on one clock; the AXI channels and
payload types, the adapter to the MIG's AXI port and StreamSoC's read-priority port; the
host helpers and data movers; the bus across clocks; and the CPU's window into the bus.
Left out, as in C: bursts (C's header warns that "bursts are not supported yet") and more
than one device port. Also left out: channels with more than one response. The types,
arbiter and crossings leave room for bursts and extra responses
([Bursts and several responses](#bursts-and-several-responses)). C's header also warns
that the "User cannot use IDs". Here ids belong to the arbiters, and a host's port has
none unless the host declares its own ([Types](#types)). A pipeline shared as a resource
needs only a generic channel; a library device for it waits for a user
([Deferred](#deferred)).

## Principles

- **Library first.** The bus is Pypeline library code in `include/pypeline/` and needs no
  compiler change ([layering rules](../src/AGENTS.md#where-a-change-belongs)). A compiler feature
  comes in only where [Compiler features](#compiler-features) names what it removes.
- **Blocks compose through arguments and returns.** The library supplies types,
  `@hw_func`s and factories. The design declares the wires and FIFOs and writes the
  wiring `@MAIN`s, as the RISC-V example's SoC module connects its devices to the memory
  map ([Adding a device](../examples/pypeline/riscv/README.md#adding-a-device)). Library
  code that makes a bus's `@MAIN`s, wires and FIFOs is future work
  ([Deferred](#deferred)).
- **Only what is used is built.** A bus has the channels its design declares, and a
  host's port has only the channels and response fields that host uses. No field is
  there to be tied off: no id where nothing sets one, no `last` until a stream carries
  bursts, and no weight except between arbiters. C has `uint1_t` "Dummy write signals"
  for read-only uses, and its host ports carry ids that the arbiter overwrites.
- **One clock first, then crossings.** The bus across clocks is the one-clock arbiter
  with clock-crossing FIFOs between arbiter levels, not a second design.
- **Do as StreamSoC does unless this plan says otherwise:** the same channels, field
  names, arbitration policy and in-flight limit. [What to keep and what to
  change](#what-to-keep-and-what-to-change) lists each departure with its reason.
- **Names a hardware engineer recognizes.** Ports and the arbiter's inputs are named
  after their hosts (`gpu.ddr_port`, `from_hosts.gpu`), and channels after AXI's.
- **Tested like other libraries:** native simulation, GHDL for the generated VHDL, and a
  synthesis test for each reusable block and for the composed top
  ([AGENTS.md](../include/pypeline/AGENTS.md#writing-pypeline-designs-and-libraries)).

## How the PipelineC bus works

PipelineC's bus is about 4,500 lines of C headers:
[`shared_resource_bus.h`](../include/shared_resource_bus.h) (types, arbiters, host
helpers), [`shared_resource_bus_decl.h`](../include/shared_resource_bus_decl.h) (one bus
instance), [`multi_host_clk_shared_resource_bus_decl.h`](../include/multi_host_clk_shared_resource_bus_decl.h),
[`shared_resource_bus_pipeline.h`](../include/shared_resource_bus_pipeline.h) and the
AXI library [`axi/axi_shared_bus.h`](../include/axi/axi_shared_bus.h). The
[wiki page](https://github.com/JulianKemmerer/PipelineC/wiki/Shared-Resource-Bus)
introduces it with graphics demos.

### Channels and types

The bus has AXI's five channels, each with a payload, an `id`, a `valid` and a `ready`.
The payloads are the user's types; the AXI library's are:

| Channel | Driven by | AXI payload | Also |
|---|---|---|---|
| Write request | host | `axi_write_req_t`: `awaddr`, `awlen`, `awsize`, `awburst` | |
| Write data | host | `axi_write_data_t`: `wdata[4]`, `wstrb[4]` | `last` |
| Write response | device | `axi_write_resp_t`: `bresp` | |
| Read request | host | `axi_read_req_t`: `araddr`, `arlen`, `arsize`, `arburst` | |
| Read data | device | `axi_read_data_t`: `rdata[4]`, `rresp` | `last` |

`SHARED_BUS_TYPE_DEF(name, ...)` takes the five payload types, adds the handshake fields
and groups the channels by direction:

```c
<name>_host_to_dev_t:  write.req, write.data, write.resp_ready, read.req, read.data_ready
<name>_dev_to_host_t:  write.resp, write.req_ready, write.data_ready, read.data, read.req_ready
```

`id_t` is `uint16_t`. The header warns: "User cannot use IDs (only used internally by
arb), and bursts are not supported yet (1 cycle tlast=1 xfers only)". The host-side types
still carry the fields: every channel has an `id`, write data's marked "AXI3 only", which
the arbiter overwrites ("Overides/ignores host value"), and both data channels have a
`last`, which the host helpers set to 1.

### Declaring a bus

A design declares one bus instance by `#define`-ing the bus's name, types and port counts
and including `shared_resource_bus_decl.h` ("Using this file as a hacky macro for
looping"), which expands the `SHARED_BUS_DECL` macro and the per-port FIFOs:

- **The host's view is one pair of wires per bus,**
  `<bus>_host_to_dev_wire_on_host_clk` and `<bus>_dev_to_host_wire_on_host_clk`, which
  every host writes and reads under those names (through macros such as
  `host_to_dev(bus, domain)`).
- **Instance arrays make that work.** `#pragma INST_ARRAY` ties each wire to an array of
  `NUM_HOST_PORTS` elements: every function instance that writes the single wire gets
  its own element, and its reads of the reverse wire return its own element
  ([Global Variables wiki](https://github.com/JulianKemmerer/PipelineC/wiki/Global-Variables#shared-global-variable-instance-arrays)).
  A host never names a port number. The array size must equal the number of writer
  instances.
- **Five clock-crossing FIFOs per host port** (`ASYNC_CLK_CROSSING`, depth
  `SHARED_RES_CLK_CROSS_FIFO_DEPTH` = 16, "min is 16 due to Xilinx XPM FIFO"), with a
  wiring `@MAIN` on each side. The header notes "INST_ARRAY doesnt support async fifos",
  so the FIFOs are declared per port, by macros repeated for up to 128 ports: most of
  `shared_resource_bus_decl.h`'s 1,219 lines. When the host and device clocks are the
  same, the same declarations build synchronous FIFOs
  ([Which FIFO hardware is generated](pipelinec_multiple_clock_domains.md#which-fifo-hardware-is-generated)).
- **In-flight limits.** The host-side wiring
  (`SHARED_BUS_ASYNC_FIFO_HOST_WIRING_PIPELINED`) counts each port's transfers in flight
  and closes the port's request handshakes at the FIFO depth. The response FIFOs then
  always have room, so a host that is slow to take its responses never stalls the device.

### Arbitration

`SHARED_BUS_ARB_PIPELINED(type, bus, NUM_DEV_PORTS)`, placed in the design's device-side
`@MAIN`, instantiates `<bus>_dev_arb_pipelined(from_devs[], from_hosts[])`. "Pipelined"
means several transfers in flight; the arbiter adds no pipeline registers.

- Each device port has a read selection and a write selection register. Each moves on
  round robin after a handshake, and stays on its host while no other host has a
  request.
- The selected host's request goes to the device with its `id` replaced by the host's
  port number ("Overides/ignores host value").
- A write keeps one host for its request and its data word: `wr_req_done` and
  `wr_data_done` hold the selection until both have gone through. These two flags are
  single registers shared by all device ports, so they work for one device port only;
  StreamSoC has one.
- Responses go back by id, and the addressed host's `ready` goes to the device.
- The selections are registers; the muxes between the port FIFOs and the device are
  combinational.

Two older arbiters in the file, `_dev_arb` and `_dev_arb_pipelined_greedy`, are marked
"DONT USE, IS OLD NEEDS FIXING". `_dev_multi_host_read_only_connect` is a rotating
one-hot connection without muxes, for pipelines shared as read-only resources.

### Hosts

- **Per-cycle helpers:** `_write_start_logic` (request, then data, both in one cycle when
  the device is ready), `_write_finish_logic`, `_read_start_logic` and
  `_read_finish_logic`, small FSMs a host calls every cycle. StreamSoC's GPU and
  frame-buffer writer use `_write_start_logic`.
- **Blocking calls** `<bus>_read(addr)` and `<bus>_write(addr, data)`, with `_start` and
  `_finish` halves for several transfers in flight, are for derived-FSM threads (C
  functions that wait with `__clk()`). Pypeline has no such threads, so these don't
  carry over.
- **Data movers:** `u32_stream_to_axi_writes` turns descriptors (`axi_descriptor_t`:
  `addr`, `num_words`) and a stream of 32-bit words into writes, and
  `axi_reads_to_u32_stream` turns reads into a stream. Firmware fills the descriptors
  with the `mm_axi_desc_*` macros.

### Devices

- `axi_shared_bus_dev_ctrl_pipelined` renames the bus fields to the MIG's 32-bit AXI port
  (`axi32_host_to_dev_t`), ids included. It has no logic.
- `rd_pri_port_arb` is a 2:1 arbiter in front of the device. Reads from the priority port
  (VGA) always win and carry id `0xFF`; writes pass through from the other port.
- `DECL_AXI_SHARED_BUS_CSR_DEV` makes an AXI-Lite-like register device (StreamSoC's
  buttons).
- `shared_resource_bus_pipeline.h` puts a pipeline behind a bus used read-only: arguments
  go out as read requests and results come back as read data (the Mandelbrot demo). The
  bus type still has all five channels, the write ones declared as `uint1_t` ("Dummy
  write signals").

### Several host clock domains

`multi_host_clk_shared_resource_bus_decl.h` declares one sub-bus per host clock domain,
at most two (`HOST0`, `HOST1`), each with its own instance arrays and per-port FIFOs. A
device-side `@MAIN` concatenates their arrays into one array of `TOTAL_HOST_PORTS` for
the arbiter. Hosts name their domain: `host_to_dev(axi_xil_mem, cpu)`.

### StreamSoC's DDR3 bus

[`shared_ddr/hardware/device.c`](../examples/stream_soc/shared_ddr/hardware/device.c)
declares the bus `axi_xil_mem` with two host domains of 4 and 1 ports and one device
port on the MIG's 83.33 MHz user-interface clock, and adds the priority read port:

| Host | Source | Clock | Traffic | Port |
|---|---|---|---|---|
| CPU memory-map window | [`cpu/hardware/devices.c`](../examples/stream_soc/cpu/hardware/devices.c) | CPU, 62.5 MHz | reads and writes, one at a time | `cpu` domain |
| Camera frame-buffer writer `fb_pos_main` | [`video/fb_pos/hardware/device.c`](../examples/stream_soc/video/fb_pos/hardware/device.c) | CPU | writes, responses dropped | `cpu` domain |
| GPU `gpu_main` | [`gpu/hardware/device.c`](../examples/stream_soc/gpu/hardware/device.c) | CPU | writes, responses dropped | `cpu` domain |
| Power-spectrum writer | [`power/hardware/device.c`](../examples/stream_soc/power/hardware/device.c) | CPU | writes (`u32_stream_to_axi_writes`) | `cpu` domain |
| Ethernet audio writer `rx_main` | [`eth_to_i2s/hardware/device.c`](../examples/stream_soc/eth_to_i2s/hardware/device.c) | Ethernet receive, 25 MHz | writes (`u32_stream_to_axi_writes`) | `i2s` domain |
| VGA reader `host_vga_reader` | [`vga/hardware/device.c`](../examples/stream_soc/vga/hardware/device.c) | MIG, 83.33 MHz | reads, as many in flight as its FIFO has room | priority port |

The device-side `@MAIN`, `axi_shared_bus_dev_arb_connect`, chains the round-robin
arbiter, `rd_pri_port_arb` and the AXI adapter to the MIG's ports. The five host ports
cross clocks through 25 FIFOs.

### What to keep and what to change

Keep:

- AXI's five channels and their field names for the AXI bus, so C hosts port line by
  line;
- the arbitration policy: a selection per channel (C's read and write), round robin, a
  write's request and data from one host, responses routed by id;
- an equal share of the device for each host port;
- in-flight limits and a response buffer per host port (C's per-port FIFOs), so a slow
  host never stalls the device;
- a clock-crossing FIFO per request and response stream, so reads and writes cross
  independently ([The crossing](#the-crossing));
- the per-cycle host helpers and the data movers.

Change:

- **Channels are declared.** A bus has the request/response channels its design names,
  each with one or more requests (a write's request and data word) and, for now, one
  response. C's bus always has the five, so a read-only use carries dummy write channels
  ([Types](#types)).
- **A host's port has only what the host uses.** A write-only host's port has no read
  channel, and a host that drops a channel's responses has no response fields for it
  ([Types](#types)).
- **Channels are interfaces nested in the port.** C's port is two flat structs, one per
  direction. Here a port is an interface with a field per channel, and each request and
  response is a stream interface of its own, so a stream meets a stream module's port or
  a FIFO end in one assignment each way ([Types](#types)).
- **Ids are the arbiters', not the hosts'.** A host's port has no id field; each arbiter
  puts its input's number above the incoming id, so arbiters nest and responses find
  their way back through several levels ([Ids across levels](#ids-across-levels)). The
  priority port gets an ordinary input number instead of id `0xFF`. A host that sets
  its own ids declares id bits, and the arbiter extends them like any input's.
- **No instance arrays.** Hosts connect through plain wires
  ([Connecting hosts to a bus](#connecting-hosts-to-a-bus)).
- **An arbiter's inputs are named, and each channel has its own.** The arbiter takes a
  struct with a field per host (`from_hosts.gpu`), and a channel arbitrates only between
  the hosts that use it, so a channel used by one host has no mux and no id bits.
- **Shares are weights.** Each host port has a weight, 1 by default, and nested arbiters
  pass the weights of their busy hosts up, so ports keep equal shares when some cross
  clocks through a shared arbiter ([Shares across levels](#shares-across-levels)).
- **Response buffers are optional per host,** on by default; a host that always takes
  its responses can do without ([The arbiter](#the-arbiter)).
- **Cross once per clock domain, not once per host port.** Hosts on one clock share an
  arbiter and one crossing ([Where to cross](#where-to-cross)).
- **Write-done flags per device port,** if the arbiter ever serves more than one.
- **No blocking `read()` and `write()` calls:** Pypeline hosts are FSMs or stream
  modules.

## Spikes

Each spike is a small design run natively (`--sim --comb --run all`), elaborated
(`--comb --no_synth`) and, where elaboration passed, run through GHDL with the generated
cocotb testbench (`--sim --comb --cocotb --ghdl --run all`). S2, S3, S6 and S8 share a
toy bus: three hosts send four numbered requests each, a round-robin arbiter `@hw_func`
with a one-cycle "add 1" device answers, and each host checks its responses with
`sim_assert`.

| Spike | What it tries | Result |
|---|---|---|
| S1 | An `@interface` whose fields are two channel interfaces, and its `.wire_t` | `.wire_t` keeps only each nested interface's forward half: a nested stream's `ready` and the read channel's response are missing ([#430](https://github.com/JulianKemmerer/PipelineC/issues/430)) |
| S2 | A plain array wire `hosts: Wire[port_t[3]]`. Three host `@MAIN`s made by one factory (`MAIN(make_host(i), name=f"host{i}")`) each write `hosts[i].h2d` at a constant index and read `hosts[i].d2h`; one arbiter `@MAIN` copies every `h2d` into the arbiter's array argument and writes every `d2h` back | Works. Native simulation and GHDL print the same 12 responses, each at its host |
| S3 | S2 with the arbiter `@MAIN` made by a library factory that closes over the bus module | Making the function never finishes: `pypeline._stable_key` walks the module object's `__dict__` ([#428](https://github.com/JulianKemmerer/PipelineC/issues/428)). In a copy that keys a module by its name, elaboration passes and native simulation fails with `AttributeError: module 'sbus' has no attribute 'hosts'` ([#429](https://github.com/JulianKemmerer/PipelineC/issues/429)) |
| S4 | One `@hw_func` that writes a wire, called from two `@MAIN`s (a helper shared by two hosts) | Elaboration stops: `is written by 'bus_drive', which has 2 instance(s) in the hierarchy (must be exactly 1)`. Native simulation runs it without an error |
| S5 | An array of stream interfaces as a wire, `Wire[chan_if_t[2]]`, and the form `Wire[chan_if_t.wire_t[2]]` | The first fails natively (`KeyError: Feedback[uint1_t]`) and in elaboration (`'stream_if_t' has no field 'stream'`) ([#432](https://github.com/JulianKemmerer/PipelineC/issues/432)). The second works natively and in GHDL |
| S6 | The arbiter as a global instance, `bus0: Inst[arbiter]`, with plain array ports; hosts write `bus0.from_hosts[i]` and read `bus0.out.to_hosts[i]` | Works natively, in elaboration and in GHDL, with S2's output |
| S7 | A bus module named `bus` (found in S2's first version) | Elaboration renames the reference to `bus_v`, since `bus` is a VHDL reserved word, and stops with `Unknown reference base 'bus_v' in func 'host'` for an element of its wire ([#431](https://github.com/JulianKemmerer/PipelineC/issues/431)). Native simulation runs |
| S8 | Each host module owns its port wire (`port: Wire[port_t]`), and the bus `@MAIN` connects them: one line per host, or a loop over a tuple of the host modules | One line per host works natively and in GHDL, with S2's output. The loop fails natively (`module 'host0' has no attribute 'port'`) and in elaboration (`Unknown reference base 'HOSTS'`, or `'host'` when the loop uses `enumerate`) ([#429](https://github.com/JulianKemmerer/PipelineC/issues/429)) |
| S9 | Nested channel ports: a `port_if_t` with a field per channel, whose channel interface holds a request stream interface and a response interface whose stream comes back. One host drives its port wire's forward leaves, one feeds its request stream from a global FIFO's read end, one is an `Inst[f]` stream module with the port as an output port. The bus `@MAIN` reads each port leaf by leaf, whole (the arbiter's inputs typed `.wire_t`), or in a loop over (name, module) pairs that writes the reverse leaves by channel and stream name (`host.port[ch][req].ready`). A host side's device port meets two crossing FIFOs through a `.fb_t` built inline at the call, as an `Inst[f]`, and through `@cast`s from flat structs | Every form works natively and in GHDL, the bus forms with S2's 12 responses; the leaf and whole forms synthesize (sky130, `--comb`) at the same clock rate with no logic loop. A local can't be a `.fb_t`, and a function returning a `.fwd_t` field must take the `.fb_t` of the same name (the port-pairing check), so the device side is an output interface port |

## Connecting hosts to a bus

The instance array is the C bus's central trick. This section compares it with what
Pypeline does with plain wires. In every option a host drives the request half of its
port and reads the response half, and the bus reads every request half and drives every
response half. Pypeline's rule for that is the
[split compound wire](pypeline_guide.md#splitting-a-compound-wire-across-multiple-writer-functions):
constant indices and fields split a wire between writer functions, each with exactly one
instance; overlapping writers are an error that names both; a field nobody drives reads
zero.

### 1. Instance arrays in the compiler

A Pypeline instance array could look like this:

```python
ddr_port: Wire[port_t, INST_ARRAY(5)]   # hypothetical: an element per writer instance

@MAIN(cpu_clk)
def gpu_main():
    ddr_port.write.req.stream = ...     # this instance's element
    rsp = ddr_port.write.resp.stream    # this instance's element

@MAIN(cpu_clk)
def ddr_bus():
    r = arbiter(ddr_port.elements, ...)   # hypothetical: the whole array
```

The compiler would need:

- **Access by instance.** Each writer's wire port connects to its own element in the
  generated top level, as C's `VHDL.WRITE_MULTIMAIN_TOP` does, and native simulation
  redirects each instance's reads and writes to its element.
- **An order.** Element numbers come from sorting the writer instances, so they must be
  a pure function of the source. C sorts them, but writes the connections into `top.vhd`
  in a hash-dependent order ([#403](issues_inventory.md#issue-403)). The order is also
  the arbitration order and the id, so renaming a `@MAIN` silently renumbers the ports.
- **A count.** Either the declared size is checked against the writers, as C does, or the
  size is inferred, which needs every writer elaborated before the arbiter's types
  exist: a second elaboration phase.
- **Every consumer of global wires** changes: the access table
  (`ParserState.global_wire_access`), the VHDL top level, the diagram, the sweep's
  attribution and native simulation.
- **Clocks stay as they are.** C refuses instance arrays across clocks ("Cannot have
  multiple clock domains for write shared instance array global") and declares its async
  FIFOs per port by hand. A Pypeline wire may have a clock per element, but the arbiter
  reads every element in one `@MAIN`, so a bus across clocks still needs an array per
  domain and crossings.

Size L: both simulation paths, the VHDL top level, the diagram and sweep, and tests.

Users gain hosts that don't name a port. They lose the port's identity: a waveform shows
`ddr_port(3)` with nothing saying it is the GPU; the number changes when unrelated names
change; there is no place for per-host options (read-only, priority, in-flight limit);
and a host whose read and write logic sit in two `@MAIN`s silently takes two ports.

### 2. A plain array wire

A plain array works today (S2):

```python
ddr_hosts: Wire[port_t[N_HOSTS]]   # one element per host

@MAIN(cpu_clk)
def gpu_main():
    ddr_hosts[GPU].write.req.stream = ...
    rsp = ddr_hosts[GPU].write.resp.stream
```

- Each host names its element with a constant: an index from the bus module (`GPU = 2`),
  a factory argument (`make_host(i)`), or the index of an unrolled loop in a `@MAIN` that
  calls N copies of one host function. The loop is the Pypeline form of the wiki's
  `INST_ARRAY` example, where N thread instances each drive one input of an accumulator:

  ```python
  increment_values: Wire[uint32_t[N_THREADS]]   # read by the accumulating @MAIN
  increment_sums: Wire[uint32_t[N_THREADS]]     # written by it

  @MAIN
  def threads():                                # N_THREADS instances of one function
      for tid in range(N_THREADS):
          increment_values[tid] = incrementer_thread(tid, increment_sums[tid])
  ```

- The size is a Python value computed from the host list, so it can't disagree with the
  hosts. An element nobody drives reads zero: an idle host.
- Two writers of one element are an error naming both. A helper that writes a port and is
  called from two `@MAIN`s gets S4's error.
- With several writers, a write through a hardware index is not supported
  ([#350](https://github.com/JulianKemmerer/PipelineC/discussions/350)), so the wiring
  uses constant indices; the arbiter's muxes work on its own local arrays.
- Each element is on its writer's clock and is read on that clock
  ([Which clock a global wire is on](pypeline_guide.md#which-clock-a-global-wire-is-on)),
  so a bus across clocks has an array per clock domain.

### 3. A struct of named ports

The bus module lists its hosts by name, and a builder makes a struct with one port per
name, as `make_mem_map` builds its records
([`mem_map.py`](../include/pypeline/cpu/mem_map.py)):

```python
DDR_HOSTS = ("cpu", "fb_pos", "gpu", "power")
ddr_ports_t = struct(NamedTuple("ddr_ports_t", [(name, port_t) for name in DDR_HOSTS]))
ddr_ports: Wire[ddr_ports_t]

@MAIN(cpu_clk)
def gpu_main():
    ddr_ports.gpu.write.req.stream = ...
```

The bus `@MAIN` loops over the names with `ddr_ports[name]`. The VHDL shows the names, and
per-host options sit next to them. Every host imports the bus module. Not spiked:
`record[name]` on a global wire inside an unrolled loop.

### 4. Ports owned by the hosts

Each host module declares its own port, as each RISC-V device declares its own wires,
and the bus module imports the hosts and connects them: one line per host in, and one
per leaf the bus drives back (S8, S9):

```python
# gpu.py
ddr_port: Wire[ddr_types.ddr_posted_write_bus.port_if_t]   # this device's DDR3 port; the bus drives its reverse leaves

# ddr.py, the SoC's bus module
from_hosts.gpu = gpu.ddr_port
...
gpu.ddr_port.write.req.ready = r.to_hosts.gpu.write.req.ready
gpu.ddr_port.write.data.ready = r.to_hosts.gpu.write.data.ready
```

- Hosts know neither the bus nor each other, so a GPU module can go into another SoC.
- The VHDL shows `gpu_ddr_port`.
- The bus module's host list sets the arbitration order and the ids.
- A loop over a list of the host modules can do the wiring instead
  ([Wiring a bus](#wiring-a-bus)).

### 5. The arbiter as a global instance

`ddr_arb: Inst[arbiter]` turns the arbiter's ports into a wire, with no wiring `@MAIN`
(S6). Hosts write `ddr_arb.from_hosts[GPU]` and read `ddr_arb.out.to_hosts[GPU]`. This is
option 2 under the instance's port names. An instance can't be put on a stated clock, and
its ports can't be arrays of interface halves
([Limitations](pypeline_guide.md#limitations--not-yet-supported)).

### Comparison

| | 1. Instance arrays | 2. Array wire | 3. Named struct | 4. Host-owned ports | 5. `Inst` arbiter |
|---|---|---|---|---|---|
| Works today | No: L compiler work | Yes (S2) | Not spiked | Yes (S8, S9) | Yes (S6) |
| A host names | nothing | its index | the bus and its name | its own wire | the instance and its index |
| Adding a host | the host; the size | an index; the size | a name | the host's wire; a list entry (and its lines in the bus, unless the bus loops over the list) | an index; the size |
| VHDL shows | `ddr_port(3)` | `ddr_hosts(3)` | `ddr_ports.gpu` | `gpu_ddr_port` | `ddr_arb.from_hosts(3)` |
| Per-host options | no place | by index | by name | in the bus module's list | by index |
| Reusable host modules | yes | no: bound to an index | no: bound to the bus | yes | no |
| Several clocks | an array per domain | an array per domain | a struct per domain | yes: each port on its host's clock | no |

### Recommendation

- **Ports owned by the hosts (4)** for StreamSoC and SoCs like it. It is the RISC-V
  example's device idiom, keeps host modules reusable and gives every port a name.
- **A plain array wire (2)** when the hosts are copies of one function, indexed by an
  unrolled loop or by factory-made `@MAIN`s.
- **No instance arrays.** The "array of wires" can be a plain array, or a set of plain
  wires, because constant indices and fields split a wire between writers, unused parts
  read zero and overlaps are reported. What instance arrays add, automatic numbering, is
  what makes the ports anonymous, and it costs an L-sized compiler change. Revisit only
  if a design with many anonymous hosts appears.
- Options 3 and 5 stay open to users, but the library's examples use 4 and 2.

## The bus on one clock

The library goes in `include/pypeline/shared_bus/` (generic bus) and
`include/pypeline/axi/` (AXI payloads and adapters). Every name below is a proposal.

### Types

A bus is a list of named channels. A channel is a list of named requests, which a host
sends together, and a list of named responses, one for now
([Bursts and several responses](#bursts-and-several-responses)). The names are pairs like
the fields of a `NamedTuple`:

```python
read = shared_bus.channel([("req", axi_read_req_t)], [("data", axi_read_data_t)])
write = shared_bus.channel(
    [("req", axi_write_req_t), ("data", axi_write_data_t)], [("resp", axi_write_resp_t)]
)
ddr_bus = shared_bus.make_bus_t("ddr_bus", [("write", write), ("read", read)])
```

gives:

- `ddr_bus.port_if_t`, a host's port: an
  [`@interface`](pypeline_guide.md#bidirectional-ports-interface) with a field per
  channel, each the channel's interface. A channel's interface has a field per request,
  a [stream interface](pypeline_guide.md#the-stream-interface-validready-handshaking) of
  its payload (`.stream` to the device, `.ready` back), and a field per response, an
  interface the library builds the other way round (`.stream` back to the host, `.ready`
  to the device). Each `.stream` is a [`stream_t`](pypeline_guide.md#streams-stream_t)
  whose data is the payload. For the bus above the host drives `write.req.stream`,
  `write.data.stream`, `write.resp.ready`, `read.req.stream` and `read.data.ready`, and
  the bus drives `write.req.ready`, `write.data.ready`, `write.resp.stream`,
  `read.req.ready` and `read.data.stream`.
- `ddr_bus.port_if_t.fwd_t` and `ddr_bus.port_if_t.fb_t`, the port's halves: the
  host's outputs and the bus's. A port wire is `Wire[ddr_bus.port_if_t]`, whose nested
  fields hold both halves
  ([`Wire[SomeInterface]`](pypeline_guide.md#where-fwd_tfb_t-may-appear--and-where-it-may-not)):
  the host drives the forward leaves and the bus the reverse ones. A host written as a
  stream module has the port as an output port.
- `ddr_bus.write_if_t` and `ddr_bus.read_if_t`, each channel's interface
  (`<channel>_if_t`), and `ddr_bus.write.req_t` and so on, each stream's payload type.
- `ddr_bus.view(...)`, a host's view of the bus, with the same members.
- `ddr_bus.with_id_bits(n)` and `ddr_bus.with_weight_bits(n)`, the same bus with an id
  or a weight, for an arbiter's device side.

**A host's view** has only what the host uses. `ddr_bus.view("write")` has only the write
channel, for a host that only writes. `ddr_bus.view("write", responses=False)` also
leaves out the write channel's response interface, for a host that drops its responses. The
design's types module names each view it uses once. StreamSoC's hosts use four:

| Host | View |
|---|---|
| CPU window | `ddr_bus` |
| Power and audio writers | `ddr_write_bus = ddr_bus.view("write")` |
| GPU and frame-buffer writer | `ddr_posted_write_bus = ddr_bus.view("write", responses=False)` |
| VGA reader | `ddr_read_bus = ddr_bus.view("read")` |

**Fields only where they are used:**

- **Ids.** A host's port has no id field. An arbiter's device side has one, and each
  arbiter extends it ([The arbiter](#the-arbiter)). A host that sets its own ids, to
  take responses out of order as AXI allows between ids, uses a view with id bits
  (`ddr_bus.view("read", id_bits=2)`). The arbiter extends them as it extends another
  arbiter's. No StreamSoC host does. Where a channel has an id, it rides on the
  channel's first request and on its response, not on its other requests: a write's
  data word follows its request in order, as in AXI4, whose write data has no id.
- **`last`** only on a stream declared as a burst stream
  ([Bursts and several responses](#bursts-and-several-responses)). The AXI adapter
  drives the MIG's `wlast` to 1.
- **Weights** only on the device side of an arbiter that feeds another arbiter
  ([Shares across levels](#shares-across-levels)).

Other buses declare other channels:

```python
# A read-only device: no write channel at all.
rom_bus = shared_bus.make_bus_t("rom_bus", [("read", read)])

# A shared pipeline: one generic request/response channel, named for what it does.
# shared_bus.req_resp(a, b) is shared_bus.channel([("req", a)], [("resp", b)]).
div_bus = shared_bus.make_bus_t("div_bus", [("div", shared_bus.req_resp(div_args_t, div_result_t))])
```

The AXI library supplies `axi_bus.read_channel` and `axi_bus.write_channel`, the two
above with AXI's payloads, so the DDR3 bus is
`shared_bus.make_bus_t("ddr_bus", [("write", axi_bus.write_channel), ("read", axi_bus.read_channel)])`.

Because each request and response is a stream interface of its own, a stream meets a
FIFO end or a stream module's port in one assignment each way
(`port.write.req.stream = reqs.rd.stream`, `reqs.rd.ready = port.write.req.ready`).
Writing a whole half into a port wire takes a line per leaf (S9), the cost CF6 would
remove ([Compiler features](#compiler-features)).

### The arbiter

`shared_bus.make_arbiter(bus, hosts, weights=None, resp_buffers=None, max_in_flight=16, send_weights=False)`
returns a `@hw_func` like C's `dev_arb_pipelined` with one device port. `hosts` lists
each host's name and view. The arbiter takes `from_hosts` and returns `to_hosts`,
structs with a field per host (`arbiter.from_hosts_t`, `arbiter.to_hosts_t`):

- `from_hosts.gpu` is the GPU's whole port, its view's `port_if_t.wire_t`, of which the
  arbiter reads the forward leaves. A port wire then goes in with one assignment, where
  a `.fwd_t` would take one per forward leaf (S9).
- `to_hosts.gpu` is the half the bus drives, the view's `port_if_t.fb_t`.
- The device port `dev_if` is an output interface port, as on a stream module: an
  `arbiter.dev_bus.port_if_t.fb_t` argument and a `.fwd_t` return field of the same
  name, as the port-pairing check requires of a returned half (S9).

For N copies of one host on a plain array wire, `hosts` is a number and `from_hosts` and
`to_hosts` are arrays.

```python
DDR_HOSTS = [   # name and view; the order is the arbitration order and the ids
    ("cpu_window", ddr_bus),
    ("fb_pos", ddr_posted_write_bus),
    ("gpu", ddr_posted_write_bus),
    ("power", ddr_write_bus),
]
arbiter = shared_bus.make_arbiter(ddr_bus, DDR_HOSTS)   # equal shares, response buffers
arbiter = shared_bus.make_arbiter(ddr_bus, DDR_HOSTS, weights={"cpu_window": 2})  # 2 turns a round
arbiter = shared_bus.make_arbiter(ddr_bus, DDR_HOSTS, resp_buffers={"cpu_window": False})
```

- **C's policy, per channel:** each channel has its own selection (C's read and write
  selections) among the hosts whose views have the channel. It moves round robin and
  stays on a host that is the only one requesting. A channel's requests come from one
  host: the selection holds until each of them (a write's request and data word) has
  gone through. A channel only one host uses has no selection and no mux, such as the
  read channel above, which only the CPU window has.
- **Weights:** a selected host keeps its turn for up to its weight in transfers while it
  has requests. `weights=None` gives every host weight 1, C's policy. An input whose
  type has a weight (another arbiter's device side) uses the weight its requests carry
  ([Shares across levels](#shares-across-levels)). A dict by host name sets fixed weights
  instead (a tuple for an array of hosts). `send_weights=True` gives the device side a
  weight field for an arbiter that feeds another one.
- **Extended ids, per channel:** a channel's device side has `ceil(log2(n))` more id bits
  than the widest of its n inputs. A request leaves with its input's number above the
  input's own id, if it has one, and a response is routed by those bits and returned
  with the input's id. Hosts' views have no id, so for a host the id is its input's
  number: 2 bits for the four writers above, none for the one reader. `arbiter.dev_bus`
  is the device side's bus type.
- **In-flight limits and response buffers per host,** `max_in_flight` deep, so the
  device never waits for a slow host. This is StreamSoC's behavior, which gets it from
  its per-port FIFOs, and the default (`resp_buffers=None`, a buffer for every host that
  takes responses). A host given `False` has no buffer and no limit. It must take each
  response in the cycle it arrives, and a response it doesn't take stalls the device's
  response channel. The arbiter checks that with a `sim_assert`. A host whose view
  drops a channel's responses needs neither: the arbiter takes them for it, as
  StreamSoC's GPU and frame-buffer writer take theirs by holding `resp_ready` at 1.
- **Its own registers on the device side.** The arbiter has state, and stateful code
  finishes in one cycle, so the sweep adds no pipeline stages to its `@MAIN`
  ([`AUTO_PIPELINE`](pypeline_guide.md#auto_pipeline)). Skid buffers on its device-side
  channels cut the path from the hosts' logic to the device; the synthesis test measures
  what they cost.

### Host helpers

- `shared_bus.make_start(bus, channel)` and `make_finish(bus, channel)`: C's per-cycle
  helpers for any channel, `@hw_func`s with `Reg` state that a host's `@MAIN` calls every
  cycle. `make_start(ddr_bus, "write")` is C's `_write_start_logic`: it sends the
  channel's requests, all in one cycle when the device is ready. `make_finish` takes the
  response. Each reads the channel's part of the port wire whole (`ddr_port.write`, a
  `.wire_t`) and returns plain values: the requests as `stream_t`s, the response's
  ready. The host's `@MAIN` writes them to the port's forward leaves.
- Test parts: `make_bus_ram(bus, words, latency)`, an on-chip RAM behind a bus port (also
  a real shared RAM), and a traffic host that issues random reads and writes and checks
  the answers.

StreamSoC's GPU, ported:

```python
# gpu.py (sketch)
ddr_write = shared_bus.make_start(ddr_types.ddr_posted_write_bus, "write")
ddr_port: Wire[ddr_types.ddr_posted_write_bus.port_if_t]   # this device's DDR3 port; the bus drives its reverse leaves

@MAIN(cpu_clk)
def gpu_main():
    ...
    w = ddr_write(wr_req, wr_data, start, ddr_port.write)   # reads the readies
    ddr_port.write.req.stream = w.req   # no response: the GPU drops them, as in StreamSoC
    ddr_port.write.data.stream = w.data
```

### Wiring a bus

The SoC's bus module connects the hosts to the arbiter and the arbiter to the device.
The MIG sits outside the generated VHDL, so its AXI port is the `@MAIN`'s argument and
return value, which the AXI library's casts turn into the device port's halves and back
(S9's cast form):

```python
# ddr.py (sketch, one clock)
DDR_HOSTS = [   # name and view; the order is the arbitration order and the ids
    ("cpu_window", ddr_types.ddr_bus),
    ("fb_pos", ddr_types.ddr_posted_write_bus),
    ("gpu", ddr_types.ddr_posted_write_bus),
    ("power", ddr_types.ddr_write_bus),
]
arbiter = shared_bus.make_arbiter(ddr_types.ddr_bus, DDR_HOSTS)

@MAIN(clk)
def ddr_main(from_mig: axi32_dev_to_host_t) -> axi32_host_to_dev_t:
    # Each host's whole port in
    from_hosts: arbiter.from_hosts_t
    from_hosts.cpu_window = cpu_window.ddr_port
    from_hosts.fb_pos = fb_pos.ddr_port
    from_hosts.gpu = gpu.ddr_port
    from_hosts.power = power.ddr_port
    r = arbiter(from_hosts, arbiter.dev_bus.port_if_t.fb_t(from_mig))
    # Each leaf the bus drives back
    cpu_window.ddr_port.write.req.ready = r.to_hosts.cpu_window.write.req.ready
    cpu_window.ddr_port.write.data.ready = r.to_hosts.cpu_window.write.data.ready
    cpu_window.ddr_port.write.resp.stream = r.to_hosts.cpu_window.write.resp.stream
    cpu_window.ddr_port.read.req.ready = r.to_hosts.cpu_window.read.req.ready
    cpu_window.ddr_port.read.data.stream = r.to_hosts.cpu_window.read.data.stream
    fb_pos.ddr_port.write.req.ready = r.to_hosts.fb_pos.write.req.ready
    fb_pos.ddr_port.write.data.ready = r.to_hosts.fb_pos.write.data.ready
    ...                                 # gpu's two, power's three
    return axi32_host_to_dev_t(r.dev_if)
```

Each host takes a list entry, one line in and a line per leaf the bus drives: five for
the CPU window, two for a posted writer. Loops over a list that also holds the host
modules write them by channel and stream name, from the views' channel lists (S9; S8's
loops and S3's factory closing over the bus module also give the per-host lines'
responses natively and in GHDL):

```python
DDR_HOSTS = [   # name, module and view; the order is the arbitration order and the ids
    ("cpu_window", cpu_window, ddr_types.ddr_bus),
    ("fb_pos", fb_pos, ddr_types.ddr_posted_write_bus),
    ("gpu", gpu, ddr_types.ddr_posted_write_bus),
    ("power", power, ddr_types.ddr_write_bus),
]
arbiter = shared_bus.make_arbiter(ddr_types.ddr_bus, [(name, view) for name, _, view in DDR_HOSTS])

@MAIN(clk)
def ddr_main(from_mig: axi32_dev_to_host_t) -> axi32_host_to_dev_t:
    from_hosts: arbiter.from_hosts_t
    for name, host, _ in DDR_HOSTS:
        from_hosts[name] = host.ddr_port
    r = arbiter(from_hosts, arbiter.dev_bus.port_if_t.fb_t(from_mig))
    for name, host, view in DDR_HOSTS:
        for ch in view.channels:
            for req in ch.requests:
                host.ddr_port[ch.name][req].ready = r.to_hosts[name][ch.name][req].ready
            for resp in ch.responses:
                host.ddr_port[ch.name][resp].stream = r.to_hosts[name][ch.name][resp].stream
    return axi32_host_to_dev_t(r.dev_if)
```

### Example and tests

`examples/pypeline/shared_bus/`: three hosts in their own modules (a writer, a reader and
a traffic checker) sharing a `make_bus_ram`, and N copies of one host on a plain array
wire. Its tests:

- **Types:** a view has only its channels' fields, and a host's view has no id, `last`
  or weight field (checked on the types' `_fields`). A channel declared with two
  responses stops elaboration with an error naming the channel.
- **Native simulation:** every response reaches its host with the right data, the
  selection goes round robin and keeps each weight's share, no host exceeds its
  in-flight limit, a host that stops taking responses doesn't stall the others, a host
  without a response buffer gets its responses, a host whose view drops responses never
  stalls the device, and a read-only bus and a one-channel generic bus build.
- **GHDL comparison** (`native_vs_vhdl_sim`): the arbiter's per-host buffers are calls
  inside unrolled loops, and native simulation and the VHDL must keep each iteration's
  state apart ([#353](issues_inventory.md#issue-353) is the same-line case).
- **Synthesis tests** (`*_synth_top.py`, `device_models`) of the arbiter alone and of the
  example's top.

## Several clock domains

### Where to cross

C crosses once per host port. This plan crosses once per clock domain: the hosts on one
clock share a domain arbiter, its device side goes through one crossing, and an arbiter on
the device clock takes the crossings and the hosts that are already on that clock.
StreamSoC's bus becomes:

```
CPU, 62.5 MHz:         CPU window, fb_pos, GPU, power -> arbiter (4 hosts) -> crossing
Ethernet rx, 25 MHz:   audio writer ------------------------------------------> crossing
MIG, 83.33 MHz:        both crossings -> arbiter (2 inputs) -> read-priority arbiter <- VGA
                       -> AXI adapter -> MIG
```

A domain with one host, the audio writer, needs no arbiter: its port goes straight into
the crossing. Each arbiter's channels have only the inputs that use them: the CPU
domain's write channel has four hosts and its read channel one, the CPU window, and the
device arbiter's read channel has only the CPU crossing, since the audio writer only
writes.

Compared with C's per-port crossings: two crossings instead of five, and 8 FIFOs instead
of 25 ([The crossing](#the-crossing)). The CPU-domain hosts pass one more arbiter. Each
host port keeps an equal share of the device, as in C
([Shares across levels](#shares-across-levels)). A design that wants C's shape gives each
host its own crossing; the library is the same.

### Shares across levels

C's per-port crossings end in one round-robin arbiter, so each of StreamSoC's five ports
gets an equal turn: a fifth of the device's transfers when all five are busy, half each
when two are. With an arbiter per clock domain, plain round robin at the device would
give each domain an equal turn instead: with every host busy, the audio writer would get
half of the device and each CPU-domain host an eighth. Weights keep C's shares:

- An arbiter built with `send_weights=True` gives each channel's first request a weight
  as it leaves the device side: the sum of the weights of that channel's inputs that
  have a request in that cycle. A host port's weight is 1, or what the arbiter's
  `weights=` gives it. An input without a weight field, such as the audio crossing,
  counts as 1.
- An arbiter lets the input it selects keep its turn for as many transfers as the weight
  its request carries, then moves round robin.
- With every StreamSoC host writing, the CPU crossing's write requests carry 4 and the
  audio crossing's count as 1. So the device arbiter takes four CPU-domain writes for
  each audio write, and the domain arbiter spreads its four round robin: a fifth each,
  as in C. With only the GPU and the audio writer busy, the CPU crossing carries 1 and
  each gets half.
- A weight is the one its request was sent with, so after a host starts or stops, the
  shares settle once the requests already in the crossing (at most its depth, 16) have
  gone through.
- Other splits are parameters: `weights={"cpu_window": 2}` on the CPU domain's arbiter
  gives the CPU window two shares, and fixed `weights={"cpu": 1, "audio": 1}` on the
  device arbiter gives each clock domain half, whatever its number of hosts.
- Each channel has its own selection, so reads and writes share separately, as in C.
- Cost per arbiter and channel: an adder of the input weights and a turn counter. The
  weight adds 3 bits to the CPU crossing's write requests (its four writers' weights sum
  to at most 4). A channel with one input sends no weight, so its read requests carry
  none.

### The crossing

- **A FIFO per request and response stream,** as C has per host port. The CPU crossing
  has one for each of `write.req`, `write.data`, `write.resp`, `read.req` and
  `read.data`. Reads and writes cross independently, in the same cycle, and a stream
  that later carries bursts crosses beat by beat
  ([Bursts and several responses](#bursts-and-several-responses)). Packing a channel's
  requests into one FIFO word would serialize reads and writes and couldn't hold a write
  whose data is a burst.
- **FIFOs only for the channels a crossing's hosts use:** the audio crossing has the
  write channel's three. With the CPU crossing's five, that is 8 FIFOs where C has 25.
- **A channel's request streams stay paired by order.** The domain arbiter sends each of
  a channel's requests from the same host in the same order, and the device arbiter
  holds its selection until each has gone through. So a write's data word meets its
  request without an id, as in AXI4.
- **In-flight limits on the host side,** per channel, at its response FIFO's depth, so
  responses always fit and the device never waits for a slow clock domain. C's
  `SHARED_BUS_ASYNC_FIFO_HOST_WIRING_PIPELINED` keeps a counter per request stream for
  the same reason. `make_host_side(bus, hosts, depth)` is the domain's arbiter with
  `send_weights=True` and these limits.
- **Declared by the design.** The bus module declares a
  [global FIFO](pypeline_guide.md#fifot--global-fifos) per stream and writes a `@MAIN`
  per clock, and library functions on each side do the arbitration and limiting.
  Library code can't declare a `Fifo[T]`
  ([Limitations](pypeline_guide.md#limitations--not-yet-supported)), and making a bus's
  FIFOs and `@MAIN`s in library code is future work ([Deferred](#deferred)).

The host side is placed as a [global instance](pypeline_guide.md#instf--global-instances),
which runs on its users' clock, so each FIFO end meets its stream of the device port in
two lines (S9's instance form). Called as a function, the host side would take the
device port's `.fb_t` built inline from the FIFO ends instead.

```python
# ddr.py, the CPU domain's side (sketch)
host_side = shared_bus.make_host_side(ddr_types.ddr_bus, DDR_HOSTS, depth=16)
cpu_side: Inst[host_side]
cpu_write_req: Fifo[host_side.dev_bus.write.req_t] = global_fifo(16)
cpu_write_data: Fifo[host_side.dev_bus.write.data_t] = global_fifo(16)
cpu_write_resp: Fifo[host_side.dev_bus.write.resp_t] = global_fifo(16)
cpu_read_req: Fifo[host_side.dev_bus.read.req_t] = global_fifo(16)
cpu_read_data: Fifo[host_side.dev_bus.read.data_t] = global_fifo(16)

@MAIN(clocks.cpu_clk)
def ddr_cpu_side():
    # The hosts, as in Wiring a bus
    cpu_side.from_hosts.cpu_window = cpu_window.ddr_port
    cpu_window.ddr_port.write.req.ready = cpu_side.to_hosts.cpu_window.write.req.ready
    ...
    # Each crossing FIFO end meets its stream of the device port
    cpu_write_req.wr.stream = cpu_side.dev_if.write.req.stream
    cpu_side.dev_if.write.req.ready = cpu_write_req.wr.ready
    cpu_write_data.wr.stream = cpu_side.dev_if.write.data.stream
    cpu_side.dev_if.write.data.ready = cpu_write_data.wr.ready
    cpu_side.dev_if.write.resp.stream = cpu_write_resp.rd.stream
    cpu_write_resp.rd.ready = cpu_side.dev_if.write.resp.ready
    cpu_read_req.wr.stream = cpu_side.dev_if.read.req.stream
    cpu_side.dev_if.read.req.ready = cpu_read_req.wr.ready
    cpu_side.dev_if.read.data.stream = cpu_read_data.rd.stream
    cpu_read_data.rd.ready = cpu_side.dev_if.read.data.ready
```

The device side is a `@MAIN` on the MIG clock. Its arbiter has an input per crossing
(`("cpu", host_side.dev_bus)`, `("audio", ddr_types.ddr_write_bus)`): the `@MAIN` fills
each from the crossing's read ends (`from_hosts.cpu.write.req.stream = cpu_write_req.rd.stream`),
drives their readies and the response FIFOs' write ends from `r.to_hosts.cpu`, and
continues as in [Wiring a bus](#wiring-a-bus). The crossings use `global_fifo`, not
`global_async_fifo`, so the same bus module also builds on one clock
([Testing several clocks](#testing-several-clocks)).

### Ids across levels

Each arbiter adds `ceil(log2(n))` id bits to a channel with n inputs, and Python computes
every level's types:

- **Write ids:** the CPU domain's four writers give 2 bits and the device arbiter's two
  crossings 1 more, 3 in all.
- **Read ids:** only the CPU window reads in the CPU domain, and only the CPU crossing
  at the device arbiter, so neither adds a bit. The read-priority arbiter adds 1 for the
  VGA reader, 1 in all.

An arbiter's inputs may have different id widths (the CPU crossing's writes carry 2 bits,
the audio crossing's none), and its device side is as wide as the widest plus its own
bits. The AXI adapter pads each channel's ids to the AXI port's id field and checks at
elaboration that they fit.

### Testing several clocks

Native simulation and generated cocotb testbenches run one clock
([Simulation across clocks](pypeline_guide.md#simulation-across-clocks)), so:

- **A one-clock build of the same design.** A `param()` in the SoC's clock module puts
  every `@MAIN` on one clock. The crossings' `global_fifo`s then build synchronous FIFOs,
  and native simulation and GHDL run the whole bus: both arbiter levels, the crossings'
  streams, the in-flight limits and the ids. Only the FIFOs' latency differs from the real build,
  and valid/ready logic doesn't depend on it.
- **The real build** is checked by elaboration and synthesis, whose
  [crossing report](pypeline_guide.md#the-crossing-report) lists each async FIFO and its
  depth, then on the board.
- **A hand-written VHDL testbench** driving `top` with three clocks, as the guide
  suggests, is the fallback if the board shows a problem the one-clock build doesn't.

## Bursts and several responses

No user needs these yet, and the first phases build neither. The shapes above leave room
for both, and a host that uses single words keeps its code when they come:

- **Lists of streams.** A channel already takes lists of requests and responses, and a
  channel can mix single-word and burst streams: an AXI write is a single-word request,
  a burst of data words and a single-word response. The first phases accept one response
  per channel and stop elaboration with an error naming the channel otherwise. Each
  extra response is routed by its id as the first one is, and needs its own buffer and
  in-flight count.
- **Burst streams.** A request or response declared as a burst stream (say
  `shared_bus.burst("data", axi_write_data_t)`) gets a `last` field; a single-word
  stream has none.
- **The arbiter holds a burst.** A channel's selection holds until the last beat of each
  burst request has gone through, as it holds now until each request word has. Response
  beats are routed by id one beat at a time, so a device that interleaves read bursts
  of different ids, as AXI4 allows, needs nothing more.
- **In-flight limits count beats.** A response buffer holds beats, so a burst response
  needs the number of beats a request asks for: the channel gives it as a `@hw_func` of
  the request (`arlen + 1` for AXI). C's counters go up one per request and down one per
  response word, which holds only for single words.
- **Crossings pass beats.** A FIFO per stream carries a burst beat by beat, and a write's
  data burst follows its request in order ([The crossing](#the-crossing)).
- **Shares count transfers.** A host with long bursts would get more of the device's time
  than one with single words. Counting beats instead needs each request's beat count at
  the arbiter, a choice for when bursts come.

## The CPU window

StreamSoC's CPU reaches the DDR3 through a memory-map entry
([`devices.c`](../examples/stream_soc/cpu/hardware/devices.c)): in its START state a CPU
access becomes one bus read or write (`write_start_logic`, `read_start_logic`), and in its
END state the CPU waits for the response, one transfer at a time. In Pypeline the window
is a custom device of the
[memory map](../include/pypeline/riscv/pypeline_riscv_guide.md#memory-map)
(`mm.add(name, device=...)`) made by `shared_bus.make_window(bus)`, with its port owned by
the CPU's module like any host's. It needs a memory port that can wait, which the CPU
plan's [M6](cpu_planning.md#m6-multi-cycle-cores-at-the-boards-pin-clocks) adds; until
then a test host stands in for the CPU.

## Compiler features

None is needed for phases 1 to 3. Ranked by when the plan could use them:

| # | Feature | Kind | What it removes | Size | When |
|---|---|---|---|---|---|
| CF6 | Assigning an interface half to the matching leaves of an interface wire in one statement | Feature | The per-leaf lines of nested ports: a host's lines in the bus `@MAIN` (five for the CPU window) or its loops over channels and streams, and a host's lines writing its helper's requests | S to M | With phase 1's example, if its wiring proves long |
| CF4 | Arrays of interface port halves in `Inst[f]` ports | Feature | Option 5 with interface ports: an `Inst` arbiter whose host ports are an array of port halves | M | When option 5 gets its first user |
| CF7 | Wires, FIFOs and `@MAIN`s made by library code ([gap 3](pypeline_stream_soc_gaps.md#3-generating-module-level-hardware-from-python-code)) | Feature | Each bus module's FIFO declarations and wiring `@MAIN`s: `ddr = shared_bus.make_bus(...)` | M | Future work ([Deferred](#deferred)) |
| CF8 | Instance arrays | Feature | Port numbers in host code, for option 2 only | L | Not planned ([Recommendation](#recommendation)) |
| CF9 | Simulating several clocks, natively or with the generated testbench | Feature | The one-clock build used for testing | L | Its own project |

## Known issues on the path

None of these blocks StreamSoC: each has a workaround the plan already uses.

- [#410](issues_inventory.md#issue-410): the VHDL leaves out a call whose result is
  unused, with its `sim_print` and `sim_assert`. Test hosts use their helpers' results.
- [#358](issues_inventory.md#issue-358): `@enum` member names reach the VHDL unchanged.
  Host FSM states keep C's suffixed names (`REQ_STATE`); a member named like a port
  (`READ_DATA` beside a `read_data` port) fails GHDL.
- [#411](issues_inventory.md#issue-411): a local first assigned inside a runtime `if` is
  unknown after it, or holds the last arm's constant when the arms assign constants.
  Arbiter code declares its locals first.
- [#350](https://github.com/JulianKemmerer/PipelineC/discussions/350): no hardware-index
  writes into a wire with several writers. The wiring uses fields and constant indices.
- S4: native simulation runs a design in which a wire's writer function has two
  instances, which elaboration rejects with a clear error. Elaborate new wiring before
  trusting a native run.

## Phases

Each phase passes its own tests and updates its own docs.

1. **The generic bus on one clock:** `include/pypeline/shared_bus/` with channels, the
   bus types and host views; `make_arbiter` with named inputs, per-channel ids, weights
   and optional response buffers; the host helpers, `make_bus_ram` and the traffic host; `examples/pypeline/shared_bus/`; the
   native, GHDL and synthesis tests of [Example and tests](#example-and-tests); a guide
   section for users.
2. **AXI:** the AXI channels and payload types, the adapter to the MIG's 32-bit AXI port
   shape, the read-priority arbiter, the data movers (stream to writes, reads to stream)
   with their descriptors, and `axi_descriptor_t` in the generated `mem_map.h`. Tests run
   against `make_bus_ram` behind the AXI adapter, the AXI memory model gap 7 also needs.
3. **Several clocks:** `make_host_side`, a crossing FIFO per stream, nested ids and
   weights, and the one-clock build. Tested natively and in GHDL on one clock, then
   elaborated and synthesized with three clocks (Vivado, Arty part).
4. **StreamSoC's hosts:** the CPU window after the CPU plan's M6, then each host as its
   gap 5 device lands (VGA reader, frame-buffer writer, GPU, power, audio), and the MIG
   on the board.
5. **Compiler features by measured need:** see
   [Compiler features](#compiler-features).

## Deferred

- **Library-made bus modules** (CF7): a factory that declares a bus's crossing FIFOs and
  writes its wiring `@MAIN`s from a list of host modules. Until then the design writes
  its own `@MAIN`s and wiring, which phase 3 sizes.
- **More than one device port,** which C's arbiter supports with shared write-done flags.
  No user needs it.
- **Bursts and channels with several responses**
  ([Bursts and several responses](#bursts-and-several-responses)).
- **A library device for pipelines shared as resources** (`shared_resource_bus_pipeline.h`):
  the generic channel carries one, but no user needs it.
- **Blocking `read()` and `write()` calls:** they need FSM threads, which Pypeline lacks.
