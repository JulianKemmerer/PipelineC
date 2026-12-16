# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""A nested function can have multi-line strings starting left of its def.

Build the if_block, factory and docstring cases with --comb --no_synth. The
first two inline raw VHDL and the third has an outdented docstring. Run the
stateful case with --sim --comb --run 3 to exercise the native Reg rewrite.
"""

from pypeline import *

FORM = param("FORM", "if_block", help="if_block, factory, docstring or stateful")

LED: Output[uint1_t]

if FORM == "if_block":

    @hw_func
    def inv(a: uint1_t) -> uint1_t:
        vhdl("""
return_output <= not a;
""")

elif FORM == "factory":

    def make_inv():
        @hw_func
        def inv(a: uint1_t) -> uint1_t:
            vhdl("""
return_output <= not a;
""")

        return inv

    inv = make_inv()

elif FORM == "docstring":

    @hw_func
    def inv(a: uint1_t) -> uint1_t:
        """Inverts a.
Continued at column 0."""
        return ~a

elif FORM == "stateful":

    @hw_func
    def inv(a: uint1_t) -> uint1_t:
        """Inverts a, one cycle late.
Continued at column 0."""
        last: Reg[uint1_t]
        rv = last
        last = ~a
        return rv

else:
    raise ValueError(f"FORM={FORM!r}: give if_block, factory, docstring or stateful")


@MAIN(100.0)
def top():
    r: Reg[uint1_t]
    LED = r
    r = inv(r)
