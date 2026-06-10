"""Central configuration. Everything comes from environment variables (.env),
never hardcoded — especially the API key."""
import os

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes")


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


class Settings:
    # LLM
    anthropic_api_key: str = os.environ.get("ANTHROPIC_API_KEY", "")
    model: str = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-6")
    llm_max_tokens: int = _int("LLM_MAX_TOKENS", 8192)

    # Agent loop budgets — the "don't melt my wallet" knobs.
    max_iterations: int = _int("MAX_ITERATIONS", 20)
    max_tokens_budget: int = _int("MAX_TOKENS_BUDGET", 300_000)
    tool_timeout_seconds: int = _int("TOOL_TIMEOUT_SECONDS", 30)
    task_timeout_seconds: int = _int("TASK_TIMEOUT_SECONDS", 600)
    tool_output_max_chars: int = _int("TOOL_OUTPUT_MAX_CHARS", 8000)

    # Sandbox
    sandbox_image: str = os.environ.get("SANDBOX_IMAGE", "python:3.12-slim")
    sandbox_memory_limit: str = os.environ.get("SANDBOX_MEMORY_LIMIT", "512m")
    sandbox_cpu_limit: float = float(os.environ.get("SANDBOX_CPU_LIMIT", "1.0"))
    sandbox_network_enabled: bool = _bool("SANDBOX_NETWORK_ENABLED", False)

    # Scheduler
    max_concurrent_tasks: int = _int("MAX_CONCURRENT_TASKS", 2)

    # Paths. WORKSPACE_ROOT is the path as seen by *this* process.
    # HOST_WORKSPACE_ROOT is the same directory as seen by the *docker host* —
    # required because the daemon resolves sandbox bind mounts on the host,
    # not inside the API container (classic sibling-container gotcha).
    workspace_root: str = os.path.abspath(os.environ.get("WORKSPACE_ROOT", "./workspaces"))
    host_workspace_root: str = os.environ.get("HOST_WORKSPACE_ROOT", "") or os.path.abspath(
        os.environ.get("WORKSPACE_ROOT", "./workspaces")
    )
    host_repo_path: str = os.environ.get("HOST_REPO_PATH", "")


settings = Settings()
