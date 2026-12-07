/* Show the switches XOR the buttons on the four LEDs, forever. */

#include "mem_map.h"

int main(void)
{
    for (;;)
        mm_gpio->ctrl.led = mm_gpio->status.switches ^ mm_gpio->status.buttons;
}
