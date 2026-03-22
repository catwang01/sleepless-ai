from __future__ import annotations

import argparse
from typing import Protocol


class AgentLoop(Protocol):
    def run(self, args: argparse.Namespace) -> int: ...

