import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { HistoryInfo, RunRow, TestPlanRow } from "../api/types";
import { PageHead, Panel, Pill } from "../components/Primitives";
import { useI18n } from "../i18n/I18nContext";
import { CleanupPanel } from "./history/CleanupPanel";
import { RunsTable, TestPlansTable } from "./history/HistoryTables";

type HistoryTab = "runs" | "plans" | "cleanup";

const TABS: Array<{ id: HistoryTab; label: string }> = [
  { id: "runs", label: "Runs" },
  { id: "plans", label: "Test plan results" },
  { id: "cleanup", label: "Cleanup" },
];

interface HistoryViewProps {
  initialTab: HistoryTab;
  onTabChange: (tab: HistoryTab) => void;
  onOpenRun: (name: string, origin: "runs" | "plans") => void;
  onOpenPlan: (kind: "matrix" | "suite", name: string) => void;
}

export function HistoryView({ initialTab, onTabChange, onOpenRun, onOpenPlan }: HistoryViewProps) {
  const { t, lang } = useI18n();
  const [tab, setTab] = useState<HistoryTab>(initialTab);
  const [runs, setRuns] = useState<RunRow[]>([]);
  const [plans, setPlans] = useState<TestPlanRow[]>([]);
  const [historyInfo, setHistoryInfo] = useState<HistoryInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);

  const load = useCallback(
    async (target: HistoryTab, cancelled?: () => boolean) => {
      setLoading(true);
      setError(null);
      try {
        if (target === "runs") {
          const data = await api<{ runs: RunRow[] }>("/api/runs");
          if (cancelled?.()) return;
          setRuns(data.runs || []);
        } else if (target === "plans") {
          const data = await api<{ plans: TestPlanRow[] }>("/api/test-plans");
          if (cancelled?.()) return;
          setPlans(data.plans || []);
        } else {
          const data = await api<HistoryInfo>("/api/history");
          if (cancelled?.()) return;
          setHistoryInfo(data);
        }
        setLoading(false);
      } catch (caught) {
        if (cancelled?.()) return;
        setLoading(false);
        setError(caught instanceof ApiError ? caught.message : String(caught));
      }
    },
    [],
  );

  useEffect(() => {
    let cancelled = false;
    void load(tab, () => cancelled);
    return () => {
      cancelled = true;
    };
  }, [tab, reloadKey, load]);

  function selectTab(next: HistoryTab) {
    setTab(next);
    onTabChange(next);
  }

  if (error) {
    return (
      <>
        <PageHead title="Console error" sub={error} />
        <div className="error-box">{t("The console could not read this view. Check the server terminal for details.")}</div>
      </>
    );
  }

  const badge =
    tab === "runs"
      ? t("{count} run(s)", { count: runs.length })
      : tab === "plans"
        ? t("{count} result(s)", { count: plans.length })
        : t("{count} result(s)", { count: historyInfo?.total ?? 0 });

  return (
    <>
      <PageHead
        title="History"
        sub="Evidence runs and test plan summaries under artifact_root."
        badges={
          <>
            <Pill text={badge} tone="blue" />
            <button type="button" className="pill blue" onClick={() => setReloadKey((value) => value + 1)}>
              {t("Refresh")}
            </button>
          </>
        }
      />
      <div className="subtabs" role="tablist" aria-label={t("History sections")}>
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            className={item.id === tab ? "active" : ""}
            aria-selected={item.id === tab ? "true" : "false"}
            onClick={() => selectTab(item.id)}
          >
            {t(item.label)}
          </button>
        ))}
      </div>
      {loading ? (
        <div className="loading">{t("Loading history…")}</div>
      ) : tab === "runs" ? (
        <Panel title="Runs" hint="newest first" flush>
          <RunsTable rows={runs} t={t} lang={lang} onOpenRun={(name) => onOpenRun(name, "runs")} />
        </Panel>
      ) : tab === "plans" ? (
        <Panel title="Test plan results" hint="newest first" flush>
          <TestPlansTable rows={plans} t={t} lang={lang} onOpenPlan={onOpenPlan} />
        </Panel>
      ) : historyInfo ? (
        <CleanupPanel info={historyInfo} onDone={() => setReloadKey((value) => value + 1)} />
      ) : null}
    </>
  );
}
