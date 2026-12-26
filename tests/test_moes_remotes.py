"""Moes battery scene switches, with the config strings they are built with."""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from client import StubProc

from tests.conftest import Device
from tests.test_switch_gestures import collect_reports
from tests.zcl_consts import (
    ZCL_ATTR_ONOFF_CONFIGURATION_SWITCH_MAX_PRESS_COUNT as MAX_COUNT,
    ZCL_ATTR_ONOFF_CONFIGURATION_SWITCH_MODE as MODE,
    ZCL_CLUSTER_ON_OFF_SWITCH_CONFIG as SWITCH_CFG,
    ZCL_ONOFF_CONFIGURATION_SWITCH_TYPE_MOMENTARY as MOMENTARY,
    ZCL_ONOFF_CONFIGURATION_SWITCH_TYPE_MOMENTARY_NC as MOMENTARY_NC,
)

BOARDS = [
    "REMOTE_TUYA_SWITCH_TS0041",
    "REMOTE_TUYA_SWITCH_TS0042",
    "REMOTE_TUYA_SWITCH_TS0043",
    "REMOTE_TUYA_SWITCH_TS0043_1",
    "REMOTE_MOES_SWITCH_TS0044",
]
MULTI_BUTTON_BOARDS = BOARDS[1:]
DEVICE_DB = (Path(__file__).resolve().parent.parent / "device_db.yaml").read_text(
    encoding="utf-8"
)

HOLD = 2
SINGLE = 5
HOLD_RELEASE = 6
DOUBLE = 7
STILL_HELD = 13


@dataclass
class Button:
    endpoint: int
    pin: str
    pressed_level: int


def config_of(board: str) -> str:
    match = re.search(rf"^{board}:\n(?:  .*\n)*?  config_str: (.+)$", DEVICE_DB, re.M)
    assert match, f"{board} is not in device_db.yaml"
    return match.group(1)


def buttons_of(config: str) -> list[Button]:
    entries = [entry for entry in config.split(";")[2:] if entry.startswith("S")]
    return [
        Button(endpoint=i, pin=entry[1:3], pressed_level=1 if entry[3] == "d" else 0)
        for i, entry in enumerate(entries, start=1)
    ]


class Remote:
    def __init__(self, proc: StubProc, buttons: list[Button]) -> None:
        self.device = Device(proc)
        self.buttons = buttons
        self.reports = collect_reports(proc)

    def wait(self, ms: int) -> None:
        self.device.step_time(ms)
        # Any command after the step lets the simulator run the due tasks.
        self.device.status()

    def press(self, button: Button) -> None:
        self.device.set_gpio(button.pin, button.pressed_level)

    def release(self, button: Button) -> None:
        self.device.set_gpio(button.pin, 1 - button.pressed_level)

    def tap(self, button: Button, duration_ms: int) -> None:
        self.press(button)
        self.wait(duration_ms)
        self.release(button)
        self.wait(50)


@pytest.fixture
def remote(board: str) -> Iterator[Remote]:
    config = config_of(board)
    with StubProc(cmd=["./build/stub/stub_end_device"], device_config=config) as proc:
        yield Remote(proc, buttons_of(config))


@pytest.mark.parametrize("board", BOARDS)
def test_board_has_the_expected_buttons(board: str):
    config = config_of(board)
    model = config.split(";")[1]
    assert len(buttons_of(config)) == int(model[len("TS004")])


@pytest.mark.parametrize("board", BOARDS)
def test_every_button_reports_on_its_own_endpoint(remote: Remote):
    for button in remote.buttons:
        remote.tap(button, 100)
    assert remote.reports == [(button.endpoint, SINGLE) for button in remote.buttons]


@pytest.mark.parametrize("board", BOARDS)
@pytest.mark.parametrize("duration_ms", [20, 30, 49])
def test_quick_tap_is_not_lost(remote: Remote, duration_ms: int):
    # The simulator reacts at once. The chip needs up to 6 ms more, or the time
    # to wake up, so anything close to the 10 ms debounce is not tested here.
    for button in remote.buttons:
        remote.tap(button, duration_ms)
    assert remote.reports == [(button.endpoint, SINGLE) for button in remote.buttons]


