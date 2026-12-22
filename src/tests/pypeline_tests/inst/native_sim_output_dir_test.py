"""native_sim registrations that run pypelinec pass it an output folder (#459).

Without --out_dir, pypelinec writes ./pipelinec_output_<file>_<pid>, relative to
the directory run_all.py was started from. A design that exports host software
types (pdw_tb) leaves that folder behind.

Registered in known_issues_tests.py.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import PYPELINEC
from native_sim_tests import get_tests

missing = [
    test.name
    for test in get_tests()
    if test.cmd[0] == PYPELINEC
    and not test.needs_out_dir
    and "--out_dir" not in map(str, test.cmd)
]
assert not missing, f"native_sim registrations with no output folder: {missing}"
