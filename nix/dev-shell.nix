# Development and test environment for PypelineC contributors. Enter it from the
# repository root:
#
#   nix-shell nix/dev-shell.nix
#   python3 src/tests/pypeline_tests/run_all.py --category elab --category unit -j 4
#
# NOT YET EVALUATED: this file was written without Nix at hand and has never been run.
# If you use Nix, please try it, and report what fails (or what works) in a GitHub
# Discussion (https://github.com/JulianKemmerer/PipelineC/discussions), or send a pull
# request with the fix. Open questions: whether nixpkgs' cocotb works with the suite
# (it is run with cocotb 2.1.0), and whether the RISC-V cross gcc below builds the
# firmware (-march=rv32i -mabi=ilp32).
#
# It is separate from default.nix and nix/package.nix, which package pypelinec for
# users, and is not named shell.nix, so a bare `nix-shell` keeps using default.nix.
{
  pkgs ? import <nixpkgs> { },
}:

let
  # Python packages the test suite needs beyond pypelinec's own
  # (docs/pypeline_TESTS.md#running). pyrtl is left out: nix/package.nix builds its
  # own copy, and the pyrtl categories need it.
  python = pkgs.python3.withPackages (ps: [
    ps.setuptools
    ps.pyparsing
    ps.cocotb # --cocotb tests (native_vs_vhdl_sim)
    ps.numpy # PDW, VGA and NCO tests
    ps.matplotlib # FIR testbench plots
    ps.pytest # cocotb's test runner
  ]);
  # Bare-metal RISC-V gcc for the RISC-V firmware tests. Its target triple is
  # riscv32-none-elf, so RISCV_GCC below points the firmware helper at it.
  riscvGcc = pkgs.pkgsCross.riscv32-embedded.buildPackages.gcc;
in
pkgs.mkShell {
  packages = [
    python
    pkgs.ghdl
    pkgs.yosys
    pkgs.yosys-ghdl
    pkgs.nextpnr
    pkgs.verilator
    pkgs.gcc # cpp for the C front end
    pkgs.ruff # CONTRIBUTING.md: format the lines you change
    riscvGcc
  ];
  shellHook = ''
    export PATH="$PWD/src:$PATH"
    export PYPELINEC_YOSYS_GHDL_PLUGIN="${pkgs.yosys-ghdl}/share/yosys/plugins/ghdl.so"
    export RISCV_GCC="${riscvGcc}/bin/riscv32-none-elf-gcc"
  '';
}
