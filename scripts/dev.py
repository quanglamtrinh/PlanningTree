import argparse
import os
import signal
import shutil
import subprocess
import sys
from pathlib import Path


def terminate_process(proc: subprocess.Popen[bytes] | subprocess.Popen[str] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def resolve_codex_cmd(explicit_value: str) -> str:
    if explicit_value:
        return explicit_value
    discovered = shutil.which("codex")
    if discovered:
        return discovered
    extension_root = Path.home() / ".vscode" / "extensions"
    if extension_root.exists():
        for candidate in sorted(extension_root.glob("openai.chatgpt-*"), reverse=True):
            candidate_exe = candidate / "bin" / "windows-x86_64" / "codex.exe"
            if candidate_exe.exists():
                return str(candidate_exe)
    return "codex"


def main() -> int:
    parser = argparse.ArgumentParser(description="Start PlanningTree backend + frontend.")
    parser.add_argument("--backend-port", type=int, default=8000)
    parser.add_argument("--frontend-port", type=int, default=5173)
    parser.add_argument("--backend-host", default="127.0.0.1")
    parser.add_argument("--frontend-host", default="127.0.0.1")
    parser.add_argument("--worker-mode", default="real_codex_cli")
    parser.add_argument("--interpreter-mode", default="stub")
    parser.add_argument("--split-source", default="real")
    parser.add_argument("--codex-cmd", default="")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    data_root = repo_root / ".local-data"

    backend_env = os.environ.copy()
    backend_env.setdefault("PLANNINGTREE_WORKER_MODE", args.worker_mode)
    backend_env.setdefault("PLANNINGTREE_INTERPRETER_MODE", args.interpreter_mode)
    backend_env.setdefault("PLANNINGTREE_SPLIT_SOURCE", args.split_source)
    backend_env.setdefault("PLANNINGTREE_DATA_ROOT", str(data_root))
    codex_cmd = resolve_codex_cmd(args.codex_cmd)
    backend_env.setdefault("PLANNINGTREE_CODEX_CMD", codex_cmd)

    frontend_env = os.environ.copy()
    frontend_env.setdefault("VITE_API_BASE", f"http://{args.backend_host}:{args.backend_port}")

    backend_cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "backend.main:app",
        "--host",
        args.backend_host,
        "--port",
        str(args.backend_port),
    ]
    frontend_cmd = [
        "npm",
        "--prefix",
        "frontend",
        "run",
        "dev",
        "--",
        "--host",
        args.frontend_host,
        "--port",
        str(args.frontend_port),
    ]

    backend_proc: subprocess.Popen[str] | None = None
    frontend_proc: subprocess.Popen[str] | None = None

    try:
        backend_proc = subprocess.Popen(backend_cmd, cwd=repo_root, env=backend_env)
        frontend_proc = subprocess.Popen(frontend_cmd, cwd=repo_root, env=frontend_env)

        def _handle_signal(_signum: int, _frame) -> None:
            terminate_process(frontend_proc)
            terminate_process(backend_proc)
            raise SystemExit(0)

        signal.signal(signal.SIGINT, _handle_signal)
        signal.signal(signal.SIGTERM, _handle_signal)

        while True:
            backend_code = backend_proc.poll()
            frontend_code = frontend_proc.poll()
            if backend_code is not None:
                print(f"Backend exited with code {backend_code}")
                terminate_process(frontend_proc)
                return backend_code
            if frontend_code is not None:
                print(f"Frontend exited with code {frontend_code}")
                terminate_process(backend_proc)
                return frontend_code
    finally:
        terminate_process(frontend_proc)
        terminate_process(backend_proc)


if __name__ == "__main__":
    raise SystemExit(main())
