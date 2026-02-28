import subprocess
import sys
from pathlib import Path


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    extra_args = sys.argv[1:]
    cmd = ["npm", "--prefix", "frontend", "run", "test:e2e"]
    if extra_args:
        cmd.extend(["--", *extra_args])
    completed = subprocess.run(cmd, cwd=repo_root, check=False)
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())

