// Machine-mode traps and CSR behavior beyond the upstream rv32mi tests.
#include "riscv_test.h"
#include "test_macros.h"

RVTEST_RV32M
RVTEST_CODE_BEGIN

// The p environment uses t5 and t6 on trap entry. Keep the expected cause,
// faulting PC, resume PC and the handler's completion flag in s0 through s3.
.macro expect_trap cause, fault_pc, resume_pc
    li s0, \cause
    la s1, \fault_pc
    la s2, \resume_pc
    li s3, 0
.endm

.macro check_trap
    beqz s3, fail
    li s0, -1
.endm

    li TESTNUM, 2
    expect_trap CAUSE_FETCH_ACCESS, dmem_word, after_fetch
    jr s1
after_fetch:
    check_trap

    li TESTNUM, 3
    li t0, 0x20000000  // Gap between IMEM and DMEM.
    li a1, 123
    expect_trap CAUSE_LOAD_ACCESS, load_gap, after_load_gap
load_gap:
    lw a1, 0(t0)
after_load_gap:
    check_trap
    li t0, 123
    bne a1, t0, fail

    li TESTNUM, 4
    la t0, tohost
    expect_trap CAUSE_LOAD_ACCESS, load_mmio, after_load_mmio
load_mmio:
    lw a1, 8(t0)  // Inside MMIO but unclaimed by the device.
after_load_mmio:
    check_trap
    li t0, 123
    bne a1, t0, fail

    // The unclaimed store traps precisely and never writes the mailbox.
    li TESTNUM, 10
    la t0, tohost
    li a2, 0
    expect_trap CAUSE_STORE_ACCESS, store_mmio, after_store_mmio
store_mmio:
    sw zero, 8(t0)
after_store_mmio:
    addi a2, a2, 1
    check_trap
    li t1, 1
    bne a2, t1, fail

    li TESTNUM, 5
    la t0, __stacktop
    expect_trap CAUSE_STORE_ACCESS, store_past_dmem, after_store
store_past_dmem:
    sw zero, 0(t0)
after_store:
    check_trap
    la t0, dmem_word
    lw t1, 0(t0)
    li t0, 123
    bne t1, t0, fail

    li TESTNUM, 6
    csrsi mstatus, MSTATUS_MIE
    expect_trap CAUSE_BREAKPOINT, breakpoint, after_break
breakpoint:
    ebreak
after_break:
    check_trap
    csrr t0, mstatus
    andi t0, t0, MSTATUS_MIE | MSTATUS_MPIE
    li t1, MSTATUS_MIE | MSTATUS_MPIE
    bne t0, t1, fail

    li TESTNUM, 7
    expect_trap CAUSE_ILLEGAL_INSTRUCTION, write_hartid, after_write_hartid
write_hartid:
    csrw mhartid, zero
after_write_hartid:
    check_trap
    csrr a1, mhartid
    bnez a1, fail
    csrrsi a1, mhartid, 0
    bnez a1, fail

    li TESTNUM, 8
    expect_trap CAUSE_ILLEGAL_INSTRUCTION, read_satp, after_read_satp
read_satp:
    csrr a1, satp
after_read_satp:
    check_trap
    wfi

    li TESTNUM, 9
    la t0, trap_vector
    ori t1, t0, 3
    csrw mtvec, t1
    csrr t1, mtvec
    bne t0, t1, fail
    ori t1, t0, 3
    csrw mepc, t1
    csrr t1, mepc
    bne t0, t1, fail

    RVTEST_PASS
fail:
    RVTEST_FAIL

    .align 2
mtvec_handler:
    csrr t3, mcause
    bne t3, s0, fail
    csrr t4, mepc
    bne t4, s1, fail
    li t4, CAUSE_BREAKPOINT
    bne t3, t4, 1f
    csrr t3, mstatus
    andi t3, t3, MSTATUS_MIE | MSTATUS_MPIE
    li t4, MSTATUS_MPIE
    bne t3, t4, fail
1:
    csrw mepc, s2
    li s3, 1
    mret
RVTEST_CODE_END

    .data
RVTEST_DATA_BEGIN
dmem_word:
    .word 123
RVTEST_DATA_END
