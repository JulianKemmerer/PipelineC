/* Echo each received byte with ASCII letter case swapped, forever. echo.c's
 * loop without its banner, so the image has no read-only data. */

#include "console.h"

int main(void)
{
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
