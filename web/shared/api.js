/**
 * Gọi API cho app người học: gửi cookie cùng origin, tự gắn token CSRF (lưu trong sessionStorage)
 * vào request ghi, và đổi lỗi HTTP thành ApiError kèm mã trạng thái và Retry-After.
 */
/** Lỗi từ API: `status` là mã HTTP, `retryAfter` là số giây nên chờ (0 nếu server không gửi). */
export class ApiError extends Error {
  constructor(message, status, retryAfter = 0) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

/** Số giây tối đa app người học còn tự thử lại khi máy bận GPU; lớn hơn thì để người dùng tự bấm "Thử lại". */
export const GPU_AUTO_RETRY_MAX_S = 30;

/** Đọc header Retry-After dạng số giây nguyên không âm; thiếu, rỗng, dạng ngày HTTP hoặc không hợp lệ thì trả 0. */
export function retryAfterSeconds(raw) {
  const text = String(raw ?? "").trim();
  return /^\d+$/.test(text) ? Number(text) : 0;
}

/** Thời gian (ms) chờ trước khi tự thử lại 1 lần; trả null nếu Retry-After ngoài 1..GPU_AUTO_RETRY_MAX_S giây. */
export function gpuAutoRetryDelayMs(retryAfter) {
  const seconds = Number(retryAfter);
  return Number.isInteger(seconds) && seconds >= 1 && seconds <= GPU_AUTO_RETRY_MAX_S ? seconds * 1000 : null;
}

/**
 * Gửi request tới API và trả về JSON; lỗi HTTP ném ApiError với thông báo `detail` của server.
 * @param {string} path Đường dẫn API, ví dụ "/api/ask".
 * @param {RequestInit} [options] Tuỳ chọn của fetch (method, body, headers...).
 */
export async function request(path, options = {}) {
  const method = String(options.method || "GET").toUpperCase();
  const csrf = sessionStorage.getItem("vskr-user-csrf");
  const headers = { Accept: "application/json", ...(options.headers || {}) };
  if (csrf && !["GET", "HEAD", "OPTIONS"].includes(method)) headers["X-CSRF-Token"] = csrf;
  const response = await fetch(path, {
    ...options,
    headers,
    credentials: "same-origin",
  });
  let body = null;
  try { body = await response.json(); } catch { /* Một số file tải về và lỗi máy chủ không có body JSON. */ }
  if (!response.ok) {
    const message = typeof body?.detail === "string" ? body.detail : `Yêu cầu thất bại (${response.status}).`;
    throw new ApiError(message, response.status, retryAfterSeconds(response.headers.get("Retry-After")));
  }
  return body;
}
