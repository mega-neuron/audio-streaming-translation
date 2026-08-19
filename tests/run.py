"""Run every async test in this package. No pytest needed:

    python -m tests.run
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import sys
import traceback

MODULES = ["tests.test_audio", "tests.test_segments", "tests.test_reading"]


async def main() -> int:
    passed, failed = 0, 0

    for name in MODULES:
        module = importlib.import_module(name)
        print(f"\n{name}")
        tests = [
            (n, f) for n, f in vars(module).items()
            if n.startswith("test_") and inspect.iscoroutinefunction(f)
        ]
        for test_name, fn in tests:
            label = test_name.removeprefix("test_").replace("_", " ")
            try:
                await fn()
            except Exception:  # noqa: BLE001
                failed += 1
                print(f"  FAIL  {label}")
                print("        " + traceback.format_exc().strip().replace("\n", "\n        "))
            else:
                passed += 1
                print(f"  ok    {label}")

    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
