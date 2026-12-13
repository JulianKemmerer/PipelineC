# pyright: reportInvalidTypeForm=none
# pyright: reportUndefinedVariable=none
"""Known issue: register_inferred_ops(cmp=True) stops every build that compares.

register_inferred_ops's docstring, and pypeline_DESIGN.md's soft-operator section,
offer it as the escape hatch that pins operators back to the built-in inferred
path. Its cmp flag pins GT, GTE, LT and LTE to INFERRED. But integer comparisons
have no inferred lowering: they are among the families that only the default soft
operators build (pypeline_DESIGN.md#default-replacements-for-c-generated-operators).
So the pinned `a < b` reaches LOGIC.PYPELINE_NO_SW_LIB_GUARD, and the build stops
with "Pypeline build reached the C-code-generation/cpp/pycparser path for
'BIN_OP_LT_uint32_t_uint32_t' -- this should be unreachable from Pypeline."

The intended behavior is the docstring's: the comparison is built as the HDL
operator, which on the iCE40 maps to the carry chain. Build --comb --no_synth.
While the bug is present the build exits nonzero; once fixed it succeeds.
"""

from pypeline import *

from operators.soft import register_inferred_ops

register_inferred_ops(cmp=True)


@MAIN
def main(a: uint32_t, b: uint32_t) -> uint1_t:
    return a < b
