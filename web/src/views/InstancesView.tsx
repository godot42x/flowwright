import { useCallback, useEffect, useMemo, useState } from "react";
import { api, postJson } from "../api/client";
import type {
  InstanceActionResponse,
  InstanceKind,
  InstanceRecord,
  InstancesReport,
} from "../api/types";
import { PageHead, Panel, Pill } from "../components/Primitives";
import { useI18n } from "../i18n/I18nContext";
import { formatTime } from "../utils/format";
import { showToast } from "../utils/toast";

function ownerDisplay(instance: InstanceRecord): string {
  const meta = instance.lease_owner_meta;
  if (!meta) return instance.lease_owner || "";
  const parts: string[] = [];
  if (meta.origin) parts.push(meta.origin);
  if (meta.job_id) parts.push(`job ${meta.job_id}`);
  if (meta.flow_id) {
    parts.push(
      meta.flow_index != null && meta.flow_total != null
        ? `flow ${meta.flow_index}/${meta.flow_total} · ${meta.flow_id}`
        : `flow ${meta.flow_id}`,
    );
  }
  if (meta.manual) parts.push("manual");
  if (meta.pid != null) parts.push(`pid ${meta.pid}`);
  return parts.join(" · ");
}

function kindFor(report: InstancesReport, instance: InstanceRecord): InstanceKind | undefined {
  return report.kinds.find(
    (kind) => kind.provider === instance.provider && (!instance.kind || kind.kind === instance.kind),
  );
}

