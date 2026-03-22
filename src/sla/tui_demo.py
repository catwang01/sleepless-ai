from __future__ import annotations

import curses
import time
from dataclasses import dataclass


@dataclass
class AppState:
    counter: int = 0
    running: bool = True
    last_input: str = "(none)"
    ticks: int = 0


def handle_input(state: AppState, key: str) -> None:
    """Update state based on a logical key event."""

    state.last_input = key
    if key == "UP":
        state.counter += 1
    elif key == "DOWN":
        state.counter -= 1
    elif key in {"r", "R"}:
        state.counter = 0
    elif key in {"q", "Q"}:
        state.running = False


def loop_step(state: AppState, key: str | None) -> None:
    """One main-loop iteration: input -> state update -> tick."""

    if key is not None:
        handle_input(state, key)
    state.ticks += 1


def render_lines(state: AppState, width: int, height: int) -> list[str]:
    """Render application state into text lines (frame buffer)."""

    width = max(20, width)
    height = max(8, height)
    spinner = "|/-\\"[state.ticks % 4]
    title = " TUI Demo: render + input + loop "
    title = title[: max(0, width - 2)]

    body = [
        f"Counter     : {state.counter}",
        f"Last input  : {state.last_input}",
        f"Tick        : {state.ticks} {spinner}",
        "",
        "Controls:",
        "  Up Arrow   -> +1",
        "  Down Arrow -> -1",
        "  r          -> reset",
        "  q          -> quit",
    ]

    top = "+" + "-" * (width - 2) + "+"
    lines = [top, "|" + title.ljust(width - 2) + "|"]

    max_body_rows = max(0, height - 3)
    for row in body[:max_body_rows]:
        lines.append("|" + row[: width - 2].ljust(width - 2) + "|")

    while len(lines) < height - 1:
        lines.append("|" + " " * (width - 2) + "|")

    lines.append(top)
    return lines[:height]


def _read_key(stdscr: curses.window) -> str | None:
    code = stdscr.getch()
    if code == -1:
        return None
    if code == curses.KEY_UP:
        return "UP"
    if code == curses.KEY_DOWN:
        return "DOWN"
    if 0 <= code <= 255:
        return chr(code)
    return None


def _draw_frame(stdscr: curses.window, lines: list[str]) -> None:
    stdscr.erase()
    for i, line in enumerate(lines):
        try:
            stdscr.addnstr(i, 0, line, len(line))
        except curses.error:
            # Ignore drawing errors near edges on tiny terminals.
            pass
    stdscr.refresh()


def run(stdscr: curses.window, fps: int = 30) -> None:
    curses.curs_set(0)
    stdscr.keypad(True)
    stdscr.nodelay(True)

    frame_time = 1.0 / max(1, fps)
    state = AppState()

    while state.running:
        started = time.monotonic()
        key = _read_key(stdscr)
        loop_step(state, key)

        height, width = stdscr.getmaxyx()
        _draw_frame(stdscr, render_lines(state, width, height))

        elapsed = time.monotonic() - started
        if elapsed < frame_time:
            time.sleep(frame_time - elapsed)


def main() -> int:
    curses.wrapper(run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
