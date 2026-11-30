/* The default demo. With traps, take one ECALL through a C trap handler.
 * Then compute a checksum from a table, a string, initialized and zeroed
 * globals and libgcc division. main returns 0 when everything matches. */

#include <stdint.h>

static const uint32_t table[] = {3, 1, 4, 1, 5, 9, 2, 6};
static const char msg[] = "Hello from Pypeline CPU!";
static volatile uint32_t bss_counter;
static volatile uint32_t data_seed = 12345;

#ifdef WITH_TRAPS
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
#endif

uint32_t checksum(void) {
    uint32_t sum = data_seed;
    for (unsigned i = 0; i < 8; ++i) {
        sum = sum * 31 + table[i] / 3 + table[i] % 3;
        ++bss_counter;
    }
    for (const char *p = msg; *p; ++p)
        sum ^= (uint32_t)*p << (bss_counter & 7);
    return sum;
}

int main(void) {
#ifdef WITH_TRAPS
    asm volatile("csrw mtvec, %0" : : "r"((uintptr_t)trap_handler) : "memory");
    asm volatile("ecall" : : : "memory");
    // Exception cause 11 is an environment call from machine mode.
    if (trap_count != 1 || trap_cause != 11)
        return 1;
#endif
    // Reference: compile checksum() for the host and print its uint32_t result.
    return checksum() == 0x784d8099u ? 0 : 1;
}
