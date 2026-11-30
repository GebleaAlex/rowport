import { useId, useRef, useState } from "react";
import type { RowportClient } from "../client";
import { CheckIcon, ErrorBanner, saveDownload, Spinner, useMounted } from "../components/common";
import type { Translator } from "../i18n";
import type { CommittedSummary } from "../types";

interface Props {
  client: RowportClient;
  t: Translator;
  committed: CommittedSummary;
  onFailure: (error: unknown) => boolean;
}

export function DoneStep({ client, t, committed, onFailure }: Props) {
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<unknown>(null);
  const busyRef = useRef(false);
  const mounted = useMounted();
  const titleId = useId();

  async function download() {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setFailure(null);
    try {
      saveDownload(await client.downloadRejected("xlsx"));
    } catch (error) {
      if (!onFailure(error) && mounted.current) setFailure(error);
    } finally {
      busyRef.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  return (
    <section className="rp-step-body rp-done" aria-labelledby={titleId}>
      <span className="rp-done-mark" aria-hidden="true">
        <CheckIcon />
      </span>
      <h2 id={titleId} className="rp-title" tabIndex={-1} data-step-title>
        {t("done.title")}
      </h2>
      <p className="rp-done-count" role="status">
        {t("done.imported", { rows: t.count("rowsImported", committed.rows) })}
      </p>
      {committed.skipped > 0 ? (
        <div className="rp-done-skipped">
          <p>{t("done.skipped", { rows: t.count("rowsSkipped", committed.skipped) })}</p>
          {/* stays enabled while busy, so it keeps keyboard focus; a second click is ignored */}
          <button type="button" className="rp-btn" onClick={() => void download()} aria-disabled={busy}>
            {busy && <Spinner />}
            {t("done.download")}
          </button>
          <p className="rp-muted rp-small">{t("done.downloadHint")}</p>
          <ErrorBanner error={failure} onRetry={() => void download()} t={t} />
        </div>
      ) : (
        <p className="rp-muted">{t("done.none")}</p>
      )}
    </section>
  );
}
