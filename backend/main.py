from __future__ import annotations

import logging
import os
import sqlite3

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .codex_app_client import CodexAppClient, HttpTransport, StdioTransport
from .interpreter import Interpreter
from .langgraph_runner import EventBroker, LangGraphRunner
from .lock_manager import LockManager
from .node_title_planner import NodeTitlePlanner
from .observability import configure_logging
from .orchestrator import Orchestrator
from .routers import events, metrics, projects
from .storage import Storage
from .worker_adapter import WorkerAdapter

logger = logging.getLogger(__name__)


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
    codex_transport = os.getenv("PLANNINGTREE_CODEX_TRANSPORT", "")
    interpreter_mode = os.getenv("PLANNINGTREE_INTERPRETER_MODE", "stub")

    # Build CodexAppClient when worker_mode is codex_app.
    codex_client: CodexAppClient | None = None
    if worker_mode in {"codex_app", "codex_app_server"}:
        transport_type = codex_transport.strip().lower() or "stdio"
        if transport_type == "http":
            transport = HttpTransport(
                api_key=os.getenv("OPENAI_API_KEY"),
                model=os.getenv("PLANNINGTREE_CODEX_MODEL", "codex-mini-latest"),
            )
        else:
            transport = StdioTransport(
                codex_cmd=codex_cmd,
                api_key=os.getenv("OPENAI_API_KEY"),
            )
        codex_client = CodexAppClient(transport)
        codex_client.start()
        logger.info("CodexAppClient started (transport=%s)", transport_type)

    storage = Storage(data_root=data_root)
    storage.ensure_supported_schema_versions()
    lock_manager = LockManager(storage.project_root, stale_timeout_seconds=60)

    # LangGraph checkpointer (SqliteSaver) for split graph state persistence
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
        checkpoint_db_path = os.path.join(storage.project_root, ".langgraph_checkpoints.db")
        checkpoint_conn = sqlite3.connect(checkpoint_db_path, check_same_thread=False)
        checkpointer = SqliteSaver(checkpoint_conn)
    except Exception:
        checkpoint_conn = None
        checkpointer = None

    worker_adapter = WorkerAdapter(
        mode=worker_mode,
        plan_source=plan_source,
        plan_timeout_sec=plan_timeout_sec,
        split_source=split_source,
        split_timeout_sec=split_timeout_sec,
        codex_cmd=codex_cmd,
        codex_client=codex_client,
        checkpointer=checkpointer,
    )
    interpreter = Interpreter(mode=interpreter_mode)
    node_title_planner = NodeTitlePlanner(
        source=node_title_source,
        codex_cmd=codex_cmd,
        timeout_sec=node_title_timeout_sec,
        codex_client=codex_client,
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

    if codex_client is not None:
        app.state.codex_client = codex_client

        @app.on_event("shutdown")
        def _shutdown_codex_client() -> None:
            app.state.codex_client.stop()
            logger.info("CodexAppClient stopped")

    if checkpoint_conn is not None:
        app.state.checkpoint_conn = checkpoint_conn

        @app.on_event("shutdown")
        def _shutdown_checkpoint_db() -> None:
            app.state.checkpoint_conn.close()
            logger.info("LangGraph checkpoint DB closed")

    return app


app = create_app()
