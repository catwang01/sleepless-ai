from __future__ import annotations

from sla.infrastructure.codex_service import CodexService


def test_format_stream_event_line_command() -> None:
    line = '{"type":"tool_call","tool_name":"exec_command","arguments":{"cmd":"rg -n TODO src"}}'
    msg = CodexService.format_stream_event_line(line, stream_name="stdout")
    assert msg is not None
    assert msg == "搜索内容: src"


def test_format_stream_event_line_command_with_line_range() -> None:
    line = '{"type":"tool_call","tool_name":"exec_command","arguments":{"cmd":"nl -ba src/app.py | sed -n \\"10,20p\\""}}'
    msg = CodexService.format_stream_event_line(line, stream_name="stdout")
    assert msg == "读取文件: src/app.py (第10-20行, 共11行)"


def test_format_stream_event_line_read_file() -> None:
    line = '{"type":"tool_call","name":"read_file","path":"src/app.py"}'
    msg = CodexService.format_stream_event_line(line, stream_name="stdout")
    assert msg == "读取文件: src/app.py"


def test_format_stream_event_line_write_file() -> None:
    line = '{"type":"tool_call","name":"apply_patch","path":"src/main.py"}'
    msg = CodexService.format_stream_event_line(line, stream_name="stdout")
    assert msg == "修改文件: src/main.py"


def test_format_stream_event_line_patch_has_line_stats() -> None:
    patch = "*** Begin Patch\\n*** Update File: src/a.py\\n@@\\n-old\\n+new\\n*** End Patch"
    line = '{"type":"tool_call","name":"apply_patch","arguments":{"patch":"' + patch + '"}}'
    msg = CodexService.format_stream_event_line(line, stream_name="stdout")
    assert msg == "修改文件: src/a.py (+1/-1行)"


def test_format_stream_event_line_search() -> None:
    line = '{"type":"tool_call","name":"search_query","query":"worker session"}'
    msg = CodexService.format_stream_event_line(line, stream_name="stdout")
    assert msg == "搜索内容: worker session"


def test_format_stream_event_line_ignores_unknown_stdout_json() -> None:
    line = '{"type":"response.output_text.delta","delta":"hello"}'
    msg = CodexService.format_stream_event_line(line, stream_name="stdout")
    assert msg is None


def test_format_stream_event_line_keeps_stderr_text() -> None:
    line = "Method not allowed"
    msg = CodexService.format_stream_event_line(line, stream_name="stderr")
    assert msg == "Method not allowed"


def test_should_emit_stderr_line_suppresses_non_error_structured_event() -> None:
    line = '{"type":"tool_call","tool_name":"exec_command","arguments":{"cmd":"Get-ChildItem"}}'

    assert CodexService.should_emit_stderr_line(line) is False


def test_should_emit_stderr_line_keeps_error_structured_event() -> None:
    line = '{"type":"error","message":"command failed"}'

    assert CodexService.should_emit_stderr_line(line) is True
