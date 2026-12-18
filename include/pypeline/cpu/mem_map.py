"""A CPU's address map, its device bus and the memory map of devices on that bus.

In file order: AddressMap places the instruction memory, data memory and MMIO
windows. mem_map_req_t and mem_map_rsp_t are the device bus a core drives. MemoryMap
places register and handshake devices in MMIO, builds the address decoder that routes
the bus to them, and generates the firmware's C header. make_mem_map_stream gives the
built map the stream ports of the multi-cycle cores.

See include/pypeline/riscv/pypeline_riscv_guide.md#memory-map.
"""

from dataclasses import dataclass
import inspect
import keyword
import os
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple

from pypeline import *
from pypeline_host import c_typedefs, check_c_layout, is_c_identifier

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
        if self.tohost % 4 or not self.mmio_base <= self.tohost <= self.mmio_last - 7:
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


# The device bus. A core sends one mem_map_req_t per cycle to its memory map and
# reads back one mem_map_rsp_t, in the same cycle for the single-cycle core. The
# legacy PipelineC cores call these types riscv_mem_map_mod_in_t and
# riscv_mem_map_mod_out_t.


@struct
class mem_map_req_t(NamedTuple):
    """A device request. Every byte enable is 0 on an idle cycle."""

    addr: uint32_t  # the accessed word's byte address, bits 1:0 zero
    wr_data: uint32_t  # store data, shifted to its little-endian byte lanes
    wr_byte_ens: uint1_t[4]  # the byte lanes a store writes
    rd_byte_ens: uint1_t[4]  # the byte lanes a load reads


@struct
class mem_map_rsp_t(NamedTuple):
    """A device response, both fields 0 when the device ignores the request."""

    addr_is_mapped: uint1_t  # the device claims the access
    rd_data: uint32_t  # the whole word for a load, read in the same cycle


@hw_func
def address_in_range(addr: uint32_t, base: uint32_t, last: uint32_t) -> uint1_t:
    """1 when base <= addr <= last. An inclusive last reaches 0xffffffff."""
    return (addr >= base) & (addr <= last)


@hw_func
def region_offset(addr: uint32_t, base: uint32_t) -> uint32_t:
    """The byte offset of addr from a region's base."""
    return addr - base


