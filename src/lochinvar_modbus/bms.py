# Written by Claude, guided by Chris.
"""The holding register table: the building-management (BMS) exchange registers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from modbus_connection.model import Component, integer

from . import _temperature
from .enums import BmsConfiguration, TemperatureUnit

if TYPE_CHECKING:
    from modbus_connection import ModbusUnit

__all__ = ["Bms", "SetpointScale"]


@dataclass(frozen=True)
class SetpointScale:
    """How the boiler turns its 0-10 V input, and so 40003, into a water setpoint.

    The values come from the boiler's installer menu, BMS section, which shows
    the temperature screens only once BMS TYPE is set to SETPOINT: BMS temp at
    low and at high analog input, volts at min and at max, and ON volts.
    Temperatures are in the boiler's display unit. 40003 carries the input in
    whole percent of 10 V (40 % is 4.0 V), so a setpoint lands on a step of
    about 1.3 F with the default span.

    The boiler only treats the input as a call above ON volts, so the lowest
    setpoint it takes is a step above the one that maps to ``on_volts``.
    Checked live on a Knight WHB399N set to 70 F at 1.7 V and 180 F at 10 V:
    40 % gave a 100 F target (the line gives 100.5).
    """

    temperature_at_min: float
    temperature_at_max: float
    volts_at_min: float = 2.0
    volts_at_max: float = 10.0
    on_volts: float = 2.0

    def __post_init__(self) -> None:
        """Refuse a scale that runs backwards or past 10 V."""
        if not self.temperature_at_min < self.temperature_at_max:
            raise ValueError("temperature_at_min must be below temperature_at_max")
        if not 0 <= self.volts_at_min < self.volts_at_max <= 10:
            raise ValueError("need 0 <= volts_at_min < volts_at_max <= 10")

    def percent(self, degrees: float) -> int:
        """The 40003 value for a water setpoint.

        Raises ``ValueError`` for a setpoint the boiler would not take as a call
        or that is past the top of the scale.
        """
        span_t = self.temperature_at_max - self.temperature_at_min
        span_v = self.volts_at_max - self.volts_at_min
        volts = (
            self.volts_at_min + (degrees - self.temperature_at_min) * span_v / span_t
        )
        percent = round(volts * 10)
        if percent <= round(self.on_volts * 10) or percent > round(
            self.volts_at_max * 10
        ):
            raise ValueError(
                f"{degrees} is outside {self.lowest_setpoint} to"
                f" {self.temperature_at_max}"
            )
        return percent

    def degrees(self, percent: int) -> float:
        """The water setpoint a 40003 value stands for, to 0.1 degree."""
        span_t = self.temperature_at_max - self.temperature_at_min
        span_v = self.volts_at_max - self.volts_at_min
        volts = percent / 10
        return round(
            self.temperature_at_min + (volts - self.volts_at_min) * span_t / span_v, 1
        )

    @property
    def lowest_setpoint(self) -> float:
        """The lowest setpoint the boiler takes as a call."""
        return self.degrees(round(self.on_volts * 10) + 1)


class Bms(Component):
    """Holding registers 40001-40008, read in one block.

    A BMS controls the boiler by setting configuration bits in 40001 and then
    writing commands, setpoints and sensor values into 40002-40008, which the
    boiler only honors once BMS control is made active in its installer menu
    and the writes are refreshed in time. When nothing is controlling it, the
    boiler reports its own values here: its tank setpoint and its tank,
    outdoor, system supply and DHW recirculation sensors. 40002 then mirrors
    its hardwired thermostat demand.

    Three writes are supported: the outdoor temperature, a water setpoint and
    the space-heat call, all through ``async_write_commands``, which a caller
    repeats on a timer.
    Checked live on a Knight Wall Hung: feeding 60.0 F moved its reset target
    from 109 F to 94 F, and a 40 % setpoint command gave a 100 F target.
    ``async_feed_outdoor_temperature`` is the older outdoor-only write.
    """

    configuration = integer(0, signed=False)
    """40001, which values the boiler takes from the BMS instead of its own
    inputs (bit 0 enable, 1 tank thermostat, 2 rate command, 3 tank setpoint,
    4 system supply, 5 outdoor, 6 tank, 7 system return temperature)."""

    command = integer(1, signed=False)
    """40002, the BMS enable and thermostat command bits."""

    rate_command = integer(2, signed=False, unit="%")
    """40003, the 0-10 V input / BMS rate or setpoint command."""

    tank_setpoint_raw = integer(3, signed=False)
    """40004, undecoded. See ``tank_setpoint``."""
    tank_temperature_raw = integer(4)
    """40005, undecoded."""
    outdoor_temperature_raw = integer(5)
    """40006, undecoded."""
    system_supply_temperature_raw = integer(6)
    """40007, undecoded."""
    dhw_recirculation_temperature_raw = integer(7)
    """40008, undecoded."""

    def __init__(self, unit: ModbusUnit, temperature_unit: TemperatureUnit) -> None:
        super().__init__(unit)
        self.temperature_unit = temperature_unit
        # Whether the last async_write_commands sent a setpoint, so stopping it
        # zeroes 40003 even before a poll has read the value back.
        self._setpoint_sent = False

    @property
    def tank_setpoint(self) -> float | None:
        """The hot water tank setpoint."""
        return _temperature.setpoint(self.tank_setpoint_raw, self.temperature_unit)

    @property
    def tank_temperature(self) -> float | None:
        """The hot water tank sensor, or None when none is connected."""
        return _temperature.measured(self.tank_temperature_raw, self.temperature_unit)

    @property
    def outdoor_temperature(self) -> float | None:
        """The outdoor sensor, or None when none is connected."""
        return _temperature.measured(
            self.outdoor_temperature_raw, self.temperature_unit
        )

    @property
    def system_supply_temperature(self) -> float | None:
        """The system supply sensor, or None when none is connected."""
        return _temperature.measured(
            self.system_supply_temperature_raw, self.temperature_unit
        )

    @property
    def dhw_recirculation_temperature(self) -> float | None:
        """The DHW recirculation sensor, or None when none is connected."""
        return _temperature.measured(
            self.dhw_recirculation_temperature_raw, self.temperature_unit
        )

    @property
    def outdoor_temperature_fed(self) -> bool | None:
        """Whether the boiler is using a BMS-fed outdoor temperature.

        While it is, ``outdoor_temperature`` reads back the fed value, not the
        sensor: the board has no other register for the sensor.
        """
        if self.configuration is None:
            return None
        return bool(self.configuration & BmsConfiguration.OUTDOOR_TEMPERATURE)

    @property
    def heat_commanded(self) -> bool | None:
        """Whether the boiler is taking its space-heat call from 40002 (bit 0)."""
        if self.configuration is None:
            return None
        return bool(self.configuration & BmsConfiguration.BOILER_ENABLE)

    @property
    def water_setpoint_commanded(self) -> bool | None:
        """Whether the boiler is taking its water setpoint from 40003."""
        if self.configuration is None:
            return None
        return bool(self.configuration & BmsConfiguration.RATE_COMMAND)

    async def async_write_commands(
        self,
        *,
        outdoor_temperature: float | None = None,
        water_setpoint: float | None = None,
        scale: SetpointScale | None = None,
        heat_enable: bool | None = None,
    ) -> None:
        """Write everything this library commands, in one pass.

        Call it on a timer, at least as often as the boiler's BAS TIMEOUT
        (installer menu) and every 4 minutes. Each call says the whole state:
        a value given is written and its bit set, a value left out has its bit
        cleared. So stopping a command is just leaving it out of the next call,
        and calling with nothing hands everything back to the boiler.

        This owns three bits of 40001 and sets or clears them on every call:
        outdoor temperature (5), rate/setpoint command (2) and BMS enable (0).
        The other bits are kept as last read. Owning the
        bits matters because every 40001 write counts as a BMS refresh: a
        write that kept a stale command bit as read would keep that command
        alive for as long as the writes went on.

        A water setpoint needs the boiler's BMS TYPE set to SETPOINT and its
        ``scale``. While one is commanded the boiler runs on it alone: it is
        the call as well as the target, and the boiler's own thermostat
        inputs, reset curve and boost are set aside. Checked live on a
        Knight WHB399N: with its tank thermostat calling (status 21, target
        109 F), bit 2 and 40 % gave a 100 F target and status 22 (BMS
        demand) within 10 s. Without bit 0, 40002 goes on reading the
        boiler's own call.

        ``heat_enable`` takes over the boiler's space-heat call (Control
        Mode 2 in the MODB-I-O manual): bit 0 of 40001 set, and bit 0 of
        40002, the coil that stands in for room thermostat 1, written 1 for
        on or 0 for off. The other 40002 bits are kept as last read. Off
        stops space heating whatever the boiler's own thermostat input says,
        and DHW goes on as normal from the boiler's own tank sensor. Off with
        a water setpoint writes the setpoint as 0 % (bit 2 still set): a
        nonzero setpoint is a call of its own, so off with 47 % kept a Knight
        WHB399N in status 22 at a 109 F target for 4 minutes, while off with
        0 % gave standby within 10 s. On with
        a water setpoint gives status 22 at that setpoint. Checked live on a
        Knight WHB399N with its thermostat input calling: off gave standby
        (status 33) within 10 s and no flame; a DHW call while off ran as
        usual (status 19); on with 47 % gave status 22 and a 109 F target
        within 11 s. Left out, bit 0 is cleared and the boiler's own input
        has the call again.

        Raises ``ValueError`` before writing anything for an outdoor value
        ``async_feed_outdoor_temperature`` would refuse, a setpoint off the
        scale, or a setpoint with no scale.
        """
        raw_outdoor = None
        if outdoor_temperature is not None:
            raw_outdoor = _temperature.encode_measured(
                outdoor_temperature, self.temperature_unit
            )
        percent = None
        if water_setpoint is not None:
            if scale is None:
                raise ValueError("a water setpoint needs the boiler's SetpointScale")
            percent = scale.percent(water_setpoint)

        if heat_enable is False and percent is not None:
            # A nonzero setpoint calls for heat by itself (status 22), so off
            # has to zero it. The bit stays set so the boiler's own call
            # doesn't come back.
            percent = 0

        command = None
        if heat_enable is not None:
            command = ((self.command or 0) & ~1) | int(heat_enable)

        bits = (self.configuration or 0) & ~(
            BmsConfiguration.BOILER_ENABLE
            | BmsConfiguration.RATE_COMMAND
            | BmsConfiguration.OUTDOOR_TEMPERATURE
        )
        if raw_outdoor is not None:
            bits |= BmsConfiguration.OUTDOOR_TEMPERATURE
        if percent is not None:
            bits |= BmsConfiguration.RATE_COMMAND
        if command is not None:
            bits |= BmsConfiguration.BOILER_ENABLE

        # Values before the bits that make the boiler use them, and a stopped
        # setpoint's bit cleared before its value is zeroed, so the boiler
        # never acts on a half-written command. Function 16 throughout, as in
        # async_feed_outdoor_temperature.
        unit = self.modbus_unit
        if raw_outdoor is not None:
            await unit.write_registers(5, [raw_outdoor])
        if percent is not None:
            await unit.write_registers(2, [percent])
        if command is not None:
            await unit.write_registers(1, [command])
        await unit.write_registers(0, [int(bits)])
        if percent is None and (self._setpoint_sent or self.rate_command):
            await unit.write_registers(2, [0])
        self._setpoint_sent = percent is not None

    async def async_feed_outdoor_temperature(self, degrees: float) -> None:
        """Make the boiler use ``degrees`` as the outdoor temperature.

        Writes 40006, then sets the outdoor bit in 40001, keeping the other
        bits as last read. Repeat it at least every 4 minutes, as the manual
        asks of a BMS refreshing its commands. Checked live: with no refresh,
        a Knight Wall Hung kept a fed value for 5 minutes 10 seconds, then
        went back to its own sensor. Its 10 s ModBus timeout (installer menu)
        did not apply to the outdoor value.

        Raises ``ValueError`` for a value the board can't take (see
        ``_temperature.encode_measured``).
        """
        raw = _temperature.encode_measured(degrees, self.temperature_unit)
        unit = self.modbus_unit
        # Function 16, not 6. The board stores a temperature in Celsius and
        # echoes it back converted, often 1 lower (410 comes back as 409), and
        # a function 6 reply has to echo the written value exactly.
        await unit.write_registers(5, [raw])
        bits = (self.configuration or 0) | BmsConfiguration.OUTDOOR_TEMPERATURE
        await unit.write_registers(0, [int(bits)])

    async def async_release_outdoor_temperature(self) -> None:
        """Hand the outdoor temperature back to the boiler's own sensor."""
        bits = (self.configuration or 0) & ~BmsConfiguration.OUTDOOR_TEMPERATURE
        await self.modbus_unit.write_registers(0, [int(bits)])
