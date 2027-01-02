import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError } from "@/lib/api";
import type { ChatRequest, Rating, Source } from "@/types/api";

export interface ChatMessage {
  id: string; // stays the same when the server's id arrives: React keys depend on it
  serverId?: string; // missing until the server confirms the answer
  role: "user" | "assistant";
  content: string;
  sources?: Source[] | null;
  latencyMs?: number | null;
  rating?: Rating | null;
  streaming?: boolean;
  toolActivity?: string | null; // friendly label of the tool the agent is currently running
  failure?: { reason: string; request: ChatRequest }; // the answer is missing or incomplete
}

const TOOL_LABELS: Record<string, string> = {
  search_documents: "Przeszukuję dokumenty…",
  compare_documents: "Porównuję dokumenty…",
  calculator: "Liczę…",
};

interface Options {
  onConversationId: (id: string) => void;
}

/**
 * Messages of the open conversation plus the answer being streamed into it.
 *
 * Stream events update their own message by id, and replacing the messages aborts the stream,
 * so a late event can never land in another conversation.
 */
export function useChatStream({ onConversationId }: Options) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const activeRef = useRef<AbortController | null>(null);

  const stop = useCallback(() => {
    if (!activeRef.current) return;
    activeRef.current.abort();
    activeRef.current = null;
    setIsStreaming(false);
    // The server keeps the part generated so far, so it stays on screen as the answer.
    setMessages((prev) =>
      prev.map((m) => (m.streaming ? { ...m, streaming: false, toolActivity: null } : m)),
    );
  }, []);

  useEffect(() => () => activeRef.current?.abort(), []);

  const replaceMessages = useCallback(
    (next: ChatMessage[]) => {
      stop();
      setMessages(next);
    },
    [stop],
  );

  async function send(body: ChatRequest) {
    const controller = new AbortController();
    activeRef.current = controller;
    const answerId = crypto.randomUUID();
    const patch = (change: (m: ChatMessage) => Partial<ChatMessage>) =>
      setMessages((prev) => prev.map((m) => (m.id === answerId ? { ...m, ...change(m) } : m)));

    setIsStreaming(true);
    setMessages((prev) => [
      ...prev,
      { id: crypto.randomUUID(), role: "user", content: body.question },
      { id: answerId, role: "assistant", content: "", streaming: true },
    ]);

    try {
      await api.chatStream(
        body,
        {
          onConversationId,
          onTool: (name) => patch(() => ({ toolActivity: TOOL_LABELS[name] ?? `Używam: ${name}…` })),
          // The first token means the tool phase is over.
          onDelta: (text) => patch((m) => ({ content: m.content + text, toolActivity: null })),
          onSources: (sources) => patch(() => ({ sources })),
          onDone: (latencyMs, serverId) => patch(() => ({ latencyMs, serverId })),
        },
        controller.signal,
      );
    } catch (e) {
      if (controller.signal.aborted) return;
      const reason = e instanceof ApiError ? e.message : "Utracono połączenie z serwerem.";
      patch(() => ({ failure: { reason, request: body } }));
    } finally {
      if (activeRef.current === controller) {
        activeRef.current = null;
        setIsStreaming(false);
        patch(() => ({ streaming: false, toolActivity: null }));
      }
    }
  }

  return { messages, isStreaming, send, stop, replaceMessages };
}
