"""Configuration for PR Gatekeeper.

All configuration comes from the environment (and an optional local ``.env``
file, which is never committed). No secrets are ever stored in the repo.
Stdlib only.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _load_dotenv(path: str = ".env") -> None:
    """Load KEY=VALUE lines from ``.env`` into os.environ (no override)."""
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                os.environ.setdefault(key, value)
    except FileNotFoundError:
        pass


@dataclass
class Config:
    """Runtime configuration, resolved from the environment."""

    # Live GitHub mode. Empty means live mode refuses to run; mock mode works.
    github_token: str = ""
    github_repo: str = ""  # "owner/repo"
    github_api_base: str = "https://api.github.com"

    # Optional LLM review (OpenAI-compatible chat completions). Empty key means
    # rule-engine-only mode: the agent still does the full job.
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_s: int = 60

    # Safety gates. Auto-push is OFF unless explicitly enabled.
    auto_push: bool = False
    kill_file: str = "KILL"
    test_timeout_s: int = 300
    max_diff_files: int = 200
    max_diff_lines: int = 20_000

    # Run output.
    runs_dir: str = "runs"

    @classmethod
    def load(cls, dotenv_path: str = ".env") -> "Config":
        _load_dotenv(dotenv_path)
        return cls(
            github_token=os.environ.get("GITHUB_TOKEN", ""),
            github_repo=os.environ.get("GITHUB_REPO", ""),
            github_api_base=os.environ.get(
                "GITHUB_API_BASE", "https://api.github.com"
            ),
            llm_base_url=os.environ.get(
                "LLM_BASE_URL", "https://api.openai.com/v1"
            ),
            llm_api_key=os.environ.get("LLM_API_KEY", ""),
            llm_model=os.environ.get("LLM_MODEL", ""),
            llm_timeout_s=int(os.environ.get("LLM_TIMEOUT_S", "60")),
            auto_push=os.environ.get("GATEKEEPER_AUTO_PUSH", "").lower()
            in ("1", "true", "yes"),
            kill_file=os.environ.get("GATEKEEPER_KILL_FILE", "KILL"),
            test_timeout_s=int(os.environ.get("GATEKEEPER_TEST_TIMEOUT_S", "300")),
            max_diff_files=int(os.environ.get("GATEKEEPER_MAX_DIFF_FILES", "200")),
            max_diff_lines=int(os.environ.get("GATEKEEPER_MAX_DIFF_LINES", "20000")),
            runs_dir=os.environ.get("GATEKEEPER_RUNS_DIR", "runs"),
        )

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key and self.llm_model)

    @property
    def live_enabled(self) -> bool:
        return bool(self.github_token and self.github_repo)
