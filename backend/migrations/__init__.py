from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

from ..models import CURRENT_SCHEMA_VERSION


class MigrationError(RuntimeError):
    pass


class NewerSchemaVersionError(MigrationError):
    pass


MIGRATIONS: dict[tuple[str, str], Callable[[dict[str, Any]], dict[str, Any]]] = {}


def _parse_schema_version(version: str) -> int:
    try:
        return int(version)
    except Exception as exc:
        raise MigrationError(f"Invalid schema version: {version}") from exc


def migrate_snapshot(project_root: Path, snapshot: dict[str, Any]) -> dict[str, Any]:
    source_version = str(snapshot.get("schema_version", "1"))
    target_version = CURRENT_SCHEMA_VERSION
    if source_version == target_version:
        return snapshot

    source_int = _parse_schema_version(source_version)
    target_int = _parse_schema_version(target_version)
    if source_int > target_int:
        raise NewerSchemaVersionError(
            f"Schema version {source_version} is newer than supported {target_version}"
        )

    state_path = project_root / "state.json"
    meta_path = project_root / "meta.json"
    backup_state = project_root / f"state.pre_migration.v{source_version}.bak.json"
    backup_meta = project_root / f"meta.pre_migration.v{source_version}.bak.json"
    shutil.copyfile(state_path, backup_state)
    if meta_path.exists():
        shutil.copyfile(meta_path, backup_meta)

    working = dict(snapshot)
    try:
        current = source_int
        while current < target_int:
            next_version = current + 1
            key = (str(current), str(next_version))
            migrate_fn = MIGRATIONS.get(key)
            if migrate_fn is None:
                raise MigrationError(
                    f"Unsupported schema migration path {current} -> {next_version}"
                )
            working = migrate_fn(working)
            working["schema_version"] = str(next_version)
            current = next_version
        return working
    except Exception as exc:
        shutil.copyfile(backup_state, state_path)
        if backup_meta.exists():
            shutil.copyfile(backup_meta, meta_path)
        raise MigrationError(str(exc)) from exc

