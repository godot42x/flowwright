export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

export async function api<T = unknown>(path: string, options?: RequestInit): Promise<T> {
  const headers = new Headers(options?.headers);
  if (!headers.has("Accept")) headers.set("Accept", "application/json");
  const response = await fetch(path, { ...options, headers });
  const text = await response.text();
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    throw new ApiError(`${path}: ${response.status} ${text.slice(0, 200)}`, response.status);
  }
  if (!response.ok) {
    const message =
      data && typeof data === "object" && "error" in data && typeof (data as { error: unknown }).error === "string"
        ? String((data as { error: string }).error)
        : `${path}: ${response.status}`;
    throw new ApiError(message, response.status);
  }
  return data as T;
}

export function postJson<T = unknown>(path: string, body: unknown): Promise<T> {
  return api<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export interface WorkspaceInfo {
  root: string;
  path: string | null;
  roots: string[];
  artifact_root: string | null;
  registry_version: string;
}

export interface Overview {
  schema: string;
  workspace: WorkspaceInfo;
  flows: {
    total: number;
    runnable: number;
    reusable: number;
    unreachable: string[];
    duplicates: string[];
    cycles: string[];
  };
  actions: { total: number };
  runs: { total: number; by_status: Record<string, number> };
  [key: string]: unknown;
}
