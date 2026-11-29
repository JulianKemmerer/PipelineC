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

    uint32_t value = pattern(FIFO_CAPACITY);
    if (try_write_handshake(&mm_fifo_in->fifo_in, &mm_fifo_in->fifo_in_valid,
                            &value, sizeof(value)))
        return 1;

    for (unsigned i = 0; i < FIFO_CAPACITY; ++i) {
        mm_handshake_read(&value, fifo_out);
        if (value != pattern(i))
            return i + 2;
    }

    int success;
    mm_handshake_try_read(&success, &value, fifo_out);
    return success ? FIFO_CAPACITY + 2 : 0;
}
