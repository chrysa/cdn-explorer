import type { FileNode } from "@/domain/types";

export function flatten(nodes: FileNode[]): FileNode[] {
  return nodes.flatMap((node) => [node, ...flatten(node.children)]);
}

export function countFiles(nodes: FileNode[]): number {
  return flatten(nodes).filter((node) => !node.is_dir).length;
}

export function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}
