# pyright: reportInvalidTypeForm=none
"""FIFOs for a whole port: one for each valid/ready stream of an interface.

    write end (wr)                             read end (rd)
        req_if  ----------> [ FIFO ] ---------->  req_if
        data_if <---------- [ FIFO ] <----------  data_if, a Feedback[...] stream

`make_interface_fifo` is the FIFO on one clock. `make_interface_fifo_end` is one end of the
same FIFOs between two clocks, which the compiler builds for a `Fifo[X_if_t]` whose ends are
on two clocks.

Both follow the interface's own structure. The module for a port instantiates one for each of
its fields, the module for an array of ports one for each element, and the module for a stream
has the FIFO. A `Feedback[...]` field runs the other way, so its module's ends are swapped.
"""

from pypeline import (
    NamedTuple,
    _array_elem_ctype,
    _array_len,
    _map_array_leaf,
    RESET,
    Reg,
    global_fifo_async_types,
    hw_func,
    interface_fields,
    stream_data_t,
    struct,
    uint1_t,
)
from stream.stream_fifo import make_stream_fifo


def _halves(if_t):
    """(forward half, feedback half) of an interface, or of an array of them."""
    fwd_t = _map_array_leaf(if_t, lambda t: t.fwd_t)
    fb_t = _map_array_leaf(if_t, lambda t: t.fb_t)
    return fwd_t, fb_t


def make_interface_fifo(if_t, depth: int):
    """A FIFO of `depth` words on one clock for each stream of the interface `if_t`.

    Returns interface_fifo(wr_if: if_t.fwd_t, rd_if: if_t.fb_t), which returns the other
    halves, .wr_if (if_t.fb_t) and .rd_if (if_t.fwd_t). A forward stream goes in at `wr_if`
    and comes out at `rd_if`; a `Feedback[...]` stream goes in at `rd_if` and comes out at
    `wr_if`. Each is a `make_stream_fifo`, so every part of the interface must be a
    valid/ready stream.
    """
    fwd_t, fb_t = _halves(if_t)

    @struct
    class interface_fifo_t(NamedTuple):
        wr_if: fb_t
        rd_if: fwd_t

    # An array of ports: the same FIFO for each element
    N = _array_len(if_t)
    if N is not None:
        element_fifo = make_interface_fifo(_array_elem_ctype(if_t), depth)

        @hw_func
        def interface_array_fifo(wr_if: fwd_t, rd_if: fb_t) -> interface_fifo_t:
            o: interface_fifo_t
            for i in range(N):
                element = element_fifo(wr_if[i], rd_if[i])
                o.wr_if[i] = element.wr_if
                o.rd_if[i] = element.rd_if
            return o

        return interface_array_fifo

    # One stream: its FIFO
    data_t = stream_data_t(if_t)
    if data_t is not None:
        stream_fifo = make_stream_fifo(data_t, depth)

        @hw_func
        def interface_stream_fifo(wr_if: fwd_t, rd_if: fb_t) -> interface_fifo_t:
            o: interface_fifo_t
            fifo = stream_fifo(
                stream_fifo.fwd_t(stream=wr_if.stream),
                stream_fifo.fb_t(ready=rd_if.ready),
            )
            o.wr_if.ready = fifo.in_stream_if.ready
            o.rd_if.stream = fifo.out_stream_if.stream
            return o

        return interface_stream_fifo

    # A port with several parts: the FIFOs of each
    PARTS = [
        (name, make_interface_fifo(field_t, depth), reverse)
        for name, field_t, reverse in interface_fields(if_t)
    ]
    fifos_t = struct(
        NamedTuple("interface_fifos_t", [(name, f.return_t) for name, f, _ in PARTS])
    )

    @hw_func
    def interface_fifo(wr_if: fwd_t, rd_if: fb_t) -> interface_fifo_t:
        o: interface_fifo_t
        fifos: fifos_t
        for name, part_fifo, reverse in PARTS:
            if reverse:
                fifos[name] = part_fifo(rd_if[name], wr_if[name])
                o.rd_if[name] = fifos[name].wr_if
                o.wr_if[name] = fifos[name].rd_if
            else:
                fifos[name] = part_fifo(wr_if[name], rd_if[name])
                o.wr_if[name] = fifos[name].wr_if
                o.rd_if[name] = fifos[name].rd_if
        return o

    return interface_fifo


class InterfaceFifoCrossing(NamedTuple):
    """The FIFO between two clocks of one stream (make_interface_fifo_crossing)."""

    # Read by no hardware, but it tells apart the ends of two FIFOs of one interface type,
    # whose functions are the same code
    name: str
    write: object
    read: object


