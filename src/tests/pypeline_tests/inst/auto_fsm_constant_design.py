"""Design under test for issue #493, constants that `AUTO_FSM` can't write back as source.

`AUTO_FSM`, `AUTO_COMB_AREA_OPT` and `AUTO_COMB_DELAY_OPT` generate Pypeline source for
the function they are given, and stop on a constant whose text isn't an integer: the
zero that a struct or array local starts from, and an enum member. Native simulation
runs every form.

-D FORM=unwritten  a struct field that is never written
-D FORM=branch     a struct field written only inside an `if`
-D FORM=enum       a comparison with an enum member
-D FORM=area       `unwritten`, through AUTO_COMB_AREA_OPT
"""

from pypeline import *

FORM = param("FORM", "unwritten", choices=("unwritten", "branch", "enum", "area"))


@enum
class op_t:
    ADD = 0
    MUL = 1


@struct
class request_t(NamedTuple):
    op: op_t
    a: uint8_t


@struct
class result_t(NamedTuple):
    value: uint8_t
    extra: uint8_t


@hw_func
def compute(request: request_t) -> result_t:
    result: result_t
    result.value = request.a * request.a
    if FORM == "branch":
        if request.a == 0:
            result.extra = 7
    elif FORM == "enum":
        result.extra = 1
        if request.op == op_t.MUL:
            result.extra = 2
    return result


EXTRA = 2 if FORM == "enum" else 0
optimized = AUTO_COMB_AREA_OPT(compute) if FORM == "area" else AUTO_FSM(compute)


@MAIN(25.0)
def main():
    count: Reg[uint8_t]
    request: request_t = request_t(op=op_t.MUL, a=3)
    result: result_t
    done: uint1_t
    if FORM == "area":
        result = optimized(request)
        done = 1
    else:
        out = optimized(optimized.in_stream_t(data=request, valid=count == 0))
        result = out.data
        done = out.valid
    if done:
        sim_print(f"{result.value} {result.extra}", debug=True)
        sim_assert(result.value == 9, "value")
        sim_assert(result.extra == EXTRA, "extra")
        sim_finish()
    count += 1
