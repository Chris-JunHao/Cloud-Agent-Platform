"""Tool registry: Claude-facing JSON schemas + dispatch into the sandbox.

The schemas are deliberately prescriptive about *when* to use each tool —
Claude's tool choice quality depends heavily on the description text.
Adding a tool = add a schema here + a handler in EXECUTORS. Nothing else.
"""
from typing import Tuple

from app.config import settings
from app.sandbox.docker_sandbox import DockerSandbox

TOOL_SCHEMAS = [
    {
        "name": "run_command",
        "description": (
            "Execute a shell command inside your isolated sandbox and get "
            "stdout+stderr. Use this for searching (grep), counting, running "
            "scripts, or anything the other tools don't cover. The working "
            "directory is /workspace; the target repository is mounted "
            "read-only at /workspace/repo. There is NO network access. "
            f"Commands are killed after {settings.tool_timeout_seconds}s."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "POSIX shell command to run"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "read_file",
        "description": (
            "Read a text file from the sandbox filesystem. Prefer this over "
            "`cat` via run_command. Output is truncated for very large files — "
            "use run_command with grep/sed to inspect specific parts instead."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute or /workspace-relative path"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "write_file",
        "description": (
            "Create or overwrite a file in the sandbox. Use this for your "
            "final deliverables (e.g. reports) — write them under /workspace "
            "so the user can retrieve them. /workspace/repo is read-only."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Destination path, e.g. /workspace/report.md"},
                "content": {"type": "string", "description": "Full file content (UTF-8)"},
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "list_dir",
        "description": "List a directory (ls -la). Use to explore the filesystem layout first.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Directory path, e.g. /workspace/repo"},
            },
            "required": ["path"],
        },
    },
]

EXECUTORS = {
    "run_command": lambda sb, inp: sb.run_command(inp["command"]),
    "read_file": lambda sb, inp: sb.read_file(inp["path"]),
    "write_file": lambda sb, inp: sb.write_file(inp["path"], inp["content"]),
    "list_dir": lambda sb, inp: sb.list_dir(inp["path"]),
}


def execute_tool(sandbox: DockerSandbox, name: str, tool_input: dict) -> Tuple[str, bool]:
    """Returns (content, is_error). Errors are returned as content, never raised:
    the agent loop feeds them back so the model can self-correct."""
    executor = EXECUTORS.get(name)
    if executor is None:
        return f"Unknown tool: {name}", True
    try:
        exit_code, output = executor(sandbox, tool_input)
    except KeyError as e:
        return f"Missing required parameter: {e}", True
    except Exception as e:  # sandbox/docker failures must not kill the loop
        return f"Tool execution failed: {type(e).__name__}: {e}", True

    if len(output) > settings.tool_output_max_chars:
        output = (
            output[: settings.tool_output_max_chars]
            + f"\n... [truncated, {len(output)} chars total — narrow your query]"
        )
    if exit_code != 0:
        return f"[exit code {exit_code}]\n{output}", True
    return output or "(no output)", False
