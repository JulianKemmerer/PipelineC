#include "console.h"

int try_write_uart(uint8_t *data)
{
    return try_write_handshake(&mm_uart_tx->uart_tx, &mm_uart_tx->uart_tx_valid,
                               data, sizeof(*data));
}

int try_read_uart(uint8_t *data)
{
    return try_read_handshake(data, sizeof(*data), &mm_uart_rx->uart_rx,
                              &mm_uart_rx->uart_rx_valid);
}

int putchar(int value)
{
    uint8_t byte = (uint8_t)value;
    while (!try_write_uart(&byte)) {}
    return byte;
}

int puts(const char *text)
{
    while (*text) {
        putchar((uint8_t)*text++);
    }
    return putchar('\n');
}

int getchar(void)
{
    uint8_t byte;
    while (!try_read_uart(&byte)) {}
    return byte;
}

void print_dec(int32_t value)
{
    static const uint32_t powers[] = {
        1000000000, 100000000, 10000000, 1000000, 100000,
        10000, 1000, 100, 10, 1
    };
    uint32_t magnitude = (uint32_t)value;
    if (value < 0) {
        putchar('-');
        /* Unsigned negation handles INT32_MIN. */
        magnitude = 0u - magnitude;
    }

    int printing = 0;
    for (unsigned i = 0; i < sizeof(powers) / sizeof(powers[0]); ++i) {
        uint32_t power = powers[i];
        int digit = '0';
        while (magnitude >= power) {
            magnitude -= power;
            ++digit;
        }
        if (printing || digit != '0' || power == 1) {
            putchar(digit);
            printing = 1;
        }
    }
}

void print_hex(uint32_t value)
{
    for (int shift = 28; shift >= 0; shift -= 4) {
        unsigned digit = (value >> shift) & 15;
        putchar(digit < 10 ? '0' + digit : 'A' + digit - 10);
    }
}
