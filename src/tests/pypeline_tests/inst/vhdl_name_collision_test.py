"""Known issue #456: two names of one scope that become one VHDL name are
accepted: struct fields or global wires that differ only in case, and locals,
struct fields or global wires that are equal once made legal VHDL (x and x_).

VHDL identifiers ignore case, and Pypeline makes a name legal VHDL by
normalizing its underscores (_sanitize_vhdl_name). Elaboration rejects two
locals or two parameters whose names differ only in case (PY_TO_LOGIC._hw_name:
"VHDL identifiers are case-insensitive"), but:

- two fields of one struct, or two global wires, that differ only in case
  elaborate, native simulation runs them as two names, and GHDL rejects the
  record VHDL writes for them (c_structs_pkg.pkg.vhd or
  global_wires_pkg.pkg.vhd: 'identifier "rx_count" already used for a
  declaration'). A MemoryMap's device names become fields of its records, so
  add("Uart", ...) beside add("uart", ...) reaches this form;
- two locals, struct fields or global wires equal after normalizing (x and x_)
  become one VHDL variable, record element or wire, with at most an
  "auto-mangled" warning: the hardware reads the last value written to either
  name where native simulation keeps two, so it computes something else.

The intended behavior is the rule case-only locals follow: an error naming both
names, before any VHDL is written (and saying that VHDL identifiers are
case-insensitive, when they differ only in case). Each --form parses one design
in process (PY_TO_LOGIC.PARSE_FILE) and asserts that error, whether @struct
raises it where the struct is declared or elaboration does:

- case_fields: a @struct with the fields rx_count and RX_COUNT;
- case_wires: the global wires tx_level and TX_LEVEL;
- sanitized_locals: the locals x and x_;
- sanitized_fields: a @struct with the fields rx_count and rx_count_;
- sanitized_wires: the global wires tx_level and tx_level_.

Registered in known_issues_tests.py as vhdl_name_collision_{form}_known_issue
with expect_fail=True, one registration per form, so fixing one shows up as an
XPASS. Inventory: issues_inventory.md#issue-456
"""

import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import PY_TO_LOGIC

# form -> (the two names, the design declaring them)
DESIGNS = {
    "case_fields": (
        ("rx_count", "RX_COUNT"),
        """
from pypeline import *

@struct
class counts_t(NamedTuple):
    rx_count: uint8_t
    RX_COUNT: uint8_t

@MAIN
def m(a: uint8_t) -> counts_t:
    o: counts_t
    o.rx_count = a
    o.RX_COUNT = a + 1
    return o
""",
    ),
    "case_wires": (
        ("tx_level", "TX_LEVEL"),
        """
from pypeline import *

tx_level: Wire[uint8_t]
TX_LEVEL: Wire[uint8_t]

@MAIN
def m(a: uint8_t) -> uint8_t:
    tx_level = a
    TX_LEVEL = a + 1
    return tx_level + TX_LEVEL
""",
    ),
    "sanitized_locals": (
        ("x", "x_"),
        """
from pypeline import *

@MAIN
def m(a: uint8_t) -> uint8_t:
    x: uint8_t = a
    x_: uint8_t = a + 1
    return x + x_
""",
    ),
    "sanitized_fields": (
        ("rx_count", "rx_count_"),
        """
from pypeline import *

@struct
class counts_t(NamedTuple):
    rx_count: uint8_t
    rx_count_: uint8_t

@MAIN
def m(a: uint8_t) -> counts_t:
    o: counts_t
    o.rx_count = a
    o.rx_count_ = a + 1
    return o
""",
    ),
    "sanitized_wires": (
        ("tx_level", "tx_level_"),
        """
from pypeline import *

tx_level: Wire[uint8_t]
tx_level_: Wire[uint8_t]

@MAIN
def m(a: uint8_t) -> uint8_t:
    tx_level = a
    tx_level_ = a + 1
    return tx_level + tx_level_
""",
    ),
}


def main():
    form = sys.argv[sys.argv.index("--form") + 1]
    (first, second), design = DESIGNS[form]
    with tempfile.TemporaryDirectory(prefix="vhdl_name_collision_") as tmpdir:
        path = Path(tmpdir) / f"{form}.py"
        path.write_text(design)
        try:
            PY_TO_LOGIC.PARSE_FILE(str(path))
        except Exception as e:
            msg = str(e)
            named = all(re.search(rf"\b{n}\b", msg) for n in (first, second))
            case_only = first.lower() == second.lower()
            if named and (not case_only or "case" in msg.lower()):
                print(f"PASS {form}: {msg}")
                return
            raise AssertionError(
                f"{form}: expected an error naming {first!r} and {second!r} as "
                f"names VHDL doesn't tell apart, got: {msg}"
            ) from e
    raise AssertionError(
        f"{form}: {first!r} and {second!r} become one VHDL name, but the design "
        f"elaborated"
    )


if __name__ == "__main__":
    main()
