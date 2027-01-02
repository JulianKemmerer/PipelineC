# pyright: reportInvalidTypeForm=none
"""A small shared bus as a library would write it, for the split instance tests.

`make_bus(hosts)` is one hw_func whose hosts may be on any clocks when it is a global
instance: on one clock it is used as it is, and on several its `split` gives a part for the
device's clock and parts for the hosts' other clocks. It knows no clock of the design.

    one clock                    a link per host                a link per clock (share_links)

    cpu   -+                     cpu   -[FIFOs]-+               cpu   -------[FIFOs]-+
    lane0 -+-> bus -> dev        lane0 -[FIFOs]-+-> bus -> dev  lane0 -+             +-> bus -> dev
    lane1 -+                     lane1 -[FIFOs]-+               lane1 -+-> -[FIFOs]-+
"""

from pypeline import *
from interface import interface
from stream import make_stream_interface


@struct
class request_t(NamedTuple):
    addr: uint16_t
    data: uint8_t


@struct
class response_t(NamedTuple):
    data: uint8_t


host_num_t = uint2_t


@struct
class numbered_request_t(NamedTuple):
    host: host_num_t
    request: request_t


@struct
class numbered_response_t(NamedTuple):
    host: host_num_t
    response: response_t


@interface
class host_if_t(NamedTuple):
    req_if: make_stream_interface(request_t)
    resp_if: Feedback[make_stream_interface(response_t)]


@interface
class dev_if_t(NamedTuple):
    """The device's port, and a link between two parts: each word has its host's number."""

    req_if: make_stream_interface(numbered_request_t)
    resp_if: Feedback[make_stream_interface(numbered_response_t)]


class Source(NamedTuple):
    """Where a part of the bus gets requests: a field of its `hosts_if`, or an element of it."""

    field: str
    index: object  # None, or the element of an array of ports
    hosts: tuple  # the numbers of the hosts behind it
    is_link: bool  # it is another part's dev_if, not a host


def make_sources(hosts):
    """`hosts` gives each field of `hosts_if` the length of its array, or None for one port."""
    sources = []
    for field, length in hosts.items():
        for index in [None] if length is None else range(length):
            sources.append(Source(field, index, (len(sources),), False))
    return sources


