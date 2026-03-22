from __future__ import annotations

from typing import Any


def new_activity_summary() -> dict[str, Any]:
    return {
        "read_files": set(),
        "modified_files": set(),
        "deleted_files": set(),
        "searches": 0,
        "commands": 0,
    }


def _extract_path_from_action_message(message: str) -> str | None:
    if ":" not in message:
        return None
    payload = message.split(":", 1)[1].strip()
    if not payload:
        return None
    path = payload.split(" (", 1)[0].strip()
    return path or None


def record_activity(summary: dict[str, Any], message: str) -> None:
    if message.startswith("读取文件:"):
        path = _extract_path_from_action_message(message)
        if path:
            summary["read_files"].add(path)
        return
    if message.startswith("修改文件:"):
        path = _extract_path_from_action_message(message)
        if path:
            summary["modified_files"].add(path)
        return
    if message.startswith("删除文件:"):
        path = _extract_path_from_action_message(message)
        if path:
            summary["deleted_files"].add(path)
        return
    if message.startswith("搜索内容:") or message.startswith("搜索文件:"):
        summary["searches"] += 1
        return
    if message.startswith("运行命令:"):
        summary["commands"] += 1
        return
    if message.startswith("查看目录:"):
        summary["commands"] += 1
        return


def freeze_activity_summary(summary: dict[str, Any]) -> dict[str, Any]:
    read_files = sorted(summary["read_files"])
    modified_files = sorted(summary["modified_files"])
    deleted_files = sorted(summary["deleted_files"])
    return {
        "read_file_count": len(read_files),
        "modified_file_count": len(modified_files),
        "deleted_file_count": len(deleted_files),
        "search_count": int(summary["searches"]),
        "command_count": int(summary["commands"]),
        "read_files": read_files,
        "modified_files": modified_files,
        "deleted_files": deleted_files,
    }


def format_activity_summary(summary: dict[str, Any]) -> str:
    return (
        f"读文件 {summary['read_file_count']} 个, "
        f"改文件 {summary['modified_file_count']} 个, "
        f"删文件 {summary['deleted_file_count']} 个, "
        f"搜索 {summary['search_count']} 次, "
        f"命令 {summary['command_count']} 条"
    )