# Polling helpers share the legacy argument order: destination, then source. The
# macros assign the typed payload, while the size-based helpers copy bytes.
# mm_handshake_try_write is the one macro without a legacy counterpart.
HANDSHAKE_HELPERS = r"""
/* A handshake register is a data field <name> and a flag <name>_valid,
 * which reads as 0 or 1. Padding in the record reads as 0.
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
KIND_DESCRIPTIONS = {
    "device": "custom device",
    "ctrl_regs_t": "control registers, written by the CPU",
    "status_regs_t": "status registers, driven by the design",
    "ctrl_and_status_regs_t": "control registers (ctrl), then status registers (status)",
    "handshake_mm_write": "handshake register, CPU to design",
    "handshake_mm_read": "handshake register, design to CPU",
}


class MappedDevice(NamedTuple):
    base: int  # first byte address
    size: int  # window size in bytes
    alignment: int  # required base alignment in bytes
    hardware: object  # the device's @hw_func
    regs_t: object  # the mapped register struct, or None for a custom device
    inputs_t: object  # the device's inputs argument type, or None
    outputs_t: object  # the device's outputs result type, or None
    has_halt: bool  # the device returns a halt request
    kind: str  # a key of KIND_DESCRIPTIONS

    @property
    def stream_device(self):
        # Handshake devices carry one stream half in an inputs/outputs record.
        return self.kind in ("handshake_mm_write", "handshake_mm_read")

    @property
    def decodes_own_address(self):
        # An opted-in device ignores requests outside its own window.
        return getattr(self.hardware, "decodes_own_address", False)


def design_port_name(name, dev):
    """The field of the map's inputs and outputs structs for device `name`.

    A handshake device's field holds one half of its stream port, so it is
    named like a port, `<name>_if`; any other device's field is `name`.
    """
    return name + "_if" if dev.stream_device else name


class MemoryMap:
    """Place devices inside an AddressMap's MMIO window."""

    def __init__(self, layout=AddressMap()):
        self.layout = layout
        # Entries stay in declaration order for generated ports and header macros.
        self._devices = {}
        # The hardware function cached by the first successful build().
        self._built = None
        # Window validation freezes the map for hardware and firmware consumers.
        self._frozen = False
        # Firmware translation units contributed by devices.
        self._c_sources = []
        # Device include directories shared by all firmware translation units.
        self._c_includes = []
        # Named device constants exported to firmware.
        self._constants = {}

    def add_constant(self, name, value):
        """Register a named integer for firmware before the map is frozen."""
        if self._frozen:
            raise ValueError(f"cannot add constant {name!r} to a built memory map")
        if not isinstance(name, str) or not is_c_identifier(name):
            raise ValueError(f"invalid memory map constant name {name!r}")
        if name in self._constants:
            raise ValueError(f"duplicate memory map constant {name!r}")
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError(f"memory map constant {name!r} must be an integer")
        self._constants[name] = int(value)

    def add_c_sources(self, sources, includes=()):
        """Register device C sources and their include directories before build()."""
        if self._frozen:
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
        if self._frozen:
            raise ValueError(f"cannot add {name!r} to a built memory map")
        if (
            not isinstance(name, str)
            or not is_c_identifier(name)
            or name in ("rsp", "halt", "mem_map_inputs", "mem_map_outputs")
        ):
            raise ValueError(f"invalid memory map device name {name!r}")
        if name in self._devices:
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
            regs_t = make_ctrl_and_status_regs_t(name, ctrl_regs_t, status_regs_t)
        data_t = (
            handshake_mm_write if handshake_mm_write is not None else handshake_mm_read
        )
        if data_t is not None:
            check_field_name(name)
            regs_t = make_handshake_regs_t(name, data_t)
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
            device = make_control_device(ctrl_regs_t, reset, base)
        if kind == "status_regs_t":
            device = make_status_device(status_regs_t, base)
        if kind == "ctrl_and_status_regs_t":
            device = make_ctrl_and_status_device(
                regs_t, ctrl_regs_t, status_regs_t, reset, base
            )
        if data_t is not None:
            device = make_handshake_device(
                name, data_t, regs_t, base, handshake_mm_write is not None
            )
        inputs_t, outputs_t, has_halt = device_ports(name, device)
        if inputs_t is not None or outputs_t is not None:
            check_field_name(name)
        entry = MappedDevice(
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
        # A handshake device's field is <name>_if, which another device can be
        # named.
        port = design_port_name(name, entry)
        for other, dev in self._devices.items():
            if design_port_name(other, dev) == port:
                raise ValueError(
                    f"{name}: its field {port!r} of the map's inputs and outputs "
                    f"has the name of device {other!r}'s field"
                )
        self._devices[name] = entry

    def _next_base(self, size, alignment):
        base = self.layout.mmio_base
        for entry in sorted(self._devices.values(), key=lambda dev: dev.base):
            base = (base + alignment - 1) // alignment * alignment
            if base + size <= entry.base:
                return base
            base = max(base, entry.base + entry.size)
        return (base + alignment - 1) // alignment * alignment

    def _validate_windows(self):
        if self._frozen:
            return
        previous = None
        end = self.layout.mmio_base
        for name, entry in sorted(self._devices.items(), key=lambda pair: pair[1].base):
            if entry.base % entry.alignment:
                raise ValueError(f"{name}: base must be {entry.alignment}-byte aligned")
            if (
                entry.base < self.layout.mmio_base
                or entry.base + entry.size - 1 > self.layout.mmio_last
            ):
                raise ValueError(f"{name}: window is outside MMIO")
            if entry.base < end:
                raise ValueError(f"{name}: window overlaps {previous}")
            previous = name
            end = entry.base + entry.size

    def build(self):
        """Check the windows and build hardware with design inputs and outputs.

        Call it once every device is added. Later calls return the same
        function. A successful build() or c_header() freezes the map.
        """
        if self._built is None:
            self._validate_windows()
            self._built = make_mem_map(tuple(self._devices.items()))
            self._frozen = True
        return self._built

    def c_header(self):
        """Validate and freeze the map, then return its C declarations and helpers."""
        self._validate_windows()
        self._frozen = True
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
        if self._constants:
            lines.append("")
            lines.extend(
                f"#define {name} {value}" for name, value in self._constants.items()
            )
        for name, dev in self._devices.items():
            macro = "MM_" + name.upper()
            c_type = "uint32_t" if dev.regs_t is None else dev.regs_t.__name__
            lines += [
                "",
                f"/* {name}: {KIND_DESCRIPTIONS[dev.kind]} */",
                f"#define {macro}_ADDR {dev.base:#x}u",
                f"#define {macro}_END_ADDR {dev.base + dev.size:#x}ull",
                f"static volatile {c_type}* const mm_{name} = "
                f"(volatile {c_type}*)(uintptr_t){macro}_ADDR;",
            ]
        lines += ["", HANDSHAKE_HELPERS, "#endif", ""]
        return "\n".join(lines)


def check_field_name(name):
    """Reject a device name that can't be a field of the map's port structs."""
    # NamedTuple hardware fields must also be legal public Python attributes.
    if name.startswith("_") or keyword.iskeyword(name):
        raise ValueError(f"invalid Pypeline device field name {name!r}")


def device_ports(name, device):
    """Check a device's signature; return its inputs and outputs types and halt flag."""
    if not is_hw_func(device):
        raise ValueError(f"{name}: expected a @hw_func device")
    args = tuple(inspect.signature(device).parameters)
    arg_types = hw_arg_types(device)
    if args not in (("req",), ("req", "inputs")) or arg_types[0] is not mem_map_req_t:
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


def make_register_access(regs_t, base):
    """Build the CPU's word reads and byte-lane writes of a register struct."""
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
            rv.addr_is_mapped = address_in_range(req.addr, base, last)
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


def make_control_device(regs_t, reset, base):
    """Control registers: the CPU writes them, and the design reads them."""
    read_regs, write_regs = make_register_access(regs_t, base)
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
        rv.rsp = read_regs(req, regs)
        rv.outputs = regs
        regs = write_regs(req, regs)
        return rv

    return ctrl_regs


def make_status_device(regs_t, base):
    """Status registers: the design drives them, and the CPU reads them."""
    read_regs, _ = make_register_access(regs_t, base)
    out_t = struct(NamedTuple("status_regs_out_t", [("rsp", mem_map_rsp_t)]))

    @hw_func
    def status_regs(req: mem_map_req_t, inputs: regs_t) -> out_t:
        rv: out_t
        rv.rsp = read_regs(req, inputs)
        return rv

    return status_regs


def make_ctrl_and_status_regs_t(name, ctrl_regs_t, status_regs_t):
    """The record of a device with both banks: ctrl, then status."""
    # One window: the control bank, then the status bank at its C offset.
    fields = [("ctrl", ctrl_regs_t), ("status", status_regs_t)]
    return struct(NamedTuple(name + "_regs_t", fields))


def make_ctrl_and_status_device(regs_t, ctrl_regs_t, status_regs_t, reset, base):
    """Control and status registers in one window."""
    read_regs, write_regs = make_register_access(regs_t, base)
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
        regs = regs_t(ctrl, status=inputs)
        rv: out_t
        rv.rsp = read_regs(req, regs)
        rv.outputs = ctrl
        # Stores to the status bank are accepted and ignored.
        written = write_regs(req, regs)
        ctrl = written.ctrl
        return rv

    return ctrl_and_status_regs


def make_handshake_regs_t(name, data_t):
    """The C record of a handshake register: the data, then a word-aligned flag."""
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


def make_handshake_device(name, data_t, regs_t, base, cpu_writes):
    """A handshake register between the CPU and one side of a stream."""
    read_regs, write_regs = make_register_access(regs_t, base)
    stream_if = make_stream_interface(data_t)
    input_half, output_half = stream_if.fwd_t, stream_if.fb_t
    if cpu_writes:
        input_half, output_half = stream_if.fb_t, stream_if.fwd_t
    # Paired interface halves must share a port name when they appear as
    # direct hardware arguments and results. The device's inputs/outputs
    # names are fixed, so carry each half inside an ordinary struct here.
    # The map wraps and unwraps the halves at the device's instance.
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
    valid = name + "_valid"

    # Only the data and one flag bit are registers. The CPU sees them through the
    # C layout: padding reads as 0 and keeps no store, and the flag word reads as
    # 0 or 1. A store sets the flag when the word it leaves is nonzero.
    @hw_func
    def handshake_view(data: data_t, flag: uint1_t) -> regs_t:
        view: regs_t
        view[name] = data
        view[valid] = flag
        return view

    if cpu_writes:

        @hw_func
        def handshake_mm_write(req: mem_map_req_t, inputs: inputs_t) -> out_t:
            data: Reg[data_t]
            flag: Reg[uint1_t]
            regs: regs_t = handshake_view(data, flag)
            rv: out_t
            rv.rsp = read_regs(req, regs)
            # The registers drive the stream, and a transfer clears the flag.
            rv.outputs.stream_if.stream.data = data
            rv.outputs.stream_if.stream.valid = flag
            if flag & inputs.stream_if.ready:
                regs[valid] = 0
            # The CPU's store applies last, so its addressed byte lanes win.
            written = write_regs(req, regs)
            data = written[name]
            flag = written[valid] != 0
            return rv

        return handshake_mm_write

    @hw_func
    def handshake_mm_read(req: mem_map_req_t, inputs: inputs_t) -> out_t:
        data: Reg[data_t]
        flag: Reg[uint1_t]
        regs: regs_t = handshake_view(data, flag)
        rv: out_t
        rv.rsp = read_regs(req, regs)
        # Ready while the flag is clear; a transfer captures data and sets it.
        rv.outputs.stream_if.ready = flag == 0
        if (flag == 0) & inputs.stream_if.stream.valid:
            regs[name] = inputs.stream_if.stream.data
            regs[valid] = 1
        # The CPU's store applies last, so its addressed byte lanes win.
        written = write_regs(req, regs)
        data = written[name]
        flag = written[valid] != 0
        return rv

    return handshake_mm_read


def make_mem_map(devices):
    """Build the map's hardware function from (name, MappedDevice) pairs.

    The function decodes each device's window, passes the request to the
    device it hits and an idle request to the rest, takes the response from
    the hit device and ORs the halt requests. A device that declares its own
    address decoding receives the request directly. Handshake devices exchange
    a bare stream half with the design, in a field named like a port
    (design_port_name): the map unwraps it from their records.
    """

    def port_type(t, dev):
        return t.__annotations__["stream_if"] if dev.stream_device else t

    # Each device's field of the inputs and outputs structs.
    port_fields = {name: design_port_name(name, dev) for name, dev in devices}
    input_fields = [
        (port_fields[name], port_type(dev.inputs_t, dev))
        for name, dev in devices
        if dev.inputs_t is not None
    ]
    output_fields = [
        (port_fields[name], port_type(dev.outputs_t, dev))
        for name, dev in devices
        if dev.outputs_t is not None
    ]
    if not input_fields:
        raise ValueError(
            "memory map needs design inputs, such as a cycle-counter status register"
        )
    if not output_fields:
        raise ValueError(
            "memory map needs design outputs, such as LED control registers"
        )
    inputs_t = struct(NamedTuple("mem_map_inputs_t", input_fields))
    outputs_t = struct(NamedTuple("mem_map_outputs_t", output_fields))
    out_t = struct(
        NamedTuple(
            "mem_map_out_t",
            [("rsp", mem_map_rsp_t), ("halt", uint1_t), ("mem_map_outputs", outputs_t)],
        )
    )
    # Keep bus-only C identifiers usable as device names even if they are
    # Python keywords or would alias after VHDL sanitization.
    result_fields = {
        name: f"device_{ordinal}_{name}" for ordinal, (name, _) in enumerate(devices)
    }
    results_t = struct(
        NamedTuple(
            "mem_map_results_t",
            [(result_fields[name], dev.hardware.return_t) for name, dev in devices],
        )
    )

    @hw_func
    def mem_map(req: mem_map_req_t, mem_map_inputs: inputs_t) -> out_t:
        rv: out_t
        reading = array_to_uint_le(req.rd_byte_ens) != 0
        active = reading | (array_to_uint_le(req.wr_byte_ens) != 0)
        # Devices outside the accessed window see no byte enables.
        zero_ens: uint1_t[4]
        idle = mem_map_req_t(
            req.addr, req.wr_data, wr_byte_ens=zero_ens, rd_byte_ens=zero_ens
        )
        results: results_t
        for name, dev in devices:
            result_field = result_fields[name]
            port = port_fields[name]
            hit: uint1_t = 0
            if active:
                hit = address_in_range(req.addr, dev.base, last=dev.base + dev.size - 1)
            request = idle
            if dev.decodes_own_address:
                request = req
            elif hit:
                request = req

            if dev.inputs_t is None:
                results[result_field] = dev.hardware(request)
            elif dev.stream_device:
                results[result_field] = dev.hardware(
                    request, dev.inputs_t(mem_map_inputs[port])
                )
            else:
                results[result_field] = dev.hardware(request, mem_map_inputs[port])

            if hit:
                rv.rsp.addr_is_mapped = results[result_field].rsp.addr_is_mapped
                if reading:
                    rv.rsp.rd_data = results[result_field].rsp.rd_data
            if dev.has_halt:
                rv.halt = rv.halt | results[result_field].halt
            if dev.outputs_t is not None:
                if dev.stream_device:
                    rv.mem_map_outputs[port] = results[result_field].outputs.stream_if
                else:
                    rv.mem_map_outputs[port] = results[result_field].outputs
        return rv

    mem_map.inputs_t = inputs_t
    mem_map.outputs_t = outputs_t
    mem_map.devices = MappingProxyType(dict(devices))
    return mem_map


# Stream ports for the multi-cycle cores, which wait for the map's response.


@struct
class mem_map_stream_resp_t(NamedTuple):
    rsp: mem_map_rsp_t  # the map's claim and read data
    halt: uint1_t  # the access asked the core to halt


# The request carries the address, store data and byte enables.
mem_map_req_if_t = make_stream_interface(mem_map_req_t)
# The response carries the claim, read data and halt together.
mem_map_resp_if_t = make_stream_interface(mem_map_stream_resp_t)
# Cycles from an accepted request to its response for each stream adapter mode.
MEM_MAP_RESPONSE_CYCLES = 1
REGISTERED_MEM_MAP_RESPONSE_CYCLES = 2


def make_mem_map_stream(mem_map, register_request=False, custom_input_modes=None):
    """Wrap a built map in stream ports, holding each response until taken.

    The default responds one cycle after acceptance. With register_request=True,
    it captures the request and its status inputs on the request handshake and
    responds two cycles after acceptance. Independently handshaken devices keep
    their live stream inputs; custom devices with inputs must declare a mode in
    custom_input_modes: "sample" uses the handshake-cycle input when processing
    the request, and requires the device not to use that input for an independent
    event in that cycle. "live" keeps it live and requires request responses not
    to depend on it. Other cycles always use live inputs.

    The adapter accepts at most one access every two cycles by default, or every
    three with a registered request. An unclaimed access responds with
    addr_is_mapped 0 and writes nothing. A halt outside an accepted request raises a
    simulation assertion and reaches no core. The caller's reset_registers="all"
    resets the adapter's registers. See my_mem_map_module in
    ../../../examples/stream_soc/cpu/hardware/devices.c for its START and END states.
    """
    inputs_t = mem_map.inputs_t
    outputs_t = mem_map.outputs_t
    devices = tuple(mem_map.devices.items())
    modes = dict(custom_input_modes or {})
    custom_names = {
        name for name, dev in devices if dev.kind == "device" and dev.inputs_t is not None
    }
    if register_request:
        missing = sorted(custom_names - set(modes))
        extra = sorted(set(modes) - custom_names)
        invalid = {name: mode for name, mode in modes.items() if mode not in ("sample", "live")}
        if missing or extra or invalid:
            raise ValueError(
                "register_request needs sample or live input modes for custom devices: "
                f"missing={missing}, extra={extra}, invalid={invalid}"
            )
    elif modes:
        raise ValueError("custom_input_modes requires register_request=True")
    status_names = tuple(
        name for name, dev in devices
        if dev.kind in ("status_regs_t", "ctrl_and_status_regs_t")
    )
    custom_sample_names = tuple(name for name, mode in modes.items() if mode == "sample")

    @struct
    class mem_map_stream_out_t(NamedTuple):
        req_if: mem_map_req_if_t.fb_t
        resp_if: mem_map_resp_if_t.fwd_t
        mem_map_outputs: outputs_t

    @hw_func
    def mem_map_stream(
        req_if: mem_map_req_if_t.fwd_t,
        resp_if: mem_map_resp_if_t.fb_t,
        mem_map_inputs: inputs_t,
    ) -> mem_map_stream_out_t:
        resp: Reg[mem_map_stream_resp_t]
        resp_valid: Reg[uint1_t]
        # Native simulation requires register declarations at function scope (#146).
        pending: Reg[uint1_t]
        saved_request: Reg[mem_map_req_t]
        sampled_inputs: Reg[inputs_t]
        rv: mem_map_stream_out_t
        rv.req_if.ready = ~resp_valid
        if register_request:
            rv.req_if.ready = ~(resp_valid | pending)
        rv.resp_if.stream.data = resp
        rv.resp_if.stream.valid = resp_valid
        accepted = req_if.stream.valid & rv.req_if.ready

        # Devices continue running on idle cycles; only a transfer enables the bus.
        zero_ens: uint1_t[4]
        incoming = req_if.stream.data
        processing = accepted
        request = mem_map_req_t(
            incoming.addr, incoming.wr_data, wr_byte_ens=zero_ens, rd_byte_ens=zero_ens
        )
        if register_request:
            # The saved byte enables already include acceptance, so pending does
            # not pass through the map's address decoder and response muxes.
            request = saved_request
            processing = pending
        elif accepted:
            request = incoming
        # The annotation keeps native struct field stores working (#438).
        device_inputs: inputs_t = mem_map_inputs
        if register_request:
            for name in status_names:
                device_inputs[name] = sampled_inputs[name]
            if pending:
                for name in custom_sample_names:
                    device_inputs[name] = sampled_inputs[name]
        mapped = mem_map(request, device_inputs)
        rv.mem_map_outputs = mapped.mem_map_outputs
        sim_assert(
            processing | ~mapped.halt,
            "device requested a halt outside an accepted access",
        )

        if resp_valid & resp_if.ready:
            resp_valid = 0
        if processing:
            resp = mem_map_stream_resp_t(mapped.rsp, mapped.halt)
            resp_valid = 1
        if register_request:
            if pending:
                pending = 0
            if accepted:
                pending = 1
            # The accepting edge samples data and status together. Each byte
            # enable is gated by the transfer before entering its register.
            write_ens: uint1_t[4]
            read_ens: uint1_t[4]
            for lane in range(4):
                write_ens[lane] = req_if.stream.data.wr_byte_ens[lane] & accepted
                read_ens[lane] = req_if.stream.data.rd_byte_ens[lane] & accepted
            # Address and data change only on a transfer; idle cycles clear enables.
            if accepted:
                saved_request = mem_map_req_t(
                    req_if.stream.data.addr, req_if.stream.data.wr_data, write_ens, read_ens
                )
            else:
                saved_request.wr_byte_ens = zero_ens
                saved_request.rd_byte_ens = zero_ens
            sampled_inputs = mem_map_inputs
        return rv

    mem_map_stream.latency = (
        REGISTERED_MEM_MAP_RESPONSE_CYCLES if register_request else MEM_MAP_RESPONSE_CYCLES
    )
    return mem_map_stream
