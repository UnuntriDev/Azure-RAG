// Typed fetch wrapper around the FastAPI backend.

import type {
  ChatRequest,
  ChatSSEEvent,
  ConversationDetail,
  ConversationRead,
  CursorPage,
  DocumentAnalysis,
  DocumentRead,
  DocumentUploadResponse,
  PromptVersion,
  Rating,
  Source,
  TraceRead,
} from "@/types/api";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = "ApiError";
  }
}

/** Text for the user. Never returns anything but a string: toasts render it as-is. */
function errorMessage(status: number, statusText: string, body: unknown): string {
  if (status === 429) return "Za dużo zapytań. Spróbuj ponownie za chwilę.";
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string" && detail) return detail;
  // FastAPI reports validation errors as a list of objects.
  if (status === 422) return "Nieprawidłowe dane w zapytaniu.";
  return statusText || `Błąd serwera (${status}).`;
}

/** Every failed response passes through here, so this is where an expired session is noticed. */
function apiError(status: number, statusText: string, body: unknown): ApiError {
  if (status === 401) window.dispatchEvent(new Event("auth:expired"));
  return new ApiError(status, errorMessage(status, statusText, body));
}

async function toApiError(res: Response): Promise<ApiError> {
  const body: unknown = await res.json().catch(() => null);
  return apiError(res.status, res.statusText, body);
}

function requestPage<T>(path: string, cursor: string | null): Promise<CursorPage<T>> {
  return request(cursor ? `${path}?cursor=${encodeURIComponent(cursor)}` : path);
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: { "Content-Type": "application/json" },
  });

  if (!res.ok) throw await toApiError(res);

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// XHR, because fetch() does not report upload progress.
async function uploadWithProgress<T>(
  path: string,
  form: FormData,
  onProgress?: (pct: number) => void,
): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${API_URL}${path}`);
    xhr.withCredentials = true;
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(xhr.responseText ? (JSON.parse(xhr.responseText) as T) : (undefined as T));
        return;
      }
      let body: unknown = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        // not JSON, so there is no detail to show
      }
      reject(apiError(xhr.status, xhr.statusText, body));
    };
    xhr.onerror = () => reject(new ApiError(0, "Błąd sieci podczas wysyłania."));
    xhr.send(form);
  });
}

export interface ChatStreamCallbacks {
  onConversationId: (id: string) => void;
  onTool: (name: string) => void;
  onDelta: (content: string) => void;
  onSources: (sources: Source[]) => void;
  onDone: (latencyMs: number, messageId: string) => void;
}

/**
 * Stream one answer. Resolves once the server confirms the answer is complete and throws in
 * every other case, including a connection that closes half-way.
 */
async function chatStream(
  body: ChatRequest,
  callbacks: ChatStreamCallbacks,
  signal: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_URL}/api/chat`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });

  if (!res.ok) throw await toApiError(res);
  if (!res.body) throw new ApiError(0, "Brak strumienia odpowiedzi.");

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let currentEvent = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) throw new ApiError(0, "Połączenie zostało przerwane przed końcem odpowiedzi.");
    buffer += decoder.decode(value, { stream: true });

    const lines = buffer.split("\n");
    buffer = lines.pop() ?? "";
    for (const line of lines) {
      if (line.startsWith("event: ")) {
        currentEvent = line.slice(7);
      } else if (line.startsWith("data: ") && currentEvent) {
        const message = { event: currentEvent, data: JSON.parse(line.slice(6)) } as ChatSSEEvent;
        switch (message.event) {
          case "conversation":
            callbacks.onConversationId(message.data.id);
            break;
          case "tool":
            callbacks.onTool(message.data.name);
            break;
          case "delta":
            callbacks.onDelta(message.data.content);
            break;
          case "sources":
            callbacks.onSources(message.data);
            break;
          case "done":
            callbacks.onDone(message.data.latency_ms, message.data.message_id);
            // The answer is complete: a connection that breaks while closing must not fail it.
            void reader.cancel();
            return;
          case "error":
            throw new ApiError(0, message.data.detail);
        }
        currentEvent = "";
      }
    }
  }
}

/** Link to the file as it was uploaded. A PDF opens in the browser, other types are downloaded. */
export function originalFile(id: string, filename: string, page?: number) {
  const url = `${API_URL}/api/documents/${id}/file`;
  if (!filename.toLowerCase().endsWith(".pdf")) return { href: url, label: "Pobierz oryginał" };
  return { href: page ? `${url}#page=${page}` : url, label: "Otwórz oryginał" };
}

export const api = {
  listDocumentsPage: (cursor: string | null) => requestPage<DocumentRead>("/api/documents", cursor),
  uploadDocument: (file: File, onProgress?: (pct: number) => void) => {
    const form = new FormData();
    form.append("file", file);
    return uploadWithProgress<DocumentUploadResponse>(
      "/api/documents/upload",
      form,
      onProgress,
    );
  },
  deleteDocument: (id: string) =>
    request<void>(`/api/documents/${id}`, { method: "DELETE" }),
  analyzeDocument: (id: string) =>
    request<DocumentAnalysis>(`/api/documents/${id}/analyze`, { method: "POST" }),
  listPromptVersions: () => request<PromptVersion[]>("/api/prompts"),
  listTraces: (cursor: string | null) => requestPage<TraceRead>("/api/traces", cursor),
  chatStream,
  listConversations: (cursor: string | null) => requestPage<ConversationRead>("/api/chat", cursor),
  getConversation: (id: string) => request<ConversationDetail>(`/api/chat/${id}`),
  rateMessage: (id: string, rating: Rating | null) =>
    request<void>(`/api/chat/messages/${id}/rating`, {
      method: "PUT",
      body: JSON.stringify({ rating }),
    }),
  deleteConversation: (id: string) =>
    request<void>(`/api/chat/${id}`, { method: "DELETE" }),
};
