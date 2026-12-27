export function fileUrl(runName: string, path: string): string {
  const encoded = path.split("/").map(encodeURIComponent).join("/");
  return `/api/runs/${encodeURIComponent(runName)}/file/${encoded}`;
}

export function formatBytes(size: number | null | undefined): string {
  if (size == null) return "—";
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

export function shortHash(value: unknown): string {
  return value ? String(value).slice(0, 12) : "—";
}

export function displayValue(value: unknown): string {
  if (value == null) return "—";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

export function truncateText(value: string, length: number): string {
  return value.length > length ? `${value.slice(0, length - 1)}…` : value;
}
