# Written by Claude, guided by Chris.
"""The one-pass BMS command write: outdoor temperature, water setpoint, heat call."""

from __future__ import annotations

import pytest
from modbus_connection.mock import MockModbusUnit

from lochinvar_modbus import BmsConfiguration, LochinvarBoiler, SetpointScale

# The live Knight WHB399N's installer menu: 70 F at 1.7 V, 180 F at 10 V, on at 2 V.
LIVE = SetpointScale(70.0, 180.0, volts_at_min=1.7)
OUTDOOR = BmsConfiguration.OUTDOOR_TEMPERATURE
SETPOINT = BmsConfiguration.RATE_COMMAND
ENABLE = BmsConfiguration.BOILER_ENABLE


def test_the_live_scale() -> None:
    # 40 % gave a 100 F target on the live boiler.
    assert LIVE.percent(100.0) == 40
    assert LIVE.degrees(40) == 100.5
    assert LIVE.percent(115.0) == 51
    assert LIVE.percent(180.0) == 100


def test_the_manual_default_scale() -> None:
    scale = SetpointScale(70.0, 180.0)
    assert scale.percent(125.0) == 60
    assert scale.lowest_setpoint == 71.4


def test_the_lowest_setpoint_is_a_step_above_on_volts() -> None:
    # 2.0 V would be the ON threshold itself, so the first setpoint is 2.1 V.
    assert LIVE.lowest_setpoint == 75.3
    assert LIVE.percent(75.3) == 21
    with pytest.raises(ValueError):
        LIVE.percent(74.0)


