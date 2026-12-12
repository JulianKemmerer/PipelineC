/* Fetch IMEM's last word and check DMEM's last word and its half-size alias.
 * Exercise every load and store width, calls and a checksum loop. This is the
 * measurement tops' firmware and the searches' tie-break program. It builds
 * with or without traps and takes one ECALL when traps are enabled. main
 * returns 0 on success. See ../../../../docs/cpu_planning.md#memories. */

#include <stdint.h>

#include "mem_map.h"

__asm__(
    ".section .imem_end,\"ax\",@progbits\n"
    ".globl imem_last_word\n"
    "imem_last_word: ret\n"
    ".previous\n");
void imem_last_word(void);

static int __attribute__((noinline)) check_far_words(volatile uint32_t *far,
                                                    volatile uint32_t *alias) {
    uint32_t saved_far = *far;
    uint32_t saved_alias = *alias;
    *far = 0x01234567u;
    *alias = 0x89abcdefu;
    uint32_t read_far = *far;
    uint32_t read_alias = *alias;

    // Only main's epilogue reads its saved return address, after we restore it.
    *far = saved_far;
    *alias = saved_alias;
    return read_far == 0x01234567u && read_alias == 0x89abcdefu;
}

static volatile uint32_t lanes = 0x12345678u;

static int check_load_store_widths(void) {
    volatile unsigned char *bytes = (volatile unsigned char *)&lanes;
    bytes[0] = 0x80;
    bytes[1] = 0x23;
    bytes[2] = 0x45;
    bytes[3] = 0x67;

    // Use both load instructions. GCC can turn a signed byte comparison
    // against a constant into lbu and compare the byte before sign extension.
    int32_t signed_byte;
    uint32_t unsigned_byte;
    __asm__ volatile("lb %0, 0(%2)\n"
                     "lbu %1, 0(%2)"
                     : "=&r"(signed_byte), "=r"(unsigned_byte)
                     : "r"(&lanes) : "memory");
    if (signed_byte != -128 || unsigned_byte != 128 || lanes != 0x67452380u)
        return 0;

    // Issue halfword operations on the word without aliasing it through a C
    // uint16_t pointer. The signed and unsigned loads read the same halfword.
    int32_t signed_half;
    uint32_t unsigned_half;
    __asm__ volatile("sh %1, 0(%0)\n"
                     "sh %2, 2(%0)"
                     : : "r"(&lanes), "r"(0x8123), "r"(0x4567) : "memory");
    __asm__ volatile("lh %0, 0(%2)\n"
                     "lhu %1, 0(%2)"
                     : "=&r"(signed_half), "=r"(unsigned_half)
                     : "r"(&lanes) : "memory");
    if (signed_half != -32477 || unsigned_half != 0x8123u ||
        lanes != 0x45678123u)
        return 0;

    lanes = 0xfedcba98u;
    return lanes == 0xfedcba98u;
}

static const uint32_t table[] = {3, 1, 4, 1, 5, 9, 2, 6};

static int check_checksum(void) {
    // Volatile reads keep the table in .rodata and the loads in the loop.
    const volatile uint32_t *words = table;
    uint32_t sum = 0x13579bdfu;
    for (unsigned i = 0; i < 8; ++i) {
        uint32_t word = words[i];
        sum = ((sum << 5) + (sum >> 3) - word) ^ word;
    }
    // Reference: run this uint32_t loop on the host and print its result.
    return sum == 0x97b0f582u;
}

#if WITH_TRAPS
static volatile uint32_t trap_count;
static volatile uint32_t trap_cause;

// GCC saves the interrupted registers and emits mret to resume at mepc.
static void __attribute__((interrupt("machine"))) trap_handler(void) {
    uint32_t cause, epc;
    __asm__ volatile("csrr %0, mcause" : "=r"(cause));
    __asm__ volatile("csrr %0, mepc" : "=r"(epc));
    trap_cause = cause;
    ++trap_count;
    // ECALL saves its own address. Resume after the four-byte instruction.
    __asm__ volatile("csrw mepc, %0" : : "r"(epc + 4));
}
#endif

int main(void) {
    imem_last_word();

    volatile uint32_t *far = (volatile uint32_t *)(DMEM_BASE_ADDR + DMEM_SIZE - 4);
    // Halfway down DMEM, clear of the static data and the stack. The two
    // addresses would alias if the top address bit were lost.
    volatile uint32_t *alias = far - DMEM_SIZE / 2 / sizeof(*far);
    if (!check_far_words(far, alias) || !check_load_store_widths() ||
        !check_checksum())
        return 1;

#if WITH_TRAPS
    __asm__ volatile("csrw mtvec, %0" : : "r"((uintptr_t)trap_handler) : "memory");
    __asm__ volatile("ecall" : : : "memory");
    // Exception cause 11 is an environment call from machine mode.
    if (trap_count != 1 || trap_cause != 11)
        return 1;
#endif
    return 0;
}
