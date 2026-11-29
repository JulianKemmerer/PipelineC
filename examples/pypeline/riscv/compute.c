#include "mem_map.h"

static unsigned reference_popcount(uint32_t operand)
{
    unsigned count = 0;
    while (operand) {
        operand &= operand - 1u;
        ++count;
    }
    return count;
}

int main(void)
{
    static const uint32_t operands[] = {
        0, 1, 0x80000000u, 0x55555555u, 0xf1230248u, UINT32_MAX,
    };
    for (unsigned i = 0; i < sizeof(operands) / sizeof(operands[0]); ++i) {
        uint32_t operand = operands[i];
        unsigned expected = reference_popcount(operand);
        mm_compute->operand = operand;
        unsigned actual = mm_compute_status->popcount;
        if (actual != expected)
            return i + 1;
    }
    return 0;
}
