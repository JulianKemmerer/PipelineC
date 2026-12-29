# pyright: reportInvalidTypeForm=none
"""`@interface` -- a bundle of signals with per-field direction.

An interface groups signals that travel together but not necessarily in the same
direction. Plain fields are *feedforward*; fields marked `Feedback[T]` are
*reverse*. Nothing here assumes a particular protocol: the reverse channel may be
any number of fields of any type. Valid/ready streaming is one use of this, not
its definition -- a credit counter, a req/ack pair, or a wide multi-signal bus are
all expressed the same way.

    @interface
    class my_if_t(NamedTuple):
        payload: some_data_t         # feedforward
        go:      uint1_t             # feedforward
        credit:  Feedback[uint4_t]   # reverse

Hardware functions never take an interface directly -- they take the two ordinary
`@struct`s it derives, one per direction, as attributes on the interface itself:

    my_if_t.fwd_t     # feedforward fields
    my_if_t.fb_t      # Feedback fields, unwrapped (None if the interface has none)
    my_if_t.stream_t  # the plain {data, valid} half nested at .fwd_t.stream,
                      # if this is a stream-shaped interface (None otherwise)

Because the halves travel opposite ways, an *input* interface puts its
feedforward half in an arg and its feedback half in a return field, and an
*output* interface does the reverse. Both halves of one port share the same name,
which is how they are paired (see `interface_func`) -- by convention that name
ends in `_if` (enforced by a lint in `interface_func.callee_ports`,
`pypeline._check_partial_interface_ports`, `pypeline._struct` for a struct
field holding a half, `interface` for a field holding an interface or a
half, and `make_hw_func_from_interface_func` for an interface function's
parameter).

Naming convention, two distinct suffixes:
  - `_if_t`: the `@interface` class itself (a type, hence the `_t`), e.g.
    `axis_if_t`. An alias of a half (`axis_fwd_t = axis_if_t.fwd_t`, or a
    factory's `.in_fwd_t`) is the same class: it pairs as a port, and the
    elaborator refuses it wherever it refuses the half
    (`PY_TO_LOGIC._interface_half_owner`).
  - `_if`: an argument/field name holding an *instance* of one port half
    (typed `some_if_t.fwd_t` or `some_if_t.fb_t`).

A global `Wire[my_if_t]` holds `my_if_t.wire_t`, a plain struct of every
field in both directions: `Feedback[T]` fields unwrapped, and a nested
interface field (or an array of them) holding that interface's own `.wire_t`
(`_derive_wire`).

A `Feedback[SomeInterface]` field is the nested interface the other way round:
`.fwd_t` holds its feedback half and `.fb_t` its forward half. The wire is the
same either way. Inside another reversed interface it runs forward again.

`.fwd_t`/`.fb_t`/`.wire_t` are memoized per interface and named
deterministically from the interface's own name and factory parameters, so
repeated derivation yields identical definitions (canonical-name
determinism). Each half's name is the interface's without its own `_t`, plus
`_fwd_t`, `_fb_t` or `_wire_t` (`pypeline._interface_half_symbol`):
`axis_if_t.fwd_t` is the struct `axis_if_fwd_t`. A plain
valid-only stream (`stream.make_stream_t`) never needs an interface at all --
it is just a `{data, valid}` struct -- and `make_stream_interface(T).stream_t`
is literally that same struct, not a separately-derived twin.

A half may also be produced/consumed by a *cast* (`dst_t(x)`, exactly one
positional argument -- see `pypeline_DESIGN.md`'s Casting section), which is
how `stream.make_stream_interface` gives its `.fwd_t`/`.fb_t` a direct
conversion to/from their plain payload without a keyword struct-init. This
module (`interface`/`_derive`) is untouched by that -- a cast is registered
externally, per interface, wherever the interface is built (e.g.
`stream._register_stream_casts`), not baked into `@interface` itself. A cast
function is exempt from the `_if`-naming lint and the port-pairing check
mentioned above (`pypeline._check_partial_interface_ports`) and from the
plain-function return ban (`PY_TO_LOGIC._check_no_indirect_interface_pairing_
return`): a cast converts between one half and its payload, not a port
crossing, so it has no second half to pair and nothing to hide behind a
function boundary.
"""

