"""CPU address windows, register devices and firmware header generation."""

from dataclasses import dataclass
import inspect
import keyword
import os
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple

from pypeline import *
from pypeline import (
    _collect_struct_types,
    _exec_generated_func,
    _name_digest,
    _name_identity,
)
from pypeline_host import _is_c_identifier, c_typedefs, check_c_layout
from cpu.mem_map_port import address_in_range, mem_map_req_t, mem_map_rsp_t
from stream import make_stream_interface

# First byte of data RAM.
DMEM_BASE_ADDR = 0x4000_0000
# First byte claimed by the memory map.
MEM_MAP_BASE_ADDR = 0x8000_0000


@dataclass(frozen=True)
class AddressMap:
    """Byte addresses shared by the hardware, ELF loader and firmware linker."""

    imem_base: int = 0
    dmem_base: int = DMEM_BASE_ADDR
    mmio_base: int = MEM_MAP_BASE_ADDR
    tohost: int = MEM_MAP_BASE_ADDR

    imem_size: int = 1024
    dmem_size: int = 2048
    mmio_size: int = 0x8000_0000

    def __post_init__(self):
        imem, dmem = self.memory_windows()
        mmio = (self.mmio_base, self.mmio_size)
        previous_end = 0
        for base, size in sorted((imem, dmem, mmio)):
            if base < 0 or base % 4 or size <= 0 or size % 4 or base + size > 2**32:
                raise ValueError(
                    "regions must be whole words within the RV32 address space"
                )
            if base < previous_end:
                raise ValueError("address regions overlap")
            previous_end = base + size
        if (
            self.tohost % 4
            or not self.mmio_base <= self.tohost <= self.mmio_last - 7
        ):
            raise ValueError(
                "both words of the aligned TOHOST mailbox must fit in MMIO"
            )

    def memory_windows(self):
        """Return RAM base and size pairs in firmware image order."""
        return (self.imem_base, self.imem_size), (self.dmem_base, self.dmem_size)

    # Inclusive endpoints fit on a 32-bit hardware port even at the top of memory.
    @property
    def imem_last(self):
        return self.imem_base + self.imem_size - 1

    @property
    def dmem_last(self):
        return self.dmem_base + self.dmem_size - 1

    @property
    def mmio_last(self):
        return self.mmio_base + self.mmio_size - 1


# Polling helpers share the legacy argument order: destination, then source. The
# macros assign the typed payload, while the size-based helpers copy bytes.
# mm_handshake_try_write is the one macro without a legacy counterpart.
_HANDSHAKE_HELPERS = r"""
/* A handshake register is a data field <name> and a flag <name>_valid.
 * Writing waits for the flag to clear, writes the data, then sets the flag.
 * Reading waits for the flag, reads the data, then clears the flag.
 * The try forms test the flag once and report whether they transferred. */

#define mm_handshake_write(hs_name, in_ptr) do { \
    while (mm_##hs_name->hs_name##_valid) {} \
    mm_##hs_name->hs_name = *(in_ptr); \
    mm_##hs_name->hs_name##_valid = 1; \
} while (0)

#define mm_handshake_read(out_ptr, hs_name) do { \
    while (!mm_##hs_name->hs_name##_valid) {} \
    *(out_ptr) = mm_##hs_name->hs_name; \
    mm_##hs_name->hs_name##_valid = 0; \
} while (0)

#define mm_handshake_try_write(success_ptr, hs_name, in_ptr) do { \
    *(success_ptr) = 0; \
    if (!mm_##hs_name->hs_name##_valid) { \
        mm_##hs_name->hs_name = *(in_ptr); \
        mm_##hs_name->hs_name##_valid = 1; \
        *(success_ptr) = 1; \
    } \
} while (0)

#define mm_handshake_try_read(success_ptr, out_ptr, hs_name) do { \
    *(success_ptr) = 0; \
    if (mm_##hs_name->hs_name##_valid) { \
        *(out_ptr) = mm_##hs_name->hs_name; \
        mm_##hs_name->hs_name##_valid = 0; \
        *(success_ptr) = 1; \
    } \
} while (0)

static inline int try_write_handshake(volatile void *hs_data,
    volatile uint32_t *hs_valid, const volatile void *data_in, int size)
{
    if (*hs_valid) {
        return 0;
    }
    for (int i = 0; i < size; ++i) {
        ((volatile uint8_t *)hs_data)[i] = ((const volatile uint8_t *)data_in)[i];
    }
    *hs_valid = 1;
    return 1;
}

static inline int try_read_handshake(volatile void *data_out, int size,
    const volatile void *hs_data, volatile uint32_t *hs_valid)
{
    if (!*hs_valid) {
        return 0;
    }
    for (int i = 0; i < size; ++i) {
        ((volatile uint8_t *)data_out)[i] = ((const volatile uint8_t *)hs_data)[i];
    }
    *hs_valid = 0;
    return 1;
}"""


