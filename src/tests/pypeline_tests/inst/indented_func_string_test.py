# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Regression test for #421: a called function defined at an indented level,
with a multi-line string whose lines start left of its def.

Elaboration, native simulation's Reg rewrite and the interface generator
re-parse a function from its source (pypeline.parse_func_source). Re-parsing
dedented source failed here: textwrap.dedent removes only the whitespace
common to every line, a string's lines included, so the def stayed indented
and ast.parse stopped with "IndentationError: unexpected indent". One form
per -D FORM=..., since the first error ends the run:

- if_block (default): a raw vhdl() function under a module-level if, the way
  a module picks a part's primitive.
- factory: the same function made inside a factory function.
- docstring: a plain Python function under a module-level if whose docstring
  continues at column 0. Not specific to vhdl().
- stateful: the docstring form with Reg state, for native simulation. The Reg
  rewrite (pypeline._build_reg_sim_func) skipped a function it could not
  parse and ran the body untransformed, which stopped with
  "UnboundLocalError: cannot access local variable 'last'".

Build the first three --comb --no_synth; run stateful with --sim --comb --run 3.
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
    # ruff format would re-indent the docstring's column-0 line.
    # fmt: off
    @hw_func
    def inv(a: uint1_t) -> uint1_t:
        """Inverts a.
Continued at column 0."""
        return ~a
    # fmt: on

elif FORM == "stateful":
    # ruff format would re-indent the docstring's column-0 line.
    # fmt: off
    @hw_func
    def inv(a: uint1_t) -> uint1_t:
        """Inverts a, one cycle late.
Continued at column 0."""
        last: Reg[uint1_t]
        rv = last
        last = ~a
        return rv
    # fmt: on

else:
    raise ValueError(f"FORM={FORM!r}: give if_block, factory, docstring or stateful")


@MAIN(100.0)
def top():
    r: Reg[uint1_t]
    LED = r
    r = inv(r)