def make_interface_fifo_crossing(crossing: str, data_t) -> InterfaceFifoCrossing:
    """The functions of the clock crossing `crossing`, a FIFO of `data_t` between two clocks.

    They have no hardware of their own. The compiler tags them as that crossing and the back
    end connects their calls to its FIFO, which it finds by their hardware names,
    <crossing>_WRITE_1 and <crossing>_READ_1, and by their argument and field names.
    """
    word_t, write_t, read_t = global_fifo_async_types(data_t)

    def write(write_data: word_t, write_enable: uint1_t) -> write_t:
        unused: write_t
        return unused

    def read(read_enable: uint1_t) -> read_t:
        unused: read_t
        return unused

    # As @hw_func(name=...) does, without its limit on the length of a user's name
    write._pypeline_user_name = f"{crossing}_WRITE_1"
    read._pypeline_user_name = f"{crossing}_READ_1"
    return InterfaceFifoCrossing(crossing, hw_func(write), hw_func(read))


def _make_interface_fifo_end_t(end_t):
    """The result of an interface_fifo_end. Made here, from the half alone, so that the ends
    of an array's elements, each with its own crossings, return one type."""

    @struct
    class interface_fifo_end_t(NamedTuple):
        end_if: end_t

    return interface_fifo_end_t


def make_interface_fifo_end(
    if_t, is_write_end: bool, crossings, hold_in_reset: bool = False
):
    """One end of the FIFOs between two clocks of the interface `if_t`'s streams.

    Returns interface_fifo_end(end_if), which takes the half that arrives at this end and
    returns the other as .end_if: the write end takes if_t.fwd_t and returns if_t.fb_t, the
    read end the reverse. `crossings` gives the InterfaceFifoCrossing of each stream by its
    path in `if_t` (`pypeline.interface_streams`). Each end uses one of its two functions, the
    write end the write function of every stream but the reversed ones.

    The FIFOs themselves are not reset. With `hold_in_reset`, this end moves no word while its
    `@MAIN` is in reset: what is beside it, which is in reset too, would lose a word it took
    from a FIFO.
    """
    fwd_t, fb_t = _halves(if_t)
    in_t, out_t = (fwd_t, fb_t) if is_write_end else (fb_t, fwd_t)
    interface_fifo_end_t = _make_interface_fifo_end_t(out_t)

    def make_part_end(part_t, part_is_write_end, token):
        """The end of the part of `if_t` at a field or an index."""
        part_crossings = {
            path[1:]: crossing
            for path, crossing in crossings.items()
            if path[0] == token
        }
        return make_interface_fifo_end(
            part_t, part_is_write_end, part_crossings, hold_in_reset
        )

    # An array of ports: each element has its own crossings
    N = _array_len(if_t)
    if N is not None:
        ELEMENTS = [
            make_part_end(_array_elem_ctype(if_t), is_write_end, i) for i in range(N)
        ]

        @hw_func
        def interface_array_fifo_end(end_if: in_t) -> interface_fifo_end_t:
            o: interface_fifo_end_t
            for i in range(N):
                element = ELEMENTS[i](end_if[i])
                o.end_if[i] = element.end_if
            return o

        return interface_array_fifo_end

    # One stream: the write or the read function of its crossing
    data_t = stream_data_t(if_t)
    if data_t is not None:
        write, read = crossings[()].write, crossings[()].read
        word_t = data_t[1]  # the crossing's words are arrays of one

        if hold_in_reset:

            @hw_func
            def held_stream_write_end(end_if: in_t) -> interface_fifo_end_t:
                running: Reg[uint1_t, RESET]  # 0 until the cycle after the reset
                o: interface_fifo_end_t
                word: word_t
                word[0] = end_if.stream.data
                written = write(word, end_if.stream.valid & running)
                o.end_if.ready = written.ready & running
                running = 1
                return o

            @hw_func
            def held_stream_read_end(end_if: in_t) -> interface_fifo_end_t:
                running: Reg[uint1_t, RESET]  # 0 until the cycle after the reset
                o: interface_fifo_end_t
                word = read(end_if.ready & running)
                o.end_if.stream.data = word.data[0]
                o.end_if.stream.valid = word.valid & running
                running = 1
                return o

            return held_stream_write_end if is_write_end else held_stream_read_end

        @hw_func
        def interface_stream_write_end(end_if: in_t) -> interface_fifo_end_t:
            o: interface_fifo_end_t
            word: word_t
            word[0] = end_if.stream.data
            written = write(word, end_if.stream.valid)
            o.end_if.ready = written.ready
            return o

        @hw_func
        def interface_stream_read_end(end_if: in_t) -> interface_fifo_end_t:
            o: interface_fifo_end_t
            word = read(end_if.ready)
            o.end_if.stream.data = word.data[0]
            o.end_if.stream.valid = word.valid
            return o

        return interface_stream_write_end if is_write_end else interface_stream_read_end

    # A port with several parts
    PARTS = [
        (name, make_part_end(field_t, is_write_end != reverse, name))
        for name, field_t, reverse in interface_fields(if_t)
    ]
    ends_t = struct(
        NamedTuple("interface_ends_t", [(name, f.return_t) for name, f in PARTS])
    )

    @hw_func
    def interface_fifo_end(end_if: in_t) -> interface_fifo_end_t:
        o: interface_fifo_end_t
        ends: ends_t
        for name, part_end in PARTS:
            ends[name] = part_end(end_if[name])
            o.end_if[name] = ends[name].end_if
        return o

    return interface_fifo_end
