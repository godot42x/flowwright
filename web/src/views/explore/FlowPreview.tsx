import type { ReactNode } from "react";
import type { ActionInfo, CollectionRow, FlowDetail } from "../../api/types";
import { FlowGraph } from "../../components/FlowGraph";
import { Chip, ChipList, Panel, Pill, Stat } from "../../components/Primitives";
import { StepList } from "../../components/StepList";
import { useI18n } from "../../i18n/I18nContext";
import { flowDestructiveActions, flowHasProvider } from "./helpers";

interface FlowPreviewProps {
  detail: FlowDetail;
  callers: string[];
  actions: ActionInfo[];
  collections: CollectionRow[];
  selected: boolean;
  setSelected: (selected: boolean) => void;
  busy: boolean;
  available: boolean;
  onRunFlow: () => void;
}

function KV({ rows }: { rows: Array<[string, ReactNode] | null> }) {
  return (
    <dl className="kv">
      {rows
        .filter((row): row is [string, ReactNode] => Boolean(row))
        .map(([key, value]) => (
          <div key={key} style={{ display: "contents" }}>
            <dt>{key}</dt>
            <dd>{value}</dd>
          </div>
        ))}
    </dl>
  );
}

export function FlowPreview({
  detail,
  callers,
  actions,
  collections,
  selected,
  setSelected,
  busy,
  available,
  onRunFlow,
}: FlowPreviewProps) {
  const { t, localize } = useI18n();
  const { flow, inventory, graph } = detail;
  const run = (flow.run || {}) as Record<string, any>;
  const contexts = inventory.contexts || [];
  const destructive = flowDestructiveActions(inventory, actions);
  const canRun = inventory.runnable && flowHasProvider(inventory);
  const disabled = !canRun || busy || !available;
  const graphActions = graph.actions || [];

  return (
    <>
      <section className="panel preview-hero">
        <div className="preview-title-row">
          <div>
            <h2>{localize(flow.title) || flow.id}</h2>
            <div className="id">{flow.id}</div>
          </div>
          {canRun ? (
            <div className="preview-actions">
              <button
                type="button"
                className="pill blue big"
                id="preview-run-flow"
                disabled={disabled}
                onClick={onRunFlow}
              >
                {t("Run this Flow")}
              </button>
              <label className="check-label">
                <input
                  type="checkbox"
                  id="preview-select-flow"
                  checked={selected}
                  disabled={disabled}
                  onChange={(event) => setSelected(event.target.checked)}
                />
                <span>{t("Selected for batch")}</span>
              </label>
            </div>
          ) : null}
        </div>
        {localize(flow.description) ? (
          <p className="preview-desc">{localize(flow.description)}</p>
        ) : null}
        <div className="preview-badges">
          <Pill text={inventory.runnable ? "runnable" : "reusable"} tone={inventory.runnable ? "green" : "purple"} />
          {run.provider ? <Pill text={t("provider {name}", { name: run.provider })} tone="blue" /> : null}
          {contexts.map((context) => (
            <Pill
              key={context.name}
              text={t("context {name} · {provider}", {
                name: context.name,
                provider: context.provider || "—",
              })}
              tone="blue"
            />
          ))}
          {flow.suite ? <Pill text={t("suite {name}", { name: flow.suite })} tone="mono" /> : null}
          {(inventory.tags || []).map((tag) => (
            <Pill key={tag} text={tag} tone="mono" />
          ))}
          {collections.length
            ? collections.map((collection) => (
                <Pill
                  key={collection.key}
                  text={`${t(collection.kind === "matrix" ? "Matrix" : "Suite")} · ${collection.id}`}
                  tone="mono"
                />
              ))
            : [<Pill key="unclassified" text={t("unclassified")} tone="mono" />]}
          {destructive.length ? (
            <Pill text={t("destructive: {list}", { list: destructive.join(", ") })} tone="red" />
          ) : null}
        </div>
      </section>

      <div className="stat-grid">
        <Stat
          label="Steps"
          value={graph.nodes.length - 1}
          note={t("{count} Actions", { count: graphActions.length })}
        />
        <Stat
          label="Actions"
          value={(inventory.actions || []).length}
          note={(inventory.actions || []).join(", ") || t("none")}
        />
        <Stat
          label="Calls"
          value={(inventory.calls || []).length}
          note={(inventory.calls || []).join(", ") || t("none")}
        />
        <Stat
          label="Covers"
          value={(inventory.covers || []).length}
          note={(inventory.covers || []).join(", ") || t("none")}
        />
      </div>

      <Panel
        title="Flow graph"
        hint={t("{count} step node(s) · top to bottom execution", { count: graph.nodes.length - 1 })}
      >
        <FlowGraph graph={graph} />
      </Panel>

      <div className="preview-columns">
        <Panel title="Steps" hint="execution order" flush>
          <StepList graph={graph} />
        </Panel>
        <Panel title="Details">
          <KV
            rows={[
              [t("Flow id"), <span className="mono">{flow.id}</span>],
              [t("Path"), <span className="mono">{detail.path}</span>],
              [t("Provider"), run.provider || "—"],
              contexts.length
                ? [
                    t("Contexts"),
                    <ChipList
                      values={contexts.map((context) => `${context.name} · ${context.provider || "—"}`)}
                      className="mono"
                    />,
                  ]
                : null,
              [
                t("Called by"),
                callers.length ? (
                  <ChipList values={callers} className="mono" />
                ) : (
                  <Chip text={t("none")} className="blank" />
                ),
              ],
              [t("Suite"), inventory.suite || "—"],
              [t("Tags"), <ChipList values={inventory.tags || []} />],
              [
                t("Collections"),
                collections.length ? (
                  <ChipList
                    values={collections.map(
                      (collection) =>
                        `${t(collection.kind === "matrix" ? "Matrix" : "Suite")} · ${collection.id}`,
                    )}
                  />
                ) : (
                  <Chip text={t("none")} className="blank" />
                ),
              ],
              [t("Requirements"), <ChipList values={inventory.requirements || []} />],
              [t("Covers"), <ChipList values={inventory.covers || []} />],
              [t("Danger closure"), <ChipList values={inventory.danger || []} className="danger" />],
            ]}
          />
        </Panel>
      </div>

      <section className="panel">
        <details className="raw">
          <summary>{t("Flow document")}</summary>
          <pre className="json">{JSON.stringify(flow, null, 2)}</pre>
        </details>
      </section>
    </>
  );
}
