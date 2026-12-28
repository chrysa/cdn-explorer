import { useCallback, useEffect, useRef, useState } from "react";
import { fetchFile } from "@/api/client";
import type { FileNode } from "@/domain/types";

export interface BatchState {
  running: boolean;
  total: number;
  saved: number;
  failed: { file: FileNode; reason: string }[];
}

const IDLE: BatchState = { running: false, total: 0, saved: 0, failed: [] };

/** Downloads files one after the other and keeps track of what was saved and what was not. */
export function useBatchDownload() {
  const [state, setState] = useState<BatchState>(IDLE);
  const controller = useRef<AbortController | null>(null);

  const stop = useCallback(() => controller.current?.abort(), []);
  const clear = useCallback(() => {
    stop();
    setState(IDLE);
  }, [stop]);

  useEffect(() => stop, [stop]);

  const start = useCallback(async (files: FileNode[]) => {
    controller.current?.abort();
    const { signal } = (controller.current = new AbortController());
    setState({ running: true, total: files.length, saved: 0, failed: [] });

    for (const file of files) {
      try {
        const blob = await fetchFile(file.url, signal);
        if (signal.aborted) break;
        save(blob, file.name);
        setState((previous) => ({ ...previous, saved: previous.saved + 1 }));
      } catch (error) {
        if (signal.aborted) break;
        const reason = error instanceof Error ? error.message : "unknown error";
        setState((previous) => ({ ...previous, failed: [...previous.failed, { file, reason }] }));
      }
    }
    // A newer batch has its own state.
    if (controller.current?.signal === signal) setState((previous) => ({ ...previous, running: false }));
  }, []);

  return { state, start, stop, clear };
}

function save(blob: Blob, name: string): void {
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(href), 10_000);
}
