# Development and test environment for PypelineC contributors and coding agents.
# Enter it from the repository root:
#
#   nix-shell nix/dev-shell.nix
#   python3 src/tests/pypeline_tests/run_all.py --category elab --category unit -j 4
#
# Provides Python 3 with the test dependencies (setuptools, pyparsing, pyrtl,
# cocotb, numpy, matplotlib, pytest), GHDL, Yosys + ghdl plugin, nextpnr,
# Verilator, gcc/cpp, ruff, and bare-metal riscv32-none-elf-gcc + binutils.
# Also works alongside a host OSS CAD Suite install: PATH tools keep priority
# over the default OSS_CAD_SUITE fallback unless OSS_CAD_SUITE is explicitly set.
#
# It is separate from default.nix and nix/package.nix, which package pypelinec for
# users, and is not named shell.nix, so a bare `nix-shell` keeps using default.nix.
{
  pkgs ? import <nixpkgs> { },
}:

let
  pyrtl = pkgs.python3.pkgs.buildPythonPackage rec {
    pname = "pyrtl";
    version = "0.11.3";
    pyproject = true;

    src = pkgs.fetchPypi {
      inherit pname version;
      hash = "sha256-F+2L55HPe1N7FuhWRlonSeB8FArOgVu54QATKn/0Otk=";
    };

    build-system = with pkgs.python3.pkgs; [
      hatchling
      hatch-vcs
    ];
    dependencies = [ pkgs.python3.pkgs.pyparsing ];
    doCheck = false;
    pythonImportsCheck = [ "pyrtl" ];
  };

  # Python packages pypelinec and the test suite need (docs/pypeline_TESTS.md#running).
  python = pkgs.python3.withPackages (ps: [
    ps.setuptools
    ps.pyparsing
    pyrtl
    ps.cocotb # --cocotb tests (native_vs_vhdl_sim)
    ps.numpy # PDW, VGA and NCO tests
    ps.matplotlib # FIR testbench plots
    ps.pytest # cocotb's test runner
  ]);
  # Bare-metal RISC-V gcc for the RISC-V firmware tests. Its target triple is
  # riscv32-none-elf, so RISCV_GCC below points the firmware helper at it.
  # Note: nixpkgs' riscv32-embedded ships an ilp32d libgcc.a, so firmware that
  # links libgcc helpers (e.g. integer division) under -march=rv32i -mabi=ilp32
  # needs a soft-float/multilib gcc such as riscv64-unknown-elf-gcc.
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
