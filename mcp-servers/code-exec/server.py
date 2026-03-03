#!/usr/bin/env python3
"""
MCP Server: code-exec
Provides a sandboxed build environment with file operations and command execution.
All file operations are confined to a configurable builds directory.
"""

import asyncio
import hashlib
import os
import shlex
from pathlib import Path

from mcp.server.fastmcp import FastMCP

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BUILDS_ROOT = Path(os.environ.get("BUILDS_ROOT", os.path.expanduser("~/kirby-workspace/builds")))
MAX_FILE_SIZE = 1 * 1024 * 1024  # 1 MB
COMMAND_TIMEOUT = 60  # seconds

ALLOWED_COMMANDS: set[str] = {
    "node",
    "npm",
    "npx",
    "git",
    "tsc",
    "eslint",
    "prettier",
    "cat",
    "ls",
    "mkdir",
    "cp",
    "mv",
    "rm",
    "echo",
    "find",
    "wc",
}

# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------

mcp = FastMCP("code-exec")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _resolve_safe(relative_path: str) -> Path:
    """Resolve *relative_path* inside BUILDS_ROOT and reject traversal."""
    resolved = (BUILDS_ROOT / relative_path).resolve()
    if resolved != BUILDS_ROOT and not str(resolved).startswith(str(BUILDS_ROOT) + os.sep):
        raise ValueError(
            f"Path escapes the builds directory: {relative_path!r}"
        )
    return resolved


def _validate_command(argv: list[str]) -> None:
    """Ensure the base command is on the allowlist."""
    if not argv:
        raise ValueError("Empty command")
    base = Path(argv[0]).name
    if base not in ALLOWED_COMMANDS:
        raise ValueError(
            f"Command {base!r} is not allowed. "
            f"Allowed: {', '.join(sorted(ALLOWED_COMMANDS))}"
        )


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool()
async def write_file(relative_path: str, content: str) -> str:
    """Write content to a file within the builds directory.

    Args:
        relative_path: Path relative to the builds root.
        content: Text content to write. Maximum 1 MB.
    """
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_FILE_SIZE:
        return f"Error: content exceeds maximum file size of {MAX_FILE_SIZE} bytes ({len(encoded)} bytes given)."

    target = _resolve_safe(relative_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(encoded)
    return f"Wrote {len(encoded)} bytes to {relative_path}"


@mcp.tool()
async def read_file(relative_path: str) -> str:
    """Read a file from the builds directory.

    Args:
        relative_path: Path relative to the builds root.
    """
    target = _resolve_safe(relative_path)
    if not target.is_file():
        return f"Error: {relative_path!r} is not a file or does not exist."
    return target.read_text(encoding="utf-8", errors="replace")


@mcp.tool()
async def list_files(relative_path: str = ".", recursive: bool = False) -> str:
    """List files in a directory within builds.

    Args:
        relative_path: Directory path relative to builds root. Defaults to ".".
        recursive: If True, list all files recursively.
    """
    target = _resolve_safe(relative_path)
    if not target.is_dir():
        return f"Error: {relative_path!r} is not a directory or does not exist."

    entries: list[str] = []
    if recursive:
        for root, dirs, files in os.walk(target):
            dirs.sort()
            for name in sorted(files):
                full = Path(root) / name
                entries.append(str(full.relative_to(BUILDS_ROOT)))
    else:
        for child in sorted(target.iterdir()):
            suffix = "/" if child.is_dir() else ""
            entries.append(str(child.relative_to(BUILDS_ROOT)) + suffix)

    if not entries:
        return "(empty directory)"
    return "\n".join(entries)


@mcp.tool()
async def run_command(command: str, working_dir: str = ".") -> str:
    """Execute an allowed command with a 60-second timeout.

    The command is split via POSIX shell rules (no actual shell is invoked).
    Only commands on the allowlist may be executed.

    Args:
        command: The command string to execute (will be split with shlex).
        working_dir: Working directory relative to builds root. Defaults to ".".
    """
    cwd = _resolve_safe(working_dir)
    if not cwd.is_dir():
        return f"Error: working directory {working_dir!r} does not exist."

    try:
        argv = shlex.split(command)
    except ValueError as exc:
        return f"Error: failed to parse command: {exc}"

    try:
        _validate_command(argv)
    except ValueError as exc:
        return f"Error: {exc}"

    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=COMMAND_TIMEOUT
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return f"Error: command timed out after {COMMAND_TIMEOUT} seconds."
    except FileNotFoundError:
        return f"Error: command {argv[0]!r} not found on this system."
    except Exception as exc:
        return f"Error: {exc}"

    parts: list[str] = []
    parts.append(f"exit code: {proc.returncode}")
    if stdout:
        parts.append(f"--- stdout ---\n{stdout.decode('utf-8', errors='replace')}")
    if stderr:
        parts.append(f"--- stderr ---\n{stderr.decode('utf-8', errors='replace')}")
    return "\n".join(parts)


@mcp.tool()
async def compute_sha256(relative_path: str) -> str:
    """Compute the SHA-256 hash of a file in the builds directory.

    Args:
        relative_path: Path relative to the builds root.
    """
    target = _resolve_safe(relative_path)
    if not target.is_file():
        return f"Error: {relative_path!r} is not a file or does not exist."

    sha = hashlib.sha256()
    with open(target, "rb") as fh:
        while True:
            chunk = fh.read(8192)
            if not chunk:
                break
            sha.update(chunk)
    return sha.hexdigest()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--http", type=int, default=None, help="Run Streamable HTTP on this port")
    args = parser.parse_args()

    if args.http:
        mcp.settings.host = "127.0.0.1"
        mcp.settings.port = args.http
        mcp.settings.stateless_http = True
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")
