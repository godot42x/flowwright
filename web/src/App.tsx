import { useEffect, useState } from "react";
import { ApiError, api, type Overview } from "./api/client";
import { PageHead, Pill } from "./components/Primitives";
import { useI18n } from "./i18n/I18nContext";
import { useTheme } from "./theme";
import { SelectionProvider } from "./state/console";
import { ExploreView } from "./views/ExploreView";
import { RunView } from "./views/RunView";
import { RunDetailView } from "./views/RunDetailView";
import { CompareView } from "./views/CompareView";
import { HistoryView } from "./views/HistoryView";
import { PlanDetailView, type PlanRef } from "./views/PlanDetailView";
import { ActionsView } from "./views/ActionsView";
import { InstancesView } from "./views/InstancesView";

type ViewName = "explore" | "run" | "instances" | "history" | "actions";
type ComparePair = { left: string; right: string };
type HistoryTab = "runs" | "plans" | "cleanup";

function initialPlan(): PlanRef | null {
  try {
    const params = new URLSearchParams(window.location.search);
    const name = params.get("plan");
    if (!name) return null;
    return { kind: params.get("view") === "matrix" ? "matrix" : "suite", name };
  } catch {
    return null;
  }
}

function initialComparePair(): ComparePair | null {
  try {
    const params = new URLSearchParams(window.location.search);
    const left = params.get("left");
    const right = params.get("right");
    if (params.get("view") === "compare" && left && right) return { left, right };
    return null;
  } catch {
    return null;
  }
}

function initialHistoryTab(): HistoryTab {
  try {
    const tab = new URLSearchParams(window.location.search).get("tab");
    if (tab === "runs" || tab === "plans" || tab === "cleanup") return tab;
  } catch {
    // best-effort deep-link parsing
  }
  return "runs";
}

function initialRunParam(): string | null {
  try {
    return new URLSearchParams(window.location.search).get("run");
  } catch {
    return null;
  }
}

function openLocation(params: Record<string, string | null>): void {
  const url = new URL(window.location.href);
  for (const [key, value] of Object.entries(params)) {
    if (value == null) url.searchParams.delete(key);
    else url.searchParams.set(key, value);
  }
  window.location.assign(url.toString());
}

const VIEW_TITLES: Record<ViewName, string> = {
  explore: "Explore",
  run: "Run",
  instances: "Instances",
  history: "History",
  actions: "Actions",
};

const NAV_ITEMS: Array<{ view: ViewName; title: string; sub: string }> = [
  { view: "explore", title: "Explore", sub: "Flows, groups & preview" },
  { view: "run", title: "Run", sub: "Select & monitor batch" },
  { view: "instances", title: "Instances", sub: "Hosts, engines & browsers" },
  { view: "history", title: "History", sub: "Runs & test plans" },
  { view: "actions", title: "Actions", sub: "Action registry" },
];

function initialView(): ViewName {
  try {
    const params = new URLSearchParams(window.location.search);
    if (params.get("flow")) return "explore";
    if (params.get("run") || params.get("plan")) return "history";
    const view = params.get("view");
    if (view === "compare") return "history";
    if (
      view === "explore" ||
      view === "run" ||
      view === "instances" ||
      view === "history" ||
      view === "actions"
    )
      return view;
  } catch {
    // best-effort deep-link parsing
  }
  return "explore";
}

