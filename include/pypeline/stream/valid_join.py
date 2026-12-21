"""Bounded, completion-driven join of ordered valid-only result streams.

Every input must supply one word per transaction, in the same order. Each
branch has its own FWFT FIFO; a result is emitted only when every head is
present, and all heads are consumed together. This retains early responses
as well as early metadata, including a response that precedes FIFO warm-up.

There is no backpressure. Depth bounds the number of unmatched words, rather
than specifying any component's latency. Overflow is sticky and asserted in
simulation, since losing one word destroys transaction pairing until reset.
Reset blocks writes/output and drains all FIFOs; hold it long enough to drain
the queues and the upstream pipelines. Clock-enable pauses freeze everything.
"""

import hashlib
import keyword
from collections.abc import Mapping

import pypeline as py
from fifo import make_fifo


def make_valid_join(data_ts, depth=32):
    """Return join, with its complete return type at join.return_t.

    A sequence of one element type makes `data` an array, in branch order:
        join(data=[a, b], valids=[valid_a, valid_b], rst=rst)
        -> joined_t{data: [a, b], valid, overflow}
    A mapping names each branch; its valid is at the same place in `valids`:
        join(samples=s, metadata=m, valids=[sv, mv], rst=rst)
        -> joined_t{samples, metadata, valid, overflow}

    The downstream consumer always accepts results. Each branch has its own
    FWFT FIFO, and the join can emit one registered result per enabled clock,
    when every FIFO has a head. The output register cuts paths from FIFO RAM
    into downstream arithmetic. `depth` is each FIFO's memory depth; make_fifo
    rounds it up to a power of two and adds a separate output word.
    """
    if isinstance(data_ts, Mapping):
        branches = tuple(data_ts.items())
        if len(branches) < 2:
            raise ValueError("make_valid_join: at least two branches are required")
        names = tuple(name for name, _ in branches)
        types = tuple(data_t for _, data_t in branches)
        reserved_names = {
            "valid",
            "overflow",
            "valids",
            "rst",
            "pop",
            "dropped",
            "result",
            "o",
            "n",
            "complete",
            "sim_assert",
        }
        # Each generated FIFO has a callable, a local result and a loss flag.
        for i in range(len(types)):
            reserved_names.update((f"FIFO{i}", f"f{i}", f"lost{i}"))
        seen_vhdl_names = {
            py.sanitize_vhdl_name(name).casefold(): name for name in reserved_names
        }
        for name in names:
            if (
                not isinstance(name, str)
                or not name.isascii()
                or not name.isidentifier()
                or name.startswith("_")
                or keyword.iskeyword(name)
            ):
                raise ValueError(f"make_valid_join: invalid branch name {name!r}")
            safe_name = py.sanitize_vhdl_name(name).casefold()
            previous = seen_vhdl_names.get(safe_name)
            if previous is not None:
                raise ValueError(
                    f"make_valid_join: branch names {previous!r} and {name!r} collide in VHDL"
                )
            seen_vhdl_names[safe_name] = name
        homogeneous = False
    else:
        types = tuple(data_ts)
        if len(types) < 2:
            raise ValueError("make_valid_join: at least two branches are required")
        names = ("data",)
        homogeneous = True
    if depth < 2:
        raise ValueError("make_valid_join: depth must be at least two")
    # Separate calls to a type factory can describe the same hardware type.
    if homogeneous and any(
        py.ctype_name(data_t) != py.ctype_name(types[0]) for data_t in types[1:]
    ):
        raise TypeError(
            "make_valid_join: a sequence of branches must have one element type"
        )
    if homogeneous:
        branch_fields = [("data", py.make_array_t(types[0], len(types)))]
        params = "data: DATA_ARRAY_T, valids: VALID_ARRAY_T"
    else:
        branch_fields = list(branches)
        params = ", ".join(f"{name}: DATA{i}_T" for i, name in enumerate(names))
        params += ", valids: VALID_ARRAY_T"
    signature = "|".join(
        f"{name}:{py.ctype_name(data_t)}" for name, data_t in zip(names, types)
    )
    signature += f"|branches={len(types)}|depth={depth}|homogeneous={homogeneous}"
    suffix = hashlib.sha256(signature.encode()).hexdigest()[:12]
    func_name = f"valid_join_h{suffix}"
    joined_t = py.struct(
        py.NamedTuple(
            f"joined_t_h{suffix}",
            branch_fields + [("valid", py.uint1_t), ("overflow", py.uint1_t)],
        )
    )
    lines = [
        "@hw_func",
        f"def {func_name}({params}, rst: uint1_t) -> JOINED_T:",
        "    pop: Feedback[uint1_t]",
        "    dropped: Reg[uint1_t]",
        "    result: Reg[JOINED_T]",
        "    o: JOINED_T = result",
        "    n: JOINED_T",
    ]
    ns = dict(
        hw_func=py.hw_func,
        Feedback=py.Feedback,
        Reg=py.Reg,
        uint1_t=py.uint1_t,
        sim_assert=py.sim_assert,
        JOINED_T=joined_t,
        VALID_ARRAY_T=py.uint1_t[len(types)],
    )
    if homogeneous:
        ns["DATA_ARRAY_T"] = py.make_array_t(types[0], len(types))
        input_refs = [f"data[{i}]" for i in range(len(types))]
    else:
        input_refs = list(names)
    for i, (data_t, input_ref) in enumerate(zip(types, input_refs)):
        fifo = make_fifo(data_t, depth)
        ns[f"DATA{i}_T"] = data_t
        ns[f"FIFO{i}"] = fifo
        result_ref = f"n.data[{i}]" if homogeneous else f"n.{names[i]}"
        lines += [
            f"    f{i} = FIFO{i}(pop, {input_ref}, valids[{i}] & ~rst)",
            f"    {result_ref} = f{i}.data_out",
            f"    lost{i}: uint1_t = valids[{i}] & ~rst & ~f{i}.data_in_ready",
        ]
    present = " & ".join(f"f{i}.data_out_valid" for i in range(len(types)))
    lost = " | ".join(f"lost{i}" for i in range(len(types)))
    lines += [
        f"    complete: uint1_t = {present}",
        "    pop = complete | rst",
        "    n.valid = complete & ~rst",
        f"    if {lost}:",
        "        dropped = 1",
        "    if rst:",
        "        dropped = 0",
        "    n.overflow = dropped",
        "    result = n",
        "    o.valid = o.valid & ~rst",
        "    o.overflow = dropped",
        '    sim_assert(~dropped, "valid_join: unmatched-result FIFO overflow")',
        "    return o",
    ]
    join = py._exec_generated_func(
        func_name, "\n".join(lines) + "\n", ns, folder="stream"
    )
    join.out_t = joined_t
    join.depth = depth
    join.branch_names = names
    join.homogeneous = homogeneous
    join._sim_clocked_pipeline_boundary = True
    return join
