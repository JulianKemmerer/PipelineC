#ifndef PYPELINE_CONSOLE_H
#define PYPELINE_CONSOLE_H

#include <stdint.h>
#include "mem_map.h"

int try_write_uart(uint8_t *data);
int try_read_uart(uint8_t *data);

int putchar(int value);
int puts(const char *text);
int getchar(void);

void print_dec(int32_t value);
void print_hex(uint32_t value);

#endif
