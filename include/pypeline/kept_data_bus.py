# pyright: reportInvalidTypeForm=none
from pypeline import make_array_t, make_uint_t, struct, NamedTuple, uint1_t


def make_kept_data_bus_t(data_t, n):
    """N lanes of data_t with a per-lane keep bit.

    Usage:
        axis32_data_bus_t = make_kept_data_bus_t(uint8_t, 4)
    """

    @struct
    class kept_data_bus_t(NamedTuple):
        data: make_array_t(data_t, n)
        keep: uint1_t[n]

        def keep_count(self) -> make_uint_t(n.bit_length()):
            count: make_uint_t(n.bit_length()) = 0
            for i in range(n):
                count += self.keep[i]
            return count

    return kept_data_bus_t
