"""Register word shared by the FIFO loopback and the CPU firmware."""

from pypeline import uint32_t

# The word both handshake registers hold.
data_t = uint32_t
