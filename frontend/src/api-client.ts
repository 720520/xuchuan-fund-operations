export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

function errorDetail(body: unknown): string | undefined {
  if (!body || typeof body !== "object" || !("detail" in body)) return;
  const detail = body.detail;
  if (typeof detail === "string") return detail.trim() || undefined;
  if (!Array.isArray(detail)) return;
  return detail.map((item: unknown) => {
    if (!item || typeof item !== "object" || !("msg" in item) || typeof item.msg !== "string") return "";
    const location = "loc" in item && Array.isArray(item.loc)
      ? item.loc.slice(1).join(".") : "";
    return `${location || "参数"}: ${item.msg}`;
  }).filter(Boolean).join("；") || undefined;
}

function responseError(status: number): string {
  const messages: Record<number, string> = {
    401: "登录已过期，请重新登录",
    403: "没有执行此操作的权限",
    404: "请求的接口或记录不存在，请刷新页面后核对",
    413: "上传内容超过大小限制，请缩小文件后重试",
    429: "请求过于频繁，请稍后再试",
    500: "服务器内部错误，请联系管理员查看服务日志",
    502: "网关无法获得有效的服务响应，请联系管理员检查服务状态",
    503: "服务暂时不可用，请稍后再试",
    504: "服务器处理超时，请先刷新并核对操作结果，避免重复提交",
  };
  return `${messages[status] || "请求失败，请稍后再试"}（HTTP ${status}）`;
}

async function readResponse(response: Response, path: string): Promise<unknown> {
  if (response.status === 401 && path !== "/auth/login")
    window.dispatchEvent(new Event("session-expired"));
  if (response.ok && (response.status === 204 || response.status === 205)) return undefined;
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    if (!response.ok) throw new ApiError(responseError(response.status), response.status);
    // An unreadable success response cannot establish whether a write succeeded.
    throw new ApiError(
      `服务器返回格式异常（HTTP ${response.status}），请先刷新并核对操作结果，避免重复提交`,
      response.status,
    );
  }
  if (!response.ok)
    throw new ApiError(errorDetail(body) || responseError(response.status), response.status);
  return body;
}

export async function api<T = unknown>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch("/api" + path, {
    credentials: "same-origin",
    ...options,
    headers: {
      ...(options.body && !(options.body instanceof FormData)
        ? { "Content-Type": "application/json" }
        : {}),
      ...options.headers,
    },
  });
  return await readResponse(response, path) as T;
}
export const post = <T = unknown>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
export const put = <T = unknown>(path: string, body: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(body) });

export async function downloadFile(path: string, fallbackName: string, options: RequestInit = {}) {
  const response = await fetch("/api" + path, { credentials: "same-origin", ...options });
  if (!response.ok) {
    await readResponse(response, path);
  }
  const disposition = response.headers.get("content-disposition") || "";
  const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  let filename = fallbackName;
  if (encoded) {
    try {
      filename = decodeURIComponent(encoded);
    } catch {
      filename = fallbackName;
    }
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

