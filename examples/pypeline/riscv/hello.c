/* Print a banner and a line of decimal and hexadecimal numbers. */

#include "console.h"

int main(void)
{
    puts("Hello from Pypeline CPU!");
    print_dec(INT32_MIN);
    putchar(' ');
    print_dec(0);
    putchar(' ');
    print_dec(1234567890);
    putchar(' ');
    print_hex(0xDEADBEEF);
    putchar('\n');
    return 0;
}
