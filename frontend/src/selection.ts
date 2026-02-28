import type { NodeRecord } from "./contracts";

export function resolveSelectedNodeId(
  nodes: NodeRecord[],
  userSelectedNodeId: string | null,
  currentNodeId: string | null
): string | null {
  if (userSelectedNodeId && nodes.some((node) => node.id === userSelectedNodeId)) {
    return userSelectedNodeId;
  }
  if (currentNodeId && nodes.some((node) => node.id === currentNodeId)) {
    return currentNodeId;
  }
  return nodes[0]?.id ?? null;
}