import sys as _sys

from pypeline import (
    NamedTuple,
    struct,
    _FeedbackType,
    _array_dims_and_leaf,
    _array_elem_ctype,
    _map_array_leaf,
    capture_factory_args,
    check_field_defaults,
    encode_param_value,
    _struct_class_getitem,
    _describe,
    _derived_type,
    _interface_half_symbol,
    _struct_by_ctype_name,
    install_handshake_methods,
    resolve_field_annotations,
    warn_interface_field_name,
)

FWD = "fwd"
FB = "fb"


class InterfaceError(Exception):
    """Raised for an invalid `@interface` declaration or use."""


# ─────────────────────────────────────────────────────────────────────────────
# Recognition helpers
# ─────────────────────────────────────────────────────────────────────────────
def is_interface(t):
    """True if `t` is an `@interface` type."""
    return bool(getattr(t, "_pypeline_is_interface", False))


def interface_of(t):
    """The `@interface` a derived (feedforward/feedback) struct came from, else None."""
    return getattr(t, "_pypeline_interface", None)


def interface_role(t):
    """`FWD`/`FB` for a derived struct, else None."""
    return getattr(t, "_pypeline_interface_role", None)


def _tname(t):
    return getattr(t, "__name__", None) or repr(t)


# ─────────────────────────────────────────────────────────────────────────────
# Validation: a plain type may not hide interface/Feedback fields
# ─────────────────────────────────────────────────────────────────────────────
def _reject_nested(t, where, seen=None):
    """A plain (non-interface) type must not contain an interface or a
    `Feedback[...]` field -- those only have meaning inside an `@interface`,
    where a direction can be assigned to them."""
    if seen is None:
        seen = set()
    if id(t) in seen:
        return
    seen.add(id(t))

    elem = _array_elem_ctype(t)
    if elem is not None:
        _reject_nested(elem, where, seen)
        return
    if not hasattr(t, "_fields"):
        return  # scalar
    for fname in t._fields:
        ann = t.__annotations__[fname]
        if is_interface(ann):
            raise InterfaceError(
                f"interface-typed field {fname!r} inside plain @struct "
                f"{_tname(t)!r} ({where}); use @interface for bundles that "
                "contain interfaces"
            )
        if isinstance(ann, _FeedbackType):
            raise InterfaceError(
                f"Feedback[...] field {fname!r} inside plain @struct {_tname(t)!r} "
                f"({where}); reverse fields are only allowed in an @interface"
            )
        _reject_nested(ann, where, seen)


# ─────────────────────────────────────────────────────────────────────────────
# The split
# ─────────────────────────────────────────────────────────────────────────────
def _split_field(ann, where):
    """Return `(feedforward_type, feedback_type)` for one field annotation.
    Either may be None (the field contributes nothing in that direction). An
    array field splits its element and keeps its dimensions in order: a
    `req_if_t[2][3]` field gives `req_if_t.fwd_t[2][3]` and
    `req_if_t.fb_t[2][3]`, and a plain `uint8_t[2][3]` field stays itself.
    `Feedback[T]` swaps the two halves of `T`, which can be an interface or an
    array of them."""
    if isinstance(ann, _FeedbackType):
        inner = ann.inner_ctype
        if isinstance(inner, _FeedbackType):
            raise InterfaceError(
                f"{where} nests Feedback[...] inside Feedback[...]; use only one "
                "Feedback[...] direction marker"
            )
        fwd, fb = _split_field(inner, where)
        return (fb, fwd)
    if is_interface(ann):
        return (ann.fwd_t, ann.fb_t)
    if getattr(ann, "_pypeline_interface_role", None) is not None:
        iface_name = _tname(interface_of(ann))
        raise InterfaceError(
            f"{where} holds interface port half {_tname(ann)!r}; use "
            f"{iface_name} or Feedback[{iface_name}] instead"
        )
    dims, leaf = _array_dims_and_leaf(ann)
    if dims:
        f, b = _split_field(leaf, where)
        return tuple(
            None if half is None else _map_array_leaf(ann, lambda _leaf: half)
            for half in (f, b)
        )
    _reject_nested(ann, where)
    return (ann, None)


