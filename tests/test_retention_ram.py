import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "helper_scripts"))

from check_retention_ram import (  # noqa: E402
    RETENTION_END,
    SRAM_END,
    read_end_of_bss,
    spare_retention_bytes,
)

BATTERY_IMAGES = sorted(ROOT.glob("bin/end_device/REMOTE_*/*.bin"))


def make_image(end_bss: int) -> bytes:
    startup = struct.pack(
        "<IIIIII", 0x12, 0x13, 0x842680, SRAM_END, 0x842480, end_bss
    )
    return bytes(0x18C) + startup + bytes(0x400)


@pytest.mark.parametrize("spare", [2496, 1, 0, -1, -2604])
def test_spare_bytes_are_measured_from_the_retention_limit(spare: int):
    assert spare_retention_bytes(make_image(RETENTION_END - spare)) == spare


def test_other_files_are_rejected():
    with pytest.raises(ValueError):
        read_end_of_bss(bytes(0x1000))


def test_battery_images_are_found():
    assert BATTERY_IMAGES


@pytest.mark.parametrize("image", BATTERY_IMAGES, ids=lambda path: path.parent.name)
def test_battery_image_keeps_its_state_during_sleep(image: Path):
    assert spare_retention_bytes(image.read_bytes()) >= 0
