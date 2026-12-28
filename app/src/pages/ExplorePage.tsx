import { useState, useCallback, useMemo } from "react";
import { useMutation } from "@tanstack/react-query";
import type { ExploreResponse } from "@/domain/types";
import { exploreUrl } from "@/api/client";
import { flatten, plural } from "@/domain/files";
import { useBatchDownload } from "@/hooks/useBatchDownload";
import { BatchStatus } from "@/components/BatchStatus";
import { FileTree } from "@/components/FileTree";
import { ScanLog } from "@/components/ScanLog";
import { Search, Download } from "lucide-react";
import styles from "./ExplorePage.module.css";

export function ExplorePage() {
  const [url, setUrl] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const batch = useBatchDownload();

  const { mutate, data, isPending, error, reset, variables } = useMutation<
    ExploreResponse,
    Error,
    string
  >({
    mutationFn: (inputUrl) => exploreUrl({ url: inputUrl }),
    onSuccess: () => setSelected(new Set()),
  });

  const clearBatch = batch.clear;
  const handleSubmit = useCallback(
    (e: React.FormEvent) => {
      e.preventDefault();
      if (url.trim()) {
        reset();
        clearBatch();
        mutate(url.trim());
      }
    },
    [url, mutate, reset, clearBatch],
  );

  const nodes = useMemo(() => flatten(data?.tree ?? []), [data]);
  const files = nodes.filter((node) => !node.is_dir);
  const chosen = files.filter((file) => selected.has(file.url));
  const crawlFailed = data !== undefined && nodes.length === 0 && (data.log ?? []).some((line) => line.includes("✗"));

  const toggleSelected = useCallback((fileUrl: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(fileUrl)) {
        next.delete(fileUrl);
      } else {
        next.add(fileUrl);
      }
      return next;
    });
  }, []);

  return (
    <main className={styles.page}>
      <header className={styles.header}>
        <h1 className={styles.title}>CDN Explorer</h1>
        <p className={styles.subtitle}>
          Navigate and download files from public CDN directory listings.
        </p>
      </header>

      <form className={styles.form} onSubmit={handleSubmit}>
        <input
          className={styles.input}
          type="url"
          placeholder="https://cdn.example.com/resources/"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          required
          aria-label="CDN URL"
        />
        <button className={styles.button} type="submit" disabled={isPending}>
          <Search size={16} aria-hidden />
          {isPending ? "Exploring…" : "Explore"}
        </button>
      </form>

      {error && (
        <div className={styles.error} role="alert">
          <span>{error.message}</span>
          {variables && (
            <button type="button" className={styles.retry} onClick={() => mutate(variables)}>
              Try again
            </button>
          )}
        </div>
      )}

      <p role="status" className={isPending ? styles.waiting : styles.srOnly}>
        {isPending && "Exploring the folders. A large site can take a minute."}
      </p>
      {isPending && (
        <div className={styles.skeleton} aria-hidden="true">
          {[60, 45, 72, 38, 55].map((width) => (
            <span key={width} style={{ width: `${width}%` }} />
          ))}
        </div>
      )}

      {data && (
        <section className={styles.results}>
          <div className={styles.resultsMeta}>
            <span>
              <strong>{plural(files.length, "file")}</strong> in{" "}
              {plural(nodes.length - files.length, "folder")}
              {data.truncated && ". The list is incomplete: the site has too many files."}
            </span>
            {chosen.length > 0 && (
              <button className={styles.downloadBtn} disabled={batch.state.running} onClick={() => void batch.start(chosen)}>
                <Download size={14} aria-hidden />
                Download {plural(chosen.length, "file")}
              </button>
            )}
          </div>

          <BatchStatus state={batch.state} onStop={batch.stop} onRetry={(failed) => void batch.start(failed)} />

          <div className={styles.tree}>
            {nodes.length > 0 ? (
              <FileTree
                nodes={data.tree}
                selected={selected}
                onToggle={toggleSelected}
                onDownload={(file) => void batch.start([file])}
                downloading={batch.state.running}
              />
            ) : (
              <p className={styles.empty}>
                {crawlFailed
                  ? "This address could not be read. The scan log below says why."
                  : "No files found. The address must show a public list of files, such as an “Index of” page."}
              </p>
            )}
          </div>

          <ScanLog log={data.log ?? []} />
        </section>
      )}
    </main>
  );
}
