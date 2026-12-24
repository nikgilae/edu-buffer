import { useEffect, useState } from "react";

export class ApiError extends Error {
  constructor(status, message, detail) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

export async function api(path, options = {}) {
  const { handleAuth = true, body, ...rest } = options;
  const multipart = body instanceof FormData;
  const response = await fetch("/api" + path, {
    ...rest,
    credentials: "same-origin",
    headers: { ...(body !== undefined && !multipart ? { "Content-Type": "application/json" } : {}), ...rest.headers },
    body: body === undefined ? undefined : multipart ? body : JSON.stringify(body),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const message = typeof data?.detail === "string" ? data.detail : data?.detail?.message || "Не удалось выполнить запрос";
    if (response.status === 401 && handleAuth) {
      window.dispatchEvent(new CustomEvent("edu-auth-required", { detail: message }));
    }
    throw new ApiError(response.status, message, data?.detail);
  }
  return data;
}

export function useQuery(path) {
  const [state, setState] = useState({ data: null, error: "", loading: true, path: null });
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    setState({ data: null, error: "", loading: true, path });
    api(path, { signal: controller.signal }).then(
      (data) => setState({ data, error: "", loading: false, path }),
      (error) => {
        if (!controller.signal.aborted) setState({ data: null, error: error.message, loading: false, path });
      },
    );
    return () => controller.abort();
  }, [path, revision]);
  const active = state.path === path ? state : { data: null, error: "", loading: true };
  return { ...active, reload: () => setRevision((value) => value + 1) };
}