# What each kind of device is, by the MemoryMap.add keyword that makes it.
_KIND_DESCRIPTIONS = {
    "device": "custom device",
    "ctrl_regs_t": "control registers, written by the CPU",
    "status_regs_t": "status registers, driven by the design",
    "ctrl_and_status_regs_t": "control registers (ctrl), then status registers (status)",
    "handshake_mm_write": "handshake register, CPU to design",
    "handshake_mm_read": "handshake register, design to CPU",
}


class _Device(NamedTuple):
    base: int  # first byte address
    size: int  # window size in bytes
    alignment: int  # required base alignment in bytes
    hardware: object  # the device's @hw_func
    regs_t: object  # the mapped register struct, or None for a custom device
    inputs_t: object  # the device's inputs argument type, or None
    outputs_t: object  # the device's outputs result type, or None
    has_halt: bool  # the device returns a halt request
    kind: str  # a key of _KIND_DESCRIPTIONS

    @property
    def stream_device(self):
        # Handshake devices carry one stream half in an inputs/outputs record.
        return self.kind in ("handshake_mm_write", "handshake_mm_read")


class MemoryMap:
    """Place devices inside an AddressMap's MMIO window."""

    def __init__(self, layout=AddressMap()):
        self.layout = layout
        # Entries stay in declaration order for generated ports and header macros.
        self._devices = {}
        # The hardware function from the first build(); add() raises after it.
        self._built = None
        # Firmware translation units contributed by devices.
        self._c_sources = []
        # Device include directories shared by all firmware translation units.
        self._c_includes = []

    def add_c_sources(self, sources, includes=()):
        """Register device C sources and their include directories before build()."""
        if self._built is not None:
            raise ValueError("cannot add C sources to a built memory map")
        source_paths = [Path(os.path.abspath(source)) for source in sources]
        include_paths = [Path(os.path.abspath(include)) for include in includes]
        for path in source_paths:
            if not path.is_file():
                raise FileNotFoundError(f"device C source does not exist: {path}")
        self._c_sources = list(dict.fromkeys(self._c_sources + source_paths))
        self._c_includes = list(dict.fromkeys(self._c_includes + include_paths))

    @property
    def c_sources(self):
        """Absolute paths of the devices' firmware sources, in registration order."""
        return tuple(self._c_sources)

    @property
    def c_includes(self):
        """Absolute include directories for the devices' firmware sources."""
        return tuple(self._c_includes)

    def add(
        self,
        name,
        device=None,
        base=None,
        size=None,
        ctrl_regs_t=None,
        status_regs_t=None,
        handshake_mm_write=None,
        handshake_mm_read=None,
        reset=None,
    ):
        """Add one device: a custom @hw_func, register banks or a stream handshake.

        Pass exactly one of `device`, `ctrl_regs_t`, `status_regs_t`,
        `handshake_mm_write` and `handshake_mm_read`, or `ctrl_regs_t` with
        `status_regs_t` for a device with both banks in one window. `base`
        places the window; otherwise it takes the next free aligned space.
        `reset` is the control registers' reset value, zero by default.
        """
        if self._built is not None:
            raise ValueError(f"cannot add {name!r} to a built memory map")
        folded = name.lower() if isinstance(name, str) else ""
        if (
            not folded
            or not _is_c_identifier(name)
            or folded in ("rsp", "halt", "mem_map_inputs", "mem_map_outputs")
        ):
            raise ValueError(f"invalid memory map device name {name!r}")
        if folded in (n.lower() for n in self._devices):
            raise ValueError(f"duplicate memory map device name {name!r}")
        kinds = {
            "device": device,
            "ctrl_regs_t": ctrl_regs_t,
            "status_regs_t": status_regs_t,
            "handshake_mm_write": handshake_mm_write,
            "handshake_mm_read": handshake_mm_read,
        }
        chosen = [kind for kind, value in kinds.items() if value is not None]
        if chosen == ["ctrl_regs_t", "status_regs_t"]:
            chosen = ["ctrl_and_status_regs_t"]
        if len(chosen) != 1:
            raise ValueError(
                f"{name}: choose one device or register kind, "
                "or ctrl_regs_t with status_regs_t"
            )
        kind = chosen[0]
        if reset is not None and (
            ctrl_regs_t is None or not isinstance(reset, ctrl_regs_t)
        ):
            raise ValueError(f"{name}: reset must be a value of ctrl_regs_t")
        for bank in (ctrl_regs_t, status_regs_t):
            if bank is not None and getattr(bank, "_fields", None) is None:
                raise ValueError(f"{name}: register bank needs a Pypeline struct")

        regs_t = ctrl_regs_t if ctrl_regs_t is not None else status_regs_t
        if kind == "ctrl_and_status_regs_t":
            regs_t = _ctrl_and_status_regs(name, ctrl_regs_t, status_regs_t)
        data_t = (
            handshake_mm_write if handshake_mm_write is not None else handshake_mm_read
        )
        if data_t is not None:
            _check_field_name(name)
            regs_t = _handshake_regs(name, data_t)
        alignment = 4
        if device is not None:
            base = getattr(device, "base", None) if base is None else base
            size = getattr(device, "size", None) if size is None else size
        else:
            alignment = max(alignment, check_c_layout(regs_t))
            if size is not None and size != byte_length(regs_t):
                raise ValueError(
                    f"{name}: size must equal the size of the mapped struct"
                )
            size = byte_length(regs_t)
            if size % 4:
                raise ValueError(
                    f"{name}: mapped struct needs trailing padding to a whole word"
                )
        if not isinstance(size, int) or size <= 0 or size % 4:
            raise ValueError(f"{name}: size must be a positive number of whole words")
        if base is None:
            base = self._next_base(size, alignment)
        if not isinstance(base, int):
            raise ValueError(f"{name}: base must be an integer byte address")

        if ctrl_regs_t is not None and reset is None:
            reset = sim_zero(ctrl_regs_t)
        if kind == "ctrl_regs_t":
            device = _make_control_device(ctrl_regs_t, reset, base)
        if kind == "status_regs_t":
            device = _make_status_device(status_regs_t, base)
        if kind == "ctrl_and_status_regs_t":
            device = _make_ctrl_and_status_device(
                regs_t, ctrl_regs_t, status_regs_t, reset, base
            )
        if data_t is not None:
            device = _make_handshake_device(
                name, data_t, regs_t, base, handshake_mm_write is not None
            )
        inputs_t, outputs_t, has_halt = _device_ports(name, device)
        if inputs_t is not None or outputs_t is not None:
            _check_field_name(name)
        self._devices[name] = _Device(
            base=base,
            size=size,
            alignment=alignment,
            hardware=device,
            regs_t=regs_t,
            inputs_t=inputs_t,
            outputs_t=outputs_t,
            has_halt=has_halt,
            kind=kind,
        )

    def _next_base(self, size, alignment):
        base = self.layout.mmio_base
        for entry in sorted(self._devices.values(), key=lambda dev: dev.base):
            base = (base + alignment - 1) // alignment * alignment
            if base + size <= entry.base:
                return base
            base = max(base, entry.base + entry.size)
        return (base + alignment - 1) // alignment * alignment

    def build(self):
        """Check the windows and return the map's hardware function.

        Call it once every device is added. Later calls return the same
        function, and add() and add_c_sources() raise after the first.
        """
        if self._built is None:
            previous = None
            end = self.layout.mmio_base
            for name, entry in sorted(
                self._devices.items(), key=lambda pair: pair[1].base
            ):
                if entry.base % entry.alignment:
                    raise ValueError(
                        f"{name}: base must be {entry.alignment}-byte aligned"
                    )
                if (
                    entry.base < self.layout.mmio_base
                    or entry.base + entry.size - 1 > self.layout.mmio_last
                ):
                    raise ValueError(f"{name}: window is outside MMIO")
                if entry.base < end:
                    raise ValueError(f"{name}: window overlaps {previous}")
                previous = name
                end = entry.base + entry.size
            self._built = make_mem_map(tuple(self._devices.items()))
        return self._built

    def c_header(self):
        """Return the firmware's C declarations, addresses and handshake helpers."""
        self.build()
        layout = self.layout
        structs = [
            dev.regs_t for dev in self._devices.values() if dev.regs_t is not None
        ]
        lines = [
            "/* Generated by MemoryMap.c_header() from the design's memory map. */",
            "#ifndef PYPELINE_MEM_MAP_H",
            "#define PYPELINE_MEM_MAP_H",
            c_typedefs(structs),
            f"#define IMEM_BASE_ADDR {layout.imem_base:#x}u",
            f"#define IMEM_SIZE {layout.imem_size:#x}u",
            f"#define DMEM_BASE_ADDR {layout.dmem_base:#x}u",
            f"#define DMEM_SIZE {layout.dmem_size:#x}u",
            f"#define MEM_MAP_BASE_ADDR {layout.mmio_base:#x}u",
        ]
        for name, dev in self._devices.items():
            macro = "MM_" + name.upper()
            c_type = "uint32_t" if dev.regs_t is None else dev.regs_t.__name__
            lines += [
                "",
                f"/* {name}: {_KIND_DESCRIPTIONS[dev.kind]} */",
                f"#define {macro}_ADDR {dev.base:#x}u",
                f"#define {macro}_END_ADDR {dev.base + dev.size:#x}ull",
                f"static volatile {c_type}* const mm_{name} = "
                f"(volatile {c_type}*)(uintptr_t){macro}_ADDR;",
            ]
        lines += ["", _HANDSHAKE_HELPERS, "#endif", ""]
        return "\n".join(lines)


