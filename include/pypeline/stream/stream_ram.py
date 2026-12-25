# pyright: reportInvalidTypeForm=none
"""Stream RAM: `make_ram`'s memory behind valid/ready streams, one request
stream and one response stream per port.

    sram = make_stream_ram(uint32_t, 1024, ports=("w", "r"), read_latency=1)

    @MAIN
    def top(w_req_if: sram.w.req_if_t.fwd_t, w_resp_if: sram.w.resp_if_t.fb_t,
            r_req_if: sram.r.req_if_t.fwd_t, r_resp_if: sram.r.resp_if_t.fb_t) -> sram.return_t:
        return sram(w_req_if, w_resp_if, r_req_if, r_resp_if)

This is the pypeline answer to old PipelineC's `DECL_STREAM_RAM_DP_W_R_1`, for
any `make_ram` shape. Backpressure is **ready used as a clock enable**, not a
skid FIFO and not an in-flight counter: each port's whole pipeline (input
registers, the RAM stage, the registered read, output registers) advances
only when its response is accepted or its last stage is empty,

    advance = resp_ready or not last_stage_valid     (resp_ready when latency is 0)
    req_ready = advance

so a stalled port holds every stage, including the memory's own read output
register, and a request's write executes exactly once -- when its RAM stage
advances. A bubble in the last stage is filled on the next edge, so a port
whose consumer keeps ready high runs at one request per cycle. Ports stall
independently.

Like `make_stream_fifo` over `make_fifo`, the handshake RAM itself is a raw
`vhdl()` core with plain ports (`ram.ram_vhdl_text(cfg, handshake=True)`, the
same generator and simulation model `make_ram` uses), and the function
returned here only gives it interface ports. It is NOT `@pipeline_latency`:
latency varies with backpressure, so it is a stateful block like a FIFO.
`.latency` is the unstalled request-to-response latency.

`make_stream_auto_pipeline_ram` uses the same port interfaces around an
auto-pipelined BRAM, with response FIFOs and credits instead of per-port
pipeline stalls. Its `.latency` is the core latency; `.min_response_latency`
includes the FIFO. See docs/AUTO_PIPELINE_DESIGN.md.
"""

from types import SimpleNamespace

import pypeline as py

from fifo import make_fifo

from pypeline import (
    _exec_generated_func,
    _finalize_hw_name,
    make_array_t,
    hw_func,
    sim_model,
    uint1_t,
    vhdl,
)

from ram import (
    RAM_GENERATED_FOLDER,
    RamConfig,
    make_auto_pipeline_ram,
    make_ram_model_class,
    make_ram_struct,
    ram_exec_globals,
    ram_port_payload_fields,
    ram_vhdl_text,
)
from stream import make_stream_interface

_STREAM_RAM_CACHE = {}