@pytest.mark.parametrize("degrees", [60.0, 181.0])
def test_setpoints_off_the_scale_are_refused(degrees: float) -> None:
    with pytest.raises(ValueError):
        LIVE.percent(degrees)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"temperature_at_min": 180.0, "temperature_at_max": 70.0},
        {"temperature_at_min": 70.0, "temperature_at_max": 180.0, "volts_at_min": 10},
        {"temperature_at_min": 70.0, "temperature_at_max": 180.0, "volts_at_max": 12},
    ],
)
def test_a_backwards_scale_is_refused(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        SetpointScale(**kwargs)


async def test_a_setpoint_sets_its_bit_and_value(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    await boiler.async_update()
    assert boiler.bms.water_setpoint_commanded is False
    await boiler.bms.async_write_commands(water_setpoint=100.0, scale=LIVE)
    assert unit.holding[2] == 40
    assert unit.holding[0] == SETPOINT
    await boiler.async_update()
    assert boiler.bms.water_setpoint_commanded is True


async def test_both_commands_in_one_pass(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    await boiler.async_update()
    await boiler.bms.async_write_commands(
        outdoor_temperature=41.0, water_setpoint=115.0, scale=LIVE
    )
    assert unit.holding[5] == 410
    assert unit.holding[2] == 51
    assert unit.holding[0] == OUTDOOR | SETPOINT


async def test_leaving_a_command_out_stops_it(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    await boiler.async_update()
    await boiler.bms.async_write_commands(
        outdoor_temperature=41.0, water_setpoint=115.0, scale=LIVE
    )
    # No poll in between: the stop must not depend on having read 40003 back.
    await boiler.bms.async_write_commands(outdoor_temperature=42.0)
    assert unit.holding[0] == OUTDOOR
    assert unit.holding[2] == 0
    assert unit.holding[5] == 420

    await boiler.bms.async_write_commands()
    assert unit.holding[0] == 0


async def test_a_stale_setpoint_bit_is_not_kept_alive(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    # Left behind by another writer: enable, setpoint command and a value.
    unit.holding[0] = BmsConfiguration.BOILER_ENABLE | SETPOINT
    unit.holding[2] = 40
    await boiler.async_update()
    await boiler.bms.async_write_commands(outdoor_temperature=41.0)
    assert unit.holding[0] == OUTDOOR
    assert unit.holding[2] == 0


async def test_bits_it_does_not_own_are_kept(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    unit.holding[0] = BmsConfiguration.TANK_SETPOINT
    await boiler.async_update()
    await boiler.bms.async_write_commands(water_setpoint=100.0, scale=LIVE)
    assert unit.holding[0] == BmsConfiguration.TANK_SETPOINT | SETPOINT


@pytest.mark.parametrize(
    "kwargs",
    [
        {"water_setpoint": 100.0},
        {"water_setpoint": 200.0, "scale": LIVE},
        {"outdoor_temperature": 20.0, "water_setpoint": 100.0, "scale": LIVE},
    ],
)
async def test_a_bad_command_writes_nothing(
    unit: MockModbusUnit, boiler: LochinvarBoiler, kwargs: dict[str, object]
) -> None:
    await boiler.async_update()
    writes: list[int] = []
    unit.on_write(lambda event: writes.append(event.function_code))
    with pytest.raises(ValueError):
        await boiler.bms.async_write_commands(**kwargs)  # type: ignore[arg-type]
    assert writes == []


async def test_command_writes_are_function_16(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    codes: list[int] = []
    unit.on_write(lambda event: codes.append(event.function_code))
    await boiler.bms.async_write_commands(
        outdoor_temperature=41.0, water_setpoint=100.0, scale=LIVE
    )
    await boiler.bms.async_write_commands()
    assert codes == [0x10] * 5


async def test_heat_off_takes_the_call_and_turns_it_off(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    await boiler.async_update()
    assert boiler.bms.heat_commanded is False
    await boiler.bms.async_write_commands(outdoor_temperature=41.0, heat_enable=False)
    assert unit.holding[1] == 0
    assert unit.holding[0] == OUTDOOR | ENABLE
    await boiler.async_update()
    assert boiler.bms.heat_commanded is True


async def test_heat_on_with_a_setpoint(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    await boiler.async_update()
    await boiler.bms.async_write_commands(
        water_setpoint=110.0, scale=LIVE, heat_enable=True
    )
    assert unit.holding[1] == 1
    assert unit.holding[2] == LIVE.percent(110.0)
    assert unit.holding[0] == ENABLE | SETPOINT


async def test_leaving_heat_out_hands_the_call_back(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    await boiler.async_update()
    await boiler.bms.async_write_commands(heat_enable=False)
    await boiler.async_update()
    await boiler.bms.async_write_commands(outdoor_temperature=41.0)
    assert unit.holding[0] == OUTDOOR


async def test_other_command_bits_are_kept(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    unit.holding[1] = 0b10000  # tank thermostat coil, not ours
    await boiler.async_update()
    await boiler.bms.async_write_commands(heat_enable=True)
    assert unit.holding[1] == 0b10001
    await boiler.async_update()
    await boiler.bms.async_write_commands(heat_enable=False)
    assert unit.holding[1] == 0b10000


async def test_heat_writes_come_before_the_bits(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    order: list[int] = []
    unit.on_write(lambda event: order.append(event.address))
    await boiler.async_update()
    await boiler.bms.async_write_commands(
        outdoor_temperature=41.0, water_setpoint=110.0, scale=LIVE, heat_enable=True
    )
    assert order == [5, 2, 1, 0]


async def test_heat_off_zeroes_the_setpoint(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    await boiler.async_update()
    await boiler.bms.async_write_commands(
        water_setpoint=110.0, scale=LIVE, heat_enable=True
    )
    await boiler.async_update()
    await boiler.bms.async_write_commands(
        water_setpoint=110.0, scale=LIVE, heat_enable=False
    )
    assert unit.holding[2] == 0
    assert unit.holding[1] == 0
    assert unit.holding[0] == ENABLE | SETPOINT
    await boiler.async_update()
    await boiler.bms.async_write_commands(
        water_setpoint=110.0, scale=LIVE, heat_enable=True
    )
    assert unit.holding[2] == LIVE.percent(110.0)
    assert unit.holding[1] == 1


async def test_heat_off_still_checks_the_setpoint(
    unit: MockModbusUnit, boiler: LochinvarBoiler
) -> None:
    with pytest.raises(ValueError):
        await boiler.bms.async_write_commands(water_setpoint=110.0, heat_enable=False)
