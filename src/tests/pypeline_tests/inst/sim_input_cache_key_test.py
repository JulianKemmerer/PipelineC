# pyright: reportInvalidTypeForm=none
"""Known issue #355: a @sim_input's once-per-cycle result cache is keyed by the
function alone, so its calls in one cycle all get the first call's result.
Two forms, each checked against what a call gives when every call site is its
own once-per-cycle process:
- arguments: sample(0) and sample(1) in one cycle both return sample(0)'s value;
- Reg state: count() keeps a Reg and is called at two sites, one of them only
  in odd cycles, where it comes first. Only the call that runs the body
  advances its site's register, so the site called every cycle repeats a
  count after each odd cycle.
Each form's mismatches are recorded and an @final(sim) hook fails the run if
either has any, so the log reports both forms. Registered in known_issues as
an expected failure. Run only via the multi-MAIN runner
(pypeline_sim.py sim_input_cache_key_test.py --run N).
"""

import sys, os

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..")
)

from pypeline import (
    MAIN,
    Input,
    Reg,
    final,
    sim_finish,
    sim_input,
    sim_output,
    uint8_t,
)

CYCLES = 6

s0: Input[uint8_t]
s1: Input[uint8_t]
count_odd: Input[uint8_t]
count_every: Input[uint8_t]

# Mutable containers, not rebound module names: simulation-only bodies run
# against a detached snapshot of this module's globals.
_cycle = [0]  # the cycle running now; the checker advances it
_calls = {"odd": 0, "every": 0}  # each count() call site's calls so far
_mismatches = {"arguments": [], "Reg state": []}  # form -> what differed


@sim_input
def sample(k: uint8_t) -> uint8_t:
    return 10 + k


@sim_input
def count() -> uint8_t:
    calls: Reg[uint8_t]
    calls += 1
    return calls


@MAIN
def calls():
    cycle: Reg[uint8_t]
    s0 = sample(0)
    s1 = sample(1)
    if cycle[0] == 1:
        count_odd = count()
    count_every = count()
    cycle += 1


@MAIN
@sim_output
def check():
    c = _cycle[0]
    if (int(s0), int(s1)) != (10, 11):
        _mismatches["arguments"].append(
            f"cycle {c}: sample(0), sample(1) gave {int(s0)}, {int(s1)}"
        )
    sites = (
        (("odd", count_odd), ("every", count_every))
        if c % 2
        else (("every", count_every),)
    )
    for site, wire in sites:
        _calls[site] += 1
        if int(wire) != _calls[site]:
            _mismatches["Reg state"].append(
                f"cycle {c}: the {site}-cycle site's count() gave {int(wire)}, "
                f"its call {_calls[site]}"
            )
    _cycle[0] += 1
    if _cycle[0] == CYCLES:
        sim_finish()


@final(sim=True)
def report():
    for form, found in _mismatches.items():
        first = f", first: {found[0]}" if found else ""
        print(f"#355 {form} form: {len(found)} mismatch(es){first}")
    assert _cycle[0] == CYCLES, _cycle
    assert not any(_mismatches.values()), _mismatches