def make_stream_ram(
    elem_t,
    size: int,
    ports=("rw",),
    read_latency: int = 1,
    in_regs: int = 0,
    out_regs: int = 0,
    init=None,
    byte_write_enables: bool = False,
    force_block_ram: bool = False,
):
    """A valid/ready stream RAM. Same arguments and memory semantics as
    `make_ram` (read-first, highest port index wins a write collision, `init`
    from Python values, byte write enables).

    Returns stream_ram, with its complete return type at stream_ram.return_t:
        stream_ram(w_req_if: stream_ram.w.req_if_t.fwd_t,
                   w_resp_if: stream_ram.w.resp_if_t.fb_t, ...) -> stream_ram_t
        stream_ram_t fields: .w_resp_if (.w.resp_if_t.fwd_t),
                             .w_req_if  (.w.req_if_t.fb_t)

    Per named port:
        request payload  .w.req_t   addr [, wr_data, wr_en]
        response payload .w.resp_t  addr [, wr_data, wr_en] [, rd_data]
    The response echoes the request (write ports' wr_data/wr_en included), plus
    the read data for "rw"/"r" ports. A write happens when a valid request
    with wr_en set advances through the RAM stage.

    With read_latency=0 and out_regs=0 the response's rd_data is a live read of
    the memory: another port's write to that address while the response is
    stalled is visible. Any registered configuration holds rd_data stable.

    `force_block_ram=True` asks synthesis to map the registered memory to block
    RAM (`rom_style` for a read-only memory); the default leaves mapping automatic.

    attrs: .elem_t .size .addr_t .ports .read_latency .in_regs .out_regs
           .latency .byte_write_enables .force_block_ram .we_t .core .out_t
           .req_if_ts .resp_if_ts .req_ts .resp_ts
           .<port_name>.req_if_t .<port_name>.resp_if_t
           .<port_name>.req_t .<port_name>.resp_t
    """
    cfg = RamConfig(
        "make_stream_ram",
        elem_t,
        size,
        ports,
        read_latency,
        in_regs,
        out_regs,
        init,
        byte_write_enables,
        force_block_ram,
    )
    cached = _STREAM_RAM_CACHE.get(cfg.key)
    if cached is not None:
        return cached

    # One request/response interface per port kind: ports of the same kind
    # share the interface objects (and so their payload types).
    by_kind = {}
    for kind in cfg.ports:
        if kind not in by_kind:
            req_fields, resp_fields = ram_port_payload_fields(cfg, kind)
            req_t = make_ram_struct(f"ram_{kind}_req_t", req_fields)
            resp_t = make_ram_struct(f"ram_{kind}_resp_t", resp_fields)
            by_kind[kind] = (
                req_t,
                resp_t,
                make_stream_interface(req_t),
                make_stream_interface(resp_t),
            )
    req_ts = [by_kind[k][0] for k in cfg.ports]
    resp_ts = [by_kind[k][1] for k in cfg.ports]
    req_if_ts = [by_kind[k][2] for k in cfg.ports]
    resp_if_ts = [by_kind[k][3] for k in cfg.ports]
    req_stream_ts = [req_if_t.stream_t for req_if_t in req_if_ts]
    resp_stream_ts = [resp_if_t.stream_t for resp_if_t in resp_if_ts]

    # The raw handshake core: plain stream structs and ready bits.
    core_fields = []
    core_params = []
    core_arg_types = []
    for group, (port_name, _, count, indices) in enumerate(cfg.logical_ports):
        req_stream_t = req_stream_ts[indices[0]]
        req_arg_t = make_array_t(req_stream_t, count) if count > 1 else req_stream_t
        ready_arg_t = make_array_t(uint1_t, count) if count > 1 else uint1_t
        core_arg_types.extend((req_arg_t, ready_arg_t))
        core_params.extend(
            (
                f"{port_name}_req: P{group}_REQ_T",
                f"{port_name}_resp_ready: P{group}_READY_T",
            )
        )
        resp_stream_t = resp_stream_ts[indices[0]]
        core_fields.extend(
            (
                (
                    f"{port_name}_resp",
                    make_array_t(resp_stream_t, count) if count > 1 else resp_stream_t,
                ),
                (f"{port_name}_req_ready", ready_arg_t),
            )
        )
    core_out_t = make_ram_struct("stream_ram_core_out_t", core_fields)
    core_name = _finalize_hw_name(f"stream_ram_core_{cfg.name_fragment}_h{cfg.digest}")
    core_src = (
        "@hw_func\n"
        f"def {core_name}({', '.join(core_params)}) -> CORE_OUT_T:\n"
        '    vhdl(VHDL_TEXT, reset="sync")\n'
    )
    core_ns = {
        "hw_func": hw_func,
        "vhdl": vhdl,
        "uint1_t": uint1_t,
        "CORE_OUT_T": core_out_t,
        "VHDL_TEXT": ram_vhdl_text(cfg, handshake=True),
    }
    for group, (req_t, ready_t) in enumerate(
        zip(core_arg_types[::2], core_arg_types[1::2])
    ):
        core_ns[f"P{group}_REQ_T"] = req_t
        core_ns[f"P{group}_READY_T"] = ready_t
    ram_exec_globals(core_ns, cfg.elem_t, core_out_t, *req_stream_ts, *core_arg_types)
    # Generated entities are described from this frame's arguments: name them
    # after the init contents' digest, never the contents (see make_ram).
    init = cfg.init_desc  # noqa: F841
    core = _exec_generated_func(
        core_name, core_src, core_ns, folder=RAM_GENERATED_FOLDER
    )
    sim_model(core)(
        make_ram_model_class(cfg, True, None, core_out_t, resp_ts, resp_stream_ts)
    )

    # The interface face.
    out_fields = []
    wrap_params = []
    core_args = []
    wrapper_setup = []
    wrapper_outputs = []
    wrap_ns = {
        "hw_func": hw_func,
        "CORE": core,
        "CORE_OUT_T": core_out_t,
        "STREAM_RAM_T": None,
    }
    for group, (port_name, _, count, indices) in enumerate(cfg.logical_ports):
        req_if_t = req_if_ts[indices[0]]
        resp_if_t = resp_if_ts[indices[0]]
        req_fwd_t = make_array_t(req_if_t.fwd_t, count) if count > 1 else req_if_t.fwd_t
        resp_fb_t = make_array_t(resp_if_t.fb_t, count) if count > 1 else resp_if_t.fb_t
        resp_fwd_t = (
            make_array_t(resp_if_t.fwd_t, count) if count > 1 else resp_if_t.fwd_t
        )
        req_fb_t = make_array_t(req_if_t.fb_t, count) if count > 1 else req_if_t.fb_t
        wrap_ns[f"P{group}_REQ_FWD_T"] = req_fwd_t
        wrap_ns[f"P{group}_RESP_FB_T"] = resp_fb_t
        wrap_params.extend(
            (
                f"{port_name}_req_if: P{group}_REQ_FWD_T",
                f"{port_name}_resp_if: P{group}_RESP_FB_T",
            )
        )
        out_fields.extend(
            ((f"{port_name}_resp_if", resp_fwd_t), (f"{port_name}_req_if", req_fb_t))
        )
        if count > 1:
            req_streams_name = f"{port_name}_req_streams"
            ready_name = f"{port_name}_response_ready"
            req_streams_t = make_array_t(req_if_t.stream_t, count)
            ready_t = make_array_t(uint1_t, count)
            wrap_ns[f"P{group}_REQ_STREAM_T"] = req_streams_t
            wrap_ns[f"P{group}_READY_T"] = ready_t
            wrapper_setup.extend(
                (
                    f"    {req_streams_name}: P{group}_REQ_STREAM_T",
                    f"    {ready_name}: P{group}_READY_T",
                )
            )
            for lane in range(count):
                wrapper_setup.append(
                    f"    {req_streams_name}[{lane}] = {port_name}_req_if[{lane}].stream"
                )
                wrapper_setup.append(
                    f"    {ready_name}[{lane}] = {port_name}_resp_if[{lane}].ready"
                )
                wrapper_outputs.append(
                    f"    o.{port_name}_resp_if[{lane}].stream = core_out.{port_name}_resp[{lane}]"
                )
                wrapper_outputs.append(
                    f"    o.{port_name}_req_if[{lane}].ready = core_out.{port_name}_req_ready[{lane}]"
                )
            core_args.extend((req_streams_name, ready_name))
        else:
            core_args.extend(
                (f"{port_name}_req_if.stream", f"{port_name}_resp_if.ready")
            )
            wrapper_outputs.extend(
                (
                    f"    o.{port_name}_resp_if.stream = core_out.{port_name}_resp",
                    f"    o.{port_name}_req_if.ready = core_out.{port_name}_req_ready",
                )
            )
    stream_ram_t = make_ram_struct("stream_ram_t", out_fields)
    wrap_ns["STREAM_RAM_T"] = stream_ram_t
    wrap_name = _finalize_hw_name(f"stream_ram_{cfg.name_fragment}_h{cfg.digest}")
    lines = [
        "@hw_func",
        f"def {wrap_name}({', '.join(wrap_params)}) -> STREAM_RAM_T:",
        "    o: STREAM_RAM_T",
    ]
    lines.extend(wrapper_setup)
    lines.append(f"    core_out: CORE_OUT_T = CORE({', '.join(core_args)})")
    lines.extend(wrapper_outputs)
    lines.append("    return o")
    ram_exec_globals(wrap_ns, stream_ram_t, core_out_t)
    stream_ram = _exec_generated_func(
        wrap_name, "\n".join(lines) + "\n", wrap_ns, folder=RAM_GENERATED_FOLDER
    )

    stream_ram.elem_t = cfg.elem_t
    stream_ram.size = cfg.size
    stream_ram.addr_t = cfg.addr_t
    stream_ram.ports = cfg.ports
    stream_ram.port_names = cfg.port_names
    stream_ram.port_kinds = cfg.port_kinds
    stream_ram.port_counts = cfg.port_counts
    stream_ram.port_indices = cfg.port_indices
    stream_ram.physical_ports = cfg.physical_ports
    stream_ram.logical_ports = cfg.logical_ports
    stream_ram.read_latency = cfg.read_latency
    stream_ram.in_regs = cfg.in_regs
    stream_ram.out_regs = cfg.out_regs
    stream_ram.latency = cfg.latency
    stream_ram.byte_write_enables = cfg.byte_write_enables
    stream_ram.force_block_ram = cfg.force_block_ram
    stream_ram.we_t = cfg.we_t
    stream_ram.core = core
    stream_ram.out_t = stream_ram_t
    stream_ram.req_if_ts = tuple(req_if_ts)
    stream_ram.resp_if_ts = tuple(resp_if_ts)
    stream_ram.req_ts = tuple(req_ts)
    stream_ram.resp_ts = tuple(resp_ts)
    for port_name, kind, count, indices in cfg.logical_ports:
        req_if_t = req_if_ts[indices[0]]
        resp_if_t = resp_if_ts[indices[0]]
        setattr(
            stream_ram,
            port_name,
            SimpleNamespace(
                req_t=req_ts[indices[0]],
                resp_t=resp_ts[indices[0]],
                req_if_t=req_if_t,
                resp_if_t=resp_if_t,
                kind=kind,
                count=count,
            ),
        )
    _STREAM_RAM_CACHE[cfg.key] = stream_ram
    return stream_ram


