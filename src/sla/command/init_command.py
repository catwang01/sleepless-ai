from __future__ import annotations

from pathlib import Path

DEFAULTS_DIR = Path(__file__).resolve().parents[1] / "default"
DEFAULT_INIT_CONFIG_PATH = DEFAULTS_DIR / "config.template.json"
DEFAULT_INIT_AGENTS_PATH = DEFAULTS_DIR / "AGENTS.md"


def _read_template(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _project_root_from_target(path: Path) -> Path:
    parent = path.parent
    if parent.name == ".sla":
        return parent.parent
    return parent


def _resolve_root_agents_path(*, output_path: Path, agents_output_path: Path) -> Path:
    output_root = _project_root_from_target(output_path)
    agents_root = _project_root_from_target(agents_output_path)
    if output_root == agents_root:
        return output_root / "AGENTS.md"
    # Prefer config output root because it defines the initialized project scope.
    return output_root / "AGENTS.md"


def run_init_command(
    output: str,
    agents_output: str,
    *,
    force: bool,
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
    output_path.write_text(_read_template(DEFAULT_INIT_CONFIG_PATH), encoding="utf-8")
    root_agents_path = _resolve_root_agents_path(output_path=output_path, agents_output_path=agents_output_path)
    if root_agents_path.exists():
        agents_text = root_agents_path.read_text(encoding="utf-8")
    else:
        agents_text = _read_template(DEFAULT_INIT_AGENTS_PATH)
    agents_output_path.write_text(agents_text, encoding="utf-8")
    print(f"Created config: {output_path}")
    print(f"Created agents file: {agents_output_path}")
    return 0
