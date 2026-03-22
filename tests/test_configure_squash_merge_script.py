from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def _run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True)


def _init_repo(repo_dir: Path) -> None:
    _run(["git", "init"], cwd=repo_dir)
    _run(["git", "config", "user.name", "Test User"], cwd=repo_dir)
    _run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir)


def _copy_script(repo_dir: Path) -> Path:
    source = Path(__file__).resolve().parents[1] / "scripts" / "configure-squash-merge.sh"
    target = repo_dir / "scripts" / "configure-squash-merge.sh"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    return target


def test_configure_squash_merge_for_explicit_branch(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    _init_repo(repo_dir)
    script = _copy_script(repo_dir)

    _run(["bash", str(script), "release"], cwd=repo_dir)

    result = _run(
        ["git", "config", "--local", "--get", "branch.release.mergeoptions"],
        cwd=repo_dir,
    )
    assert result.stdout.strip() == "--squash"


def test_configure_squash_merge_defaults_to_current_branch(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    _init_repo(repo_dir)
    _run(["git", "checkout", "-b", "dev"], cwd=repo_dir)
    script = _copy_script(repo_dir)

    _run(["bash", str(script)], cwd=repo_dir)

    result = _run(
        ["git", "config", "--local", "--get", "branch.dev.mergeoptions"],
        cwd=repo_dir,
    )
    assert result.stdout.strip() == "--squash"
