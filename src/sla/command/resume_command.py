from __future__ import annotations

import argparse
from collections.abc import Callable


def run_resume_command(args: argparse.Namespace, run_loop_command: Callable[[argparse.Namespace], int]) -> int:
    args.resume = args.resume_target
    return run_loop_command(args)
