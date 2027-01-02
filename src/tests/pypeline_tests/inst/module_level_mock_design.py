# pyright: reportInvalidTypeForm=none
"""A mock object at module level ends elaboration with "RecursionError: maximum recursion
depth exceeded", though no hardware uses it.

PY_TO_LOGIC._discover_structs_from_module looks for struct types among the public names
of the design and of each module that it imports a name from. For an array type it goes
on with the element type, `_elem_ctype`. A mock object answers any name with another mock
object, that one does too, and the search never ends. FORM says where the object is:

- import: `from unittest.mock import patch` makes the elaborator look through
  unittest.mock, whose `call` is such an object;
- object: a MagicMock of the design's own.

Both should build: native simulation runs them, and top() is a plain adder.
"""

from pypeline import *

FORM = param("FORM", "import")

if FORM == "import":
    from unittest.mock import patch
else:
    from unittest import mock

    fake = mock.MagicMock()


@MAIN
def top(x: uint8_t) -> uint8_t:
    return x + 1