def _check_field_name(name):
    # NamedTuple hardware fields must also be legal public Python attributes.
    if name.startswith("_") or keyword.iskeyword(name):
        raise ValueError(f"invalid Pypeline device field name {name!r}")


def _device_ports(name, device):
    if not is_hw_func(device):
        raise ValueError(f"{name}: expected a @hw_func device")
    args = tuple(inspect.signature(device).parameters)
    arg_types = hw_arg_types(device)
    if (
        args not in (("req",), ("req", "inputs"))
        or arg_types[0] is not mem_map_req_t
    ):
        raise ValueError(f"{name}: device must take req and optional inputs")
    out = getattr(device.return_t, "__annotations__", {})
    if (
        out.get("rsp") is not mem_map_rsp_t
        or out.get("halt", uint1_t) is not uint1_t
        or set(out) - {"rsp", "halt", "outputs"}
    ):
        raise ValueError(
            f"{name}: device must return rsp and optional halt and outputs"
        )
    return (
        arg_types[1] if len(arg_types) == 2 else None,
        out.get("outputs"),
        "halt" in out,
    )


def _make_register_access(regs_t, base):
    words = byte_length(regs_t) // 4
    last = base + words * 4 - 1
    to_bytes = make_type_to_bytes(regs_t)
    from_bytes = make_type_from_bytes(regs_t)

    @hw_func
    def read_regs(req: mem_map_req_t, regs: regs_t) -> mem_map_rsp_t:
        rv: mem_map_rsp_t
        offset_read = array_to_uint_le(req.rd_byte_ens)
        offset_write = array_to_uint_le(req.wr_byte_ens)
        if (offset_read | offset_write) != 0:
            rv.addr_is_mapped = address_in_range(addr=req.addr, base=base, last=last)
        if offset_read != 0:
            packed = to_bytes(regs)
            data: uint8_t[4]
            for word in range(words):
                if req.addr == base + word * 4:
                    for lane in range(4):
                        data[lane] = packed[word * 4 + lane]
            rv.rd_data = array_to_uint_le(data)
        return rv

    @hw_func
    def write_regs(req: mem_map_req_t, regs: regs_t) -> regs_t:
        rv = regs
        if array_to_uint_le(req.wr_byte_ens) != 0:
            packed = to_bytes(regs)
            data = uint_to_array_le(req.wr_data, 8)
            for word in range(words):
                if req.addr == base + word * 4:
                    for lane in range(4):
                        if req.wr_byte_ens[lane]:
                            packed[word * 4 + lane] = data[lane]
            rv = from_bytes(packed)
        return rv

    return read_regs, write_regs


