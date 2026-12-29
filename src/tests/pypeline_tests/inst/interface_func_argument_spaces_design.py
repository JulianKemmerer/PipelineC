# pyright: reportInvalidTypeForm=none
"""An interface function passes each call argument and return value on as written.

`make_hw_func_from_interface_func` strips the whitespace out of their source text, so
a string constant silently loses its spaces, `not v` becomes the name `notv`, and a
comment inside an argument written over several lines swallows the rest of it (issue
#488). Native simulation and hardware run the same generated source, so both are wrong
alike. The value typed into a local first (`-D FORM=local`) is right.

FORM picks one of them, since each fails its own way.

Registered in known_issues_tests.py.
"""

from typing import NamedTuple

from interface import interface
from interface_func import make_hw_func_from_interface_func
from pypeline import *
from stream import make_stream_interface

FORM = param("FORM", "string", choices=("string", "not", "comment", "return", "local"))

chan_if_t = make_stream_interface(uint8_t)


@struct
class tagger_t(NamedTuple):
    in_if: chan_if_t.fb_t
    out_if: chan_if_t.fwd_t


@hw_func
def tagger(
    in_if: chan_if_t.fwd_t, tag: char_t[3], add: uint8_t, out_if: chan_if_t.fb_t
) -> tagger_t:
    """Send tag's middle character plus add."""
    rv: tagger_t
    INTRF_ASSIGN(rv.out_if, in_if)
    rv.out_if.stream.data = tag[1] + add
    return rv


@interface
class tagged_out_if_t(NamedTuple):
    out_if: chan_if_t
    tag: char_t[3]


def string_wiring(in_if: chan_if_t, v: uint1_t) -> tagged_out_if_t:
    t = tagger(in_if, "a b", 0)
    return tagged_out_if_t(out_if=t.out_if, tag="a-b")


def not_wiring(in_if: chan_if_t, v: uint1_t) -> tagged_out_if_t:
    t = tagger(in_if, tag="a-b", add=not v)
    return tagged_out_if_t(out_if=t.out_if, tag="a-b")


def comment_wiring(in_if: chan_if_t, v: uint1_t) -> tagged_out_if_t:
    t = tagger(
        in_if,
        "a-b",
        (
            v  # 0 in this test
            + 1
        ),
    )
    return tagged_out_if_t(out_if=t.out_if, tag="a-b")


def return_wiring(in_if: chan_if_t, v: uint1_t) -> tagged_out_if_t:
    t = tagger(in_if, "a-b", 0)
    return tagged_out_if_t(out_if=t.out_if, tag="a b")


def local_wiring(in_if: chan_if_t, v: uint1_t) -> tagged_out_if_t:
    tag: char_t[3] = "a b"
    add: uint8_t = not v
    t = tagger(in_if, tag, add)
    return tagged_out_if_t(out_if=t.out_if, tag=tag)


# form: its wiring, the character it sends while v is 0, and the tag it returns
SPACE = 32
HYPHEN = 45
WIRING, SENT, RETURNED = {
    "string": (string_wiring, SPACE, HYPHEN),
    "not": (not_wiring, HYPHEN + 1, HYPHEN),
    "comment": (comment_wiring, HYPHEN + 1, HYPHEN),
    "return": (return_wiring, HYPHEN, SPACE),
    "local": (local_wiring, SPACE + 1, SPACE),
}[FORM]

wired = make_hw_func_from_interface_func(WIRING)


@MAIN
def main():
    r = wired(
        chan_if_t.fwd_t(chan_if_t.stream_t(data=0, valid=1)),
        0,
        chan_if_t.fb_t(ready=1),
    )
    returned: uint8_t = r.tag[1]
    sim_print(f"sent {r.out_if.stream.data}, returned {returned}")
    sim_assert(r.out_if.stream.data == SENT, "an argument lost its spaces")
    sim_assert(returned == RETURNED, "a returned string lost its spaces")
    sim_finish()
