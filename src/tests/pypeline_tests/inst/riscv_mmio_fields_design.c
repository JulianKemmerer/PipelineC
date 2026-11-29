#include "mem_map.h"

#define BYTE(i) ((uint64_t)((0xa3u + 23u * (i)) & 0xffu))
#define HALF(i) (BYTE(i) | BYTE((i) + 1) << 8)
#define WORD(i) (HALF(i) | HALF((i) + 2) << 16)
#define PATTERN(i, size) ((size) == 1 ? BYTE(i) : \
    (size) == 2 ? HALF(i) : (size) == 4 ? WORD(i) : WORD(i) | WORD((i) + 4) << 32)

#define FIELDS(X) \
    X(1, first_byte) \
    X(2, second_byte) \
    X(3, half) \
    X(4, word) \
    X(5, long_word) \
    X(6, values[0]) \
    X(7, values[1]) \
    X(8, nested.low) \
    X(9, nested.high) \
    X(10, nested.half)

#define FIELD_PATTERN(item) \
    PATTERN(offsetof(mmio_fields_t, item), sizeof(mm_ctrl->item))

#define WORDS_OF(type, device) ((volatile type *)(device))

static unsigned field_at(unsigned offset)
{
#define IN_FIELD(index, item) \
    if (offset < offsetof(mmio_fields_t, item) + sizeof(mm_ctrl->item)) return index;
    FIELDS(IN_FIELD)
#undef IN_FIELD
    return 0;
}

int main(void)
{
    enum { size = sizeof(mmio_fields_t) };

#define CHECK_RESET(index, item) if (mm_ctrl->item != 5) return index;
    FIELDS(CHECK_RESET)
#undef CHECK_RESET

#define WRITE_FIELD(index, item) mm_ctrl->item = FIELD_PATTERN(item);
    FIELDS(WRITE_FIELD)
#undef WRITE_FIELD

#define READ_FIELD(index, item) \
    if (mm_ctrl->item != FIELD_PATTERN(item) || mm_status->item != FIELD_PATTERN(item)) \
        return 16 + index;
    FIELDS(READ_FIELD)
#undef READ_FIELD

    for (unsigned i = 0; i < size; ++i)
        WORDS_OF(uint8_t, mm_ctrl)[i] = (uint8_t)~PATTERN(i, 1);

    for (unsigned i = 0; i < size; ++i)
        if (WORDS_OF(uint8_t, mm_ctrl)[i] != (uint8_t)~PATTERN(i, 1) ||
            WORDS_OF(uint8_t, mm_status)[i] != PATTERN(i, 1))
            return 32 + field_at(i);

    for (unsigned i = 0; i < size; i += 2)
        WORDS_OF(uint16_t, mm_ctrl)[i / 2] = (uint16_t)PATTERN(i, 2);

    for (unsigned i = 0; i < size; i += 2)
        if (WORDS_OF(uint16_t, mm_ctrl)[i / 2] != PATTERN(i, 2) ||
            WORDS_OF(uint16_t, mm_status)[i / 2] != PATTERN(i, 2))
            return 48 + field_at(i);

    /* Status stores are accepted without changing the design's inputs. */
    mm_status->word = 0;
    for (unsigned i = 0; i < size; i += 4)
        if (WORDS_OF(uint32_t, mm_ctrl)[i / 4] != PATTERN(i, 4) ||
            WORDS_OF(uint32_t, mm_status)[i / 4] != PATTERN(i, 4))
            return 64 + field_at(i);

    return 0;
}
