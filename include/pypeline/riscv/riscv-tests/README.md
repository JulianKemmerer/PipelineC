# RISC-V ISA test sources

The 42 assembly files under `isa/rv32ui`, their 42 includes under
`isa/rv64ui`, the 16 files under `isa/rv32mi`, their includes under
`isa/rv64mi` and `isa/rv64si`, and `isa/macros/scalar/test_macros.h` come verbatim from
[riscv-tests at 3df703cd](https://github.com/riscv-software-src/riscv-tests/tree/3df703cd).
They carry the upstream [BSD license](LICENSE). The physical test environment
(`env/p/riscv_test.h` and `env/encoding.h`) comes verbatim from
[riscv-test-env at 6de71edb](https://github.com/riscv/riscv-test-env/tree/6de71edb)
and carries its own [BSD license](env/LICENSE).
The single-cycle core uses the physical environment with traps enabled and its
own [trap-free test environment](../test_env/riscv_test.h) otherwise.
