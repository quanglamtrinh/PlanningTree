from __future__ import annotations

import subprocess
from pathlib import Path


def get_git_metadata(workspace_root: str) -> dict[str, str] | None:
    root = Path(workspace_root)
    if not (root / ".git").exists():
        return None
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(root),
            text=True,
            capture_output=True,
            check=False,
            timeout=5,
        )
        branch = subprocess.run(
            ["git", "branch", "--show-current"],
            cwd=str(root),
            text=True,
            capture_output=True,
            check=False,
            timeout=5,
        )
        if commit.returncode != 0:
            return None
        return {
            "head_commit": commit.stdout.strip(),
            "branch": branch.stdout.strip(),
        }
    except Exception:
        return None

