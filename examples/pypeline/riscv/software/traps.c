/* Take one ECALL through a C trap handler. Needs the core's traps
 * (WITH_TRAPS). main returns 0 when the handler ran once, saw an environment
 * call, and returned past the ECALL. */

#include <stdint.h>

#ifndef WITH_TRAPS
#error "traps.c needs a build with traps (WITH_TRAPS=1)"
#endif

static volatile uint32_t trap_count;
static volatile uint32_t trap_cause;

// A trap sends the PC to mtvec. GCC saves the interrupted registers and
// emits mret, which resumes at the address saved in mepc.
static void __attribute__((interrupt("machine"))) trap_handler(void) {
    uint32_t cause, epc;
    asm volatile("csrr %0, mcause" : "=r"(cause));
    asm volatile("csrr %0, mepc" : "=r"(epc));
    trap_cause = cause;
    ++trap_count;
    // ECALL saves its own address. Skip that four-byte instruction on return.
    asm volatile("csrw mepc, %0" : : "r"(epc + 4));
}

int main(void) {
    asm volatile("csrw mtvec, %0" : : "r"((uintptr_t)trap_handler) : "memory");
    asm volatile("ecall" : : : "memory");
    // Exception cause 11 is an environment call from machine mode.
    return trap_count == 1 && trap_cause == 11 ? 0 : 1;
}