@pytest.mark.parametrize("before_battery", [True, False])
def test_config_can_still_set_a_longer_debounce(before_battery: bool):
    config = config_of("REMOTE_MOES_SWITCH_TS0044")
    config = config.replace(";BT", ";D100;BT") if before_battery else config + "D100;"
    with StubProc(cmd=["./build/stub/stub_end_device"], device_config=config) as proc:
        remote = Remote(proc, buttons_of(config))
        remote.tap(remote.buttons[0], 60)
        remote.wait(200)
        assert remote.reports == []
        remote.tap(remote.buttons[0], 150)
        remote.wait(200)
        assert remote.reports == [(1, SINGLE)]


@pytest.mark.parametrize("board", BOARDS)
@pytest.mark.parametrize("max_press_count", [1, 2])
def test_contact_bounce_counts_as_one_tap(remote: Remote, max_press_count: int):
    button = remote.buttons[0]
    remote.device.write_zigbee_attr(
        button.endpoint, SWITCH_CFG, MAX_COUNT, max_press_count
    )
    for settle, bounce in ((remote.press, remote.release), (remote.release, remote.press)):
        for _ in range(3):  # 12 ms of chatter, then the contact settles
            settle(button)
            remote.wait(2)
            bounce(button)
            remote.wait(2)
        settle(button)
        remote.wait(20)
    remote.wait(500)
    assert remote.reports == [(button.endpoint, SINGLE)]


@pytest.mark.parametrize("board", BOARDS)
def test_every_hold_is_followed_by_one_release(remote: Remote):
    expected = []
    for duration_ms in (850, 1000, 3000, 10_000):
        for button in remote.buttons:
            remote.tap(button, duration_ms)
            expected += [(button.endpoint, HOLD), (button.endpoint, HOLD_RELEASE)]
    assert remote.reports == expected


@pytest.mark.parametrize("board", MULTI_BUTTON_BOARDS)
def test_two_buttons_held_together(remote: Remote):
    first, second = remote.buttons[:2]
    remote.press(first)
    remote.wait(30)
    remote.press(second)
    remote.wait(1000)
    remote.release(first)
    remote.wait(300)
    remote.release(second)
    remote.wait(50)
    for button in (first, second):
        codes = [code for endpoint, code in remote.reports if endpoint == button.endpoint]
        assert codes == [HOLD, HOLD_RELEASE]


@pytest.mark.parametrize("board", MULTI_BUTTON_BOARDS)
def test_tap_while_another_button_is_held(remote: Remote):
    held, tapped = remote.buttons[:2]
    remote.press(held)
    remote.wait(1000)
    remote.tap(tapped, 30)
    remote.release(held)
    remote.wait(50)
    assert remote.reports == [
        (held.endpoint, HOLD),
        (tapped.endpoint, SINGLE),
        (held.endpoint, HOLD_RELEASE),
    ]


@pytest.mark.parametrize("board", BOARDS)
def test_missed_release_still_completes_a_double_click(remote: Remote):
    button = remote.buttons[0]
    remote.device.write_zigbee_attr(button.endpoint, SWITCH_CFG, MAX_COUNT, 2)
    remote.tap(button, 40)
    remote.press(button)
    remote.wait(40)
    # The release edge is lost, only re-reading the pin can find it.
    remote.device.set_gpio_silent(button.pin, 1 - button.pressed_level)
    remote.wait(50)
    remote.wait(20)
    remote.wait(1000)
    assert remote.reports == [(button.endpoint, DOUBLE)]


@pytest.mark.parametrize("board", BOARDS)
def test_missed_release_still_ends_a_hold(remote: Remote):
    button = remote.buttons[0]
    remote.press(button)
    remote.wait(1000)
    remote.device.set_gpio_silent(button.pin, 1 - button.pressed_level)
    remote.wait(250)
    remote.wait(20)
    assert remote.reports == [(button.endpoint, HOLD), (button.endpoint, HOLD_RELEASE)]


