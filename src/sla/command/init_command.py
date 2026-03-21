from __future__ import annotations

from pathlib import Path


def run_init_command(
    output: str,
    agents_output: str,
    *,
    force: bool,
    default_init_config: str,
    default_init_agents: str,
) -> int:
    output_path = Path(output).expanduser()
    agents_output_path = Path(agents_output).expanduser()

    existing_targets: list[Path] = []
    if output_path.exists():
        existing_targets.append(output_path)
    if agents_output_path.exists():
        existing_targets.append(agents_output_path)
    if existing_targets and not force:
        existing_text = ", ".join(str(p) for p in existing_targets)
        print(f"Init target already exists: {existing_text}. Use --force to overwrite.")
        return 2

    output_path.parent.mkdir(parents=True, exist_ok=True)
    agents_output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(default_init_config, encoding="utf-8")
    root_agents_path = Path("AGENTS.md")
    if root_agents_path.exists():
        agents_text = root_agents_path.read_text(encoding="utf-8")
    else:
        agents_text = default_init_agents
    agents_output_path.write_text(agents_text, encoding="utf-8")
    print(f"Created config: {output_path}")
    print(f"Created agents file: {agents_output_path}")
    return 0