export function App() {
  const { lang, setLang, t } = useI18n();
  const { pref, cycleTheme } = useTheme();
  const [view, setView] = useState<ViewName>(initialView);
  const [runDetailName, setRunDetailName] = useState<string | null>(initialRunParam);
  const [planDetail, setPlanDetail] = useState<PlanRef | null>(initialPlan);
  const [comparePair, setComparePair] = useState<ComparePair | null>(initialComparePair);
  const [historyTab, setHistoryTab] = useState<HistoryTab>(initialHistoryTab);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    document.title = `${t(VIEW_TITLES[view])} · Flowwright Console`;
  }, [lang, view, t]);

  useEffect(() => {
    let cancelled = false;
    api<Overview>("/api/overview")
      .then((data) => {
        if (!cancelled) setOverview(data);
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setError(caught instanceof ApiError ? caught.message : String(caught));
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const themeName = t(pref === "system" ? "System" : pref === "light" ? "Light" : "Dark");
  const workspace = overview?.workspace;
  const artifactText = workspace?.artifact_root
    ? t("evidence · {path}", { path: workspace.artifact_root })
    : t("no artifact_root configured");

  return (
    <SelectionProvider>
      <a className="skip-link" href="#view">
        {t("Skip to workspace")}
      </a>
      <header className="topbar">
        <div className="brand">
          <span className="mark" aria-hidden="true">
            FW
          </span>
          <div className="brand-copy">
            <span className="name">Flowwright</span>
            <span className="product">{t("Local workspace console")}</span>
          </div>
        </div>
        <nav className="primary-nav" id="nav" aria-label={t("Primary")}>
          {NAV_ITEMS.map((item) => (
            <button
              key={item.view}
              type="button"
              data-view={item.view}
              className={view === item.view ? "active" : ""}
              onClick={() => {
                setView(item.view);
                setRunDetailName(null);
                setPlanDetail(null);
                setComparePair(null);
                if (item.view === "history") setHistoryTab("runs");
              }}
            >
              <span className="nav-title">{t(item.title)}</span>
              <span className="nav-sub">{t(item.sub)}</span>
            </button>
          ))}
        </nav>
        <div className="topbar-right">
          <div className="workspace-block">
            <span className="workspace-label">{t("Workspace")}</span>
            <code id="workspace" title={workspace?.path || workspace?.root}>
              {workspace ? workspace.root : t("loading…")}
            </code>
            <span className="workspace-meta" id="artifact-root">
              {workspace ? artifactText : ""}
            </span>
          </div>
          <div className="topbar-controls" aria-label={t("Display options")}>
            <a
              className="utility-btn"
              href="/editor"
              title={t("Open the Flow editor prototype")}
            >
              {t("Edit")}
            </a>
            <button
              type="button"
              className="utility-btn"
              id="theme-toggle"
              title={t("Switch theme")}
              aria-label={t("Theme: {name}", { name: themeName })}
              onClick={cycleTheme}
            >
              <span className="utility-icon" aria-hidden="true">
                ◐
              </span>
              <span id="theme-label">{themeName}</span>
            </button>
            <button
              type="button"
              className="utility-btn"
              id="lang-toggle"
              title={t("Switch language")}
              aria-label={t("Switch language")}
              onClick={() => setLang(lang === "zh" ? "en" : "zh")}
            >
              <span className="utility-icon" aria-hidden="true">
                文
              </span>
              <span id="lang-label">{lang === "zh" ? "EN" : "中文"}</span>
            </button>
          </div>
        </div>
      </header>
      <main className="main" id="view" tabIndex={-1}>
        {error ? (
          <div className="error-box fatal-error" id="console-error" role="alert">
            {t("Console UI error: {message}", { message: error })}
          </div>
        ) : !overview ? (
          <div className="empty">{t("Loading the workspace…")}</div>
        ) : comparePair ? (
          <CompareView
            leftName={comparePair.left}
            rightName={comparePair.right}
            onBack={() => {
              setComparePair(null);
              setView("history");
              setHistoryTab("runs");
            }}
            onOpenRun={(name) => {
              setComparePair(null);
              setRunDetailName(name);
              setView("history");
              setHistoryTab("runs");
            }}
          />
        ) : runDetailName ? (
          <RunDetailView
            name={runDetailName}
            onBackToRuns={() => {
              setRunDetailName(null);
              setView("history");
              setHistoryTab("runs");
            }}
            onCompare={(left, right) => setComparePair({ left, right })}
            onOpenFlow={(flowId) => openLocation({ flow: flowId, run: null, plan: null, view: null })}
          />
        ) : planDetail ? (
          <PlanDetailView
            plan={planDetail}
            onBack={() => {
              setPlanDetail(null);
              setView("history");
              setHistoryTab("plans");
            }}
            onOpenRun={(name) => {
              setPlanDetail(null);
              setRunDetailName(name);
              setView("history");
            }}
          />
        ) : view === "explore" ? (
          <ExploreView
            onNavigate={(next) => {
              setView(next);
              setRunDetailName(null);
              setPlanDetail(null);
              setComparePair(null);
            }}
          />
        ) : view === "run" ? (
          <RunView
            onNavigate={(next) => {
              setView(next);
              setRunDetailName(null);
              setPlanDetail(null);
              setComparePair(null);
            }}
          />
        ) : view === "instances" ? (
          <InstancesView />
        ) : view === "history" ? (
          <HistoryView
            initialTab={historyTab}
            onTabChange={setHistoryTab}
            onOpenRun={(name, origin) => {
              setRunDetailName(name);
              setView("history");
              setHistoryTab(origin);
            }}
            onOpenPlan={(kind, name) => {
              setPlanDetail({ kind, name });
              setView("history");
              setHistoryTab("plans");
            }}
          />
        ) : (
          <ActionsView />
        )}
      </main>
      <div className="toast-stack" id="toast-stack" aria-live="polite" />
    </SelectionProvider>
  );
}
