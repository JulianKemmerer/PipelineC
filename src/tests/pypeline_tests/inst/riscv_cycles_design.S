// The sample in docs/cpu_planning.md#measuring-and-testing covers dependencies,
// control flow, every load/store width and trapping instructions.
    .text
    .globl _start
_start:
    // The handler advances past each fault and returns.
    la t0, handler
    csrw mtvec, t0
    // A dependent instruction sees the preceding register write.
    addi x1, x1, 1
    addi x2, x1, 0
    li t2, 1
    bne x2, t2, fail
    // A taken branch skips a failure.
    beq x0, x0, 1f
    j fail
1:
    // A call and indirect return preserve the link.
    jal ra, stub
    // A word store and load agree.
    li t0, DMEM_BASE
    sw x2, 0(t0)
    lw t1, 0(t0)
    bne t1, x2, fail
    // Signed and unsigned byte and halfword loads preserve each stored value.
    li t1, 0x80
    sb t1, 1(t0)
    li t1, 0x8001
    sh t1, 2(t0)
    lb t1, 1(t0)
    li t2, -128
    bne t1, t2, fail
    lbu t1, 1(t0)
    li t2, 128
    bne t1, t2, fail
    lh t1, 2(t0)
    li t2, -32767
    bne t1, t2, fail
    lhu t1, 2(t0)
    li t2, 32769
    bne t1, t2, fail
    // A misaligned load traps with cause 4.
    lw t1, 1(t0)
    csrr t1, mcause
    li t2, 4
    bne t1, t2, fail
    // A misaligned JALR traps with cause 0 and does not write its link.
    li x6, 0x55
    la t4, aligned_target
    jalr x6, 2(t4)
    li t2, 0x55
    bne x6, t2, fail
    csrr t1, mcause
    bne t1, x0, fail
    // ECALL returns at the following instruction.
    ecall
    csrr t1, mcause
    li t2, 11
    bne t1, t2, fail
    // Report success.
    li t0, TOHOST
    li t1, 1
    sw t1, 0(t0)
1:  j 1b
fail:
    li t0, TOHOST
    li t1, 3
    sw t1, 0(t0)
1:  j 1b
stub:
    jalr x0, 0(ra)
    .align 2
aligned_target:
    j fail
handler:
    csrr t3, mepc
    addi t3, t3, 4
    csrw mepc, t3
    mret