def _make_control_device(regs_t, reset, base):
    read_regs, write_regs = _make_register_access(regs_t, base)
    out_t = struct(
        NamedTuple(
            "ctrl_regs_out_t",
            [
                ("rsp", mem_map_rsp_t),
                ("outputs", regs_t),
            ],
        )
    )

    @hw_func
    def ctrl_regs(req: mem_map_req_t) -> out_t:
        regs: Reg[regs_t] = reset
        rv: out_t
        rv.rsp = read_regs(req=req, regs=regs)
        rv.outputs = regs
        regs = write_regs(req=req, regs=regs)
        return rv

    return ctrl_regs


def _make_status_device(regs_t, base):
    read_regs, _ = _make_register_access(regs_t, base)
    out_t = struct(NamedTuple("status_regs_out_t", [("rsp", mem_map_rsp_t)]))

    @hw_func
    def status_regs(req: mem_map_req_t, inputs: regs_t) -> out_t:
        rv: out_t
        rv.rsp = read_regs(req=req, regs=inputs)
        return rv

    return status_regs


def _ctrl_and_status_regs(name, ctrl_regs_t, status_regs_t):
    # One window: the control bank, then the status bank at its C offset.
    fields = [("ctrl", ctrl_regs_t), ("status", status_regs_t)]
    return struct(NamedTuple(name + "_regs_t", fields))


