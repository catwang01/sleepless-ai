from __future__ import annotations

from codex_supervisor.services import CodexService


def test_format_stream_event_line_command() -> None:
    line = '{"type":"tool_call","tool_name":"exec_command","arguments":{"cmd":"rg -n TODO src"}}'
    msg = CodexService.format_stream_event_line(line, stream_name="stdout")
    assert msg is not None
    assert "运行命令:" in msg
    assert "rg -n TODO src" in msg


def test_format_stream_event_line_read_file() -> None:
    line = '{"type":"tool_call","name":"read_file","path":"src/app.py"}'
    msg = CodexService.format_stream_event_line(line, stream_name="stdout")
    assert msg == "读取文件: src/app.py"


def test_format_stream_event_line_write_file() -> None:
    line = '{"type":"tool_call","name":"apply_patch","path":"src/main.py"}'
    msg = CodexService.format_stream_event_line(line, stream_name="stdout")
    assert msg == "修改文件: src/main.py"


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
