import { useState } from "react";
import type { FileNode } from "@/domain/types";
import { countFiles, plural } from "@/domain/files";
import { ChevronRight, ChevronDown, Folder, File, Download } from "lucide-react";
import styles from "./FileTree.module.css";

interface Props {
  nodes: FileNode[];
  selected: Set<string>;
  onToggle: (url: string) => void;
  onDownload: (file: FileNode) => void;
  downloading: boolean;
}

type RowProps = Omit<Props, "nodes"> & { node: FileNode };

function FolderRow({ node, ...shared }: RowProps) {
  const [open, setOpen] = useState(false);
  const Chevron = open ? ChevronDown : ChevronRight;

  return (
    <li>
      <button type="button" className={styles.folder} aria-expanded={open} onClick={() => setOpen((v) => !v)}>
        <Chevron size={16} aria-hidden />
        <Folder size={16} aria-hidden />
        <span className={styles.name}>{node.name}</span>
        <span className={styles.quiet}>{plural(countFiles(node.children), "file")}</span>
      </button>
      {open &&
        (node.children.length > 0 ? (
          <Branch nodes={node.children} {...shared} nested />
        ) : (
          <p className={styles.emptyFolder}>This folder is empty, or was not explored.</p>
        ))}
    </li>
  );
}

function FileRow({ node, selected, onToggle, onDownload, downloading }: RowProps) {
  return (
    <li className={styles.file}>
      <label className={styles.fileLabel}>
        <input
          type="checkbox"
          checked={selected.has(node.url)}
          onChange={() => onToggle(node.url)}
          aria-label={`Select ${node.name}`}
        />
        <File size={16} aria-hidden />
        <span className={styles.name}>{node.name}</span>
        {node.size && <span className={styles.quiet}>{node.size}</span>}
      </label>
      <button
        type="button"
        className={styles.downloadBtn}
        disabled={downloading}
        onClick={() => onDownload(node)}
        aria-label={`Download ${node.name}`}
      >
        <Download size={16} aria-hidden />
      </button>
    </li>
  );
}

function Branch({ nodes, nested = false, ...shared }: Props & { nested?: boolean }) {
  return (
    <ul className={nested ? styles.nested : styles.list}>
      {nodes.map((node) =>
        node.is_dir ? (
          <FolderRow key={node.url} node={node} {...shared} />
        ) : (
          <FileRow key={node.url} node={node} {...shared} />
        ),
      )}
    </ul>
  );
}

export function FileTree(props: Props) {
  return <Branch {...props} />;
}
