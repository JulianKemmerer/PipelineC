#ifndef PYPELINE_CONSOLE_H
#define PYPELINE_CONSOLE_H

#include <stdint.h>
#include "mem_map.h"

/* try_write_uart sends a byte if the uart_tx handshake register is empty, and
 * try_read_uart takes a byte if uart_rx holds one. Each returns 1 when it
 * moved a byte and 0 otherwise. */
int try_write_uart(uint8_t *data);
int try_read_uart(uint8_t *data);

/* Wait for room or for a byte. puts appends a newline. Use these in place
 * of stdio.h. */
int putchar(int value);
int puts(const char *text);
int getchar(void);

/* A signed decimal number, and eight uppercase hexadecimal digits. */
void print_dec(int32_t value);
void print_hex(uint32_t value);

#endif