def _make_ctrl_and_status_device(regs_t, ctrl_regs_t, status_regs_t, reset, base):
    read_regs, write_regs = _make_register_access(regs_t, base)
    out_t = struct(
        NamedTuple(
            "ctrl_and_status_regs_out_t",
            [
                ("rsp", mem_map_rsp_t),
                ("outputs", ctrl_regs_t),
            ],
        )
    )

    @hw_func
    def ctrl_and_status_regs(req: mem_map_req_t, inputs: status_regs_t) -> out_t:
        ctrl: Reg[ctrl_regs_t] = reset
        regs = regs_t(ctrl=ctrl, status=inputs)
        rv: out_t
        rv.rsp = read_regs(req=req, regs=regs)
        rv.outputs = ctrl
        # Stores to the status bank are accepted and ignored.
        written = write_regs(req=req, regs=regs)
        ctrl = written.ctrl
        return rv

    return ctrl_and_status_regs


def _handshake_regs(name, data_t):
    alignment = max(4, check_c_layout(data_t))
    size = byte_length(data_t)
    padding = (-size - 4) % alignment
    before_valid = -size % 4
    after_valid = padding - before_valid
    fields = [(name, data_t)]
    if before_valid:
        fields.append((name + "_padding_before_valid", uint8_t[before_valid]))
    fields.append((name + "_valid", uint32_t))
    if after_valid:
        fields.append((name + "_padding_after_valid", uint8_t[after_valid]))
    return struct(NamedTuple(name + "_handshake_t", fields))


