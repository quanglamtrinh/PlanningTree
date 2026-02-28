import React, { useMemo, useState } from "react";

import type { VersionIndex, VersionRecord } from "../../contracts";

type Props = {
  versionIndex: VersionIndex | null;
  isPreviewMode: boolean;
  previewVersionId: string | null;
  staleWhilePreview: boolean;
  onPreviewVersion: (versionId: string) => Promise<void>;
  onRestoreVersion: (versionId: string) => Promise<void>;
  onReturnToLive: () => Promise<void>;
};

function versionBadgeLabel(activeVersionId: string | null): string {
  if (!activeVersionId) {
    return "v0";
  }
  if (activeVersionId.startsWith("v_")) {
    return `v${activeVersionId.slice(2)}`;
  }
  return activeVersionId;
}

function buildVersionRows(versions: VersionRecord[]): Array<{ item: VersionRecord; depth: number }> {
  const byId = new Map<string, VersionRecord>();
  const childrenByParent = new Map<string | null, VersionRecord[]>();
  for (const version of versions) {
    byId.set(version.version_id, version);
  }
  for (const version of versions) {
    const parentId = version.parent_version_id && byId.has(version.parent_version_id)
      ? version.parent_version_id
      : null;
    const list = childrenByParent.get(parentId) ?? [];
    list.push(version);
    childrenByParent.set(parentId, list);
  }
  for (const entries of childrenByParent.values()) {
    entries.sort((a, b) => a.created_at.localeCompare(b.created_at));
  }

  const rows: Array<{ item: VersionRecord; depth: number }> = [];
  const visit = (parentId: string | null, depth: number) => {
    const children = childrenByParent.get(parentId) ?? [];
    for (const child of children) {
      rows.push({ item: child, depth });
      visit(child.version_id, depth + 1);
    }
  };
  visit(null, 0);
  return rows;
}

export function VersionNavigator({
  versionIndex,
  isPreviewMode,
  previewVersionId,
  staleWhilePreview,
  onPreviewVersion,
  onRestoreVersion,
  onReturnToLive,
}: Props) {
  const [open, setOpen] = useState(false);
  const [previewingId, setPreviewingId] = useState<string | null>(null);
  const [restoringId, setRestoringId] = useState<string | null>(null);
  const versions = versionIndex?.versions ?? [];
  const activeVersionId = versionIndex?.active_version_id ?? null;

  const rows = useMemo(() => buildVersionRows(versions), [versions]);

  async function handlePreview(versionId: string) {
    setPreviewingId(versionId);
    try {
      await onPreviewVersion(versionId);
    } finally {
      setPreviewingId(null);
    }
  }

  async function handleRestore(versionId: string) {
    setRestoringId(versionId);
    try {
      await onRestoreVersion(versionId);
    } finally {
      setRestoringId(null);
    }
  }

  return (
    <section className="version-nav">
      <button
        type="button"
        className="version-nav-button"
        onClick={() => setOpen((value) => !value)}
      >
        {versionBadgeLabel(activeVersionId)}
      </button>
      {open ? (
        <div className="version-nav-panel">
          <div className="version-nav-head">
            <strong>Version History</strong>
            <button type="button" onClick={() => setOpen(false)}>
              Close
            </button>
          </div>
          {isPreviewMode ? (
            <div className="version-preview-banner">
              <span>Preview mode</span>
              {staleWhilePreview ? <span>Live state changed.</span> : null}
              <button type="button" onClick={() => void onReturnToLive()}>
                Return to Live
              </button>
            </div>
          ) : null}
          <div className="version-nav-list">
            {rows.length === 0 ? <p>No versions.</p> : null}
            {rows.map(({ item, depth }) => {
              const isActive = item.version_id === activeVersionId;
              const isPreview = item.version_id === previewVersionId;
              return (
                <div
                  key={item.version_id}
                  className={`version-row ${isActive ? "is-active" : ""} ${isPreview ? "is-preview" : ""}`}
                  style={{ paddingLeft: `${8 + depth * 14}px` }}
                >
                  <div className="version-row-main">
                    <button
                      type="button"
                      disabled={previewingId !== null}
                      onClick={() => void handlePreview(item.version_id)}
                    >
                      Preview
                    </button>
                    <span>{item.label}</span>
                    {isActive ? <span className="version-tag">active</span> : null}
                    {isPreview ? <span className="version-tag">preview</span> : null}
                  </div>
                  <div className="version-row-meta">
                    <span>{item.version_id}</span>
                    <span>{item.trigger}</span>
                  </div>
                  <button
                    type="button"
                    disabled={isPreviewMode || restoringId !== null}
                    onClick={() => void handleRestore(item.version_id)}
                  >
                    Restore
                  </button>
                </div>
              );
            })}
          </div>
        </div>
      ) : null}
    </section>
  );
}