def make_part(sources, counts: bool):
    """A round-robin arbiter from `sources` to one `dev_if`. The part at the device `counts`
    the requests it has served since its reset, on the plain output `served`."""
    N = len(sources)
    lengths = {}
    for source in sources:
        lengths[source.field] = None if source.index is None else source.index + 1
    links = {source.field for source in sources if source.is_link}
    hosts_if_t = interface(
        NamedTuple(
            "hosts_if_t",
            [
                (
                    field,
                    dev_if_t
                    if field in links
                    else host_if_t
                    if n is None
                    else host_if_t[n],
                )
                for field, n in lengths.items()
            ],
        )
    )
    index_t = make_uint_t(max(1, (N - 1).bit_length()))

    @struct
    class counting_part_t(NamedTuple):
        hosts_if: hosts_if_t.fb_t
        dev_if: dev_if_t.fwd_t
        served: uint8_t

    @struct
    class plain_part_t(NamedTuple):
        hosts_if: hosts_if_t.fb_t
        dev_if: dev_if_t.fwd_t

    part_t = counting_part_t if counts else plain_part_t
    # Only the part at the device is reset: no reset reaches the other clocks
    served_reg_t = Reg[uint8_t, RESET] if counts else Reg[uint8_t]

    @hw_func
    def bus_part(hosts_if: hosts_if_t.fwd_t, dev_if: dev_if_t.fb_t) -> part_t:
        last: Reg[index_t]
        served_count: served_reg_t
        o: part_t

        requests: numbered_request_t[N]
        valids: uint1_t[N]
        readys: uint1_t[N]
        for i, source in enumerate(sources):
            if source.is_link:
                requests[i] = hosts_if[source.field].req_if.stream.data
                valids[i] = hosts_if[source.field].req_if.stream.valid
                readys[i] = hosts_if[source.field].resp_if.ready
            elif source.index is None:
                requests[i].host = source.hosts[0]
                requests[i].request = hosts_if[source.field].req_if.stream.data
                valids[i] = hosts_if[source.field].req_if.stream.valid
                readys[i] = hosts_if[source.field].resp_if.ready
            else:
                requests[i].host = source.hosts[0]
                requests[i].request = hosts_if[source.field][
                    source.index
                ].req_if.stream.data
                valids[i] = hosts_if[source.field][source.index].req_if.stream.valid
                readys[i] = hosts_if[source.field][source.index].resp_if.ready

        # The first source that asks, but one after the last served comes before it
        pick: index_t = 0
        first: uint1_t = 1
        for i in range(N):
            if valids[i] & first:
                pick = i
                first = 0
        later: uint1_t = 0
        for i in range(N):
            if valids[i] & (i > last) & ~later:
                pick = i
                later = 1
        o.dev_if.req_if.stream.data = requests[pick]
        o.dev_if.req_if.stream.valid = valids[pick]

        # A response goes to the source with its host behind it
        response: numbered_response_t = dev_if.resp_if.stream.data
        mine: uint1_t[N]
        taken: uint1_t = 0
        for i, source in enumerate(sources):
            for host in source.hosts:
                if response.host == host:
                    mine[i] = 1
            taken |= mine[i] & readys[i]
        o.dev_if.resp_if.ready = taken

        for i, source in enumerate(sources):
            granted: uint1_t = (pick == i) & dev_if.req_if.ready
            responds: uint1_t = mine[i] & dev_if.resp_if.stream.valid
            if source.is_link:
                o.hosts_if[source.field].req_if.ready = granted
                o.hosts_if[source.field].resp_if.stream.data = response
                o.hosts_if[source.field].resp_if.stream.valid = responds
            elif source.index is None:
                o.hosts_if[source.field].req_if.ready = granted
                o.hosts_if[source.field].resp_if.stream.data = response.response
                o.hosts_if[source.field].resp_if.stream.valid = responds
            else:
                o.hosts_if[source.field][source.index].req_if.ready = granted
                o.hosts_if[source.field][
                    source.index
                ].resp_if.stream.data = response.response
                o.hosts_if[source.field][source.index].resp_if.stream.valid = responds

        if counts:
            o.served = served_count
        if valids[pick] & dev_if.req_if.ready:
            last = pick
            served_count += 1
        return o

    return bus_part


def split_bus(sources, share_links, far):
    """The parts of the bus for hosts on other clocks than its own: `far` has the clock of each
    stream used on one, by its path in the bus's ports."""
    far_clocks = {(path[1], *path[2:-1]): clock for path, clock in far.items()}
    here = []  # the sources of the part at the device
    groups = {}  # link name -> (clock, sources on it)
    for source in sources:
        host = (source.field,) if source.index is None else (source.field, source.index)
        clock = far_clocks.get(host)
        flat = source._replace(field=f"host{source.hosts[0]}_if", index=None)
        ports = {("hosts_if", flat.field): ("hosts_if", *host)}
        if clock is None:
            here.append((flat, ports))
        else:
            link = clock.name if share_links else f"host{source.hosts[0]}"
            groups.setdefault(link, (clock, []))[1].append((flat, ports))

    parts = []
    for link, (clock, members) in groups.items():
        ports = {"dev_if": f"{link}_link_if"}
        for _source, source_ports in members:
            ports.update(source_ports)
        part = make_part([source for source, _ports in members], counts=False)
        # More responses than a FIFO of the usual depth holds
        parts.append(
            SplitInstPart(
                link, part, clock, ports, {(f"{link}_link_if", "resp_if"): 32}
            )
        )
        numbers = tuple(n for source, _ports in members for n in source.hosts)
        here.append(
            (
                Source(f"{link}_if", None, numbers, True),
                {("hosts_if", f"{link}_if"): f"{link}_link_if"},
            )
        )
    ports = {}
    for _source, source_ports in here:
        ports.update(source_ports)
    part = make_part([source for source, _ports in here], counts=True)
    return [*parts, SplitInstPart(None, part, ports=ports)]


def make_bus(hosts, share_links=False, clock=None):
    """The bus for `hosts` (make_sources). As an `Inst`, it runs on `clock`, or on the clock its
    device port is used on."""
    sources = make_sources(hosts)
    bus = make_part(sources, counts=True)
    bus.split = lambda far: split_bus(sources, share_links, far)
    if clock is None:
        bus.clock_port = "dev_if"
    else:
        bus.clock = clock
    return bus
