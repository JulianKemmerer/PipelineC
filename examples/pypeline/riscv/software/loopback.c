/* Fill the loopback through the fifo_in handshake register, then drain it
 * through fifo_out. FIFO_CAPACITY, defined by soc.py from fifo_loopback.py,
 * counts the FIFO's entries and the two handshake registers. main returns 0
 * on success, or the number of the check that failed. */

#include "mem_map.h"

static uint32_t pattern(unsigned index)
{
    return 0x51020304u + index * 0x01122334u;
}

int main(void)
{
    for (unsigned i = 0; i < FIFO_CAPACITY; ++i) {
        uint32_t value = pattern(i);
        mm_handshake_write(fifo_in, &value);
    }

    /* Every slot is full, so one more write must fail. */
    int success;
    uint32_t value = pattern(FIFO_CAPACITY);
    mm_handshake_try_write(&success, fifo_in, &value);
    if (success)
        return 1;

    for (unsigned i = 0; i < FIFO_CAPACITY; ++i) {
        mm_handshake_read(&value, fifo_out);
        if (value != pattern(i))
            return i + 2;
    }

    /* Every value came back, so one more read must fail. */
    mm_handshake_try_read(&success, &value, fifo_out);
    return success ? FIFO_CAPACITY + 2 : 0;
}
