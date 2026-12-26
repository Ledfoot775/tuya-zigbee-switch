#!/usr/bin/env python3
"""Check that a Telink TLSR8258 battery image keeps its state while asleep.

Battery devices sleep in "deep retention" mode, which only powers the first
32 KB of SRAM (0x840000 to 0x848000). Variables placed above that line are
lost on every sleep. The SDK linker script has an ASSERT for this, but it is
commented out, so an image that is too big links without any warning.

The end of the variables (_end_bss_) is read from the literal pool of the SDK
start-up code (cstartup_8258.S, label DAT0), so this works on a plain .bin.
"""

import argparse
import struct
import sys
from pathlib import Path

SRAM_START = 0x840000
SRAM_END = 0x850000
RETENTION_END = 0x848000

# DAT0 starts with the IRQ and SVC mode constants, followed by the IRQ stack,
# the stack end, _start_bss_ and _end_bss_.
DAT0_MARKER = struct.pack("<II", 0x12, 0x13)
DAT0_FORMAT = "<IIIIII"
STARTUP_SIZE = 0x400


def read_end_of_bss(image: bytes) -> int:
    """Return the address of _end_bss_ stored in the start-up code."""
    size = struct.calcsize(DAT0_FORMAT)
    for offset in range(0, min(STARTUP_SIZE, len(image) - size), 4):
        if image[offset : offset + len(DAT0_MARKER)] != DAT0_MARKER:
            continue
        *_, stack_end, start_bss, end_bss = struct.unpack_from(
            DAT0_FORMAT, image, offset
        )
        if stack_end == SRAM_END and SRAM_START < start_bss <= end_bss < SRAM_END:
            return end_bss
    raise ValueError("start-up code not found, is this a TLSR8258 .bin file?")


def spare_retention_bytes(image: bytes) -> int:
    """Bytes left below the retention limit, negative if the image is too big."""
    return RETENTION_END - read_end_of_bss(image)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("bin_file", type=Path)
    args = parser.parse_args()

    try:
        spare = spare_retention_bytes(args.bin_file.read_bytes())
    except ValueError as error:
        print(f"ERROR: {args.bin_file}: {error}", file=sys.stderr)
        return 1
    if spare < 0:
        print(
            f"ERROR: {args.bin_file}: {-spare} bytes of variables do not fit in the "
            "32 KB of SRAM kept during deep retention sleep",
            file=sys.stderr,
        )
        return 1
    print(f"Retention RAM: {spare} bytes spare")
    return 0


if __name__ == "__main__":
    sys.exit(main())