export function InstancesView() {
  const { t, lang } = useI18n();
  const [report, setReport] = useState<InstancesReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [selectedKind, setSelectedKind] = useState("");
  const [launchMode, setLaunchMode] = useState("editor");
  const [launchMap, setLaunchMap] = useState("");
  const [launchSlot, setLaunchSlot] = useState("0");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await api<InstancesReport>("/api/instances");
      setReport(data);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const launchKinds = useMemo(
    () => (report?.kinds || []).filter((kind) => kind.can_launch !== false && kind.provider),
    [report],
  );
  const activeKind = useMemo(
    () => launchKinds.find((kind) => `${kind.provider}:${kind.kind}` === selectedKind) || launchKinds[0],
    [launchKinds, selectedKind],
  );
  const activeModes = activeKind?.modes?.length ? activeKind.modes : ["editor"];

  useEffect(() => {
    if (!activeKind) return;
    const key = `${activeKind.provider}:${activeKind.kind}`;
    if (selectedKind !== key) setSelectedKind(key);
    if (!activeModes.includes(launchMode)) setLaunchMode(activeModes[0]);
  }, [activeKind, activeModes, launchMode, selectedKind]);

  const applyResponse = useCallback((response: InstanceActionResponse) => {
    setReport(response.snapshot);
    setActionError(null);
  }, []);

  async function runAction(
    key: string,
    path: string,
    body: Record<string, unknown>,
    after: (response: InstanceActionResponse) => void,
  ) {
    setBusyKey(key);
    setActionError(null);
    try {
      const response = await postJson<InstanceActionResponse>(path, body);
      applyResponse(response);
      after(response);
    } catch (caught) {
      const message = caught instanceof Error ? caught.message : String(caught);
      setActionError(message);
      showToast(t("Instance action failed: {message}", { message }), "error");
    } finally {
      setBusyKey(null);
    }
  }

  async function launchInstance() {
    if (!activeKind) return;
    const slot = Number.parseInt(launchSlot, 10);
    const spec: Record<string, unknown> = {
      mode: launchMode || activeModes[0],
      map: launchMap,
      allow_launch: true,
    };
    if (Number.isFinite(slot) && slot > 0) spec.slot = slot;
    await runAction("launch", "/api/instances/start", { provider: activeKind.provider, spec }, (response) => {
      const result = response.result || {};
      const key = String(result.key || "");
      const pid = result.pid ?? "—";
      const endpoint = result.endpoint || "—";
      showToast(
        t(result.launched ? "Launched {key} (pid {pid}, {endpoint})." : "Reused {key} (pid {pid}, {endpoint}).", {
          key,
          pid,
          endpoint,
        }),
      );
    });
  }

  async function adoptInstance(instance: InstanceRecord) {
    if (!instance.adopt) return;
    await runAction(`adopt:${instance.id}`, "/api/instances/start", {
      provider: instance.provider,
      key: instance.adopt.key,
      spec: instance.adopt.spec,
    }, () => showToast(t("Adopted {key}.", { key: instance.key })));
  }

  async function stopInstance(instance: InstanceRecord) {
    if (!instance.provider) return;
    const external = instance.ownership === "external";
    const prompt = external
      ? t("Detach external instance {key} from the registry? The process will not be killed.", {
          key: instance.key,
        })
      : t("Stop instance {key}?", { key: instance.key });
    if (!window.confirm(prompt)) return;
    await runAction(`stop:${instance.id}`, "/api/instances/stop", {
      provider: instance.provider,
      key: instance.key,
      force: false,
    }, (response) => {
      const result = response.result || {};
      if (result.detached) {
        showToast(t("Detached {key} from the registry (process kept).", { key: instance.key }));
      } else if (result.stopped) {
        showToast(t("Stopped {key}.", { key: instance.key }));
      } else if (result.keep_reason) {
        showToast(String(result.keep_reason), "error");
      }
    });
  }

  async function sweepInstances() {
    await runAction("sweep", "/api/instances/sweep", {}, (response) => {
      const result = response.result || {};
      let count = 0;
      if (result.providers && typeof result.providers === "object") {
        for (const value of Object.values(result.providers as Record<string, any>)) {
          count += Number(value?.stopped_count || 0);
        }
      } else {
        count = Number(result.stopped_count || 0);
      }
      showToast(t("Swept {count} instance(s).", { count }));
    });
  }

  if (loading && !report) return <div className="loading">{t("Loading instances…")}</div>;
  if (error) {
    return (
      <>
        <PageHead title="Console error" sub={error} />
        <div className="error-box">{t("Instances API error: {message}", { message: error })}</div>
      </>
    );
  }
  if (!report) return null;

  const errors = report.management?.errors || [];
  return (
    <>
      <PageHead
        title="Instances"
        sub="Host and engine instances registered or discovered through HostManager."
        badges={
          <>
            <Pill text={t("{count} instance(s)", { count: report.instances.length })} tone="blue" />
            <button type="button" className="pill blue" disabled={busyKey === "sweep"} onClick={() => void sweepInstances()}>
              {t("Sweep idle")}
            </button>
            <button type="button" className="pill" onClick={() => void load()}>
              {t("Refresh")}
            </button>
          </>
        }
      />
      {actionError ? <div className="error-box instance-action-error">{actionError}</div> : null}
      {errors.length ? (
        <div className="error-box">
          {errors.map((item) => `${item.provider}: ${item.error}`).join(" · ")}
        </div>
      ) : null}

      {launchKinds.length ? (
        <Panel title="Launch / prewarm instance" hint="ask the project HostDriver to start or adopt a warm instance">
          <div className="instance-form">
            <label>
              <span>{t("Instance kind")}</span>
              <select
                aria-label={t("Instance kind")}
                value={activeKind ? `${activeKind.provider}:${activeKind.kind}` : ""}
                onChange={(event) => setSelectedKind(event.target.value)}
              >
                {launchKinds.map((kind) => (
                  <option key={`${kind.provider}:${kind.kind}`} value={`${kind.provider}:${kind.kind}`}>
                    {`${kind.title || kind.kind} · ${kind.provider}`}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>{t("Mode")}</span>
              <select
                aria-label={t("Mode")}
                value={launchMode}
                onChange={(event) => setLaunchMode(event.target.value)}
              >
                {activeModes.map((mode) => (
                  <option key={mode} value={mode}>
                    {mode}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span>{t("Map (optional)")}</span>
              <input
                type="text"
                value={launchMap}
                placeholder="/Game/Maps/..."
                aria-label={t("Map (optional)")}
                onChange={(event) => setLaunchMap(event.target.value)}
              />
            </label>
            <label>
              <span>{t("Slot")}</span>
              <input
                type="number"
                min="0"
                step="1"
                value={launchSlot}
                aria-label={t("Slot")}
                onChange={(event) => setLaunchSlot(event.target.value)}
              />
            </label>
            <button
              type="button"
              className="pill blue"
              disabled={busyKey === "launch"}
              onClick={() => void launchInstance()}
            >
              {busyKey === "launch" ? t("Starting instance…") : t("Launch instance")}
            </button>
          </div>
          {activeKind ? (
            <div className="instance-kind-meta muted">
              <span className="mono">{activeKind.driver || activeKind.provider}</span>
              {activeKind.protocol ? <span>{` · ${activeKind.protocol}`}</span> : null}
              {activeKind.registry_dir ? <span className="mono">{` · ${activeKind.registry_dir}`}</span> : null}
            </div>
          ) : null}
        </Panel>
      ) : (
        <Panel title="Launch / prewarm instance" hint="ask the project HostDriver to start or adopt a warm instance">
          <div className="empty">{t("No instance kinds support launch in this workspace.")}</div>
        </Panel>
      )}

      {report.kinds.length ? (
        <Panel title="Instance kinds" hint="host drivers declared by workspace providers" flush>
          <table>
            <thead>
              <tr>
                <th>{t("Kind")}</th>
                <th>{t("Provider")}</th>
                <th>{t("Driver")}</th>
                <th>{t("Protocol")}</th>
                <th>{t("Modes")}</th>
                <th>{t("Registry")}</th>
              </tr>
            </thead>
            <tbody>
              {report.kinds.map((kind) => (
                <tr key={`${kind.provider}:${kind.kind}`}>
                  <td className="mono">{kind.title || kind.kind}</td>
                  <td className="mono">{kind.provider}</td>
                  <td className="mono">{kind.driver || "—"}</td>
                  <td className="mono">{kind.protocol || "—"}</td>
                  <td className="mono">{(kind.modes || []).join(", ") || "—"}</td>
                  <td className="mono instance-endpoint">{kind.registry_dir || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      ) : null}

      <Panel title="Registered & discovered instances" hint="HostManager registry plus live HostDriver discovery" flush>
        {report.instances.length === 0 ? (
          <div className="empty">{t("No instances registered or discovered.")}</div>
        ) : (
          <table>
            <thead>
              <tr>
                <th>{t("Instance")}</th>
                <th>{t("Ownership")}</th>
                <th>{t("Liveness")}</th>
                <th>{t("Endpoint / protocol")}</th>
                <th>{t("Lease")}</th>
                <th>{t("Timing / keep")}</th>
                <th>{t("Actions")}</th>
              </tr>
            </thead>
            <tbody>
              {report.instances.map((instance) => {
                const kind = kindFor(report, instance);
                const canStop = Boolean(instance.provider && kind);
                const external = instance.ownership === "external";
                const ownerText = ownerDisplay(instance);
                return (
                  <tr key={instance.id} data-instance-key={instance.key}>
                    <td>
                      <div className="mono instance-key">{instance.key}</div>
                      <div className="muted instance-sub">
                        {[instance.provider, kind?.driver || instance.driver, instance.kind, instance.mode, instance.slot]
                          .filter(Boolean)
                          .join(" · ") || "—"}
                      </div>
                      {instance.registered === false ? (
                        <Pill text={t("unregistered")} tone="yellow" />
                      ) : null}
                    </td>
                    <td>
                      {instance.ownership ? (
                        <Pill
                          text={instance.ownership}
                          tone={external ? "purple" : "blue"}
                        />
                      ) : null}
                      <div className="muted instance-sub">{instance.state || "—"}</div>
                    </td>
                    <td>
                      <div className="mono">{instance.pid || "—"}</div>
                      {instance.alive === true ? (
                        <Pill text={t("alive")} tone="green" />
                      ) : instance.alive === false ? (
                        <Pill text={t("not running")} tone="red" />
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                    <td>
                      <div className="mono instance-endpoint">{instance.endpoint || "—"}</div>
                      <div className="muted instance-sub">
                        {[instance.protocol, instance.port != null ? `:${instance.port}` : null]
                          .filter(Boolean)
                          .join(" ") || "—"}
                      </div>
                    </td>
                    <td>
                      {instance.lease_active ? (
                        <>
                          <Pill text={t("lease active")} tone="green" />
                          <div className="mono instance-lease-owner" title={instance.lease_owner || ""}>
                            {ownerText || instance.lease_owner || "—"}
                          </div>
                          {instance.lease_owner ? (
                            <div className="muted instance-sub mono">{instance.lease_owner}</div>
                          ) : null}
                          {instance.lease_expires_at ? (
                            <div className="muted instance-sub">
                              {formatTime(instance.lease_expires_at, lang)}
                            </div>
                          ) : null}
                        </>
                      ) : (
                        <span className="muted">{t("no lease")}</span>
                      )}
                    </td>
                    <td>
                      {instance.last_used_at ? (
                        <div className="instance-sub">{`${t("Last used")}: ${formatTime(instance.last_used_at, lang)}`}</div>
                      ) : null}
                      {instance.idle_deadline ? (
                        <div className="muted instance-sub">{`${t("Idle deadline")}: ${formatTime(instance.idle_deadline, lang)}`}</div>
                      ) : null}
                      {instance.idle_ttl_s != null ? (
                        <div className="muted mono instance-sub">{`TTL ${instance.idle_ttl_s}s`}</div>
                      ) : null}
                      {instance.keep_reason ? (
                        <div className="muted instance-sub">{instance.keep_reason}</div>
                      ) : null}
                      {instance.keep_permanent ? <Pill text={t("keep permanent")} tone="yellow" /> : null}
                    </td>
                    <td>
                      <div className="instance-actions">
                        {instance.registered === false && instance.adopt ? (
                          <button
                            type="button"
                            className="pill blue"
                            disabled={busyKey === `adopt:${instance.id}`}
                            onClick={() => void adoptInstance(instance)}
                          >
                            {t("Adopt")}
                          </button>
                        ) : null}
                        {instance.registered !== false ? (
                          <button
                            type="button"
                            className={`pill ${external ? "" : "red"}`}
                            disabled={!canStop || busyKey === `stop:${instance.id}`}
                            title={canStop ? undefined : t("instance management unavailable")}
                            onClick={() => void stopInstance(instance)}
                          >
                            {external ? t("Detach") : t("Stop")}
                          </button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Panel>
    </>
  );
}
