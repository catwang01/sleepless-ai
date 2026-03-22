from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any


class GitService:
    def __init__(self, *, subprocess_module: Any = subprocess) -> None:
        self._subprocess = subprocess_module

    def run(self, args: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
        return self._subprocess.run(
            ["git", *args],
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
        )
