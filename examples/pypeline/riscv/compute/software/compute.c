/* Write each operand to the compute device's control registers and read
 * the byte-reversed value from its status registers on the next instruction.
 * main returns 0 on success, or the 1-based index of the first wrong result. */

#include "mem_map.h"

static uint32_t reference_byte_swap(uint32_t operand)
{
    return ((operand & 0x000000ffu) << 24) |
           ((operand & 0x0000ff00u) << 8) |
           ((operand & 0x00ff0000u) >> 8) |
           ((operand & 0xff000000u) >> 24);
}

int main(void)
{
    static const uint32_t operands[] = {
        0, 1, 0x80000000u, 0x55555555u, 0xf1230248u, UINT32_MAX, 0x12345678u,
    };
    for (unsigned i = 0; i < sizeof(operands) / sizeof(operands[0]); ++i) {
        uint32_t operand = operands[i];
        uint32_t expected = reference_byte_swap(operand);
        mm_compute->ctrl.operand = operand;
        uint32_t actual = mm_compute->status.swapped;
        if (actual != expected)
            return i + 1;
    }
    return 0;
}
