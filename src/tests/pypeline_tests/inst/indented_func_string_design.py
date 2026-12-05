# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue: a called function defined at an indented level cannot be
elaborated when a multi-line string in its body has lines further left than
its def.

PY_TO_LOGIC._elaborate_live_func re-parses each called function from
inspect.getsource(), after textwrap.dedent(). dedent removes only the
whitespace common to every line, and a multi-line string's lines count too:
one starting at column 0 leaves the def indented, and ast.parse stops with
"IndentationError: unexpected indent". Raw vhdl() text written from column 0
is the usual case. One form per -D FORM=..., since the first error ends the
run:

- if_block (default): a raw vhdl() function under a module-level if, the way
  a module picks a part's primitive.
- factory: the same function made inside a factory function.
- docstring: a plain Python function under a module-level if whose docstring
  continues at column 0. Not specific to vhdl().
- stateful: the docstring form with Reg state, for native simulation. Its Reg
  rewrite (the re-parse in pypeline._build_reg_sim_func) gives up on the
  SyntaxError and runs the body untransformed, which stops with
  "UnboundLocalError: cannot access local variable 'last'".

Build the first three --comb --no_synth: while the bug is present elaboration
stops with the IndentationError; once fixed it writes the VHDL. Run stateful
with --sim --comb --run 3: native simulation runs the other forms' designs.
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