def make_stream_auto_pipeline_ram(
    elem_t,
    size,
    ports=("rw",),
    init=None,
    byte_write_enables=False,
    *,
    latency=None,
    start_latency=None,
    max_latency=None,
):
    """make_stream_ram's interfaces around a freely advancing auto-pipelined RAM.

    .latency is the core latency; .min_response_latency includes the FIFO's
    two cycles. Credits reserve storage until a response is consumed. All
    ports accept independently, and every accepted request gets a response.
    The core supports Vivado and ECP5 OPEN_TOOLS synthesis; selected target
    geometry and latency also determine the response FIFO's credit capacity.
    """
    core = make_auto_pipeline_ram(
        elem_t,
        size,
        ports,
        init,
        byte_write_enables,
        latency=latency,
        start_latency=start_latency,
        max_latency=max_latency,
    )

    depth = 1 << (core.latency + 2).bit_length()  # ceil_pow2(L + 3)
    counter_t = py.make_uint_t(depth.bit_length())
    req_ts, resp_ts, req_if_ts, resp_if_ts, fifos = [], [], [], [], []
    by_kind = {}
    for kind in core.ports:
        if kind not in by_kind:
            req, resp = ram_port_payload_fields(core, kind)
            req_t = make_ram_struct(f"ram_{kind}_req_t", req)
            resp_t = make_ram_struct(f"ram_{kind}_resp_t", resp)
            by_kind[kind] = (
                req_t,
                resp_t,
                make_stream_interface(req_t),
                make_stream_interface(resp_t),
            )
    for kind in core.ports:
        req_t, resp_t, req_if_t, resp_if_t = by_kind[kind]
        req_ts.append(req_t)
        resp_ts.append(resp_t)
        req_if_ts.append(req_if_t)
        resp_if_ts.append(resp_if_t)
        fifos.append(make_fifo(resp_t, depth))

    fields = []
    params = []
    ns = dict(
        hw_func=py.hw_func,
        Reg=py.Reg,
        uint1_t=py.uint1_t,
        COUNTER_T=counter_t,
        CORE=core,
        CORE_T=core.return_t,
        DEPTH=depth,
    )
    for group, (port_name, _, count, indices) in enumerate(core.logical_ports):
        req_if_t = req_if_ts[indices[0]]
        resp_if_t = resp_if_ts[indices[0]]
        req_fwd_t = make_array_t(req_if_t.fwd_t, count) if count > 1 else req_if_t.fwd_t
        resp_fb_t = make_array_t(resp_if_t.fb_t, count) if count > 1 else resp_if_t.fb_t
        resp_fwd_t = (
            make_array_t(resp_if_t.fwd_t, count) if count > 1 else resp_if_t.fwd_t
        )
        req_fb_t = make_array_t(req_if_t.fb_t, count) if count > 1 else req_if_t.fb_t
        fields.extend(
            ((f"{port_name}_resp_if", resp_fwd_t), (f"{port_name}_req_if", req_fb_t))
        )
        params.extend(
            (
                f"{port_name}_req_if: P{group}_REQ_FWD_T",
                f"{port_name}_resp_if: P{group}_RESP_FB_T",
            )
        )
        ns[f"P{group}_REQ_FWD_T"] = req_fwd_t
        ns[f"P{group}_RESP_FB_T"] = resp_fb_t
        ns[f"P{group}_IN_T"] = (
            make_array_t(core.in_ts[indices[0]], count)
            if count > 1
            else core.in_ts[indices[0]]
        )
    out_t = make_ram_struct("stream_auto_pipeline_ram_t", fields)
    name = f"stream_auto_pipeline_ram_h{core._auto_pipeline_ram['config_key']}_p{core.plan.fingerprint}"
    lines = ["@hw_func", f"def {name}({', '.join(params)}) -> OUT_T:", "    o: OUT_T"]
    core_inputs = []
    for group, (port_name, kind, count, indices) in enumerate(core.logical_ports):
        core_input = f"x_{port_name}"
        lines.append(f"    {core_input}: P{group}_IN_T")
        core_inputs.append(core_input)
        for lane, i in enumerate(indices):
            suffix = f"[{lane}]" if count > 1 else ""
            ns[f"P{i}_RESP_T"] = resp_ts[i]
            ns[f"FIFO{i}"] = fifos[i]
            ns[f"FIFO{i}_T"] = fifos[i].return_t
            req_ref = f"{port_name}_req_if{suffix}"
            x_ref = f"{core_input}{suffix}"
            lines += [
                f"    count{i}: Reg[COUNTER_T]",
                f"    ready{i}: Reg[uint1_t]",
                f"    o.{port_name}_req_if{suffix}.ready = ready{i}",
                f"    {x_ref}.valid = {req_ref}.xfer(ready{i})",
            ]
            for field, _ in ram_port_payload_fields(core, kind)[0]:
                lines.append(f"    {x_ref}.{field} = {req_ref}.stream.data.{field}")
    lines.append(f"    r: CORE_T = CORE({', '.join(core_inputs)})")
    for port_name, kind, count, indices in core.logical_ports:
        for lane, i in enumerate(indices):
            suffix = f"[{lane}]" if count > 1 else ""
            resp_ref = f"{port_name}_resp_if{suffix}"
            core_ref = f"r.{port_name}{suffix}"
            lines.append(f"    payload{i}: P{i}_RESP_T")
            for field, _ in ram_port_payload_fields(core, kind)[1]:
                lines.append(f"    payload{i}.{field} = {core_ref}.{field}")
            lines += [
                f"    f{i}: FIFO{i}_T = FIFO{i}({resp_ref}.ready, payload{i}, {core_ref}.valid)",
                f"    o.{port_name}_resp_if{suffix}.stream.data = f{i}.data_out",
                f"    o.{port_name}_resp_if{suffix}.stream.valid = f{i}.data_out_valid",
                f"    accepted{i}: uint1_t = x_{port_name}{suffix}.valid",
                f"    retired{i}: uint1_t = o.{port_name}_resp_if{suffix}.xfer({resp_ref})",
                f"    ready{i} = count{i} < DEPTH",
                f"    if accepted{i} & ~retired{i}:",
                f"        ready{i} = count{i} < (DEPTH - 1)",
                f"        count{i} += 1",
                f"    elif retired{i} & ~accepted{i}:",
                f"        ready{i} = 1",
                f"        count{i} -= 1",
            ]
    lines.append("    return o")
    ns["OUT_T"] = out_t
    ram_exec_globals(ns, elem_t, out_t, core.return_t, *req_ts, *resp_ts)
    init = core._auto_pipeline_ram["key"]  # avoid large init values in generated names
    wrapped = py._exec_generated_func(
        name, "\n".join(lines) + "\n", ns, folder=RAM_GENERATED_FOLDER
    )
    info = py._replace_name_info(
        wrapped._pypeline_name_info,
        params=(("implementation", core.plan.fingerprint),)
        + wrapped._pypeline_name_info.params,
    )
    wrapped._pypeline_name_info = py._inspect.unwrap(wrapped)._pypeline_name_info = info
    for attr in (
        "elem_t",
        "size",
        "addr_t",
        "ports",
        "read_latency",
        "in_regs",
        "out_regs",
        "latency",
        "byte_write_enables",
        "we_t",
        "read_after_write_gap",
        "plan",
    ):
        setattr(wrapped, attr, getattr(core, attr))
    wrapped.port_names = core.port_names
    wrapped.port_kinds = core.port_kinds
    wrapped.port_counts = core.port_counts
    wrapped.port_indices = core.port_indices
    wrapped.physical_ports = core.physical_ports
    wrapped.logical_ports = core.logical_ports
    wrapped.core, wrapped.out_t = core, out_t
    wrapped._sim_clocked_pipeline_boundary = True
    wrapped.min_response_latency = core.latency + 2
    wrapped.fifo_depth = depth
    wrapped.req_ts, wrapped.resp_ts = tuple(req_ts), tuple(resp_ts)
    wrapped.req_if_ts, wrapped.resp_if_ts = tuple(req_if_ts), tuple(resp_if_ts)
    for port_name, kind, count, indices in core.logical_ports:
        req_if_t = req_if_ts[indices[0]]
        resp_if_t = resp_if_ts[indices[0]]
        setattr(
            wrapped,
            port_name,
            SimpleNamespace(
                req_t=req_ts[indices[0]],
                resp_t=resp_ts[indices[0]],
                req_if_t=req_if_t,
                resp_if_t=resp_if_t,
                kind=kind,
                count=count,
            ),
        )
    return wrapped
