import { useState } from "react";
import { Panel, Pill } from "../../components/Primitives";
import { postJson } from "../../api/client";
import type { HistoryInfo, PruneReport } from "../../api/types";
import { useI18n } from "../../i18n/I18nContext";
import { formatBytes } from "../run/urls";
import { showToast } from "../../utils/toast";
import { HistoryCleanupTable } from "./HistoryTables";

function KV({ rows }: { rows: Array<[string, string]> }) {
  return (
    <dl className="kv">
      {rows.map(([key, value]) => (
        <div key={key} style={{ display: "contents" }}>
          <dt>{key}</dt>
          <dd className={key === "Artifact root" ? "mono" : undefined}>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function readPayload(
  dryRun: boolean,
  days: string,
  keep: string,
  kinds: Record<string, boolean>,
  t: (text: string, vars?: Record<string, string | number>) => string,
): Record<string, unknown> {
  const payload: Record<string, unknown> = { dry_run: dryRun };
  const rawDays = days.trim();
  const rawKeep = keep.trim();
  if (rawDays) {
    const value = Number(rawDays);
    if (!Number.isFinite(value) || value <= 0) {
      throw new Error(t("Older than days must be a positive number."));
    }
    payload.older_than_days = value;
  }
  if (rawKeep) {
    const value = Number(rawKeep);
    if (!Number.isInteger(value) || value < 0) {
      throw new Error(t("Keep newest per kind must be a non-negative integer."));
    }
    payload.keep = value;
  }
  if (payload.older_than_days == null && payload.keep == null) {
    throw new Error(t("Set an age or keep count."));
  }
  const selected = Object.keys(kinds).filter((kind) => kinds[kind]);
  if (!selected.length) throw new Error(t("Select at least one result kind."));
  if (selected.length < Object.keys(kinds).length) payload.kinds = selected;
  return payload;
}

export function CleanupPanel({
  info,
  onDone,
}: {
  info: HistoryInfo;
  onDone: () => void;
}) {
  const { t, lang } = useI18n();
  const [days, setDays] = useState("");
  const [keep, setKeep] = useState("");
  const [kinds, setKinds] = useState<Record<string, boolean>>({ run: true, suite: true, matrix: true });
  const [preview, setPreview] = useState<PruneReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const byKind = info.by_kind || {};
  const kindSummary =
    ["run", "suite", "matrix"]
      .filter((kind) => byKind[kind])
      .map((kind) => `${kind}: ${byKind[kind].count} (${formatBytes(byKind[kind].bytes)})`)
      .join(" · ") || t("none");

  async function runPrune(dryRun: boolean) {
    let payload: Record<string, unknown>;
    try {
      payload = readPayload(dryRun, days, keep, kinds, t);
    } catch (error) {
      showToast(String((error as Error).message || error), "error");
      return;
    }
    if (!dryRun) {
      const scope = payload.older_than_days != null
        ? t("older than {days} day(s)", { days: String(payload.older_than_days) })
        : "";
      const newest = payload.keep != null
        ? t("outside the newest {keep} per kind", { keep: String(payload.keep) })
        : "";
      const rule = [scope, newest].filter(Boolean).join(", ");
      if (!window.confirm(t("Delete stored results {rule}? This cannot be undone.", { rule }))) return;
    }
    setBusy(true);
    setPreviewError(null);
    try {
      const report = await postJson<PruneReport>("/api/history/prune", payload);
      setBusy(false);
      if (!dryRun) {
        showToast(
          t("Deleted {count} result(s), freed {bytes}.", {
            count: report.deleted_count ?? 0,
            bytes: formatBytes(report.bytes_freed),
          }),
        );
        setPreview(null);
        onDone();
        return;
      }
      setPreview(report);
    } catch (error) {
      setBusy(false);
      const message = String((error as Error).message || error);
      setPreviewError(message);
      showToast(message, "error");
    }
  }

  const summaryRows: Array<[string, string]> = [
    [t("Artifact root"), info.root || "—"],
    [t("Stored results"), String(info.total ?? 0)],
    [t("Stored size"), formatBytes(info.total_bytes || 0)],
    [t("By kind"), kindSummary],
  ];

  return (
    <>
      <Panel title="History cleanup" hint="preview first, then delete">
        <KV rows={summaryRows} />
      </Panel>
      <Panel title="Cleanup rule" hint="runs, suites and matrix results under artifact_root">
        <p className="muted cleanup-hint">
          {t("Combined rules keep the newest N per kind and only remove entries older than the age threshold. Nothing outside artifact_root is touched.")}
        </p>
        <div className="cleanup-controls">
          <label>
            <span>{t("Older than days")}</span>
            <input
              type="number"
              min="1"
              step="1"
              inputMode="numeric"
              placeholder="14"
              id="history-cleanup-days"
              aria-label={t("Older than days")}
              value={days}
              onChange={(event) => setDays(event.target.value)}
            />
          </label>
          <label>
            <span>{t("Keep newest per kind")}</span>
            <input
              type="number"
              min="0"
              step="1"
              inputMode="numeric"
              placeholder="10"
              id="history-cleanup-keep"
              aria-label={t("Keep newest per kind")}
              value={keep}
              onChange={(event) => setKeep(event.target.value)}
            />
          </label>
          <div className="cleanup-kinds">
            <span className="faint">{t("Kinds")}</span>
            {["run", "suite", "matrix"].map((kind) => (
              <label key={kind} className="check-label">
                <input
                  type="checkbox"
                  data-cleanup-kind={kind}
                  checked={Boolean(kinds[kind])}
                  onChange={(event) => setKinds((current) => ({ ...current, [kind]: event.target.checked }))}
                />
                <span>{t(kind)}</span>
              </label>
            ))}
          </div>
          <div className="toolbar">
            <button
              type="button"
              className="pill blue"
              id="history-cleanup-preview-btn"
              disabled={busy}
              onClick={() => runPrune(true)}
            >
              {t("Preview cleanup")}
            </button>
          </div>
        </div>
        <div id="history-cleanup-result">
          {previewError ? <div className="error-box">{previewError}</div> : null}
          {preview ? (
            <>
              <div className="toolbar cleanup-summary" id="history-cleanup-preview">
                <Pill
                  text={t("Would delete {count} result(s) ({bytes})", {
                    count: preview.candidate_count,
                    bytes: formatBytes(preview.candidate_bytes),
                  })}
                  tone={preview.candidate_count ? "red" : "green"}
                />
                <button
                  type="button"
                  className="pill red"
                  id="history-cleanup-delete"
                  disabled={!preview.candidate_count || busy}
                  onClick={() => runPrune(false)}
                >
                  {t("Delete {count} result(s)", { count: preview.candidate_count })}
                </button>
              </div>
              {(preview.failures || []).length ? (
                <div className="error-box">
                  {(preview.failures || []).map((item) => `${item.name}: ${item.error}`).join(" · ")}
                </div>
              ) : null}
              <HistoryCleanupTable rows={preview.candidates || []} t={t} lang={lang} />
            </>
          ) : null}
        </div>
      </Panel>
    </>
  );
}
