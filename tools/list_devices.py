"""Show the WASAPI loopback devices, so you can pin LIVETL_DEVICE_INDEX.

    python -m tools.list_devices
"""

from __future__ import annotations

from livetl.audio import describe_devices


def main() -> int:
    devices = describe_devices()
    if not devices:
        print("No WASAPI loopback devices found. Is an output device enabled?")
        return 1

    print("\nWASAPI loopback devices (system audio):\n")
    for dev in devices:
        mark = "*" if dev["is_default"] else " "
        print(f" {mark} [{dev['index']:>2}] {dev['name']}")
        print(f"      {dev['channels']} ch @ {dev['rate']} Hz")
    print("\n  * = picked automatically. To force another, set LIVETL_DEVICE_INDEX in .env\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
