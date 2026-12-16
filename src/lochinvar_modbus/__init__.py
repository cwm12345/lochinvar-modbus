# Written by Claude, guided by Chris.
"""Read Lochinvar boilers with the MODB-I-O Modbus board, as typed objects."""

from .bms import Bms, SetpointScale
from .device import COMPONENTS, LochinvarBoiler
from .enums import (
    BlockingCode,
    BmsConfiguration,
    DiscreteInputs,
    LockoutCode,
    StatusCode,
    TemperatureUnit,
)
from .status import Status

__all__ = [
    "COMPONENTS",
    "BlockingCode",
    "Bms",
    "BmsConfiguration",
    "DiscreteInputs",
    "LochinvarBoiler",
    "LockoutCode",
    "SetpointScale",
    "Status",
    "StatusCode",
    "TemperatureUnit",
]
