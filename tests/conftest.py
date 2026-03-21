from __future__ import annotations

import sys
import asyncio
import inspect
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def pytest_configure(config) -> None:  # type: ignore[no-untyped-def]
    config.addinivalue_line("markers", "asyncio: run async test function in an event loop")


def pytest_pyfunc_call(pyfuncitem) -> bool | None:  # type: ignore[no-untyped-def]
    test_func = pyfuncitem.obj
    if not inspect.iscoroutinefunction(test_func):
        return None
    asyncio.run(test_func(**pyfuncitem.funcargs))
    return True
