/* Print a banner, then echo each received byte with ASCII letter case swapped. */

#include "console.h"

int main(void)
{
    puts("Hello from Pypeline CPU!");
    for (;;) {
        int byte = getchar();
        if (byte >= 'a' && byte <= 'z') {
            byte -= 'a' - 'A';
        } else if (byte >= 'A' && byte <= 'Z') {
            byte += 'a' - 'A';
        }
        putchar(byte);
    }
}
