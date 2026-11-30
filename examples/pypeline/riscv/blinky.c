/* Toggle the four LEDs every blink_cycles CPU cycles, forever. */

#include "mem_map.h"

int main(void)
{
    uint32_t start = mm_board->cpu_clock;
    uint32_t interval = mm_board->blink_cycles;
    uint8_t pattern = 0;
    for (;;) {
        while ((uint32_t)(mm_board->cpu_clock - start) < interval) {}
        start = mm_board->cpu_clock;
        pattern ^= 15u;
        mm_leds->led = pattern;
    }
}
