from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .interpreter import Interpreter
from .langgraph_runner import EventBroker, LangGraphRunner
from .lock_manager import LockManager
from .node_title_planner import NodeTitlePlanner
from .observability import configure_logging
from .orchestrator import Orchestrator
from .routers import events, metrics, projects
from .storage import Storage
from .worker_adapter import WorkerAdapter


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(title="PlanningTree WS v1", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    data_root = os.getenv("PLANNINGTREE_DATA_ROOT")
    worker_mode = os.getenv("PLANNINGTREE_WORKER_MODE", "real_codex_cli")
    plan_source = os.getenv("PLANNINGTREE_PLAN_SOURCE", "deterministic")
    plan_timeout_raw = os.getenv("PLANNINGTREE_PLAN_TIMEOUT_SEC", "60")
    split_source = os.getenv("PLANNINGTREE_SPLIT_SOURCE", "real")
    split_timeout_raw = os.getenv("PLANNINGTREE_SPLIT_TIMEOUT_SEC", "60")
    node_title_source = os.getenv("PLANNINGTREE_NODE_TITLE_SOURCE", "real")
    node_title_timeout_raw = os.getenv("PLANNINGTREE_NODE_TITLE_TIMEOUT_SEC", "20")
    try:
        plan_timeout_sec = int(plan_timeout_raw)
    except ValueError:
        plan_timeout_sec = 60
    try:
        split_timeout_sec = int(split_timeout_raw)
    except ValueError:
        split_timeout_sec = 60
    try:
        node_title_timeout_sec = int(node_title_timeout_raw)
    except ValueError:
        node_title_timeout_sec = 20
    codex_cmd = os.getenv("PLANNINGTREE_CODEX_CMD", "codex")
    interpreter_mode = os.getenv("PLANNINGTREE_INTERPRETER_MODE", "stub")

    storage = Storage(data_root=data_root)
    storage.ensure_supported_schema_versions()
    lock_manager = LockManager(storage.project_root, stale_timeout_seconds=60)
    worker_adapter = WorkerAdapter(
        mode=worker_mode,
        plan_source=plan_source,
        plan_timeout_sec=plan_timeout_sec,
        split_source=split_source,
        split_timeout_sec=split_timeout_sec,
        codex_cmd=codex_cmd,
    )
    interpreter = Interpreter(mode=interpreter_mode)
    node_title_planner = NodeTitlePlanner(
        source=node_title_source,
        codex_cmd=codex_cmd,
        timeout_sec=node_title_timeout_sec,
    )
    orchestrator = Orchestrator(storage, worker_adapter, interpreter, node_title_planner)
    event_broker = EventBroker()
    runner = LangGraphRunner(orchestrator, storage, event_broker, lock_manager)

    app.state.storage = storage
    app.state.event_broker = event_broker
    app.state.runner = runner

    app.include_router(projects.router)
    app.include_router(events.router)
    app.include_router(metrics.router)
    return app


app = create_app()