def _derive(iface, role, params):
    """The `role` (FWD/FB) half of `iface`, or None if no field travels that
    way. `params` is the interface's factory-parameter name suffix."""
    if not is_interface(iface):
        raise InterfaceError(f"{iface!r} is not an @interface")
    memo = iface._pypeline_iface_derived
    if role in memo:
        return memo[role]
    memo[role] = None  # recursion guard
    where = f"@interface {iface._pypeline_iface_canonical}"
    fields = []
    for fname in iface._fields:
        f, b = _split_field(iface.__annotations__[fname], f"{where} field {fname!r}")
        chosen = f if role == FWD else b
        if chosen is not None:
            fields.append((fname, chosen))
    if not fields:
        return None
    name = _interface_half_symbol(iface.__name__, role) + params
    half = NamedTuple(name, fields)
    # Stamped before struct() reads it: the @interface's fields name a half's
    # fields, and interface() lints them, so pypeline._struct doesn't.
    half._pypeline_named_by_interface = True
    cls = struct(half)
    cls._pypeline_name_info = _derived_type(iface, role, fields)
    cls._pypeline_interface = iface
    cls._pypeline_interface_role = role
    _struct_by_ctype_name[cls._pypeline_ctype_name] = cls
    memo[role] = cls
    return cls


def _wire_field(ann):
    """The type of one interface field in its `.wire_t`: `Feedback[T]`
    unwraps to plain `T`, a nested interface becomes its own `.wire_t` and
    an array of interfaces the same-shaped array of `.wire_t` (both halves of
    each), and any other field stays itself."""
    if isinstance(ann, _FeedbackType):
        ann = ann.inner_ctype
    return _map_array_leaf(ann, lambda t: t.wire_t if is_interface(t) else t)


def _derive_wire(iface, params):
    """The flat, non-directional struct backing `Wire[SomeInterface]` (the
    bare interface class used directly as a global Wire's type): one plain
    field per interface field (`_wire_field`), `Feedback[T]` fields unwrapped
    to plain `T` exactly like `.fb_t` unwraps them, and a nested interface
    field holding the nested interface's `.wire_t`, so both of its halves --
    direction only matters at a real port crossing, and a Wire is not one, so
    both halves are just ordinary struct fields here, each independently
    multi-writer-flattenable like any other plain @struct field. `params` is
    as for `_derive`. It runs after `_derive` has split (and so validated)
    every field."""
    memo = iface._pypeline_iface_derived
    if "wire" in memo:
        return memo["wire"]
    memo["wire"] = None  # recursion guard
    fields = [
        (fname, _wire_field(iface.__annotations__[fname])) for fname in iface._fields
    ]
    name = _interface_half_symbol(iface.__name__, "wire") + params
    wire = NamedTuple(name, fields)
    wire._pypeline_named_by_interface = True  # as for the halves (_derive)
    cls = struct(wire)
    cls._pypeline_name_info = _derived_type(iface, "wire", fields)
    cls._pypeline_interface = iface
    cls._pypeline_is_wire = True
    _struct_by_ctype_name[cls._pypeline_ctype_name] = cls
    memo["wire"] = cls
    return cls


