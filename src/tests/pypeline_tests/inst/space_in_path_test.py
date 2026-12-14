#!/usr/bin/env python3
"""Known issue #451: a space in the output directory path breaks the build.

SYN.GET_VHDL_FILES_TCL_TEXT_AND_TOP returns the VHDL file list as one string
of paths separated by spaces, and its readers split it on whitespace
(SYN.CHECK_VHDL_FILES_CONSISTENCY, GHDL's response file in the cocotb run) or
paste it into tool scripts unquoted, so a path holding a space names files that
don't exist. Each --form puts the space in the output path another way:

  out_dir          builds and simulates space_in_path_design.py through cocotb
                   and GHDL with --out_dir "<out_dir>/out dir". Needs GHDL.
  default_out_dir  copies the design to "space in path.py" and builds it with
                   --comb --no_synth and no --out_dir, so the default output
                   directory, pipelinec_output_<file name>_<pid>, holds it.

Exits 1 while the bug is present (registered expect_fail in
known_issues_tests.py), 0 once the form builds. A build that fails for another
reason fails too, so read the log for "vhdl_files.txt references a missing
file".
"""

import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PYPELINEC = os.path.join(HERE, "..", "..", "..", "pypelinec")
DESIGN = os.path.join(HERE, "space_in_path_design.py")


def main():
    form = sys.argv[sys.argv.index("--form") + 1]
    out_dir = sys.argv[sys.argv.index("--out_dir") + 1]
    if form == "out_dir":
        cwd = out_dir
        args = [DESIGN, "--sim", "--comb", "--cocotb", "--ghdl", "--run", "3"]
        args += ["--out_dir", os.path.join(out_dir, "out dir")]
    elif form == "default_out_dir":
        cwd = os.path.join(out_dir, "work")
        os.makedirs(cwd, exist_ok=True)
        src = os.path.join(cwd, "space in path.py")
        shutil.copyfile(DESIGN, src)
        args = [src, "--comb", "--no_synth"]
    else:
        print(f"unknown --form {form}")
        return 2
    print("running in", cwd, ":", args, flush=True)
    returncode = subprocess.run([sys.executable, PYPELINEC] + args, cwd=cwd).returncode
    if returncode != 0:
        print(f"FAIL: the build exited {returncode} with a space in the output path")
        return 1
    print("PASS: the build succeeded with a space in the output path")
    return 0


if __name__ == "__main__":
    sys.exit(main())