@pytest.mark.parametrize("board", BOARDS)
def test_button_held_for_long_is_checked_rarely(remote: Remote):
    button = remote.buttons[0]
    remote.press(button)
    remote.wait(1000)
    remote.wait(20_000)
    # Only the periodic check can find this release, so it shows how often it runs.
    remote.device.set_gpio_silent(button.pin, 1 - button.pressed_level)
    remote.wait(4900)
    assert remote.reports == [(button.endpoint, HOLD)]
    remote.wait(100)
    remote.wait(20)
    assert remote.reports == [(button.endpoint, HOLD), (button.endpoint, HOLD_RELEASE)]


@pytest.mark.parametrize("board", BOARDS)
def test_button_says_it_is_still_held_until_the_release(remote: Remote):
    button = remote.buttons[0]
    remote.press(button)
    remote.wait(1000)
    expected = [(button.endpoint, HOLD)]
    assert remote.reports == expected
    for _ in range(3):
        remote.wait(250)
        assert remote.reports == expected
        remote.wait(250)
        expected.append((button.endpoint, STILL_HELD))
        assert remote.reports == expected
    remote.release(button)
    for _ in range(8):
        remote.wait(250)
    assert remote.reports == [*expected, (button.endpoint, HOLD_RELEASE)]


@pytest.mark.parametrize("board", BOARDS)
def test_button_held_for_long_goes_quiet_after_five_seconds(remote: Remote):
    button = remote.buttons[0]
    remote.press(button)
    remote.wait(1000)
    for _ in range(60):
        remote.wait(250)
    assert remote.reports == [(button.endpoint, HOLD)] + [(button.endpoint, STILL_HELD)] * 10
    remote.release(button)
    remote.wait(50)
    assert remote.reports[-1] == (button.endpoint, HOLD_RELEASE)


@pytest.mark.parametrize("board", MULTI_BUTTON_BOARDS)
def test_each_held_button_reports_for_itself(remote: Remote):
    first, second = remote.buttons[:2]
    remote.press(first)
    remote.wait(1000)
    remote.press(second)
    remote.wait(1000)
    remote.release(first)
    remote.wait(50)
    before = len(remote.reports)
    for _ in range(4):
        remote.wait(250)
    assert remote.reports[before:] == [(second.endpoint, STILL_HELD)] * 2


@pytest.mark.parametrize("board", BOARDS)
@pytest.mark.parametrize("modes", [[MOMENTARY], [MOMENTARY_NC, MOMENTARY]])
def test_setting_the_switch_mode_keeps_the_wiring(remote: Remote, modes: list[int]):
    for button in remote.buttons:
        for mode in modes:
            remote.device.write_zigbee_attr(button.endpoint, SWITCH_CFG, MODE, mode)
        remote.tap(button, 100)
        remote.wait(2000)
    assert remote.reports == [(button.endpoint, SINGLE) for button in remote.buttons]


@pytest.mark.parametrize("board", BOARDS)
def test_normally_closed_mode_is_the_opposite_of_the_wiring(remote: Remote):
    button = remote.buttons[0]
    remote.device.write_zigbee_attr(button.endpoint, SWITCH_CFG, MODE, MOMENTARY_NC)
    remote.press(button)  # The contact closes, which is the rest position
    remote.wait(2000)
    assert remote.reports == []
    remote.release(button)
    remote.wait(100)
    remote.press(button)
    remote.wait(100)
    assert remote.reports == [(button.endpoint, SINGLE)]


@pytest.mark.parametrize("board", BOARDS)
@pytest.mark.parametrize(
    "extra_ms, expected", [(0, [SINGLE]), (1000, [HOLD, HOLD_RELEASE])]
)
def test_press_while_the_clock_restarts(
    monkeypatch: pytest.MonkeyPatch, board: str, extra_ms: int, expected: list[int]
):
    monkeypatch.setenv("STUB_CLOCK_WRAP_MS", "268435")
    config = config_of(board)
    with StubProc(cmd=["./build/stub/stub_end_device"], device_config=config) as proc:
        remote = Remote(proc, buttons_of(config))
        button = remote.buttons[0]
        remote.wait(268_435 - 200)
        remote.press(button)
        remote.wait(20)
        remote.wait(300)  # The clock restarts in here
        remote.wait(extra_ms)
        remote.release(button)
        remote.wait(50)
        assert remote.reports == [(button.endpoint, code) for code in expected]
