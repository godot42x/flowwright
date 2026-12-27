import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api/client";
import type { ActionInfo, ActionsSnapshot } from "../api/types";
import { ChipList, PageHead, Pill } from "../components/Primitives";
import { useI18n } from "../i18n/I18nContext";
import { localizeText, localizedSearchText } from "../i18n";

function actionNamespace(action: ActionInfo): string {
  const name = String(action.name || "");
  const dot = name.indexOf(".");
  return dot > 0 ? name.slice(0, dot) : "(other)";
}

function actionSecondSegment(action: ActionInfo): string {
  const name = String(action.name || "");
  const parts = name.split(".");
  return parts.length > 2 ? parts[1] : "(root)";
}

function actionArgs(action: ActionInfo): string[] {
  const properties = (action.args as { properties?: Record<string, unknown> } | undefined)?.properties;
  return properties ? Object.keys(properties) : [];
}

function ActionCard({ action }: { action: ActionInfo }) {
  const { t, lang } = useI18n();
  const args = actionArgs(action);
  const required = new Set(Array.isArray((action.args as { required?: unknown } | undefined)?.required)
    ? (((action.args as { required?: unknown[] }).required || []).map(String))
    : []);
  const dangerous = Boolean(action.danger && action.danger !== "none");
  const description = localizeText(lang, action.description);
  const effects = action.effects || [];
  return (
    <article className="action-card">
      <div className="action-card-head">
        <code className="action-name" title={action.name}>
          {action.name}
        </code>
        {dangerous ? <Pill text={t(action.danger || "")} tone="red" /> : null}
      </div>
      <p className="action-desc">{description || t("No description")}</p>
      <div className="action-card-meta">
        <ChipList
          values={effects.map((effect) => t(effect))}
          className={effects.includes("mutate") ? "danger" : ""}
        />
        <ChipList values={action.providers || []} className="mono" />
      </div>
      <div className="action-card-args">
        <span className="faint">{t("args ")}</span>
        <span className="mono">{args.length ? args.join(", ") : t("none")}</span>
      </div>
      {required.size ? (
        <div className="action-card-args">
          <span className="faint">{t("required ")}</span>
          <span className="mono">{[...required].join(", ")}</span>
        </div>
      ) : null}
    </article>
  );
}

function actionMatches(action: ActionInfo, query: string): boolean {
  if (!query) return true;
  const haystack = [
    action.name,
    localizedSearchText(action.description),
    action.danger,
    ...(action.effects || []),
    ...(action.providers || []),
    ...actionArgs(action),
  ]
    .join(" ")
    .toLowerCase();
  return haystack.includes(query);
}

function ActionCards({ actions }: { actions: ActionInfo[] }) {
  return (
    <div className="action-cards">
      {actions.map((action) => (
        <ActionCard key={action.name} action={action} />
      ))}
    </div>
  );
}

