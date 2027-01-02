"""The adders of shared_function_region_design.py (#496), in a module of their own:
the sweep blames a path on them only by the module-prefixed function name.
"""

from pypeline import hw_func, uint32_t


@hw_func
def fold(x: uint32_t, y: uint32_t) -> uint32_t:
    return x + y


@hw_func
def fold2(x: uint32_t, y: uint32_t) -> uint32_t:
    return x + y
