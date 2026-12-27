export function durationText(seconds: number | null | undefined): string {
  if (seconds == null) return "—";
  const value = Number(seconds);
  if (!Number.isFinite(value)) return "—";
  if (value < 1) return `${Math.round(value * 1000)} ms`;
  return `${value.toFixed(2)} s`;
}

export function formatElapsed(seconds: number | null | undefined): string {
  if (seconds == null) return "—";
  const value = Number(seconds);
  if (!Number.isFinite(value)) return "—";
  if (value < 60) return `${value.toFixed(1)} s`;
  const minutes = Math.floor(value / 60);
  return `${minutes}m ${Math.round(value - minutes * 60)}s`;
}

export function statusTone(status: string | null | undefined): string {
  if (status === "passed" || status === "completed") return "green";
  if (status === "failed" || status === "xpassed") return "red";
  if (status === "error") return "yellow";
  if (status === "running") return "blue";
  if (status === "skipped" || status === "xfailed" || status === "quarantined" || status === "cancelled") return "purple";
  return "";
}

export function formatTime(seconds: number | null | undefined, lang: "zh" | "en"): string {
  if (!seconds) return "—";
  return new Date(seconds * 1000).toLocaleString(lang === "zh" ? "zh-CN" : "en-US");
}
