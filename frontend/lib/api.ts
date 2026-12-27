"use client";

import { clearVault } from "../public/offline-store.js";

type UnauthorizedListener = () => void;
let unauthorizedListener: UnauthorizedListener | null = null;

export function setUnauthorizedHandler(listener: UnauthorizedListener | null) {
  unauthorizedListener = listener;
}

export function notifyUnauthorized() {
  try {
    clearVault();
  } catch {
    // Ignore storage errors in restricted contexts.
  }
  unauthorizedListener?.();
}

export async function apiRequest<T>(
  path: string,
  options?: {
    method?: string;
    body?: unknown;
    signal?: AbortSignal;
    suppressAuthReset?: boolean;
  },
): Promise<T> {
  const body = options?.body;
  const isForm = typeof FormData !== "undefined" && body instanceof FormData;
  const method = options?.method || (body !== undefined ? "POST" : "GET");
  const response = await fetch("/api" + path, {
    method,
    headers: {
      "X-SF-Request": "1",
      ...(!isForm && body !== undefined ? { "Content-Type": "application/json" } : {}),
    },
    body: body !== undefined ? (isForm ? (body as FormData) : JSON.stringify(body)) : undefined,
    cache: "no-store",
    signal: options?.signal,
  });
  const data = await response.json().catch((err) => {
    if (options?.signal?.aborted || (err instanceof DOMException && err.name === "AbortError")) {
      throw err;
    }
    return {};
  });
  if (options?.signal?.aborted) {
    throw new DOMException("The operation was aborted.", "AbortError");
  }
  if (!response.ok) {
    if (response.status === 401 && !options?.suppressAuthReset && !path.startsWith("/auth/login")) {
      notifyUnauthorized();
    }
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : response.status === 422
          ? "กรุณาตรวจสอบข้อมูลที่กรอก"
          : `คำขอไม่สำเร็จ (${response.status})`,
    );
  }
  return data as T;
}
