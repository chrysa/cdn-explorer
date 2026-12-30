import { plural } from "@/domain/files";
import type { FileNode } from "@/domain/types";
import type { BatchState } from "@/hooks/useBatchDownload";
import styles from "./BatchStatus.module.css";

interface Props {
  state: BatchState;
  onStop: () => void;
  onRetry: (files: FileNode[]) => void;
}

export function BatchStatus({ state, onStop, onRetry }: Props) {
  const { running, total, saved, failed } = state;
  const left = total - saved - failed.length;

  return (
    <div className={total > 0 ? styles.status : undefined}>
      <p role="status" className={styles.text}>
        {total > 0 && `${running ? "Downloading: " : ""}${saved} of ${plural(total, "file")} downloaded`}
        {!running && left > 0 && `, stopped before the last ${left}`}
        {failed.length > 0 && `, ${failed.length} failed`}
      </p>
      {running && (
        <button type="button" className={styles.action} onClick={onStop}>
          Stop
        </button>
      )}
      {!running && failed.length > 0 && (
        <button type="button" className={styles.action} onClick={() => onRetry(failed.map(({ file }) => file))}>
          Retry the failed ones
        </button>
      )}
      {failed.length > 0 && (
        <ul className={styles.failures}>
          {failed.map(({ file, reason }) => (
            <li key={file.url}>
              <strong>{file.name}</strong>: {reason}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
