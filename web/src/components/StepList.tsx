import type { GraphDocument } from "../api/types";
import { useI18n } from "../i18n/I18nContext";
import { Pill } from "./Primitives";
import { argsSignature } from "../views/explore/helpers";

export function StepList({ graph }: { graph: GraphDocument }) {
  const { t, localize } = useI18n();
  return (
    <div className="step-list">
      {graph.nodes
        .filter((node) => node.id !== "$")
        .map((node) => {
          const indent = Math.max(0, node.id.split("/").length - 2);
          const args = argsSignature(node.args, t);
          return (
            <div className="step-row" key={node.id}>
              <div className="step-main" style={{ paddingLeft: `${indent * 12}px` }}>
                <span className="step-kind">{t(node.kind)}</span>
                <span className="step-name">{node.action || node.flow || node.id}</span>
                {localize(node.description) || node.assert_message ? (
                  <span className="step-desc">{localize(node.description) || node.assert_message}</span>
                ) : null}
                {args ? <span className="step-args">{args}</span> : null}
              </div>
              <div className="step-meta">
                {node.context ? <Pill text={`context ${node.context}`} tone="blue" /> : null}
                {node.danger && node.danger !== "none" ? <Pill text={node.danger} tone="red" /> : null}
                {(node.effects || []).map((effect) => (
                  <Pill key={effect} text={effect} tone="mono" />
                ))}
              </div>
            </div>
          );
        })}
    </div>
  );
}