def _make_handshake_device(name, data_t, regs_t, base, cpu_writes):
    read_regs, write_regs = _make_register_access(regs_t, base)
    stream_if = make_stream_interface(data_t)
    input_half, output_half = stream_if.fwd_t, stream_if.fb_t
    if cpu_writes:
        input_half, output_half = stream_if.fb_t, stream_if.fwd_t
    # Paired interface halves must share a port name when they appear as
    # direct hardware arguments and results. The device's inputs/outputs
    # names are fixed, so carry each half inside an ordinary struct here.
    # The generated map unwraps these records at the device call.
    inputs_t = struct(NamedTuple("handshake_inputs_t", [("stream_if", input_half)]))
    outputs_t = struct(NamedTuple("handshake_outputs_t", [("stream_if", output_half)]))
    out_t = struct(
        NamedTuple(
            "handshake_out_t",
            [
                ("rsp", mem_map_rsp_t),
                ("outputs", outputs_t),
            ],
        )
    )
    prefix = "handshake_mm_write" if cpu_writes else "handshake_mm_read"
    digest = _name_digest(_name_identity((name, regs_t, base)))
    func_name = f"{prefix}_{name}_{digest}"
    valid = name + "_valid"
    lines = [
        "@hw_func",
        f"def {func_name}(req: mem_map_req_t, inputs: inputs_t) -> out_t:",
        "    regs: Reg[regs_t]",
        "    rv: out_t",
        "    rv.rsp = read_regs(req=req, regs=regs)",
    ]
    if cpu_writes:
        lines += [
            "    # The registers drive the stream, and a transfer clears the flag.",
            f"    rv.outputs.stream_if.stream.data = regs.{name}",
            f"    rv.outputs.stream_if.stream.valid = regs.{valid} != 0",
            f"    if (regs.{valid} != 0) & inputs.stream_if.ready:",
            f"        regs.{valid} = 0",
        ]
    else:
        lines += [
            "    # Ready while the flag is clear; a transfer captures data and sets it.",
            f"    rv.outputs.stream_if.ready = regs.{valid} == 0",
            f"    if (regs.{valid} == 0) & inputs.stream_if.stream.valid:",
            f"        regs.{name} = inputs.stream_if.stream.data",
            f"        regs.{valid} = 1",
        ]
    # The pending hardware update is the base for the byte merge. In the
    # case of simultaneous CPU and device writes the CPU's addressed lanes win.
    lines += [
        "    # The CPU's store applies last, so its addressed byte lanes win.",
        "    regs = write_regs(req=req, regs=regs)",
        "    return rv",
    ]
    ns = dict(
        globals(),
        regs_t=regs_t,
        inputs_t=inputs_t,
        out_t=out_t,
        read_regs=read_regs,
        write_regs=write_regs,
    )
    for t in (regs_t, inputs_t, out_t):
        ns.update(_collect_struct_types(t))
    return _exec_generated_func(func_name, "\n".join(lines) + "\n", ns)


