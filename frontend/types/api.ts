export interface CursorPage<T> {
  items: T[];
  next_cursor: string | null;
}

export type DocumentStatus = "pending" | "processing" | "indexed" | "failed";

export interface DocumentRead {
  id: string;
  filename: string;
  status: DocumentStatus;
  chunk_count: number | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

/** Still on its way to "indexed" or "failed". */
export function isIndexing(doc: DocumentRead): boolean {
  return doc.status === "pending" || doc.status === "processing";
}

export interface DocumentUploadResponse {
  id: string;
  filename: string;
  status: DocumentStatus;
  duplicate_of: string | null; // name of a document with exactly the same content
}

export interface Source {
  document_id: string;
  filename: string;
  page: number;
  location: string; // citation label: PDF "s. 5" / Excel "arkusz X, w. 2–51" / Word "sekcja: …"
  chunk_index: number;
  score: number;
  content: string;
}

export interface Entity {
  name: string;
  type: string;
}

export interface DocumentAnalysis {
  summary: string;
  key_points: string[];
  entities: Entity[];
  suggested_questions: string[];
}

export interface ChatRequest {
  question: string;
  conversation_id?: string | null;
  agent?: boolean;
  prompt_version?: string;
  document_ids?: string[] | null; // null = all docs
}

export interface PromptVersion {
  id: string;
  label: string;
  description: string;
  default: boolean;
}

export type Rating = "up" | "down";

export interface MessageRead {
  id: string;
  role: "user" | "assistant";
  content: string;
  sources: Source[] | null;
  latency_ms: number | null;
  rating: Rating | null;
  created_at: string;
}

export interface ConversationRead {
  id: string;
  title: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetail extends ConversationRead {
  messages: MessageRead[];
}

export interface TraceSpan {
  name: string;
  duration_ms: number;
  meta: Record<string, unknown>;
}

export interface TraceRead {
  id: string;
  correlation_id: string | null;
  kind: string; // "agent" | "rag"
  question: string;
  prompt_version: string;
  spans: TraceSpan[];
  total_ms: number;
  created_at: string;
}

// Events of the POST /api/chat stream
export type ChatSSEEvent =
  | { event: "conversation"; data: { id: string } }
  | { event: "tool"; data: { name: string } }
  | { event: "delta"; data: { content: string } }
  | { event: "sources"; data: Source[] }
  | { event: "done"; data: { latency_ms: number; message_id: string } }
  | { event: "error"; data: { detail: string } };