# ─────────────────────────────────────────────────────────────────────────────
# The decorator
# ─────────────────────────────────────────────────────────────────────────────
def interface(cls):
    """Mark a NamedTuple as an interface: plain fields feedforward, `Feedback[T]`
    fields reverse. Derives (and validates) both direction structs eagerly, so a
    bad declaration fails where it is written, and attaches them as `.fwd_t`/
    `.fb_t` on the class itself -- the only supported way to get a port's two
    halves (there is no public `make_interface_type`/`make_interface_feedback_type`;
    a plain valid-only stream doesn't need an interface at all, see
    `stream.make_stream_t`). Also attaches `.stream_t`, the plain `{data, valid}`
    struct nested at `.fwd_t.stream` -- populated only for stream-shaped
    interfaces (built via `make_stream_interface`/`make_axis_interface`),
    `None` otherwise."""
    if not hasattr(cls, "_fields"):
        raise InterfaceError(
            f"@interface must be applied to a NamedTuple class (got {_tname(cls)!r})"
        )
    if not cls._fields:
        raise InterfaceError(f"@interface {_tname(cls)!r} has no fields")
    resolve_field_annotations(cls, _sys._getframe(1), "@interface")
    check_field_defaults(cls, "@interface")
    # A field holding an interface or a port half (in a Feedback[...], an
    # array at any depth, or both) is named like a port. The halves and the
    # .wire_t derived below take their field names from here, so they lint
    # nothing.
    for fname in cls._fields:
        held = cls.__annotations__[fname]
        if isinstance(held, _FeedbackType):
            held = held.inner_ctype
        leaf = _array_dims_and_leaf(held)[1]
        if not fname.endswith("_if") and (
            is_interface(leaf) or interface_role(leaf) is not None
        ):
            warn_interface_field_name(f"@interface {_tname(cls)!r}", "field", fname, 2)

    cls.__class_getitem__ = classmethod(_struct_class_getitem)
    cls._pypeline_is_interface = True
    factory_args = capture_factory_args(cls.__qualname__, _sys._getframe(1))
    cls._pypeline_name_info = _describe(
        cls, "interface", factory_args, _sys._getframe(1)
    )
    params = (
        "_" + "_".join(f"{k}_{encode_param_value(v)}" for k, v in factory_args.items())
        if factory_args
        else ""
    )
    cls._pypeline_iface_canonical = cls.__name__ + params
    cls._pypeline_iface_derived = {}

    fwd = _derive(cls, FWD, params)
    fb = _derive(cls, FB, params)
    if fwd is None and fb is None:
        raise InterfaceError(
            f"@interface {_tname(cls)!r} is empty: no feedforward and no Feedback fields"
        )
    cls.fwd_t = fwd
    cls.fb_t = fb
    cls.stream_t = (
        fwd.typeof("stream")
        if fwd is not None and "stream" in fwd._fields
        else None
    )
    # .fwd_t/.fb_t already carry a _pypeline_interface back-reference (set by
    # _derive, above). Stamp .stream_t the same way, so interface_of() answers
    # for it too. It gets no _pypeline_interface_role: it is a plain type, not
    # one half of a port. A scalar or array `stream` field is left unstamped:
    # that type is one object for every user (`uint8_t[4] is uint8_t[4]`), so a
    # stamp would tie them all to this interface. So is a `stream` field that
    # nests an interface: its half names that interface, which ports pair by.
    if (
        cls.stream_t is not None
        and hasattr(cls.stream_t, "_fields")
        and getattr(cls.stream_t, "_pypeline_interface_role", None) is None
    ):
        cls.stream_t._pypeline_interface = cls
    cls.wire_t = _derive_wire(cls, params)
    # @struct gives stream_t the handshake methods; the halves and the wire
    # carry them too, so a port or wire takes .xfer() like its stream.
    if {"data", "valid"}.issubset(getattr(cls.stream_t, "_fields", ())):
        for owner in (cls.wire_t, cls.fwd_t, cls.fb_t):
            if owner is not None and hasattr(owner, "_pypeline_ctype_name"):
                install_handshake_methods(owner)
    return cls