def make_mem_map(devices):
    """Generate the map's hardware function from (name, _Device) pairs.

    The function decodes each device's window, passes the request to the
    device it hits and an idle request to the rest, takes the response from
    the hit device and ORs the halt requests. Handshake devices exchange a
    bare stream half with the design: the map unwraps it from their records.
    """

    def port_type(t, dev):
        return t.__annotations__["stream_if"] if dev.stream_device else t

    input_fields = [
        (name, port_type(dev.inputs_t, dev))
        for name, dev in devices
        if dev.inputs_t is not None
    ]
    output_fields = [
        (name, port_type(dev.outputs_t, dev))
        for name, dev in devices
        if dev.outputs_t is not None
    ]
    inputs_t = (
        struct(NamedTuple("mem_map_inputs_t", input_fields))
        if input_fields
        else None
    )
    outputs_t = (
        struct(NamedTuple("mem_map_outputs_t", output_fields))
        if output_fields
        else None
    )
    fields = [("rsp", mem_map_rsp_t), ("halt", uint1_t)]
    if outputs_t is not None:
        fields.append(("mem_map_outputs", outputs_t))
    out_t = struct(NamedTuple("mem_map_out_t", fields))
    ns = dict(globals(), inputs_t=inputs_t, out_t=out_t)
    for t in (inputs_t, out_t):
        if t is not None:
            ns.update(_collect_struct_types(t))

    def bind(alias, value, name):
        # A name made from a device name must not hide one the code reads.
        if alias in ns:
            raise ValueError(f"{name}: generated name {alias!r} is already in use")
        ns[alias] = value

    func_name = f"mem_map_{_name_digest(_name_identity(devices))}"
    args = "req: mem_map_req_t"
    if inputs_t is not None:
        args += ", mem_map_inputs: inputs_t"
    lines = ["@hw_func", f"def {func_name}({args}) -> out_t:", "    rv: out_t"]
    if devices:
        lines += [
            "    reading = array_to_uint_le(req.rd_byte_ens) != 0",
            "    active = reading | (array_to_uint_le(req.wr_byte_ens) != 0)",
            "    # Devices outside the accessed window see no byte enables.",
            "    zero_ens: uint1_t[4]",
            "    idle = mem_map_req_t(addr=req.addr, wr_data=req.wr_data, "
            "wr_byte_ens=zero_ens, rd_byte_ens=zero_ens)",
        ]
    # Each device's names end in _device, _inputs_t, _hit, _req or _result,
    # so two devices' names never match each other or the fixed locals.
    for name, dev in devices:
        callee = f"{name}_device"
        bind(callee, dev.hardware, name)
        hit, request, result = f"{name}_hit", f"{name}_req", f"{name}_result"
        inputs = ""
        if dev.inputs_t is not None:
            argument = f"mem_map_inputs.{name}"
            if dev.stream_device:
                wrapper = f"{name}_inputs_t"
                bind(wrapper, dev.inputs_t, name)
                argument = f"{wrapper}(stream_if={argument})"
            inputs = f", inputs={argument}"
        lines += [
            f"    {hit}: uint1_t = 0",
            "    if active:",
            f"        {hit} = address_in_range(addr=req.addr, "
            f"base={dev.base:#x}, last={dev.base + dev.size - 1:#x})",
            f"    {request} = idle",
            f"    if {hit}:",
            f"        {request} = req",
            f"    {result} = {callee}(req={request}{inputs})",
            f"    if {hit}:",
            f"        rv.rsp.addr_is_mapped = {result}.rsp.addr_is_mapped",
            "        if reading:",
            f"            rv.rsp.rd_data = {result}.rsp.rd_data",
        ]
        if dev.has_halt:
            lines.append(f"    rv.halt = rv.halt | {result}.halt")
        if dev.outputs_t is not None:
            suffix = ".stream_if" if dev.stream_device else ""
            lines.append(f"    rv.mem_map_outputs.{name} = {result}.outputs{suffix}")
    lines.append("    return rv")
    mem_map = _exec_generated_func(func_name, "\n".join(lines) + "\n", ns)
    mem_map.inputs_t = inputs_t
    mem_map.outputs_t = outputs_t
    mem_map.devices = MappingProxyType(dict(devices))
    return mem_map