export function ActionsView() {
  const { t } = useI18n();
  const [snapshot, setSnapshot] = useState<ActionsSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const groupsHostRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    api<ActionsSnapshot>("/api/actions")
      .then((data) => {
        if (!cancelled) setSnapshot(data);
      })
      .catch((caught: unknown) => {
        if (!cancelled) setError(caught instanceof Error ? caught.message : String(caught));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const actions = snapshot?.actions || [];
  const orderedGroups = useMemo(() => {
    const groups = new Map<string, ActionInfo[]>();
    for (const action of actions) {
      const key = actionNamespace(action);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key)!.push(action);
    }
    return [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [actions]);

  const trimmedQuery = query.trim().toLowerCase();
  const renderedGroups = useMemo(() => {
    const result: Array<{
      prefix: string;
      total: number;
      matched: ActionInfo[];
      providers: string[];
      dangerCount: number;
      mutated: number;
      subgroups: Array<[string, ActionInfo[]]> | null;
    }> = [];
    for (const [prefix, groupActions] of orderedGroups) {
      const matched = groupActions.filter((action) => actionMatches(action, trimmedQuery));
      if (!matched.length) continue;
      const providers = [...new Set(matched.flatMap((action) => action.providers || []))].sort();
      const dangerCount = matched.filter((action) => action.danger && action.danger !== "none").length;
      const mutated = matched.filter((action) => (action.effects || []).includes("mutate")).length;
      const second = new Map<string, ActionInfo[]>();
      for (const action of matched) {
        const key = actionSecondSegment(action);
        if (!second.has(key)) second.set(key, []);
        second.get(key)!.push(action);
      }
      const familyCount = [...second.keys()].filter((key) => key !== "(root)").length;
      const subgroups =
        matched.length > 12 && familyCount >= 4
          ? [...second.entries()].sort((a, b) => a[0].localeCompare(b[0]))
          : null;
      result.push({ prefix, total: groupActions.length, matched, providers, dangerCount, mutated, subgroups });
    }
    return result;
  }, [orderedGroups, trimmedQuery]);

  if (error) {
    return (
      <>
        <PageHead title="Console error" sub={error} />
        <div className="error-box">{t("The console could not read this view. Check the server terminal for details.")}</div>
      </>
    );
  }
  if (!snapshot) return <div className="loading">{t("Loading the workspace…")}</div>;

  const totalMatches = renderedGroups.reduce((sum, group) => sum + group.matched.length, 0);
  const summaryText = trimmedQuery
    ? t("{matches} of {total} Actions shown", { matches: totalMatches, total: actions.length })
    : t("{groups} groups · {total} Actions", { groups: orderedGroups.length, total: actions.length });

  return (
    <>
      <PageHead
        title="Actions"
        sub="Grouped by Action namespace; expand a group or search to inspect arguments, effects and providers."
        badges={
          <>
            <Pill text={t("{count} registered", { count: actions.length })} tone="blue" />
            <Pill text={t("version {version}", { version: snapshot.registry_version || "—" })} tone="mono" />
          </>
        }
      />
      {actions.length === 0 ? (
        <div className="empty">{t("This workspace has no Action manifest.")}</div>
      ) : (
        <>
          <div className="actions-toolbar">
            <div className="search-box">
              <input
                type="search"
                id="action-search"
                placeholder={t("Filter Actions by name, argument, effect or provider")}
                autoComplete="off"
                spellCheck="false"
                aria-label={t("Filter Actions")}
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
            </div>
            <span className="muted action-match-count">{summaryText}</span>
            <button
              type="button"
              className="pill"
              onClick={() =>
                groupsHostRef.current
                  ?.querySelectorAll("details")
                  .forEach((node) => {
                    node.open = true;
                  })
              }
            >
              {t("Expand all")}
            </button>
            <button
              type="button"
              className="pill"
              onClick={() =>
                groupsHostRef.current
                  ?.querySelectorAll("details")
                  .forEach((node) => {
                    node.open = false;
                  })
              }
            >
              {t("Collapse all")}
            </button>
          </div>
          <div className="action-groups" ref={groupsHostRef}>
            {renderedGroups.map((group) => {
              const meta = [
                group.providers.length ? t("providers {list}", { list: group.providers.join(", ") }) : null,
                group.dangerCount ? t("{count} guarded/destructive", { count: group.dangerCount }) : null,
                group.mutated ? t("{count} mutate", { count: group.mutated }) : null,
              ]
                .filter(Boolean)
                .join(" · ");
              return (
                <details
                  key={group.prefix}
                  className="action-group"
                  open={Boolean(trimmedQuery) || undefined}
                >
                  <summary>
                    <span className="action-group-name">{t(group.prefix)}</span>
                    <span className="action-group-count">
                      {trimmedQuery
                        ? t("{matched} / {total} actions", {
                            matched: group.matched.length,
                            total: group.total,
                          })
                        : t("{count} actions", { count: group.matched.length })}
                    </span>
                    <span className="action-group-meta">{meta}</span>
                  </summary>
                  {group.subgroups ? (
                    group.subgroups.map(([segment, segmentActions]) => (
                      <details
                        key={segment}
                        className="action-subgroup"
                        open={Boolean(trimmedQuery) || undefined}
                      >
                        <summary>
                          <span className="action-subgroup-name">{t(segment)}</span>
                          <span className="action-group-count">
                            {t("{count} actions", { count: segmentActions.length })}
                          </span>
                        </summary>
                        <ActionCards actions={segmentActions} />
                      </details>
                    ))
                  ) : (
                    <ActionCards actions={group.matched} />
                  )}
                </details>
              );
            })}
            {renderedGroups.length === 0 ? (
              <div className="empty">{t("No Actions match this filter.")}</div>
            ) : null}
          </div>
        </>
      )}
    </>
  );
}
