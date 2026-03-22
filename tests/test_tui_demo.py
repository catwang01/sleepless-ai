from __future__ import annotations

from sla.tui_demo import AppState, handle_input, loop_step, render_lines


def test_handle_input_updates_counter_and_quit() -> None:
    state = AppState()

    handle_input(state, "UP")
    handle_input(state, "UP")
    handle_input(state, "DOWN")

    assert state.counter == 1
    assert state.last_input == "DOWN"
    assert state.running is True

    handle_input(state, "q")
    assert state.running is False


def test_handle_input_reset() -> None:
    state = AppState(counter=9)

    handle_input(state, "r")

    assert state.counter == 0
    assert state.last_input == "r"


def test_loop_step_increments_ticks_with_or_without_input() -> None:
    state = AppState()

    loop_step(state, None)
    loop_step(state, "UP")

    assert state.ticks == 2
    assert state.counter == 1


def test_render_lines_contains_main_sections_and_matches_height() -> None:
    state = AppState(counter=3, last_input="UP", ticks=5)

    lines = render_lines(state, width=40, height=12)

    assert len(lines) == 12
    assert lines[0].startswith("+") and lines[0].endswith("+")
    assert any("Counter" in line for line in lines)
    assert any("Last input" in line for line in lines)
    assert any("Controls:" in line for line in lines)
