"""Battery devices must stay reachable long enough to be set up after joining."""

import pytest
from client import StubProc
from conftest import Device
from zcl_consts import (
    ZCL_CLUSTER_ON_OFF,
    ZCL_CLUSTER_POLL_CONTROL,
    ZCL_CMD_ONOFF_ON,
    ZCL_CMD_POLL_CTRL_FAST_POLL_STOP,
)

CONFIG = "StubManufacturer;StubDevice;BTC5;SA0u;RB0;"

NOT_JOINED = 0
JOINED = 1

FAST = 500
SLOW = 120_000
FAST_POLL_MS = 10_000
JOIN_WINDOW_MS = 60_000
CLOCK_WRAP_MS = 268_435  # The Telink clock restarts from zero after this time


def start_device(joined: bool) -> StubProc:
    return StubProc(
        cmd=["./build/stub/stub_end_device"],
        device_config=CONFIG,
        joined=joined,
        freeze_time=True,
    )


@pytest.fixture
def device() -> Device:
    with start_device(joined=False) as proc:
        yield Device(proc)


def zcl_traffic(device: Device) -> None:
    device.call_zigbee_cmd(2, ZCL_CLUSTER_ON_OFF, ZCL_CMD_ONOFF_ON)


def slow_join(device: Device) -> None:
    """Join only after the fast poll period that starts at boot is over."""
    device.step_time(FAST_POLL_MS + 4000)
    assert device.poll_rate_ms() == SLOW
    device.set_network(JOINED)
    assert device.poll_rate_ms() == FAST


def test_slow_join_gets_the_full_window(device: Device):
    slow_join(device)

    device.step_time(JOIN_WINDOW_MS - 1000)
    assert device.poll_rate_ms() == FAST

    device.step_time(1001)
    assert device.poll_rate_ms() == SLOW


def test_quick_join_gets_the_full_window(device: Device):
    device.step_time(3000)
    device.set_network(JOINED)

    device.step_time(JOIN_WINDOW_MS - 1000)
    assert device.poll_rate_ms() == FAST

    device.step_time(1001)
    assert device.poll_rate_ms() == SLOW


def test_traffic_does_not_shorten_the_window(device: Device):
    slow_join(device)

    device.step_time(2000)
    zcl_traffic(device)

    device.step_time(JOIN_WINDOW_MS - 3000)
    assert device.poll_rate_ms() == FAST

    device.step_time(1001)
    assert device.poll_rate_ms() == SLOW


def test_traffic_at_the_end_of_the_window_extends_fast_poll(device: Device):
    slow_join(device)

    device.step_time(JOIN_WINDOW_MS - 1000)
    zcl_traffic(device)

    device.step_time(FAST_POLL_MS - 1000)
    assert device.poll_rate_ms() == FAST

    device.step_time(1001)
    assert device.poll_rate_ms() == SLOW


def test_stop_command_ends_the_window(device: Device):
    slow_join(device)

    device.call_zigbee_cmd(
        1, ZCL_CLUSTER_POLL_CONTROL, ZCL_CMD_POLL_CTRL_FAST_POLL_STOP
    )
    assert device.poll_rate_ms() == SLOW

    # The next traffic gives the usual 10 seconds again, not a minute
    zcl_traffic(device)
    assert device.poll_rate_ms() == FAST
    device.step_time(FAST_POLL_MS + 1)
    assert device.poll_rate_ms() == SLOW


def test_joining_again_gives_a_new_window(device: Device):
    slow_join(device)
    device.step_time(JOIN_WINDOW_MS + 1)
    assert device.poll_rate_ms() == SLOW

    device.set_network(NOT_JOINED)
    device.step_time(20_000)
    device.set_network(JOINED)

    device.step_time(JOIN_WINDOW_MS - 1000)
    assert device.poll_rate_ms() == FAST
    device.step_time(1001)
    assert device.poll_rate_ms() == SLOW


@pytest.mark.parametrize("before_restart_ms", [500, 5000, 9500])
def test_fast_poll_ends_when_the_clock_restarts(
    monkeypatch: pytest.MonkeyPatch, before_restart_ms: int
):
    monkeypatch.setenv("STUB_CLOCK_WRAP_MS", str(CLOCK_WRAP_MS))
    with start_device(joined=True) as proc:
        device = Device(proc)
        uptime_ms = int(device.status()["uptime_ms"])
        device.step_time(CLOCK_WRAP_MS - before_restart_ms - uptime_ms)
        assert device.poll_rate_ms() == SLOW

        zcl_traffic(device)
        for _ in range(18):  # 9 seconds, in the steps of a polling device
            device.step_time(FAST)
        assert device.poll_rate_ms() == FAST

        for _ in range(4):
            device.step_time(FAST)
        assert device.poll_rate_ms() == SLOW


def test_window_ends_when_the_clock_restarts(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STUB_CLOCK_WRAP_MS", str(CLOCK_WRAP_MS))
    with start_device(joined=False) as proc:
        device = Device(proc)
        uptime_ms = int(device.status()["uptime_ms"])
        device.step_time(CLOCK_WRAP_MS - 30_000 - uptime_ms)
        device.set_network(JOINED)

        for _ in range(118):  # 59 seconds
            device.step_time(FAST)
        assert device.poll_rate_ms() == FAST

        for _ in range(4):
            device.step_time(FAST)
        assert device.poll_rate_ms() == SLOW
