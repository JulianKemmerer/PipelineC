/* Toggle the four LEDs every BLINK_CYCLES CPU cycles, forever.
 * The GPIO device exports BLINK_CYCLES through mem_map.h. */

#include "mem_map.h"

int main(void)
{
    uint32_t start = mm_clock->cpu_clock;
    uint8_t pattern = 0;
    for (;;) {
        while ((uint32_t)(mm_clock->cpu_clock - start) < BLINK_CYCLES) {}
        start = mm_clock->cpu_clock;
        pattern ^= 15u;
        mm_gpio->ctrl.led = pattern;
    }
}
