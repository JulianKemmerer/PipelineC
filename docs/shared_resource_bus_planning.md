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
phase lands, change its section to say what was built and where, and remove answered
questions from [Open questions](#open-questions).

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
- [The CPU window](#the-cpu-window)
- [Compiler features](#compiler-features)
- [Known issues on the path](#known-issues-on-the-path)
- [Phases](#phases)
- [Deferred](#deferred)
- [Open questions](#open-questions)

## Goal and scope

A shared resource bus connects several hosts to one device. Hosts send requests, an
arbiter passes one request at a time to the device, and each response goes back to the
host that asked. A bus has the channels its design declares, each a request and a
response with names the design chooses: AXI's read and write for the DDR3, one generic
request/response channel for a shared pipeline, or a read channel alone for a read-only
device ([Types](#types)).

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
Left out, as in C: bursts and ids chosen by hosts (C's header warns that "User cannot use
IDs" and "bursts are not supported yet"), and more than one device port. A pipeline
shared as a resource needs only a generic channel; a library device for it waits for a
user ([Deferred](#deferred)).

## Principles

- **Library first.** The bus is Pypeline library code in `include/pypeline/` and needs no
  compiler change ([layering rules](../AGENTS.md#layering-rules)). A compiler feature
  comes in only where [Compiler features](#compiler-features) names what it removes.
- **Blocks compose through arguments and returns.** The library supplies types,
  `@hw_func`s and factories. The design declares the wires and FIFOs and writes the
  wiring `@MAIN`s, as the RISC-V example's SoC module connects its devices to the memory
  map ([Adding a device](../examples/pypeline/riscv/README.md#adding-a-device)). Library
  code that makes a bus's `@MAIN`s, wires and FIFOs is future work
  ([Deferred](#deferred)).
- **Only what is declared is built.** A bus has the channels its design declares, and a
  host port carries only those.
- **One clock first, then crossings.** The bus across clocks is the one-clock arbiter
  with clock-crossing FIFOs between arbiter levels, not a second design.
- **Do as StreamSoC does unless this plan says otherwise:** the same channels, field
  names, arbitration policy and in-flight limit. [What to keep and what to
  change](#what-to-keep-and-what-to-change) lists each departure with its reason.
- **Names a hardware engineer recognizes.** Ports are named after their hosts
  (`gpu.ddr_port`) and channels after AXI's.
- **Tested like other libraries:** native simulation, GHDL for the generated VHDL, and a
  synthesis test for each reusable block and for the composed top
  ([AGENTS.md](../AGENTS.md#writing-pypeline-designs-and-libraries)).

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
arb), and bursts are not supported yet (1 cycle tlast=1 xfers only)".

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
- the per-cycle host helpers and the data movers.

Change:

- **Channels are declared.** A bus has the request/response channels its design names,
  each with one or more requests (a write's request and data word) and one response. C's
  bus always has the five, so a read-only use carries dummy write channels
  ([Types](#types)).
- **No instance arrays.** Hosts connect through plain wires
  ([Connecting hosts to a bus](#connecting-hosts-to-a-bus)).
- **Shares are weights.** Each host port has a weight, 1 by default, and nested arbiters
  pass the weights of their busy hosts up, so ports keep equal shares when some cross
  clocks through a shared arbiter ([Shares across levels](#shares-across-levels)).
- **Response buffers are optional per host,** on by default; a host that always takes
  its responses can do without ([The arbiter](#the-arbiter)).
- **Ids are extended, not replaced.** Each arbiter puts its port number above the
  incoming id, so arbiters nest and responses find their way back through several
  levels ([Ids across levels](#ids-across-levels)). The priority port gets an ordinary
  port number instead of id `0xFF`.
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
| S1 | An `@interface` whose fields are two channel interfaces, and its `.wire_t` | `.wire_t` keeps only each nested interface's forward half: a nested stream's `ready` and the read channel's response are missing ([#430](issues_inventory.md#issue-430)) |
| S2 | A plain array wire `hosts: Wire[port_t[3]]`. Three host `@MAIN`s made by one factory (`MAIN(make_host(i), name=f"host{i}")`) each write `hosts[i].h2d` at a constant index and read `hosts[i].d2h`; one arbiter `@MAIN` copies every `h2d` into the arbiter's array argument and writes every `d2h` back | Works. Native simulation and GHDL print the same 12 responses, each at its host |
| S3 | S2 with the arbiter `@MAIN` made by a library factory that closes over the bus module | Making the function never finishes: `pypeline._stable_key` walks the module object's `__dict__` ([#428](issues_inventory.md#issue-428)). In a copy that keys a module by its name, elaboration passes and native simulation fails with `AttributeError: module 'sbus' has no attribute 'hosts'` ([#429](issues_inventory.md#issue-429)) |
| S4 | One `@hw_func` that writes a wire, called from two `@MAIN`s (a helper shared by two hosts) | Elaboration stops: `is written by 'bus_drive', which has 2 instance(s) in the hierarchy (must be exactly 1)`. Native simulation runs it without an error |
| S5 | An array of stream interfaces as a wire, `Wire[chan_if_t[2]]`, and the form `Wire[chan_if_t.wire_t[2]]` | The first fails natively (`KeyError: Feedback[uint1_t]`) and in elaboration (`'stream_if_t' has no field 'stream'`) ([#432](issues_inventory.md#issue-432)). The second works natively and in GHDL |
| S6 | The arbiter as a global instance, `bus0: Inst[arbiter]`, with plain array ports; hosts write `bus0.from_hosts[i]` and read `bus0.out.to_hosts[i]` | Works natively, in elaboration and in GHDL, with S2's output |
| S7 | A bus module named `bus` (found in S2's first version) | Elaboration renames the reference to `bus_v`, since `bus` is a VHDL reserved word, and stops with `Unknown reference base 'bus_v' in func 'host'` for an element of its wire ([#431](issues_inventory.md#issue-431)). Native simulation runs |
| S8 | Each host module owns its port wire (`port: Wire[port_t]`), and the bus `@MAIN` connects them: one line per host, or a loop over a tuple of the host modules | One line per host works natively and in GHDL, with S2's output. The loop fails natively (`module 'host0' has no attribute 'port'`) and in elaboration (`Unknown reference base 'HOSTS'`, or `'host'` when the loop uses `enumerate`) ([#429](issues_inventory.md#issue-429)) |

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
    ddr_port.to_dev = ...               # this instance's element
    rsp = ddr_port.to_host              # this instance's element

@MAIN(cpu_clk)
def ddr_bus():
    r = arbiter(ddr_port.elements.to_dev, ...)   # hypothetical: the whole array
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
    ddr_hosts[GPU].to_dev = ...
    rsp = ddr_hosts[GPU].to_host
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
    ddr_ports.gpu.to_dev = ...
```

The bus `@MAIN` loops over the names with `ddr_ports[name]`. The VHDL shows the names, and
per-host options sit next to them. Every host imports the bus module. Not spiked:
`record[name]` on a global wire inside an unrolled loop.

### 4. Ports owned by the hosts

Each host module declares its own port, as each RISC-V device declares its own wires,
and the bus module imports the hosts and connects them, one line per host and direction
(S8):

```python
# gpu.py
ddr_port: Wire[ddr_types.ddr_bus.port_if_t]   # this device's DDR3 port; the bus drives .to_host

# ddr.py, the SoC's bus module
from_hosts[2] = gpu.ddr_port.to_dev      # port 2: the GPU
...
gpu.ddr_port.to_host = r.to_hosts[2]
```

- Hosts know neither the bus nor each other, so a GPU module can go into another SoC.
- The VHDL shows `gpu_ddr_port`.
- The bus module's list sets the port numbers, which are the arbitration order and the
  ids.
- A loop over the host modules doesn't build yet (S8, [#429](issues_inventory.md#issue-429));
  [CF2](#compiler-features) would make the wiring one loop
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
| Works today | No: L compiler work | Yes (S2) | Not spiked | Yes (S8) | Yes (S6) |
| A host names | nothing | its index | the bus and its name | its own wire | the instance and its index |
| Adding a host | the host; the size | an index; the size | a name | the host's wire; 2 lines in the bus | an index; the size |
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

A bus is a list of named channels. A channel is one or more named requests, which a host
sends together, and one named response; the names are pairs like the fields of a
`NamedTuple`:

```python
read = shared_bus.channel([("req", axi_read_req_t)], ("data", axi_read_data_t))
write = shared_bus.channel(
    [("req", axi_write_req_t), ("data", axi_write_data_t)], ("resp", axi_write_resp_t)
)
ddr_bus = shared_bus.make_bus_t("ddr_bus", [("write", write), ("read", read)])
```

gives:

- `ddr_bus.to_dev_t`, the host's outputs: each request and the response's ready, under
  the channel's name. For the bus above these are C's field paths: `write.req`,
  `write.data`, `write.resp_ready`, `read.req`, `read.data_ready`. Each request and
  response is a [`stream_t`](pypeline_guide.md#streams-stream_t) whose data holds the
  id and the payload.
- `ddr_bus.to_host_t`, the bus's outputs: each request's ready and the response:
  `write.req_ready`, `write.data_ready`, `write.resp`, `read.req_ready`, `read.data`.
- `ddr_bus.port_if_t`, an [`@interface`](pypeline_guide.md#bidirectional-ports-interface)
  with two fields, `to_dev: ddr_bus.to_dev_t` and `to_host: Feedback[ddr_bus.to_host_t]`.
  A port wire is `Wire[ddr_bus.port_if_t]`: the host drives `to_dev` and the bus drives
  `to_host`. A host written as a stream module has it as an output port.
- `ddr_bus.with_id_bits(n)`, the same bus with wider ids, for an arbiter's device side.

Other buses declare other channels:

```python
# A read-only device: no write channel at all.
rom_bus = shared_bus.make_bus_t("rom_bus", [("read", read)])

# A shared pipeline: one generic request/response channel, named for what it does.
# shared_bus.req_resp(a, b) is shared_bus.channel([("req", a)], ("resp", b)).
div_bus = shared_bus.make_bus_t("div_bus", [("div", shared_bus.req_resp(div_args_t, div_result_t))])
```

The AXI library supplies `axi_bus.read_channel` and `axi_bus.write_channel`, the two
above with AXI's payloads, so the DDR3 bus is
`shared_bus.make_bus_t("ddr_bus", [("write", axi_bus.write_channel), ("read", axi_bus.read_channel)])`.

The port is a flat interface, one plain field and one `Feedback` field, the shape of a
stream interface, which S5's array form exercised. An interface of channel interfaces
would let each channel connect to a stream module in one assignment, but nested
interfaces lose their reverse halves in `.wire_t` ([#430](issues_inventory.md#issue-430),
CF3), and the flat shape already makes a write-only host one assignment per direction
(`ddr_port.to_dev.write = ...`).

### The arbiter

`shared_bus.make_arbiter(bus, n_hosts, weights=None, resp_buffers=None, max_in_flight=16)`
returns a `@hw_func` taking `from_hosts: bus.to_dev_t[n_hosts]` and
`from_dev: dev_bus.to_host_t`, and returning `to_hosts` and `to_dev`, like C's
`dev_arb_pipelined` with one device port:

```python
arbiter = shared_bus.make_arbiter(ddr_bus, 4)   # equal shares, response buffers
arbiter = shared_bus.make_arbiter(ddr_bus, 4, weights=(2, 1, 1, 1))  # host 0: 2 turns a round
arbiter = shared_bus.make_arbiter(ddr_bus, 4, resp_buffers=(True, False, False, True))
```

- **C's policy, per channel:** each channel has its own selection (C's read and write
  selections), which moves round robin and stays on a host that is the only one
  requesting. A channel's requests come from one host: the selection holds until each of
  them (a write's request and data word) has gone through.
- **Weights:** a selected host keeps its turn for up to its weight in transfers while it
  has requests. `weights=None` gives every host weight 1, C's policy, or, for an input
  that is another arbiter's device side, the weight its requests carry
  ([Shares across levels](#shares-across-levels)). A tuple sets fixed weights instead.
- **Extended ids:** the device side is `dev_bus = bus.with_id_bits(bus.id_bits +
  ceil(log2(n_hosts)))`. A request leaves with the port number above the host's id, and
  a response is routed by those bits and returned with the host's id.
- **In-flight limits and response buffers per host,** `max_in_flight` deep, so the
  device never waits for a slow host. This is StreamSoC's behavior, which gets it from
  its per-port FIFOs, and the default (`resp_buffers=None`, a buffer for every host). A
  host given `False` has no buffer and no limit: it must take each response in the cycle
  it arrives, as StreamSoC's GPU and frame-buffer writer do by holding `resp_ready` at 1,
  and a response it doesn't take stalls the device's response channel. The arbiter
  checks that with a `sim_assert`.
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
  response.
- Test parts: `make_bus_ram(bus, words, latency)`, an on-chip RAM behind a bus port (also
  a real shared RAM), and a traffic host that issues random reads and writes and checks
  the answers.

StreamSoC's GPU, ported:

```python
# gpu.py (sketch)
ddr_write = shared_bus.make_start(ddr_types.ddr_bus, "write")
ddr_port: Wire[ddr_types.ddr_bus.port_if_t]   # this device's DDR3 port; the bus drives .to_host

@MAIN(cpu_clk)
def gpu_main():
    ...
    w = ddr_write(wr_req, wr_data, start, ddr_port.to_host.write)
    ddr_port.to_dev.write = w.to_dev
    ddr_port.to_dev.write.resp_ready = 1    # responses are dropped, as in StreamSoC
```

### Wiring a bus

The SoC's bus module connects the hosts to the arbiter and the arbiter to the device.
The MIG sits outside the generated VHDL, so its AXI port is the `@MAIN`'s argument and
return value:

```python
# ddr.py (sketch, one clock)
arbiter = shared_bus.make_arbiter(ddr_types.ddr_bus, 4)

@MAIN(clk)
def ddr_main(from_mig: axi32_dev_to_host_t) -> axi32_host_to_dev_t:
    from_hosts: ddr_types.ddr_bus.to_dev_t[4]    # the order is the arbitration order and the id
    from_hosts[0] = cpu_window.ddr_port.to_dev
    from_hosts[1] = fb_pos.ddr_port.to_dev
    from_hosts[2] = gpu.ddr_port.to_dev
    from_hosts[3] = power.ddr_port.to_dev
    r = arbiter(from_hosts, axi_bus.from_axi32(from_mig))
    cpu_window.ddr_port.to_host = r.to_hosts[0]
    fb_pos.ddr_port.to_host = r.to_hosts[1]
    gpu.ddr_port.to_host = r.to_hosts[2]
    power.ddr_port.to_host = r.to_hosts[3]
    return axi_bus.to_axi32(r.to_dev)
```

Each host takes two lines, one per direction. With [CF2](#compiler-features) the same
wiring is a loop over a tuple of the host modules, whose order sets the port numbers:

```python
DDR_HOSTS = (cpu_window, fb_pos, gpu, power)   # the arbitration order and the ids
arbiter = shared_bus.make_arbiter(ddr_types.ddr_bus, len(DDR_HOSTS))

@MAIN(clk)
def ddr_main(from_mig: axi32_dev_to_host_t) -> axi32_host_to_dev_t:
    from_hosts: ddr_types.ddr_bus.to_dev_t[len(DDR_HOSTS)]
    for i, host in enumerate(DDR_HOSTS):
        from_hosts[i] = host.ddr_port.to_dev
    r = arbiter(from_hosts, axi_bus.from_axi32(from_mig))
    for i, host in enumerate(DDR_HOSTS):
        host.ddr_port.to_host = r.to_hosts[i]
    return axi_bus.to_axi32(r.to_dev)
```

### Example and tests

`examples/pypeline/shared_bus/`: three hosts in their own modules (a writer, a reader and
a traffic checker) sharing a `make_bus_ram`, and N copies of one host on a plain array
wire. Its tests:

- **Native simulation:** every response reaches its host with the right data, the
  selection goes round robin and keeps each weight's share, no host exceeds its
  in-flight limit, a host that stops taking responses doesn't stall the others, a host
  without a response buffer gets its responses, and a read-only bus and a one-channel
  generic bus build.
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
CPU, 62.5 MHz:         CPU window, fb_pos, GPU, power -> arbiter (4 ports) -> crossing
Ethernet rx, 25 MHz:   audio writer ------------------------------------------> crossing
MIG, 83.33 MHz:        both crossings -> arbiter (2 ports) -> read-priority arbiter <- VGA
                       -> AXI adapter -> MIG
```

A domain with one host, the audio writer, needs no arbiter: its port goes straight into
the crossing.

Compared with C's per-port crossings: two crossings instead of five, and with the packing
below 4 FIFOs instead of 25. The CPU-domain hosts pass one more arbiter. Each host port
keeps an equal share of the device, as in C ([Shares across levels](#shares-across-levels)).
A design that wants C's shape gives each host its own crossing; the library is the same.

### Shares across levels

C's per-port crossings end in one round-robin arbiter, so each of StreamSoC's five ports
gets an equal turn: a fifth of the device's transfers when all five are busy, half each
when two are. With an arbiter per clock domain, plain round robin at the device would
give each domain an equal turn instead: with every host busy, the audio writer would get
half of the device and each CPU-domain host an eighth. Weights keep C's shares:

- Every request leaving an arbiter's device side carries a weight: the sum of the
  weights of that arbiter's inputs that have a request in that cycle. A host port's
  weight is 1, or what the arbiter's `weights=` gives it; a host that goes straight into
  a crossing sends 1.
- An arbiter lets the input it selects keep its turn for as many transfers as the weight
  its request carries, then moves round robin.
- With every StreamSoC host busy, the CPU crossing's requests carry 4 and the audio
  crossing's 1, so the device arbiter takes four CPU-domain transfers for each audio
  transfer, and the domain arbiter spreads its four round robin: a fifth each, as in C.
  With only the GPU and the audio writer busy, the CPU crossing carries 1 and each gets
  half.
- A weight is the one its request was sent with, so after a host starts or stops, the
  shares settle once the requests already in the crossing (at most its depth, 16) have
  gone through.
- Other splits are parameters: `weights=(2, 1, 1, 1)` on the CPU domain's arbiter gives
  the CPU window two shares, and fixed `weights=(1, 1)` on the device arbiter gives each
  clock domain half, whatever its number of hosts.
- Each channel has its own selection, so reads and writes share separately, as in C.
- Cost per arbiter and channel: an adder of the input weights and a turn counter, and the
  weight in each crossing's request word (3 bits for the CPU crossing, whose weights sum
  to at most 4).

### The crossing

- **Two FIFOs per crossing:** requests (all of one channel's requests, such as a write's
  request and data word, with the channel's number, the id and the weight) and responses
  (one channel's response with its number and id). The bus has no bursts, so each of a
  channel's requests is one word, and the domain arbiter already sends them together;
  packing loses nothing. It does allow only one request per cycle through a crossing,
  where a FIFO per request and response (C's five) passes a read and a write together.
- **In-flight limit on the host side** at the response FIFO's depth, as C's
  `SHARED_BUS_ASYNC_FIFO_HOST_WIRING_PIPELINED` does, so responses always fit.
- **Declared by the design.** The bus module declares two
  [global FIFOs](pypeline_guide.md#fifot--global-fifos) per crossing and writes a
  `@MAIN` per clock, and library functions on each side do the arbitration, packing and
  limiting. Library code can't declare a `Fifo[T]`
  ([Limitations](pypeline_guide.md#limitations--not-yet-supported)), and making a bus's
  FIFOs and `@MAIN`s in library code is future work ([Deferred](#deferred)).

```python
# ddr.py, the CPU domain's side (sketch)
cpu_side = shared_bus.make_host_side(ddr_types.ddr_bus, 4, depth=16)
cpu_reqs: Fifo[cpu_side.req_t] = global_fifo(16)
cpu_rsps: Fifo[cpu_side.rsp_t] = global_fifo(16)

@MAIN(clocks.cpu_clk)
def ddr_cpu_side():
    from_hosts: ddr_types.ddr_bus.to_dev_t[4]
    from_hosts[0] = cpu_window.ddr_port.to_dev
    ...
    r = cpu_side(from_hosts, cpu_reqs.wr.ready, cpu_rsps.rd.stream)
    cpu_reqs.wr.stream = r.reqs
    cpu_rsps.rd.ready = r.rsps_ready
    cpu_window.ddr_port.to_host = r.to_hosts[0]
    ...
```

The device side is a `@MAIN` on the MIG clock that unpacks each crossing's read end into
a port of the device arbiter, packs the responses into the crossings' write ends, and
continues as in [Wiring a bus](#wiring-a-bus). The crossings use `global_fifo`, not
`global_async_fifo`, so the same bus module also builds on one clock
([Testing several clocks](#testing-several-clocks)).

### Ids across levels

Each arbiter adds `ceil(log2(n))` id bits, and Python computes every level's types: the
CPU domain's 4 hosts give 2 bits, the device arbiter's 2 crossings 1 more, and the
read-priority arbiter 1 more, 4 in all. The inputs of one arbiter are padded to the
widest id (the CPU crossing carries 2 bits, the audio crossing none). The AXI adapter
checks at elaboration that the final width fits the AXI port's id field.

### Testing several clocks

Native simulation and generated cocotb testbenches run one clock
([Simulation across clocks](pypeline_guide.md#simulation-across-clocks)), so:

- **A one-clock build of the same design.** A `param()` in the SoC's clock module puts
  every `@MAIN` on one clock. The crossings' `global_fifo`s then build synchronous FIFOs,
  and native simulation and GHDL run the whole bus: both arbiter levels, the packing,
  the in-flight limits and the ids. Only the FIFOs' latency differs from the real build,
  and valid/ready logic doesn't depend on it.
- **The real build** is checked by elaboration and synthesis, whose
  [crossing report](pypeline_guide.md#the-crossing-report) lists each async FIFO and its
  depth, then on the board.
- **A hand-written VHDL testbench** driving `top` with three clocks, as the guide
  suggests, is the fallback if the board shows a problem the one-clock build doesn't.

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
| CF1 | A factory-made function that holds a module object never finishes building ([#428](issues_inventory.md#issue-428), S3) | Bug | Nothing the plan needs: the design writes its own wiring `@MAIN`s | XS | Soon: the build hangs without a message |
| CF2 | Wire references through a module held in a Python value: a closure (S3), a tuple element or a loop variable (S8) ([#429](issues_inventory.md#issue-429)) | Bug: native simulation loses the writes, and the closure form's hardware differs from it. Feature: elaborating the tuple and loop forms | The per-host wiring lines: a loop over the host modules ([Wiring a bus](#wiring-a-bus)) | S to M | The native bug soon; the loop after phase 1, if the per-host lines prove error-prone |
| CF3 | `.wire_t` of an interface with interface fields keeps one half of each ([#430](issues_inventory.md#issue-430), S1) | Bug | Lets a port be an interface of channel interfaces | S | Before a design nests interfaces; the flat port doesn't need it |
| CF4 | Arrays of interfaces in `Wire[...]` ([#432](issues_inventory.md#issue-432), S5) and in `Inst[f]` ports | Bug (misleading errors) and feature | `Wire[port_if_t[N]]` instead of `Wire[port_if_t.wire_t[N]]` | S for `Wire`, M for `Inst` | When option 2 gets its first user |
| CF5 | An index or field of a wire reached through a module named like a VHDL reserved word ([#431](issues_inventory.md#issue-431), S7) | Bug | Nothing: name the module otherwise | XS to S | Any time |
| CF6 | Assigning an interface half to the matching parts of an interface wire in one statement | Feature | The per-channel lines of nested ports | S to M | With CF3, if channel interfaces are wanted |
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
  unknown after it. Arbiter code declares its locals first.
- [#350](https://github.com/JulianKemmerer/PipelineC/discussions/350): no hardware-index
  writes into a wire with several writers. The wiring uses constant indices.
- [#428](issues_inventory.md#issue-428) and [#429](issues_inventory.md#issue-429): no
  library function holds a design module, and the bus module names each host module.
- [#430](issues_inventory.md#issue-430): the port is a flat interface.
- [#431](issues_inventory.md#issue-431): no module that holds bus wires is named, or
  imported as, a VHDL reserved word such as `bus`.
- [#432](issues_inventory.md#issue-432): an array of ports is
  `Wire[port_if_t.wire_t[N]]`.
- S4: native simulation runs a design in which a wire's writer function has two
  instances, which elaboration rejects with a clear error. Elaborate new wiring before
  trusting a native run.

## Phases

Each phase passes its own tests and updates its own docs.

1. **The generic bus on one clock:** `include/pypeline/shared_bus/` with channels and the
   bus types, `make_arbiter` with weights and optional response buffers, the host
   helpers, `make_bus_ram` and the traffic host; `examples/pypeline/shared_bus/`; the
   native, GHDL and synthesis tests of [Example and tests](#example-and-tests); a guide
   section for users.
2. **AXI:** the AXI channels and payload types, the adapter to the MIG's 32-bit AXI port
   shape, the read-priority arbiter, the data movers (stream to writes, reads to stream)
   with their descriptors, and `axi_descriptor_t` in the generated `mem_map.h`. Tests run
   against `make_bus_ram` behind the AXI adapter, the AXI memory model gap 7 also needs.
3. **Several clocks:** `make_host_side` and the device-side unpacking, nested ids and
   weights, and the one-clock build. Tested natively and in GHDL on one clock, then
   elaborated and synthesized with three clocks (Vivado, Arty part).
4. **StreamSoC's hosts:** the CPU window after the CPU plan's M6, then each host as its
   gap 5 device lands (VGA reader, frame-buffer writer, GPU, power, audio), and the MIG
   on the board.
5. **Compiler features by measured need:** CF2's loop after phase 1, if the wiring lines
   proved error-prone.

## Deferred

- **Library-made bus modules** (CF7): a factory that declares a bus's crossing FIFOs and
  writes its wiring `@MAIN`s from a list of host modules. Until then the design writes
  its own `@MAIN`s and wiring, which phase 3 sizes.
- **More than one device port,** which C's arbiter supports with shared write-done flags.
  No user needs it.
- **Bursts and ids chosen by hosts,** as in C.
- **A library device for pipelines shared as resources** (`shared_resource_bus_pipeline.h`):
  the generic channel carries one, but no user needs it.
- **Blocking `read()` and `write()` calls:** they need FSM threads, which Pypeline lacks.

## Open questions

1. **Two FIFOs per crossing** (recommended: fewer FIFOs and declarations, one request per
   cycle) **or a FIFO per request and response, as in C** (a read and a write together)?
