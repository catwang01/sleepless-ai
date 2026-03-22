from __future__ import annotations

from pathlib import Path


class PromptLoader:
    def __init__(self, prompts_dir: Path | None = None) -> None:
        self.prompts_dir = prompts_dir or (Path(__file__).resolve().parents[2] / "resources" / "prompts")
        self._cache: dict[str, str] = {}

    def load(self, prompt_name: str) -> str:
        return self.load_prompt(prompt_name)

    def load_prompt(self, prompt_name: str, **format_kwargs: str) -> str:
        normalized_name = (prompt_name or "").strip()
        if not normalized_name:
            raise ValueError("prompt_name must be a non-empty string")

        filename = normalized_name if normalized_name.endswith(".md") else f"{normalized_name}.md"
        content = self._cache.get(filename)
        if content is None:
            path = self.prompts_dir / filename
            if not path.exists() or not path.is_file():
                raise FileNotFoundError(f"Prompt file not found: {path}")

            content = path.read_text(encoding="utf-8").strip()
            if not content:
                raise ValueError(f"Prompt file is empty: {path}")

            self._cache[filename] = content

        if not format_kwargs:
            return content

        try:
            return content.format(**format_kwargs)
        except KeyError as exc:
            missing_key = exc.args[0]
            raise ValueError(f"Missing prompt format key: {missing_key}") from exc
