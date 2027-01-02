# RV32I CPU

The default core executes one little-endian RV32I instruction per clock. Set
`-D CORE=fsm` for the [multi-cycle FSM core](#the-fsm-core) or
`-D CORE=staged` for the [multi-cycle staged core](#the-staged-core). The example top builds
the C demo or a selected ISA test during design import. Start with the
[example commands](../../../examples/pypeline/riscv/README.md).
Select a multi-cycle configuration with `-D CORE_CONFIG=NAME` ([configurations](#cores-and-configurations)).

## Table of Contents

- [The datapath](#the-datapath)
  - [Two versions of execute](#two-versions-of-execute)
- [The multi-cycle units](#the-multi-cycle-units)
  - [When an instruction finishes](#when-an-instruction-finishes)
- [The FSM core](#the-fsm-core)
- [The staged core](#the-staged-core)
- [Cores and configurations](#cores-and-configurations)
  - [Writing a configuration](#writing-a-configuration)
- [Address map and reset](#address-map-and-reset)
- [Core and device port](#core-and-device-port)
  - [Joining a memory map](#joining-a-memory-map)
  - [Connecting devices yourself](#connecting-devices-yourself)
  - [Status and halting](#status-and-halting)
  - [The exit mailbox](#the-exit-mailbox)
  - [The run report](#the-run-report)
- [Memory map](#memory-map)
- [Console](#console)
- [C header](#c-header)
- [Traps and CSRs](#traps-and-csrs)
- [Building firmware](#building-firmware)
- [ISA tests and traces](#isa-tests-and-traces)
- [Future work](#future-work)
  - [A latency the build picks](#a-latency-the-build-picks)
  - [A latency for any block](#a-latency-for-any-block)

## The datapath

[`single_cycle.py`](single_cycle.py) builds the single-cycle datapath of
Patterson & Hennessy's *Computer Organization and Design, RISC-V Edition*
(chapter 4, section 4.4) and Harris & Harris's *Digital Design and Computer
Architecture, RISC-V Edition* (chapter 7, section 7.3). Each of the five stages
is its own function, and
the signals use the books' names. One instruction passes through all five in
one clock cycle. A stage's output struct holds the values that leave it,
roughly what a pipelined core keeps in its IF/ID, ID/EX, EX/MEM and MEM/WB
registers. The books name the stages IF, ID, EX, MEM and WB; the cores and their
[configurations](#writing-a-configuration) name them FETCH, DECODE, EXE, MEM and
WRITE_BACK.

| Stage | Textbook blocks | Function | Notes |
|---|---|---|---|
| PC | PC register | [`pc_register`](single_cycle.py) | Loads the next PC at the clock edge. A halt sends it to the reset vector and stops the core |
| FETCH | Instruction memory, PC + 4 adder | [`fetch_stage`](single_cycle.py): `check_fetch_address` and the IMEM | Passes the PC on, as the IF/ID register does |
| DECODE | Control unit, immediate generator, register file | [`decode_stage`](single_cycle.py): [`rv32i.decode`](rv32i.py), [`rv32i.imm_gen`](rv32i.py) and `register_file` | Instruction fields `rd`, `rs1`, `rs2`, `funct3`, `funct7`; control signals `reg_write`, `result_src`, `mem_read`, `mem_write`, `pc_src`; `read_data1`, `read_data2` |
| EXE | ALU, branch comparator, PC + imm adder, PCSrc mux | [`execute_stage`](single_cycle.py): [`rv32i.execute_shared_units`](rv32i.py), [`rv32i.next_pc_mux`](rv32i.py) | One result: the ALU value, the memory address, or a jump or branch target |
| MEM | Data memory | [`memory_stage`](single_cycle.py): `route_load_store`, the data RAM and device port, `check_mem_access` and `extend_load` | Byte and halfword lanes, alignment checks, and the memory-mapped device |
| WRITE_BACK | ResultSrc mux | [`write_back_stage`](single_cycle.py): [`rv32i.result_mux`](rv32i.py) | The register write goes back to the register file, and ECALL, EBREAK or a device request goes back to the PC as a halt. With traps enabled, the register write goes through the trap unit and only the device request halts |
| TRAP | Exception control and CSR registers | [`trap_unit`](traps.py) | With traps enabled, selects the next PC and the final register write after WRITE_BACK |

Every core uses the same logic around its two memories, from
[`stage_logic.py`](stage_logic.py). `make_rv32i_stage_logic` builds it for an address
map and the memories' word index types:

- `check_fetch_address(pc)`: the IMEM word the PC selects, and whether fetching from
  the PC faults.
- `route_load_store(address, write_data, decoded, running)`: a load or store's data RAM
  word, the byte lanes it writes, the store data shifted into those lanes, and the
  device request.
- `extend_load(address, decoded, word)`: a load's byte or halfword, picked out of the
  word read and extended to 32 bits.
- `check_mem_access(decoded, running, access, addr_is_mapped)`: whether a load or store
  faults, misaligned or reaching no RAM or device.

None of them depends on when a memory responds. The register file drops writes to x0,
and its RAM starts at zero, so x0 reads zero with no mux on the read data, as in
StreamSoC's [`reg_file.h`](../../risc-v/reg_file.h).

The book figures decide a branch with the ALU's Zero flag and a separate
target adder. Here execute compares the registers itself and returns the
branch's next PC, target or PC + 4, so `pc_src` is set for every branch and
jump. Loads and stores also handle bytes and halfwords, which the book figures leave
out.

### Two versions of execute

[`rv32i.py`](rv32i.py) has two functions for execute, with the same arguments and the
same result for every instruction:

- **`execute`** gives each instruction an operator of its own, as the ISA manual lists
  them: separate adders, comparators and shifters for the register and immediate
  forms, and a comparator for each branch. It is the easier one to check against the
  specification. No core instantiates it.
- **`execute_shared_units`** is the one all three cores instantiate. As in the books' ALU,
  the instructions share one adder, one subtractor and one shifter, and the second
  operand, SrcB, is rs2 or the immediate. The subtractor works in 33 bits, with both
  operands sign-extended for a signed comparison and zero-extended for an unsigned
  one, so its top bit answers every less-than and its low 32 bits are SUB's result. A
  left shift is a right shift of the bit-reversed value: SLL, SRL and SRA share one
  shifter, and the reversal costs only wiring and its muxes. Only BEQ and BNE keep a
  comparator of their own.

The shared version exists to save logic. With `execute`, neither multi-cycle core fit
the pico-ice's iCE40 UP5K. Sharing the units is the larger of the two cuts that make
both fit; the other is the memory map's
[one-bit handshake flags](#memory-map). Both cuts also shrink the Arty builds. To
compare the two, use `execute` in `ex_unit` and in the single-cycle core's
`execute_stage`.

In [the RV32I decoder](rv32i.py), `match rv.opcode` selects an instruction
family using the [seven-bit opcode encodings](encoding.py). The subject is
the raw seven-bit field, so a reserved opcode reaches `case _` and raises
`illegal_instruction`. Inside a family, `match rv.funct3` distinguishes
operations that reuse the same three bits. For example, `010` selects LW
in a load and SW in a store. A guard admits JALR only when `funct3 == 0`.

This is the datapath's view, `single_cycle_core`, without traps (`-D WITH_TRAPS=0`) in
the example's `diagram.html`
([Viewing the design](../../../docs/README.md#viewing-the-design)), copied with
**copy as Mermaid**. Dotted edges go through a `Feedback`: a value a later stage
computes and an earlier one uses in the same cycle. Three values go back this way:
the next PC and the halt request to `pc_register`, and the register write to the
register file in DECODE. The example's core holds
this datapath and its memory map, which responds to `mem_map_req` with
`mem_map_rsp` and `device_halt` ([Core and device port](#core-and-device-port)).

```mermaid
flowchart LR
    n2["pc_register"]
    n3["fetch_stage"]
    n4["decode_stage"]
    n5["execute_stage"]
    n6["memory_stage"]
    n7["write_back_stage"]
    subgraph inputs[" "]
        n0["mem_map_rsp<br>input  mem_map_rsp_t (33b)"]
        n1["device_halt<br>input  uint1_t (1b)"]
    end
    style inputs fill:none,stroke:none
    subgraph outputs[" "]
        n8["pc<br>output  uint32_t (32b)"]
        n9["mem_out_of_range<br>output  uint1_t (1b)"]
        n10["mem_map_req<br>output  mem_map_req_t (72b)"]
        n11["illegal_instruction<br>output  uint1_t (1b)"]
        n12["retired<br>output  uint1_t (1b)"]
        n13["completed<br>output  uint1_t (1b)"]
        n14["halt<br>output  uint1_t (1b)"]
    end
    style outputs fill:none,stroke:none
    n0 -->|"mem_map_rsp"| n6
    n1 -->|"device_halt"| n7
    n2 -->|"pc_out.pc"| n3
    n2 -->|"pc_out.running"| n4
    n2 -->|"pc_out.running"| n6
    n2 -->|"pc_out.pc"| n8
    n2 -->|"pc_out.running"| n12
    n2 -->|"pc_out.running"| n13
    n2 -->|"pc_out.halt"| n14
    n3 -->|"fetch_out.instr"| n4
    n3 -->|"fetch_out: pc, pc_plus4"| n5
    n3 -->|"fetch_out.pc_plus4"| n7
    n4 -->|"decode_stage → execute_stage.decode_out"| n5
    n4 -->|"decode_out: read_data2, decoded"| n6
    n4 -->|"decode_out.decoded"| n7
    n4 -->|"decode_out.decoded.illegal_instruction"| n11
    n5 -.->|"execute_out.next_pc"| n2
    n5 -->|"execute_out.alu_result"| n6
    n5 -->|"execute_out.alu_result"| n7
    n6 -->|"mem_out.read_data"| n7
    n6 -->|"mem_out.mem_out_of_range"| n9
    n6 -->|"mem_out.mem_map_req"| n10
    n7 -.->|"write_back_out.halt"| n2
    n7 -.->|"write_back_out.rd_write"| n4
    n7 ~~~ n8
```

With traps, the example's default, the trap unit selects the final next PC and register write.

```mermaid
flowchart LR
    n2["pc_register"]
    n3["fetch_stage"]
    n4["decode_stage"]
    n5["execute_stage"]
    n6["write_back_stage"]
    n7["trap_unit"]
    n8(("& ~<br>4 ops"))
    n9["memory_stage"]
    subgraph inputs[" "]
        n0["device_halt<br>input  uint1_t (1b)"]
        n1["mem_map_rsp<br>input  mem_map_rsp_t (33b)"]
    end
    style inputs fill:none,stroke:none
    subgraph outputs[" "]
        n10["pc<br>output  uint32_t (32b)"]
        n11["illegal_instruction<br>output  uint1_t (1b)"]
        n12["retired<br>output  uint1_t (1b)"]
        n13["mem_map_req<br>output  mem_map_req_t (72b)"]
        n14["mem_out_of_range<br>output  uint1_t (1b)"]
        n15["completed<br>output  uint1_t (1b)"]
        n16["halt<br>output  uint1_t (1b)"]
    end
    style outputs fill:none,stroke:none
    n0 -.->|"device_halt"| n2
    n0 -->|"device_halt"| n6
    n1 -->|"mem_map_rsp"| n9
    n2 -->|"pc_out.pc"| n3
    n2 -->|"pc_out.running"| n4
    n2 -->|"pc_out.running"| n7
    n2 -->|"pc_out.running"| n8
    n2 -->|"pc_out.pc"| n10
    n2 -->|"pc_out.running"| n15
    n2 -->|"pc_out.halt"| n16
    n3 -->|"fetch_out.instr"| n4
    n3 -->|"fetch_out: pc, pc_plus4"| n5
    n3 -->|"fetch_out.pc_plus4"| n6
    n3 -->|"fetch_out: pc, instr, fetch_fault"| n7
    n3 -->|"fetch_out.fetch_fault"| n8
    n4 -->|"decode_stage → execute_stage.decode_out"| n5
    n4 -->|"decode_out.decoded"| n6
    n4 -->|"decode_out: decoded, read_data1"| n7
    n4 -->|"decode_out: read_data2, decoded"| n9
    n5 -->|"execute_out.alu_result"| n6
    n5 -->|"execute_out.next_pc"| n7
    n5 -->|"execute_out.alu_result"| n9
    n6 -->|"write_back_out.rd_write"| n7
    n7 -.->|"trap_out.next_pc"| n2
    n7 -.->|"trap_out.rd_write"| n4
    n7 -->|"trap_out.trap"| n8
    n7 -->|"trap_out.illegal_instruction"| n11
    n8 -->|"memory_stage.running"| n9
    n8 -->|"rv.retired"| n12
    n9 -->|"mem_out.read_data"| n6
    n9 -->|"mem_out: misaligned, mem_out_of_range"| n7
    n9 -->|"mem_out.mem_map_req"| n13
    n9 -->|"mem_out.mem_out_of_range"| n14
    n9 ~~~ n10
```

To refresh the core views, build the example with `--comb --no_synth`, open
`diagram.html`, go to `soc_main`, then `soc`, then `core`, then `single_cycle_core`,
and use **copy as Mermaid**.
Add `-D WITH_TRAPS=0` to export the view without traps.

## The multi-cycle units

Both multi-cycle cores keep one instruction in flight, and build the same units with
`make_core_units` in [`multi_cycle.py`](multi_cycle.py). Each unit has a request port
and a response port, both valid/ready streams
([The stream interface](../../../docs/pypeline_guide.md#the-stream-interface-validready-handshaking)).
The configuration sets each unit's latency: the cycles from a request's acceptance to
its response, 0 for the same cycle.

| Unit | Built by | Request | Response | Latency |
|---|---|---|---|---|
| IMEM | `make_stream_ram`, one read port | The word `check_fetch_address` selects | The instruction | 1, plus `imem_out_regs` |
| Register file | `make_register_file` | `reg_read_req_t`: rs1 and rs2 | `reg_read_resp_t`: both values | `regfile_read_latency`, 0 or 1, plus `regfile_out_regs` |
| Execute | `make_pipelined_unit(ex_unit, ...)` | `ex_request_t`: `execute_shared_units`'s arguments | `ex_result_t`: the result, and a load's or store's address from an adder of its own | `exe_latency`, plus 1 for each enabled boundary register (`exe_input_reg` and `exe_output_reg`) |
| Data memory | `make_data_memory` | `mem_request_t`, from `route_load_store` | `mem_map_stream_resp_t`: the word read, whether a device claimed the address, and whether it asks the core to halt | 1, plus `dmem_out_regs`, from the data RAM; a device's own |

The register file also has a write port, `reg_write_stream_t`, a plain stream with no ready:
it takes a write every cycle, and a read in that cycle sees the old value.

Each unit honors ready on both ports, so it works with any producer and consumer, and
holds one request at a time:

- `make_pipelined_unit(func, latency, output_reg=False, input_reg=False)` runs a
  one-argument hardware function in an `AUTO_PIPELINE` of `latency` registers with
  optional input and output registers. Its
  request port is ready while no request is in flight. A result the response port
  doesn't take waits in a one-entry buffer, a reverse-mode
  [skid buffer](../stream/skid_buffer.py), since the `AUTO_PIPELINE` can't stall
  ([#122](../../../docs/issues_inventory.md#issue-122)).
- `make_data_memory` passes a request to the data RAM or to the device port by its
  address, and returns the response from where the request went.

The cores take a shortcut that one instruction in flight allows. An instruction waits
for each response it asks for, so a core ties each unit's response ready to 1. Execute's
one-entry buffer then never loads, and synthesis removes it. The cores still wait for
each unit's request ready.

Both cores also follow these rules:

- Each unit is instantiated once, outside any `if`, and a cycle that doesn't use it
  gives it a request with `valid` 0. An `if` around the instance would
  [clock-enable it](../../../docs/pypeline_guide.md#clock-enable-via-if-around-a-call).
- Each accepted request gets one response, a store's included, and every store waits for
  its response. An access in a device's window that no device claims faults there, and
  the exit store halts there, so a store's line has the data memory's latency between
  `MEM$start` and `MEM$end` as a load's does.
- A `make_stream_ram` port with a latency of 0, such as a register file's read port in
  LUTs or flip-flops, passes its response ready through to its request ready. A consumer
  of your own that waits for the request to be accepted before it raises response ready
  deadlocks.
- Fetch sends the next PC in the cycle the last instruction finishes, or the cycle after
  with `PC$start | PC$end`. The IMEM's response ready stays 1, so no `ready` or `valid`
  loops combinationally around the core.

### When an instruction finishes

Both cores settle an instruction's effects in the single-cycle core's order:

1. **Candidates.** `WRITE_BACK` gives the candidate register write and next PC.
2. **One decision.** `TRAP` takes the candidates and returns the final register write
   and next PC. The trap unit runs every cycle and acts in one, once per instruction,
   when it also updates its CSRs. With traps off, the
   [halt rules](#status-and-halting) apply instead.
3. **One effect.** `NEXT_PC` applies the decision. A trap or `rd` 0 writes no register,
   and on a halt the core keeps the PC it stopped at. Memory effects happen once, when
   the access is accepted.

Every load and store sends the data memory a request, one that faults included: a
misaligned address, one outside both the RAM and MMIO, or a fetch fault. It reaches no
device and writes nothing. It reads some word of the data RAM, which nothing uses, and
goes on to `TRAP` after its line's cycles. A way around the data memory for faults would
put the address checks in front of the request, on the longest path. A load to x0 still
makes its access and can fault. Decode flags every SYSTEM instruction
but ECALL and EBREAK as illegal, and the trap unit accepts the CSR instructions, MRET and
WFI, so a core acts on the flag only at `TRAP`. Decode also recognizes those, and an
illegal CSR access, in `decoded.system`, so `TRAP` doesn't start from the instruction word.

## The FSM core

The textbook multi-cycle processor (Harris & Harris, section 7.4) in one function,
ported from StreamSoC's C core, [`fsm_riscv_decl.h`](../../risc-v/fsm_riscv_decl.h). A
state register names the block the instruction is in: `FETCH`, `DECODE`, `REG_RD`,
`EXE`, `MEM`, `WRITE_BACK`, `TRAP` or `NEXT_PC`, the blocks of a
[configuration's lines](#writing-a-configuration) after the PC. The function's body is
the blocks in that order. It instantiates each unit once, outside any `if`, so the unit
runs every cycle, and the state decides which request is valid, which registers load
and the next state.

A block with a unit has two halves, as StreamSoC's `FETCH_START` and `FETCH_END` states
do. In START the block's request is valid, and the state moves to END when the unit
accepts it. END waits for the response. The state register, a `cpu_state_t`, holds the
block and `is_start`. This is the EXE block:

```python
# EXE, START: send the instruction to execute.
executing = (state.stage == cpu_stage_t.EXE) & state.is_start
operands = read_data
if REGS_WAIT:
    operands = rf.read_resp_if.stream.data
ex_req: ex_req_if_t.stream_t
ex_req.data = ex_request_t(
    inst_fetch.pc,
    inst_fetch.pc_plus4,
    inst_decoded,
    inst_imm,
    operands.read_data1,
    operands.read_data2,
)
ex_req.valid = executing
ex = execute_unit(ex_req_if_t.fwd_t(ex_req), ex_resp_if_t.fb_t(ready=1))
# Execute accepts it: wait in END for the result.
if ex_req.xfer(ex.req_if):
    next_state = cpu_state_t(cpu_stage_t.EXE, is_start=0)
    state = next_state
# EXE, END: execute responds with the result. Load it.
exe_taken = (state.stage == cpu_stage_t.EXE) & ~state.is_start & ex.resp_if.stream.valid
if exe_taken:
    alu_result = ex.resp_if.stream.data.alu_result
    mem_address = ex.resp_if.stream.data.mem_address
    ...  # on to MEM or WRITE_BACK
```

`next_state` is the state at the next clock edge. A block that hands the instruction on
also updates `state`, so the next block's `if`, further down the function, runs in the
same cycle: StreamSoC's "SAME CYCLE STATE TRANSITION". The configuration's register
stages become waits in two ways:

- **A unit's latency:** END waits for the response. With a latency of 0, as in the
  example's combinational execute, the response comes in the START cycle, and END loads
  it in that cycle.
- **A register the core builds itself,** `PC$start | PC$end`, `EXE | MEM$start`,
  `EXE |` on the `other` line only, or `WRITE_BACK |`: the block sets only `next_state`,
  so the next block starts at the next clock edge.

The registers between the blocks are the textbook's: the PC register, `fetched` (the
instruction register, with the instruction's PC, PC + 4 and whether its fetch faulted),
`read_data` (the two register values), `alu_result` and `mem_address` (execute's results),
`mem_access` (what the address checks found) and `mem_resp` (the data memory's response,
with the word read). `decoded` and `imm` hold the decoder's outputs.

**After a register stage, the blocks read only registers.** Where every instruction waits
a clock edge, for the register file, for execute, or after `EXE` with a stage on the
`other` line, the function sets `state` back to `start_state` and `inst_fetch`,
`inst_decoded` and `inst_read_data` to the `saved_` values. The live variables would
give the same results, since the instruction's values don't change while it waits, and
every simulation would pass. But they would also build a path from before the register
stage to after it. No instruction takes that path, yet static timing counts it, so the
clock stays where it was and another register stage doesn't help. A path in a timing
report that crosses a `|` of the configuration's lines is a sign of such a read.

[`make_rv32i_fsm_core`](fsm_core.py) takes the initial instruction and data words,
a [`CoreTable`](configurations.py), and the same layout, trap and map options as the
single-cycle factory. The example defaults to `REGFILE_BRAM`, with registered-read
memories and a combinational execute. It takes two cycles per instruction, and three
for a load or store when the memory or device responds in one cycle.

## The staged core

The same core as five stage functions joined in a ring by valid/ready streams: fetch,
decode, execute, memory and write-back, which sends the next PC back to fetch. There
is no state register in the source: the stage that holds the instruction is the
state, and the stages' valid bits encode it one-hot. Each stage reads like one column
of the textbook's pipelined datapath, though only one instruction is in flight.

| Stage | Blocks | Unit |
|---|---|---|
| `fetch_stage` | `PC`, `FETCH$start`, `FETCH$end` | The IMEM |
| `decode_stage` | `DECODE`, `REG_RD$start`, `REG_RD$end` | The register file |
| `execute_stage` | `EXE$start`, `EXE$end` | Execute |
| `memory_stage` | `MEM$start`, `MEM$end` | The data memory, with the device port behind it |
| `write_back_stage` | `WRITE_BACK`, `TRAP`, `NEXT_PC` | The trap unit. It sends the register write to the register file and the next PC to fetch |

`make_stage` builds the control of fetch, decode, execute and memory: the register that
holds the stage's instruction, and the stage's handshakes. Each arrow is a valid/ready
stream:

```text
in_if: the instruction, from the previous stage
  |
arrival_logic
  |
held register ----> request_logic ----> req_if ----> unit
  |                                                   |
response_logic <-------------------------- resp_if <--+
  |
out_if: the instruction, to the next stage
```

The hooks are combinational hardware functions:

- `request_logic(held)` returns the unit's request. A valid of 0 skips the unit, and
  the instruction leaves in the cycle it starts.
- `response_logic(held, response)` returns the instruction out, with the stage's results
  added.
- `arrival_logic(instruction)`, if given, returns what the stage holds: decode's decodes
  the instruction before the register file reads.

The stage takes an instruction while it holds none. In that cycle the hooks read the
arriving instruction, so an instruction that needs no wait goes from `in_if` to `out_if`
in the same cycle. The held register keeps it across the clock edges it waits: until the
unit accepts the request (START), and until the response comes (END), like the FSM
core's halves. Like the FSM core, a stage ties its unit's response ready to 1, and
checks with a `sim_assert` that the next stage takes each instruction. The options add
a register in front of the unit, and set fetch up:

- `delay_request` holds an arriving instruction for a clock edge before its request:
  fetch's held register is the PC register with `PC$start | PC$end`, and memory's is
  the register in front of the data memory with `EXE | MEM$start`. When every
  instruction waits, the unit's request reads only the held register. A delay that
  applies to only some instructions keeps the bypass for the others.
- `reset_held` is the instruction held at reset: fetch holds the reset vector.
- `registered_response` is for a stage where every instruction waits a clock edge: what
  leaves reads only the held register and the unit's response, as in the FSM core after a
  register stage. Fetch always uses it; decode and execute do when their units have
  latency, and memory with a stage after `EXE` on the `other` line, where an instruction
  that skips the data memory leaves the cycle after it arrives.
- `accept_on_leave` lets fetch take the next PC in the cycle the IMEM's registered
  response passes the held instruction on.

Each stage is an
[interface function](../../../docs/pypeline_guide.md#interface-functions-write-feedforward-get-the-reverse-wired)
that instantiates its control and its unit. This is execute:

```python
def execute_stage(in_if: decode_to_execute_if_t) -> execute_stage_out_if_t:
    control = execute_control(in_if, ex.resp_if)
    ex = execute_unit(control.req_if)
    return execute_stage_out_if_t(out_if=control.out_if)
```

Write-back is a hand-written hardware function. It takes each instruction in the cycle
it arrives. With `WRITE_BACK |`, a register holds the default result and the
instruction for one cycle. The trap unit decides the final write and PC in the
completion cycle, and write-back sends them to decode's register file and fetch. The core
wires the ring with one line per stage:

```python
f = fetch_stage(wb.next_pc_if)
d = decode_stage(f.out_if, wb.reg_write)
e = execute_stage(d.out_if)
m = memory_stage(e.out_if, mem_map_resp)
wb = write_back_stage(m.out_if)
```

A value used before the line that produces it, such as write-back's next PC and register
write and each stage's ready, goes through a `Feedback` that the interface function
generates.

[`make_rv32i_staged_core`](staged_core.py) takes the same `CoreTable` and options as
the FSM factory, and builds the same units.

## Cores and configurations

[`make_rv32i_core`](cores.py) builds a core by its name in `CORES`: `single_cycle`,
`fsm` or `staged`. A multi-cycle core also takes a configuration: where its register
stages fall. Each register stage is a clock edge the instruction waits for, so the
configuration sets the cycles each instruction takes and the longest path between two
registers, which limits the clock rate. The single-cycle core has no configuration and
ignores the table. On the example top, try
`-D CORE=staged -D CORE_CONFIG=MOST_REGISTERS`.

These are the named configurations in [`CONFIGURATIONS`](configurations.py), with the
cycles an instruction takes. The counts assume each unit responds at
its fixed latency, including the data memory for load and store. The example SoC's
multi-cycle map responds two cycles after it accepts a device request, independent of
the data memory output registers. An MMIO access takes one cycle longer than with the
default map adapter. A device can respond sooner or stall longer.

| Name | Configuration | Cycles, other instructions | Cycles, loads and stores |
|---|---|---:|---:|
| `REGFILE_COMB` | Register file in LUTs or flip-flops, read in decode's cycle | 1 | 2 |
| `REGFILE_COMB_OTHER_EXE_REG` | `REGFILE_COMB` with a register after execute on the `other` line only | 2 | 2 |
| `REGFILE_BRAM` | Register file in block RAM. The default | 2 | 3 |
| `REGFILE_BRAM_OTHER_EXE_REG` | `REGFILE_BRAM` with a register after execute on the `other` line only | 3 | 3 |
| `REGFILE_BRAM_EXE_OUT` | `REGFILE_BRAM` with an output register after combinational execute | 3 | 4 |
| `EXE_LATENCY_1` | `REGFILE_BRAM` with one pipeline register inside execute | 3 | 4 |
| `EXE_LATENCY_2` | `REGFILE_BRAM` with two pipeline registers inside execute | 4 | 5 |
| `EXE_IO_LATENCY_4_WB_REG` | `REGFILE_BRAM` with registers before and after execute, four pipeline registers inside it and a write-back register before trap selection | 9 | 10 |
| `MEM_OUT_REGS` | `REGFILE_BRAM` with an output register on each memory | 4 | 6 |
| `MEM_INPUT_REG` | `REGFILE_BRAM` with an input register on the memory stage | 2 | 4 |
| `STREAMSOC_COMB_EXE` | StreamSoC's core without its execute registers: `REGFILE_BRAM`, with the IMEM reading the PC register | 3 | 4 |
| `STREAMSOC` | StreamSoC's core: registers before and after execute, with the IMEM reading the PC register | 5 | 6 |
| `MOST_REGISTERS` | `STREAMSOC` with two pipeline registers inside execute and an output register on each memory | 9 | 11 |
| `MOST_REGISTERS_COMB_EXE` | `MOST_REGISTERS` with a combinational execute | 7 | 9 |
| `MOST_REGISTERS_WB_REG` | `MOST_REGISTERS` with a write-back register before trap selection | 10 | 12 |
| `MOST_REGISTERS_WB_REG_EXE3` | `MOST_REGISTERS_WB_REG` with three pipeline registers inside execute | 11 | 13 |
| `WB_REG_RF1` | `MOST_REGISTERS_WB_REG` with one register-file output stage instead of two | 9 | 11 |
| `WB_REG_RF1_EXE3` | `WB_REG_RF1` with a third pipeline register inside execute | 10 | 12 |
| `WB_REG_RF0_DM0` | `WB_REG_RF1` with zero register-file and data RAM output stages | 8 | 9 |
| `WB_REG_RF0_DM0_EXE1` | `WB_REG_RF0_DM0` with one internal execute register | 7 | 8 |
| `WB_REG_RF0_DM0_EXE0` | `WB_REG_RF0_DM0` with combinational execute | 6 | 7 |
| `WB_REG_RF0_DM0_EXE0_PC_BYPASS` | `WB_REG_RF0_DM0_EXE0` with the next PC forwarded directly to the IMEM | 5 | 6 |
| `WB_REG_MEM_IN_PC_BYPASS` | `WB_REG_RF0_DM0_EXE0_PC_BYPASS` with the execute-result register on load and store requests only | 4 | 6 |
| `WB_REG_EXE_INPUT` | `WB_REG_RF1` with the entire execute request registered at execute's input | 9 | 11 |
| `WB_REG_EXE_IO_DM0` | `WB_REG_EXE_INPUT` with combinational execute and zero data RAM output stages | 7 | 8 |
| `WB_REG_EXE_IO_DM0_PC_BYPASS` | `WB_REG_EXE_IO_DM0` with the next PC forwarded directly to the IMEM | 6 | 7 |
| `WB_REG_EXE_INPUT_MEM_IN_PC_BYPASS` | `WB_REG_MEM_IN_PC_BYPASS` with the entire execute request registered at execute's input | 5 | 7 |

Every top importing the example SoC accepts `-D CORE_CONFIG=NAME`, defaulting
to `REGFILE_BRAM`. A non-default configuration requires `-D CORE=fsm` or
`-D CORE=staged`.

GHDL stops on the first clock edge when the FSM core pipelines execute with no execute
output register, as in `EXE_LATENCY_1`
([#487](../../../docs/issues_inventory.md#issue-487)): simulate those natively.

A configuration's cycles per instruction are its longest line's register stages, so they
don't depend on the program, and its instructions per second are its clock rate divided
by that count. The IMEM and the data memory read on a clock edge, so the fewest is 2:
one for other instructions and two for loads and stores, with the register file in LUTs
or flip-flops. With the register file in block RAM it is 3. Decode and the register
file's read request run side by side, since `rs1` and `rs2` sit at fixed bits of the
instruction. A program's own rate also depends on its instructions: most are on the
`other` line, so a stage there costs a program cycles even when it isn't the longest.

### Writing a configuration

A configuration is written as instruction lines in
[`CONFIGURATIONS`](configurations.py): the blocks an instruction passes through, from
the PC to the next PC, with a `|` at each register stage. These are the two lines of
`REGFILE_BRAM`:

```text
other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC
load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC
```

The `other` line can have one more register stage after `EXE` than the load and store
lines, which wait for the data memory's own register there. These are
`REGFILE_COMB_OTHER_EXE_REG`'s:

```text
other:       PC FETCH$start | FETCH$end DECODE REG_RD EXE | WRITE_BACK TRAP NEXT_PC
load, store: PC FETCH$start | FETCH$end DECODE REG_RD EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC
```

Both lines take two cycles, and write-back starts from registers for every instruction.

Every instruction passes through the PC, fetch, decode, register read, execute,
write-back, trap and next PC; only loads and stores pass through memory. A line starts
with `other:`, `load:` or `store:`, and classes with identical lines can share a
comma-separated label. A line without a colon continues the line above; blank lines and
lines starting with `#` are skipped.

A unit with a latency of its own is written `NAME$start ... NAME$end`, with its
internal register stages between the two: the IMEM and the data memory read on one
clock edge (`FETCH$start | FETCH$end`), the register file reads on one in block RAM
(`REG_RD$start | REG_RD$end`), and execute's pipeline has any number. A unit without
one is written by its bare name (`PC`, `REG_RD`, `EXE`). Register stages after a unit
are its output registers. Each place becomes this hardware:

| Place | Hardware | The path it shortens |
|---|---|---|
| `PC$start \| PC$end` | The IMEM reads the current PC from the PC register, one cycle after the previous instruction writes it. With bare `PC`, the next PC goes straight to the IMEM's address register on the edge that also writes the PC register | Next PC and trap selection into the IMEM's address |
| `FETCH$start \| FETCH$end` | The IMEM's registered read | Always there |
| `FETCH$end \| ...` | IMEM output registers | The block RAM's clock-to-output, into decode |
| `REG_RD$start \| REG_RD$end` | The register file's block RAM read | The register read, off the path from the IMEM to execute |
| `REG_RD$end \| ...` | Register file output registers | The register read, off the path through execute |
| `EXE$input \|` | The execute input register captures the PC, decoded instruction, operands and request valid | Register values, decode and request control, off execute's first stage |
| `EXE$start \| ... EXE$end` | Pipeline registers inside execute's `AUTO_PIPELINE` | The ALU and branch compare |
| `EXE$end \|` | Execute's output register | Execute into write-back, the next PC and the data address |
| `EXE \|` on the `other` line, one more than on the load and store lines | Instructions that skip the data memory wait a clock edge in its place (`other_exe_reg`) | Execute into write-back and the next PC, without adding a cycle to loads and stores |
| `EXE \| MEM$start`, on the load and store lines only | The memory stage's input register holds the execute result for the request | The address add, off the data memory's and memory map's address decode |
| `MEM$start \| MEM$end` | The data memory's registered read | Always there |
| `MEM$end \| ...` | Data memory output registers | The data RAM's clock-to-output, into write-back |
| `WRITE_BACK \|` | Register the default write-back, next PC and memory faults before trap selection. All instruction classes wait one cycle | Write-back's results and memory faults, off the path through trap selection |

The PC stage takes at most one cycle. The original spelling `PC |` also parses as
`PC$start | PC$end`. Write `EXE$input |` immediately before `EXE` or `EXE$start`
to add one execute input register. The cores build at most one register after execute
and write-back, and none after decode, trap or next PC. Every line has the same
register stages, with two exceptions after `EXE`: the load and store lines may add the
memory stage's input register, or the `other` line one stage to match the data memory's
own. A register on only some lines, at a place every line passes, would be a register
with a bypass around it: static timing would still time the path through the bypass, so
the clock would not improve.
`parse_configuration` rejects any other line, with an error that names the
configuration and quotes the line.

Each multi-cycle build prints the normalized lines and the hardware of each register
stage, for example:

```text
Configuration REGFILE_BRAM: other 2 cycles, load and store 3
  other:       PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC
  load, store: PC FETCH$start | FETCH$end DECODE REG_RD$start | REG_RD$end EXE MEM$start | MEM$end WRITE_BACK TRAP NEXT_PC
  FETCH$start | FETCH$end: the IMEM's registered read
  REG_RD$start | REG_RD$end: the register file's block RAM read (regfile_read_latency=1)
  MEM$start | MEM$end: the data memory's registered read
```

Add a named entry to `CONFIGURATIONS` to select it with `-D CORE_CONFIG=NAME`.
A build that re-parses the design prints the block once per parse.

In your own top design, bind the parameter as `CORE_STYLE = param("CORE", ...)`.
A top-level `CORE` binding can shadow a generated stream RAM callable and stop
elaboration ([#441](../../../docs/issues_inventory.md#issue-441)).

## Address map and reset

| Default byte address | Contents |
|---|---|
| `0` through `IMEM_SIZE - 1` | Instruction ROM, reset vector at zero |
| `0x40000000` through `0x40000000 + DMEM_SIZE - 1` | Read/write data, including constants, globals and the descending stack |
| `0x80000000` through `0xffffffff` | Memory-mapped devices |

Each region has its own byte base and size. Choose non-overlapping regions in
any order, with word-aligned bases and positive whole-word capacities. Gaps
remain unmapped. Constructing an `AddressMap` checks these constraints. Its
`imem_last`, `dmem_last` and `mmio_last` properties give the inclusive last
byte of each region. The hardware uses `address_in_range` for membership and
`region_offset` for the byte offset from a RAM base. Instruction fetches must be word-aligned. The IMEM base is
the reset vector. On the example top, use `-D IMEM_BASE=...`, `DMEM_BASE`,
`MMIO_BASE` and their corresponding `*_SIZE` parameters to set the regions.
`TOHOST` defaults to the MMIO base and occupies two words inside it. When
setting `MMIO_SIZE`, allow space for all the example's register banks and
for any gap left by a relocated `TOHOST`.

Byte and halfword loads and stores (LB, LH, LBU, LHU, SB and SH) are RV32I
instructions, and C compiles every `char` and `uint8_t` access to them. The
MEM stage implements them on byte lanes of the 32-bit word. RV32I leaves only
misaligned accesses, such as a word at an address that is not a multiple of
four, to the execution environment. This core supports naturally aligned
accesses only. A byte may use any address, a halfword an even address, and a
word an address divisible by four. For
example, at DMEM base + 2, a halfword succeeds and a word fails. At base + 1
even a halfword fails, though both bytes fit in one RAM word. An invalid data
access asserts in simulation with traps off. With traps enabled, it enters
the firmware handler. The core suppresses misaligned and out-of-range RAM
writes and sets `mem_out_of_range` for the faulting data access in either
configuration. Firmware must use naturally aligned accesses.
The PipelineC single-cycle implementation checked
only for accesses spilling across a word boundary. Its DMEM write path could
also alias an out-of-range store onto a RAM word. Here both the region and
alignment checks qualify a RAM write. See the [RV32I load/store specification](https://docs.riscv.org/reference/isa/unpriv/rv32.html).

Instantiate the core in a `@MAIN` with `reset_registers="all"` and a reset: its
clock's primary reset, as the example's `soc_main` takes it
([Which clock a bare `@MAIN` gets](../../../docs/pypeline_guide.md#which-clock-a-bare-main-gets)),
or one named with `reset=rst`. Reset restarts the PC at the IMEM base and clears the halt and device registers. Both memories
and the register file retain their contents. The architectural x0 always reads
zero. C startup sets the stack pointer and clears `.bss` on every boot.
Initialized writable `.data` retains the program's last writes across reset.
Reload the image to restore its initial values.

Reset also clears a multi-cycle core's pending requests and responses. A device
connected to its stream ports must share that reset or discard any pending response,
so a stale response cannot finish an instruction after restart.

## Core and device port

A core reaches its devices through MEM's device port: a request, `mem_map_req_t`, and a
response, `mem_map_rsp_t`, from [`cpu.mem_map`](../cpu/mem_map.py). The legacy PipelineC
names are `riscv_mem_map_mod_in_t` and `riscv_mem_map_mod_out_t`. A core joins the port
to a [memory map](#memory-map) when it is built with one, or leaves it for the caller
to connect.

### Joining a memory map

Pass the hardware function returned by `mm.build()` as `mem_map=` when
constructing a core with its own devices. The core joins the map to MEM's
request and response port with `Feedback`. For the single-cycle core the map
responds to the current instruction's load and fault check in the same cycle,
and its halt request reaches the PC without adding a clock cycle. Both
multi-cycle cores join it through [`make_mem_map_stream`](../cpu/mem_map.py), which
by default responds with the claim, data and halt one cycle after accepting the access.
The example SoC registers the request and responds two cycles after acceptance.

The core's `mem_map_inputs` argument has type `mem_map.inputs_t`. Its result
field `mem_map_outputs` has type `mem_map.outputs_t`. Each type contains
only the devices with signals in that direction. A hardware map needs at least
one device with design inputs and one with design outputs. Use `core.return_t`
to annotate the full result.

```python
from typing import NamedTuple
from pypeline import MAIN, Input, Output, struct, uint1_t, uint32_t
from cpu.mem_map import AddressMap, MemoryMap
from riscv import firmware
from riscv.single_cycle import make_rv32i_single_cycle_core
from riscv.tohost import make_tohost_device

@struct
class gpio_word_t(NamedTuple):
    value: uint32_t

# MMIO below both RAMs, with unmapped space between the regions.
layout = AddressMap(
    imem_base=0x8000, imem_size=1024, dmem_base=0x10000, dmem_size=2048,
    mmio_base=0x400, mmio_size=128, tohost=0x440,
)
mm = MemoryMap(layout)
mm.add("tohost", make_tohost_device(layout.tohost))
mm.add("gpio", ctrl_regs_t=gpio_word_t, status_regs_t=gpio_word_t)
mem_map = mm.build()
fw = firmware.build([source], layout, mem_map=mm)
core = make_rv32i_single_cycle_core(
    fw.imem_init, fw.dmem_init, layout, mem_map=mem_map
)
switches: Input[uint32_t]
leds: Output[uint32_t]
passed: Output[uint1_t]

@MAIN
def soc_main():
    inputs = mem_map.inputs_t(gpio=gpio_word_t(switches))
    cpu = core(inputs)
    leds = cpu.mem_map_outputs.gpio.value
    passed = cpu.mem_map_outputs.tohost.exit_code == 1
```

Separate call sites instantiate independent cores, including when they use
the same factory result. Each instance has its own CPU and map registers.
Each factory can take its own layout and firmware.

### Connecting devices yourself

When the caller connects the devices itself, omit `mem_map=`. The core then has the
device port as its own ports:

- **The single-cycle core** takes `mem_map_rsp` and `device_halt` and returns
  `mem_map_req`, all in the same cycle. Join it to a device or map with `Feedback`,
  as the core does with its own map:

  ```python
  mem_map_rsp: Feedback[mem_map_rsp_t]
  device_halt: Feedback[uint1_t]
  cpu = single_cycle_core(mem_map_rsp, device_halt)
  mapped = mem_map(cpu.mem_map_req, mem_map_inputs)
  mem_map_rsp = mapped.rsp
  device_halt = mapped.halt
  ```

- **A multi-cycle core** sends its request on a valid/ready port, `mem_map_req_if`: it
  takes the device's ready, the reverse half `mem_map_req_if_t.fb_t`, and returns the
  request, the forward half, in its result. Its response port, `mem_map_resp`, is a
  plain stream, `mem_map_resp_if_t.stream_t`, with no ready: a load or store waits for
  the response, so the core takes it in the cycle it comes. The response,
  `mem_map_stream_resp_t`, carries `mem_map_rsp_t` and the device's halt request.
  `make_mapped_core` in [`multi_cycle.py`](multi_cycle.py) joins a core to
  `make_mem_map_stream` this way:

  ```python
  req_ready: Feedback[uint1_t]
  response: Feedback[mem_map_resp_if_t.stream_t]
  cpu = core(
      mem_map_req_if=mem_map_req_if_t.fb_t(ready=req_ready),
      mem_map_resp=response,
  )
  # The core takes every response when it comes.
  mapped = map_stream(
      cpu.mem_map_req_if, mem_map_resp_if_t.fb_t(ready=1), mem_map_inputs
  )
  req_ready = mapped.req_if.ready
  response = mapped.resp_if.stream
  ```

The request has a word-aligned byte address (`addr`), `wr_data` and the
four-bit lane arrays `wr_byte_ens` and `rd_byte_ens`. Store data and enables
are shifted to their little-endian word lanes. The core clears both enables
when it is idle or the address is misaligned or outside MMIO.

A custom `@hw_func` device takes the request as `req` and can accept design
inputs in an `inputs` argument. It returns a struct with `rsp` and optional
`halt` and `outputs` fields. Devices qualify transfers with their address
decode. The response claims active mapped accesses with `addr_is_mapped`
and returns combinational `rd_data` for reads. Keep both fields zero on idle
cycles. The core checks the claim for active MMIO accesses, selects the
requested load lanes, and sign-extends LB and LH. Connect design-side outputs
directly where they are used.

### Status and halting

Every core reports the current `pc`, `illegal_instruction`, `mem_out_of_range`,
`halt`, `completed` and `retired`. The core sets `completed` when the current instruction
finishes and `retired` when it finishes without entering a trap. A multi-cycle core's
`pc` is the PC of the instruction in flight, through the cycle it completes. With traps
off, ECALL, EBREAK and a device halt request each stop execution, and every completed
instruction retires, including the one that halts the core. With traps enabled,
ECALL and EBREAK enter the handler, and the device can still halt the core.
On the first halt cycle the PC identifies the stopping instruction. At the
edge the single-cycle core's PC returns to the reset vector, where it stays
until reset. The multi-cycle cores hold the stopping instruction's PC. Subsequent
cycles disable register writes and RAM/MMIO transfers, so a halted core sends no
device request. The devices continue clocking. A testbench that needs the stopping PC
or fault flags captures them on the first halt cycle. FENCE follows each core's
ordinary non-memory instruction timing. The Harvard cores have read-only
instruction memory. FENCE.I is an illegal instruction in all three cores.

### The exit mailbox

C startup and the ISA tests report completion by writing the linked `tohost`
symbol. This exit mailbox is the riscv-tests host-interface convention and can
be used with or without a trap handler. There is no inbound `fromhost` channel.
Some device must claim the mailbox, or the exit store is an access to unmapped
memory. [`make_tohost_device`](tohost.py) accepts full-word stores to `TOHOST`
at the configured mailbox address (default `0x80000000`). A store of 1 reports
success. An odd code `(n << 1) | 1` with nonzero `n` reports the failing test
number or C return value. In hardware the device requests halt on the low-word
store and holds the raw exit code from a full-word write until reset. The
example drives its `passed` pin when that code equals 1. The upper word at
`TOHOST + 4` accepts stores and both words read zero.

By default, in simulation the device also prints the code at the exit store and fails
the run for any code other than 1 or a partial store. A passing run ends two cycles
after the verdict, giving the registered [run report](#the-run-report) time to print
and expose its result. Without the simulation checks a passing run would continue to
its cycle limit. [`sim_finish`](../../../docs/pypeline_guide.md#sim_assert--sim_finish--simulation-control)
ends the cycle in which it is requested.

A multi-cycle core completes the exit store when the map's response arrives, a cycle
or more after the mailbox takes the store. To give the verdict in the cycle the core
completes the store, build the mailbox with `end_at_completion=True` and drive its
`completed` input with the core's `completed` output, through a `Feedback`, as the
[example SoC](../../../examples/pypeline/riscv/hardware/soc.py) does:

```python
mm.add("tohost", make_tohost_device(layout.tohost, end_at_completion=True))
...
completed: Feedback[uint1_t]
mem_map_inputs.tohost.completed = completed
cpu = core(mem_map_inputs)
completed = cpu.completed
```

The mailbox still saves the exit code, checks for a partial store and requests a
halt at the store. It prints the saved code and checks the verdict in the cycle the
core completes the store, then ends simulation two cycles later.

### The run report

The [run report](../cpu/README.md#run-report) counts a core's active cycles and retired
instructions, signs the PCs it completed, and shows the values over UART or VGA after the
first halt, so a board can be compared with simulation. It takes the core's `halt`, `pc`,
`completed` and `retired` outputs.

## Memory map

Build a `MemoryMap(layout)` and add devices by name before calling
`build()`. The built map is a hardware function with a `req` argument
and a `mem_map_inputs` struct. Each field of that struct is named
for the device it drives. The result carries the bus `rsp`, the OR of the
devices' halt requests, and `mem_map_outputs`. A status register can supply a
design input, and a control register can supply a design output. Firmware can
generate the C header from a map with any combination of ports.
A core built with the map consumes `rsp` and `halt` and passes the
design-side outputs through its result, including on idle and halted cycles.

```python
from cpu.mem_map import MemoryMap

mm = MemoryMap(layout)
mm.add("tohost", make_tohost_device(layout.tohost))
mm.add("clock", status_regs_t=clock_status_regs_t)
mm.add("gpio", ctrl_regs_t=gpio_ctrl_regs_t, status_regs_t=gpio_status_regs_t)
mm.add("fifo_in", handshake_mm_write=uint32_t)
mm.add("fifo_out", handshake_mm_read=uint32_t)
mem_map = mm.build()
fw = firmware.build([source], layout, mem_map=mm)
```

The map places devices in the next aligned space in MMIO unless you provide
a `base=` address. A custom device needs a `size=` in bytes, or it can
provide `base` and `size` attributes as the tohost device does.
Names are unique C identifiers. Device names used as port
fields must also be valid public Python field names. The map checks window
bounds, alignment and overlap. Inspect a built map with
`mem_map.devices[name].base`, `.size`, `mem_map.inputs_t`, and
`mem_map.outputs_t`. The map takes the response from the device whose window the
access hits. Other devices normally see the address with no byte enables. A custom
device may set `decodes_own_address = True` on its hardware function only if requests
outside its window cannot affect its response, halt or state; independent activity may
continue. The map then passes the request directly, avoiding a redundant address gate;
the tohost device makes this guarantee.

| Device | CPU access | Design port |
|---|---|---|
| `ctrl_regs_t=T` | Byte-enabled reads and writes | Outputs the register value, initialized to `reset=T(...)` or zero |
| `status_regs_t=T` | Combinational reads. Stores are accepted and ignored | Takes the current status in its inputs |
| `ctrl_regs_t=T, status_regs_t=S` | One window: `T` as above, then `S` as above | Outputs the `T` value and takes the `S` value in its inputs |
| `handshake_mm_write=T` | Wait for valid to clear, write the data, then set valid | Drives the stream's `fwd_t`, receives its `fb_t`, and clears valid on acceptance |
| `handshake_mm_read=T` | Wait for valid to set, read the data, then clear valid | Receives the stream's `fwd_t`, drives its `fb_t`, and captures the data when empty |

A handshake device's field is named like a port, the device's name plus
`_if` (`fifo_in_if` for `fifo_in`), and must not match another device's
field. Its `mem_map_outputs` field is the stream half it drives,
and its `mem_map_inputs` field takes the half that comes back. For
`handshake_mm_write`, the output is a `fwd_t` for a FIFO's `in_stream_if`
argument, and the input is the `fb_t` the FIFO returns as `in_stream_if`.
For `handshake_mm_read`, the output is an `fb_t` for the FIFO's
`out_stream_if` argument, and the input is the `fwd_t` it returns. The
example uses one `Wire[stream_if_t]` per FIFO port in
[`fifo_loopback_device.py`](../../../examples/pypeline/riscv/fifo_loopback/hardware/fifo_loopback_device.py).
The sender drives `.stream` and the receiver drives `.ready`. The SoC copies
each between a wire and the map's fields
(`mem_map_inputs.fifo_in_if.ready = fifo_loopback.in_if.ready`), and the
device's MAIN wraps each into a port half where it meets the FIFO.

Each handshake register holds one transfer. The CPU's addressed byte lanes win when it writes
the valid flag in the same cycle the device updates it. The flag is one bit in hardware:
its word reads as 0 or 1, and a store sets it when the word it leaves is nonzero. The
padding the C layout puts around the data and flag reads as 0 and keeps no store. The
device's stream data and flow control come from its registers, so they can connect to a
FIFO with combinational ready.

The registers hold only the data and that one flag bit, not the whole C record. The
device uses no other bit of the flag word and none of the padding, so storing them
would only spend flip-flops and the logic that writes them. `handshake_view` presents
the two registers to the CPU in the C layout. This is one of the two cuts that let
both multi-cycle cores fit the pico-ice, with
[execute's shared units](#two-versions-of-execute).

[`make_mem_map_stream(mem_map)`](../cpu/mem_map.py) wraps a built map
with `req_if` and `resp_if` stream ports and passes through `mem_map_inputs`
and `mem_map_outputs`. The response carries `rsp` (`addr_is_mapped` and
`rd_data`) and that access's `halt`. By default the response appears one cycle after the request is accepted. With
`register_request=True`, the adapter samples the request and status inputs on that
handshake and returns its response two cycles after acceptance. It holds the response
and its valid bit together until taken and accepts no requests in the meantime.
The single-cycle core uses the plain map port.

With a registered request, supply `custom_input_modes` for every custom device with
inputs. `"sample"` supplies its input from the acceptance cycle while the request is
processed; the device must not need that input for a separate live event in that cycle.
`"live"` keeps its input live and requires its response not to depend on that input.
Handshake devices keep their live stream inputs. These modes keep independent device
transfers running while preserving the request's sampled status. The example's tohost
completion input uses `"live"`, because it is an independent simulation event.

Before building the map, a device can register firmware sources with
`mm.add_c_sources(sources, includes=())`. The map stores absolute paths and
checks that each source file exists. Top-level firmware can list its own
sources and use `mem_map=mm` to bring in the devices' sources and headers.
Call `mm.add_constant(name, value)` before `build()` or `c_header()` to export
a device's integer constant as `#define NAME value` in `mem_map.h`. Constant
names must be unique C identifiers.

## Console

Call [`add_console(mm)`](../cpu/console.py) before building the memory map.
It adds the `uart_tx` write handshake and the `uart_rx` read handshake for
bytes, and registers the console's C library. Build the hardware with
`make_console(baud=115200, tx_depth=16, rx_depth=16, line_chars=80)`. The
returned hardware function connects each handshake to a FIFO and a
[UART MAC](../uart/uart_mac.py). Its `uart_tx_if` argument takes the TX
forward stream and returns ready in the matching result field. Its
`uart_rx_if` argument takes RX ready and returns the forward stream. The
function also takes an `rx` pin and returns `tx` and `rx_overflow`.
`tx_capacity_beats` and `rx_capacity_beats` give the FIFO capacities.
Each handshake register can hold one additional byte.

The example's [`console_device.py`](../../../examples/pypeline/riscv/console/hardware/console_device.py)
uses one `Wire[stream_if_t]` for TX and one for RX between the memory map
and the console device. It builds the device once and owns one bare `@MAIN`;
the MAIN inherits its clock from the handshake wires shared with the CPU.
Each top's console pin file connects `uart_txd` and `uart_rxd` to its pins;
the pico-ice top's run report shares TX, so that top connects them itself. The
UART MAC derives its divisor from `context.clock.mhz` and the 115200 baud
default. Set `-D UART_CLKS_PER_BIT=...` on the console device to override that
divisor for a specific frame length. RX waits for a high sample after
synchronization. The shared top can therefore simulate with
its receive pin undriven, which reads as zero natively and `'U'` in GHDL.

The native simulation console collects bytes when the TX FIFO accepts them.
A newline prints the current line, a carriage return is skipped, and a
full line prints before the next byte is appended. The output callback and
its line buffer are outside the generated hardware. GHDL runs the serial
transmitter at the selected baud divisor. The CPU example can finish on
`TOHOST` while bytes are still queued or on the wire. The pin-level console
tests wait for the complete serial message and check the bytes it sends.

C firmware includes [`console.h`](../cpu/console.h) for the nonblocking
`try_write_uart` and `try_read_uart` helpers, the blocking `putchar`,
`puts` and `getchar` functions, and `print_dec` and `print_hex`.
`print_dec` prints a signed 32-bit integer. `print_hex` prints eight
uppercase digits. Use this header in place of `stdio.h`.

## C header

Pass `mem_map=mm` to `firmware.build` and include `mem_map.h` in C.
The header gives the IMEM, DMEM and MMIO layout, `MM_<NAME>_ADDR` and
`MM_<NAME>_END_ADDR` device boundaries, and `volatile` pointers such as
`mm_clock`. The end address is exclusive. A device with both register banks
has one pointer whose `ctrl` and `status` members are the two banks, as in
`mm_compute->ctrl.operand` and `mm_compute->status.swapped`.

The C typedefs use natural RV32 ILP32 alignment, not packed structs
(`-fpack-struct=1`, as the PipelineC StreamSoC firmware uses). Packing changes how GCC
accesses fields: with GCC 12.1 (`-march=rv32i -O2`, with or without `-mstrict-align`),
a write to a `uint32_t` field through a pointer to a packed struct becomes four byte
reads and four byte writes, while a write through a constant address stays one `sw`. A
register with side effects, such as a UART TX, would see each access. Each leaf takes one, two,
four or eight bytes and begins at a multiple of its size. Each struct's size
is a multiple of its largest leaf, including nested structs. A mapped
register bank occupies whole words. Add explicit padding to meet these
rules. For example, `uint4_t` occupies a byte as `uint8_t` in C, and the
hardware keeps its low four bits. The generator checks offsets and sizes
and adds a `_Static_assert` for every field and array element. An RV32 load
or store of a 64-bit value takes two word accesses, so the reader can see the
halves from different cycles.

Handshake banks put data in a field named after the device, followed by a
word-aligned `<name>_valid`. For example, the blocking helpers use
`mm_handshake_write(fifo_in, &value)` and
`mm_handshake_read(&value, fifo_out)`. The nonblocking
`mm_handshake_try_write(&success, fifo_in, &value)` and
`mm_handshake_try_read(&success, &value, fifo_out)` set `success` to 1 on a
transfer and 0 otherwise. The inline `try_write_handshake(data_reg, valid_reg, data_in, size)` and
`try_read_handshake(data_out, size, data_reg, valid_reg)` helpers return 1
on a transfer. They use volatile accesses and write data before setting
valid or read data before clearing it.

## Traps and CSRs

Set `with_traps=True` on `make_rv32i_single_cycle_core` to enable machine-mode
exceptions, MRET, WFI and the six Zicsr instructions. The factory and
`firmware.build` default to `with_traps=False`. The example top's `WITH_TRAPS`
parameter defaults to 1 and passes the same value to both. `-D WITH_TRAPS=0`
builds the core without traps.

On a trap, the core saves the faulting PC to `mepc`, writes `mcause`, copies
MIE to MPIE, clears MIE and jumps to `mtvec`. The faulting instruction does
not commit a register write or a memory transfer. MRET jumps to `mepc`,
copies MPIE to MIE and sets MPIE. Reset sets `mtvec` to the IMEM base and
clears the writable bits of all other CSRs. MPP always reads as machine mode.
WFI completes as a no-op. This core implements synchronous exceptions.
[Machine-level ISA](https://docs.riscv.org/reference/isa/priv/machine.html).

The CSR instructions return the old value in `rd`. CSRRW replaces the CSR,
CSRRS sets bits, and CSRRC clears bits. The immediate variants use the
zero-extended five-bit field in place of the register value. CSRRS and CSRRC
and their immediate forms read without a write when the source field is zero.
An unknown CSR address or a write to a read-only address raises an illegal
instruction. [Zicsr](https://docs.riscv.org/reference/isa/unpriv/zicsr.html).

| CSR | Address | Reads | Writes |
|---|---|---|---|
| `mstatus` | `0x300` | MIE (3), MPIE (7), MPP (12:11) fixed to machine mode | MIE, MPIE |
| `misa` | `0x301` | `0x40000100` (RV32I) | Ignored |
| `mie` | `0x304` | 0 | Ignored |
| `mtvec` | `0x305` | Handler base, MODE bits 1:0 fixed to 0 (direct) | Bits 31:2 |
| `mstatush` | `0x310` | 0 | Ignored |
| `mscratch` | `0x340` | Software scratch value | All bits |
| `mepc` | `0x341` | Saved PC, bits 1:0 fixed to 0 | Bits 31:2 |
| `mcause` | `0x342` | Saved cause | All bits |
| `mtval`, `mip` | `0x343`, `0x344` | 0 | Ignored |
| `mvendorid`, `marchid`, `mimpid`, `mhartid` | `0xF11`–`0xF14` | 0 | Illegal |

| Exception in priority order | `mcause` | Condition |
|---|---|---|
| Instruction access fault | 1 | The PC is outside IMEM, including a target in DMEM |
| Illegal instruction | 2 | Unsupported encoding or illegal CSR access |
| Instruction address misaligned | 0 | A jump or taken branch targets an address that is not word-aligned |
| Breakpoint | 3 | EBREAK |
| Environment call from machine mode | 11 | ECALL |
| Load or store address misaligned | 4 or 6 | Address fails natural alignment |
| Load or store access fault | 5 or 7 | Address is outside DMEM and MMIO, or the device does not claim it |

For a fetch fault, `mepc` records the fetched address. For a misaligned
branch or jump, it records the address of the branch or jump itself. The
result exposes `illegal_instruction` for an illegal encoding or CSR access
and `mem_out_of_range` for a data fault. Firmware reads `mcause` to distinguish
the exceptions.

## Building firmware

`firmware.build(sources, layout, includes=(), defines=(), bootstrap=True, with_traps=False, mem_map=None, name="firmware")` returns two lists of 32-bit words sized to the memory
windows. Pass paths relative to the invoking directory or anchor a source to
the design, as the example's `hardware/soc.py` does: it resolves `-D PROGRAM=<path>`
against the example root, `Path(__file__).resolve().parents[1]`. Set `-D RISCV_GCC=...`
or the `RISCV_GCC` environment variable to select gcc. Otherwise the helper
searches PATH for `riscv32-unknown-elf-gcc`, then its conventional installation
under `/opt/riscv/bin`.

GCC scans each translation unit for dependencies, then compiles and links in
a temporary project using relative source and include paths. Compilation uses
`-march=rv32i -mabi=ilp32 -O2 -ffunction-sections -fdata-sections`. Linking uses
`-nostdlib -nostartfiles -T link.ld` and `-lgcc`. A C program started by the
bootstrap also links with `-Wl,--gc-sections`, so its image keeps only the
functions and data that `main` reaches: a program that calls `getchar` and
`putchar` leaves out the rest of the console library. A program with its own
`_start` (`bootstrap=False`, as the ISA tests) links whole, since the
riscv-tests signature region holds data that the code never names. Fixed
object filenames keep ELF bytes stable across repeated imports.

When the map contributes C sources, GCC scans and compiles them using the
same flags and include search paths as the program. The build asks GCC for
its target archiver with `-print-prog-name=ar`, creates `libdevices.a` and
links it before `-lgcc`. The linker pulls in the archive members that satisfy
references in the firmware.

With `with_traps=True`, the build and its exported recipe use
`-march=rv32i_zicsr -DWITH_TRAPS=1`. The dependency scan uses the same flags
so conditional firmware headers are tracked too. Use `defines=` for more
preprocessor definitions, for example `defines=("CAPACITY=7",)`.

The firmware build follows the [PipelineC firmware example](../../../examples/pico-ice/ice_makefile_pipelinec/risc-v/firmware/Makefile), which credits [MicroRV32’s basic C build](https://github.com/agra-uni-bremen/microrv32/tree/master/microrv32/sw/basic-c). Its [linker script](../../../examples/pico-ice/ice_makefile_pipelinec/risc-v/firmware/link.ld) also thanks dutracgi and cites the [Memfault linker-script guide](https://interrupt.memfault.com/blog/how-to-write-linker-scripts-for-firmware).

The PipelineC script fixes the RAM addresses and groups data, constants and BSS
in a RAM section with its load address in ROM. Here the linker takes the same
layout as the core, and the loader initializes each RAM directly. A separate
NOLOAD BSS section gives startup precise bounds for clearing it on reset.
The linker emits separate ELF load segments for IMEM and DMEM so neither includes ELF headers when the base is inside a page. It puts `.text.init` first, maps read-only data and writable data to
DMEM, and defines `__stacktop`, `__bss_start` and `_end`. A program can put one
instruction in `.imem_end`, at IMEM's last word, to check that fetches reach the
end of IMEM. A larger section overflows the region and stops the link. The
linker discards the empty section, so a program without it gets the same image.
The linker places a firmware `.tohost` section at `TOHOST` as NOLOAD in its own
ELF segment and provides
the `tohost` symbol for firmware that uses the linker-defined mailbox. The
upstream `p` test environment needs both `TOHOST` and the IMEM base to be
64-byte aligned. The linker checks the mailbox address and the loader checks
the entry address. C builds
start at `_bootstrap`. Assembly with its own entry sets `bootstrap=False` and
defines `_start` at the IMEM base. The loader checks ELF class, endianness, machine,
entry and segment bounds. It places file bytes by virtual address, zero-fills
the rest of each loadable segment, and skips disjoint NOLOAD segments.

The import declares the original sources and transitive project and toolchain
headers from GCC's dependency scan. A repeated build detects edits to those
inputs. To use a prebuilt ELF, call `firmware.load(elf_path, layout)`.
That also declares the ELF as a build input.

The compiler exports the project under `<out_dir>/software/firmware/`. It
includes the C header when you pass a map, the linked `fw.elf`, `link.ld`,
`Makefile`, optional `bootstrap.S`, the device archive when present, and the
sources and non-toolchain headers under `src/`. Their relative
includes still work after copying the project. Run `make` from the copy,
with the cross compiler on PATH or selected through `RISCV_GCC`. The copied
recipe also rebuilds the device archive with that compiler's archiver. It has
`dump-code`, `dump-elf` and `dump-comment` targets.
Use `firmware.build(name=...)` when one design imports several distinct
projects. Each name gets its own directory under `software/`.

## ISA tests and traces

The trap-free environment follows the example of [PicoRV32’s test header](https://github.com/YosysHQ/picorv32/blob/main/tests/riscv_test.h). The single-cycle datapath is adapted from the [PipelineC implementation](../../../examples/risc-v/risc-v_decl.h).

The pinned upstream copy contains the RV32I and machine-mode tests. The
example uses the replacement environment with traps off and the unmodified
physical (`p`) environment with traps enabled. In both, `gp` holds the
current test number and `TOHOST` reports success or failure.
[Vendored sources](riscv-tests/README.md).

| Excluded test | Why |
|---|---|
| `rv32ui/fence_i` | Writes instruction memory |
| `rv32ui/ma_data` | Needs misaligned accesses to complete. The `p` environment does not emulate them |
| `rv32mi/breakpoint` | Needs the debug trigger CSRs `tselect`, `tdata1` and `tdata2` |
| `rv32mi/zicntr` | Needs the `cycle` and `instret` counters |
| `rv32mi/instret_overflow` | Needs `minstret` |
| `rv32mi/pmpaddr` | Needs physical memory protection CSRs |

Set `-D ISA_TEST=rv32ui/add` or a machine-mode test such as
`-D ISA_TEST=rv32mi/csr` on the example top, which runs it in the `p`
environment. Add `-D WITH_TRAPS=0` to run an `rv32ui` test in the
replacement environment without traps. Use `--run all` so the program
runs to its exit store. The top asserts a `MAX_CYCLES` deadline.
`-D RISCV_TRACE=1` prints, for each instruction, the PC and
instruction word, the register write (`reg_write`, `rd` and the data), and
the memory access (`mem_write`, the address, rs2's value and the unshifted
byte mask). All three cores use [`trace.py`](trace.py). In single-cycle native logs
the instruction line comes before any messages from its device. A multi-cycle
core prints its record in the completion cycle, the instruction's last cycle.
The completion-timed mailbox prints its exit in the same cycle, after the
exit-store record in native simulation and before it in GHDL for the traps demo.
With traps enabled, a second line appears for trap
entry, MRET and CSR writes. It includes the cause for trap entry, the final
next PC, and the CSR address and write operand when a CSR write is enabled.
The native and GHDL runs compare both lines cycle by cycle.
[Test coverage](../../../docs/pypeline_TESTS.md#risc-v-cpu-coverage).

## Future work

These extensions are not built yet.

- **Fix [#402](../../../docs/issues_inventory.md#issue-402) first.** The decoder's rows hold
  control-struct constants, so `c = ctrl` from a module-level table must elaborate. The
  typed-local workaround (`k: ctrl_t = ctrl`) works, but the table should read the way the
  guide says module-level constants work.
- **Decoder table:** each instruction is a Python row of name, mask, match and control
  values. A compile-time loop over the rows builds `decode()`. Traces use the same table
  to name instructions.
- **Match several fields in one case.** Prioritize fixed-length tuple subjects and
  nested sequence patterns. They would let a reader check an instruction against
  the ISA encoding in one line. For example, this proposed spelling describes the
  register ADD/SUB and immediate ADDI families. ADDI uses every value of the upper
  immediate bits, while register ADD/SUB accepts exactly two values of `funct7`.

  ```python
  match rv.opcode, rv.funct3, rv.funct7:
      case opcode_t.OP, enc.FUNCT3_ADD_SUB, enc.FUNCT7_ADD | enc.FUNCT7_SUB:
          rv.reg_write = 1
      case opcode_t.OP_IMM, enc.FUNCT3_ADD_SUB, _:
          rv.reg_write = 1
      # Other instruction families go here.
      case _:
          rv.illegal_instruction = 1
  ```

  Allow alternatives and wildcards within each field. Keep guards on the whole
  case so a rejected guard falls through to the next pattern. A mask/value
  table row can already use `case _ if (instr & mask) == value:`.
- **Bind fields that a rule uses.** A capture such as `case opcode_t.LOAD, width, _:`
  would bind the raw three-bit load width for a guard or a nested match. An `as` pattern
  such as `(enc.FUNCT3_LB | enc.FUNCT3_LH) as width` could name the matched load
  width for its guard and body. Require the same bindings in every alternative of
  an OR pattern and preserve each field's width and signedness. A read after
  the match needs a typed local with a value on every incoming path.
- **Match hardware records by field name.** A keyword class pattern such as
  `case decoded_t(opcode=opcode_t.JALR, funct3=0):` would let execute and trap
  rules name only the fields they inspect. Positional patterns could follow the
  `NamedTuple` field order. For fixed-size hardware arrays, sequence patterns
  could check the length and allow one starred remainder with a statically known
  length. Mapping patterns could select fields in elaboration-time tables with
  known keys. Singleton patterns (`True`, `False`, `None`) would need subjects
  with Python's corresponding identity semantics. A one-bit integer already
  matches the value patterns `0` and `1`. [Python pattern reference](https://docs.python.org/3/reference/compound_stmts.html#patterns)
- **`decoded_t`:** built with `struct(NamedTuple(...))` from the field lists of the
  enabled plugins.
- **Plugins:** a plugin is a Python object that contributes rows, control fields and an
  execute function. It can also bring state or MMIO devices. The core factory takes a
  list of plugins. RV32I is the first one, and the CSRs and traps the second. The
  firmware helper takes the same list. It sets `-march` from it (`rv32im` with the M
  plugin), and the ISA test registration runs only the riscv-tests suites of the enabled
  plugins. The pinned riscv-tests sources gain `rv32um` and its `rv64um` includes.
- **First extension, M:** `mul`, `mulh*`, `div*` and `rem*`, checked with `rv32um`
  through the `p` environment. In a single-cycle core these instructions are
  combinational and set the clock rate, so the work measures that. A multi-cycle execute
  stays deferred.
- **Custom instruction:** a custom-0 instruction that wraps a Pypeline function (CFU
  style). Its plugin also generates a C header from its rows: one inline function per
  instruction, emitting it with the assembler's `.insn` directive, so firmware calls it by
  name. GCC 12.1 assembles `.insn r CUSTOM_0, ...` under `-march=rv32i`.
- **Optimized decoder netlist** (needs a compiler feature): a combinational function
  tagged for optimization would be synthesized on its own with Yosys and ABC. The
  optimized gate netlist would come back as ordinary Pypeline operators, so the source
  can be a table loop or a `match` statement and still get an optimized netlist.
  Unlike a `vhdl()` body, the result stays visible to the elaborator, so autopipelining
  can cut it. No such tag exists. A manual trial on a divider step cut cells and delay
  sharply; limiting ABC's gate list to AND, OR, XOR and MUX avoids gates that Pypeline
  must build from two operators (NAND, NOR, XNOR, ANDNOT, ORNOT). Judge fine-grained
  gate netlists with the sweep, not `--coarse`.
- **Single-cycle implementation review:** review the instruction encodings, decoder and
  execute selectors as idiomatic Pypeline. Compare alternative byte-lane steering for
  stores and sign extension for loads, preserving alignment faults, exact window bounds
  and idle write enables. Measure alternatives on the same part with the same ROM, memory
  sizes and synthesis settings, comparing LUTs and the reported critical path, before
  adopting a more complex encoding or mux. For `address_in_range`, evaluate simpler
  forms for aligned layouts, down to a single address bit where membership is exactly
  equivalent across the address space, and check boundaries and unmapped gaps. Compare
  `region_offset` subtraction with low-bit extraction for power-of-two capacities, and
  constant masks with bit slices and concatenation. Also evaluate the
  `AUTO_COMB_DELAY_OPT` and `AUTO_COMB_AREA_OPT` policies for execute and other
  combinational blocks.

Each adopted change needs:

- the ISA traces preserved, and measured area and timing;
- the table decoder matching the current decoder on every RV32I encoding class, checked
  through `sim_call` with an exhaustive sweep of the opcode and funct fields plus random
  words;
- `rv32ui` and the `rv32mi` set passing with the table decoder, and `rv32um` with the M
  plugin;
- elaboration time and synthesis results recorded against the current decoder, and
  against the optimized-netlist decoder if that feature exists, to decide whether the
  current decoder stays.

### A latency the build picks

Execute's latency is fixed in the lines, as `AUTO_PIPELINE(latency=N)`. Without
`latency=`, an `AUTO_PIPELINE` gets the fewest registers that meet the clock goal
([Controlling the latency](../../../docs/pypeline_guide.md#controlling-the-latency-latency-start_latency-max_latency)).
A line written `EXE$start * EXE$end` would leave the count to the build.

- The parser takes `*`. A build fills in the register stages from its
  [`latency_profile.json`](../../../docs/SWEEP_DESIGN.md#5-latency-memory), checked
  against the request-to-response cycles of a simulation of the built hardware, and
  prints the configuration log once, not once per sweep pass.
- Cores and firmware don't change: both cores wait for execute's `valid`, nothing reads
  `.latency`, and the build needs no extra elaboration pass. One configuration can serve
  both boards.
- Named configurations with `*` go beside the fixed-latency ones, which stay. A board top
  uses one only if it wins.
- At a board's pin clock it takes one build, itself several synthesis runs, since it
  retries with fewer registers
  ([`--pipeline_min_effort`](../../../docs/SWEEP_DESIGN.md#6-command-line)). That doesn't
  prove the fewest. Compare the count with a scan of fixed latencies, and check the
  verdict against `sweep_history.json`
  ([#381](../../../docs/issues_inventory.md#issue-381)).
- For the most instructions per second the knob becomes the clock goal, and each one
  tried is a sweep, so a scan of fixed latencies is cheaper.
- The build adds registers only inside execute. When the path is elsewhere, it stops and
  names the function.
- A plain native run reads a picked latency as 0, so its cycle counts differ from the
  hardware's. A bench comparison needs
  [a simulation of the built hardware](../../../docs/README.md#simulating-a-testbench-on-built-hardware).
- `sweep_fsm_auto_pipeline_test.py` sweeps an FSM with an `AUTO_PIPELINE` region inside.
  No CPU-sized design has been tried.

### A latency for any block

`DECODE`, `WRITE_BACK`, `TRAP` and `NEXT_PC` are combinational. A line could give a block
a latency as execute has:

```text
PC FETCH$start | FETCH$end DECODE$start | DECODE$end REG_RD$start | REG_RD$end EXE WRITE_BACK TRAP NEXT_PC
```

- The parser takes the block's `$start` and `$end`. A line that lists a block without them
  keeps it combinational, so only configurations named for it give a block a latency.
- The block's pure function goes in execute's wrapper, an `AUTO_PIPELINE(latency=N)`
  behind stream ports, and the core waits for its `valid`. A picked latency then applies
  to it too.
- Only pure logic takes the wrapper. `DECODE` and `WRITE_BACK` are pure. `TRAP` holds the
  CSRs, so its pure decision is split from the one CSR update first, and the single-cycle
  core's traces are compared before and after, since the cores share that logic.
  `NEXT_PC` has no logic to pipeline.
- In the FSM core the block's code splits around the wrapper: `$start` sends the request
  and `$end` waits, using the state's `is_start` flag. The staged core gets a stage of the
  block's own from the stage factory.
- The register read then waits for `DECODE$end`, since lines list blocks in order.
  Overlapping the two is a change of its own, made only if a measured configuration calls
  for it.
