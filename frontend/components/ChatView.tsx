"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowUp,
  Bot,
  CalendarSearch,
  Check,
  FileText,
  ListChecks,
  Loader2,
  PanelLeft,
  Plus,
  Sparkles,
  Square,
  TriangleAlert,
  Wrench,
  X,
} from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { useSettings } from "@/lib/settings";
import { toast } from "sonner";

import { ConversationHistory } from "@/components/ConversationHistory";
import { MessageContent } from "@/components/MessageContent";
import { RateAnswer } from "@/components/RateAnswer";
import { SourcesList } from "@/components/SourcesList";
import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";
import { useChatStream } from "@/lib/useChatStream";
import { isIndexing, type ChatRequest } from "@/types/api";

const MAX_MB = Number(process.env.NEXT_PUBLIC_MAX_UPLOAD_MB) || 50; // same limit as MAX_UPLOAD_MB in the backend
const MAX_QUESTION_CHARS = 2000; // same limit as ChatRequest in the backend
const ALLOWED_EXTENSIONS = [".pdf", ".docx", ".xlsx", ".csv"];
const ACCEPT =
  ".pdf,.docx,.xlsx,.csv,application/pdf," +
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document," +
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,text/csv";

const LAST_CONVERSATION_KEY = "chat:conversation";

const QUICK_PROMPTS = [
  { icon: ListChecks, label: "Najważniejsze fakty", prompt: "Wypisz najważniejsze fakty z dokumentu." },
  { icon: FileText, label: "Streść dokument", prompt: "Streść dokument w kilku zdaniach." },
  { icon: CalendarSearch, label: "Znajdź datę", prompt: "Jakie daty pojawiają się w dokumencie?" },
  { icon: Sparkles, label: "O czym to jest?", prompt: "O czym jest ten dokument?" },
];

function validateFile(file: File): string | null {
  const name = file.name.toLowerCase();
  if (!ALLOWED_EXTENSIONS.some((ext) => name.endsWith(ext)))
    return "Dozwolone formaty: PDF, Word (.docx), Excel (.xlsx), CSV.";
  if (file.size > MAX_MB * 1024 * 1024) return `Maksymalny rozmiar to ${MAX_MB} MB.`;
  return null;
}

export function ChatView() {
  const queryClient = useQueryClient();
  const router = useRouter();
  const searchParams = useSearchParams();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const questionRef = useRef<HTMLTextAreaElement>(null);
  const [question, setQuestion] = useState("");
  const [progress, setProgress] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [attachedIds, setAttachedIds] = useState<string[]>([]);
  const [conversationId, setConversationIdState] = useState<string | null>(null);
  // Bumped whenever the chat is pointed somewhere else, so a slow load cannot overwrite it.
  const loadSeq = useRef(0);
  const lastCount = useRef(0);

  // Kept for the tab, so the conversation is still there after a reload or a visit to another page.
  const setConversationId = useCallback((id: string | null) => {
    setConversationIdState(id);
    if (id) sessionStorage.setItem(LAST_CONVERSATION_KEY, id);
    else sessionStorage.removeItem(LAST_CONVERSATION_KEY);
  }, []);

  const { messages, isStreaming, send, stop, replaceMessages } = useChatStream({
    onConversationId: (id) => {
      setConversationId(id);
      // A new conversation has just got its id, so the history list is out of date.
      queryClient.invalidateQueries({ queryKey: ["conversations"] });
    },
  });
  const [historyOpen, setHistoryOpen] = useState(false);
  const [loadingConv, setLoadingConv] = useState(false);
  // A new object per click, so clicking the same citation again opens its source again.
  const [highlightedCites, setHighlightedCites] = useState<Record<string, { index: number }>>({});
  const highlightCite = useCallback(
    (messageId: string, index: number) =>
      setHighlightedCites((prev) => ({ ...prev, [messageId]: { index } })),
    [],
  );
  const { settings } = useSettings();
  const [agentChoice, setAgentChoice] = useState<boolean | null>(null); // null: the saved preference
  const agentMode = agentChoice ?? settings.defaultChatMode === "agent";
  const [promptVersion, setPromptVersion] = useState("v1");

  // The newest page is enough: attachments are files uploaded a moment ago.
  const { data: docsPage } = useQuery({
    queryKey: ["documents"],
    queryFn: () => api.listDocumentsPage(null),
    refetchInterval: (q) =>
      q.state.data?.items.some(isIndexing) ? 2000 : false,
  });
  const docs = docsPage?.items;

  const { data: promptVersions } = useQuery({
    queryKey: ["prompt-versions"],
    queryFn: api.listPromptVersions,
    staleTime: Infinity,
    placeholderData: [
      { id: "v1", label: "Pełny", description: "Pełne, rzeczowe odpowiedzi", default: true },
      { id: "v2", label: "Skrócony", description: "Krótkie odpowiedzi, samo sedno", default: false },
    ],
  });

  const indexedCount = docs?.filter((d) => d.status === "indexed").length ?? 0;
  // With more pages an indexed document may sit on one of them, and the server decides anyway.
  const noIndexedDocs = docsPage !== undefined && indexedCount === 0 && !docsPage.next_cursor;
  const attached = attachedIds
    .map((id) => docs?.find((d) => d.id === id))
    .filter((d): d is NonNullable<typeof d> => Boolean(d));

  // Attached files narrow the search to themselves, so every one of them has to be indexed:
  // a question sent earlier would silently skip the rest. Without attachments any indexed
  // document will do.
  const attachmentsPending = attached.some(isIndexing);
  const attachmentsFailed = attached.some((d) => d.status === "failed");
  const cannotSubmit =
    attachmentsPending || attachmentsFailed || (attachedIds.length === 0 && noIndexedDocs);

  // Follow the answer only while the reader is at the bottom; a new message always scrolls.
  useEffect(() => {
    const added = messages.length !== lastCount.current;
    lastCount.current = messages.length;
    const nearBottom =
      window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 200;
    if (added || nearBottom) messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  // Sending unmounts or disables the control that had focus (first message, send, retry).
  useEffect(() => {
    if (isStreaming) questionRef.current?.focus();
  }, [isStreaming]);

  // Load conversation from URL param (?conv=<id>), set by the "Otwórz" links on /historia.
  useEffect(() => {
    const convParam = searchParams.get("conv");
    if (!convParam || convParam === conversationId) return;
    loadConversation(convParam).then(() => {
      // Strip the param so Back/refresh doesn't re-load unexpectedly.
      router.replace("/");
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  // Back on the page without a link to follow: reopen what this tab had open.
  useEffect(() => {
    const last = sessionStorage.getItem(LAST_CONVERSATION_KEY);
    if (last && !searchParams.get("conv")) loadConversation(last, { restoring: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleUpload(file: File) {
    const error = validateFile(file);
    if (error) {
      toast.error(error);
      return;
    }
    setUploading(true);
    setProgress(0);
    try {
      const doc = await api.uploadDocument(file, setProgress);
      if (doc.duplicate_of) {
        toast.warning(
          `Ten sam plik jest już wgrany jako „${doc.duplicate_of}”. Kopia zajmie miejsce w wynikach, więc jedną warto usunąć.`,
          { duration: 10_000 }, // the only place that says so
        );
      } else {
        toast.success(`Wgrano „${doc.filename}”. Trwa indeksowanie.`);
      }
      setAttachedIds((prev) => [...prev, doc.id]);
      queryClient.invalidateQueries({ queryKey: ["documents"] });
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : "Nie udało się wgrać pliku.");
    } finally {
      setUploading(false);
    }
  }

  async function submit() {
    const q = question.trim();
    if (!q || isStreaming || cannotSubmit) return;
    if (q.length > MAX_QUESTION_CHARS) {
      toast.error(`Pytanie ma ${q.length} znaków, a limit to ${MAX_QUESTION_CHARS}.`);
      return;
    }

    setQuestion("");
    loadSeq.current++;
    setLoadingConv(false);
    await send({
      question: q,
      conversation_id: conversationId,
      agent: agentMode,
      prompt_version: promptVersion,
      document_ids: attachedIds.length > 0 ? attachedIds : null,
    });
  }

  function retry(request: ChatRequest) {
    // The failed attempt may already have created the conversation.
    send({ ...request, conversation_id: conversationId });
  }

  function newChat() {
    loadSeq.current++;
    setLoadingConv(false);
    setConversationId(null);
    replaceMessages([]);
    setAttachedIds([]);
  }

  async function loadConversation(id: string, { restoring = false } = {}) {
    if (id === conversationId) {
      setHistoryOpen(false);
      return;
    }
    const seq = ++loadSeq.current;
    setLoadingConv(true);
    try {
      const conv = await api.getConversation(id);
      if (seq !== loadSeq.current) return; // the user has moved on while this was loading
      replaceMessages(
        conv.messages.map((m) => ({
          id: m.id,
          serverId: m.id,
          role: m.role,
          content: m.content,
          sources: m.sources,
          latencyMs: m.latency_ms,
          rating: m.rating,
        })),
      );
      setConversationId(conv.id);
      setAttachedIds([]);
      setHistoryOpen(false);
    } catch (e) {
      if (seq !== loadSeq.current) return;
      // A remembered conversation may be gone, or belong to whoever used this tab before.
      if (restoring) sessionStorage.removeItem(LAST_CONVERSATION_KEY);
      else toast.error(e instanceof ApiError ? e.message : "Nie udało się wczytać rozmowy.");
    } finally {
      if (seq === loadSeq.current) setLoadingConv(false);
    }
  }

  function handleDeleted(id: string) {
    // If the open conversation was deleted, reset to a fresh chat.
    if (id === conversationId) newChat();
  }

  const hasMessages = messages.length > 0;
  const lastMessage = messages.at(-1);

  // Announced instead of the answer, which would be read again on every token.
  let answerStatus = "";
  if (lastMessage?.streaming) answerStatus = lastMessage.toolActivity ?? "Generuję odpowiedź…";
  else if (lastMessage?.streaming === false && !lastMessage.failure) answerStatus = "Odpowiedź gotowa.";

  const inputPanel = (
    <div className="w-full max-w-2xl space-y-4">
      {hasMessages && (
        <button
          type="button"
          onClick={newChat}
          className="mx-auto flex items-center gap-1.5 rounded-full border border-white/10 px-3 py-1 text-xs text-muted-foreground transition-colors hover:bg-white/5 hover:text-foreground"
        >
          <Plus className="size-3" />
          Nowa rozmowa
        </button>
      )}

      <div className="rounded-3xl border border-white/10 bg-white/5 p-3 shadow-card backdrop-blur-xl transition-colors focus-within:border-white/20 sm:p-4">
        {(attached.length > 0 || uploading) && (
          <div className="mb-2 flex flex-wrap gap-2 px-1">
            {attached.map((d) => (
              <span
                key={d.id}
                className="inline-flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-muted-foreground"
              >
                {d.status === "indexed" ? (
                  <Check role="img" aria-label="Gotowy" className="size-3.5 text-emerald-400" />
                ) : d.status === "failed" ? (
                  <TriangleAlert role="img" aria-label="Błąd" className="size-3.5 text-destructive" />
                ) : (
                  <Loader2 role="img" aria-label="Indeksowanie" className="size-3.5 animate-spin" />
                )}
                <span className="max-w-[14rem] truncate text-foreground/90">{d.filename}</span>
                {d.status === "failed" && (
                  <span className="max-w-[16rem] truncate text-destructive" title={d.error_message ?? undefined}>
                    {d.error_message ?? "Nie udało się przetworzyć pliku."}
                  </span>
                )}
                <button
                  type="button"
                  aria-label={`Odepnij ${d.filename}`}
                  onClick={() => setAttachedIds((prev) => prev.filter((id) => id !== d.id))}
                  className="text-muted-foreground transition-colors hover:text-foreground"
                >
                  <X className="size-3.5" />
                </button>
              </span>
            ))}
            {uploading && (
              <span className="inline-flex items-center gap-2 rounded-lg border border-white/10 bg-white/5 px-2.5 py-1 text-xs text-muted-foreground">
                <Loader2 className="size-3.5 animate-spin" />
                Wgrywanie… {progress}%
              </span>
            )}
          </div>
        )}

        <textarea
          ref={questionRef}
          aria-label="Pytanie o dokumenty"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
          rows={2}
          placeholder={
            attachmentsFailed
              ? "Odepnij dokument, którego nie udało się przetworzyć…"
              : attachmentsPending
                ? "Podpięty dokument jeszcze się indeksuje…"
                : noIndexedDocs
                ? "Najpierw wgraj dokument (przycisk +)…"
                : "Zadaj pytanie o swoje dokumenty…"
          }
          className="max-h-48 w-full resize-none bg-transparent px-2 pt-1 text-foreground outline-none ring-0 placeholder:text-muted-foreground"
        />

        <div className="mt-2 flex items-end justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              aria-label="Wgraj plik"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
              className="flex size-9 shrink-0 items-center justify-center rounded-lg border border-white/10 text-foreground transition-colors hover:bg-white/10 disabled:opacity-50"
            >
              {uploading ? <Loader2 className="size-4 animate-spin" /> : <Plus className="size-4" />}
            </button>

            <button
              type="button"
              aria-pressed={agentMode}
              onClick={() => setAgentChoice(!agentMode)}
              title={
                agentMode
                  ? "Tryb agenta: model sam wybiera narzędzia (wyszukiwanie, porównanie, kalkulator)"
                  : "Klasyczny RAG: jedno wyszukiwanie + odpowiedź"
              }
              className={
                "flex h-9 shrink-0 items-center gap-1.5 rounded-lg border px-3 text-sm transition-colors " +
                (agentMode
                  ? "border-primary/40 bg-primary/15 text-primary"
                  : "border-white/10 text-muted-foreground hover:bg-white/5 hover:text-foreground")
              }
            >
              <Bot className="size-4" />
              Agent
            </button>

            {promptVersions && promptVersions.length > 1 && (
              <>
              <div aria-hidden className="h-5 w-px bg-white/15" />
              <div className="flex h-9 shrink-0 items-center rounded-lg border border-white/10 bg-white/[0.03] p-0.5">
                {promptVersions.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    aria-pressed={promptVersion === p.id}
                    onClick={() => setPromptVersion(p.id)}
                    className={
                      "relative rounded-md px-3 py-1 text-sm transition-all duration-200 " +
                      (promptVersion === p.id
                        ? "bg-primary/20 font-semibold text-primary shadow-sm"
                        : "text-muted-foreground hover:text-foreground")
                    }
                  >
                    {p.label}
                  </button>
                ))}
              </div>
              </>
            )}
          </div>

          <button
            type="button"
            aria-label={isStreaming ? "Zatrzymaj odpowiedź" : "Wyślij"}
            onClick={
              isStreaming
                ? () => {
                    stop();
                    questionRef.current?.focus(); // this button is about to be disabled
                  }
                : submit
            }
            disabled={!isStreaming && (!question.trim() || cannotSubmit)}
            className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-foreground text-background transition-opacity hover:opacity-90 disabled:opacity-30"
          >
            {isStreaming ? <Square className="size-3.5 fill-current" /> : <ArrowUp className="size-4" />}
          </button>
        </div>

        <input
          ref={fileInputRef}
          type="file"
          accept={ACCEPT}
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) handleUpload(file);
            e.target.value = "";
          }}
        />
      </div>

      {!hasMessages && (
        <div className="flex flex-wrap justify-center gap-2">
          {QUICK_PROMPTS.map(({ icon: Icon, label, prompt }) => (
            <button
              key={label}
              type="button"
              onClick={() => setQuestion(prompt)}
              className="inline-flex items-center gap-2 rounded-full border border-white/10 px-3.5 py-1.5 text-sm text-muted-foreground transition-colors hover:bg-white/5 hover:text-foreground"
            >
              <Icon className="size-4" />
              {label}
            </button>
          ))}
        </div>
      )}
    </div>
  );

  return (
    <div className="flex min-h-[70vh] flex-col items-center py-8">
      <div role="status" className="sr-only">
        {answerStatus}
      </div>

      <ConversationHistory
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        currentId={conversationId}
        onSelect={loadConversation}
        onDeleted={handleDeleted}
      />

      <button
        type="button"
        aria-label="Historia rozmów"
        onClick={() => setHistoryOpen(true)}
        className="fixed left-4 top-20 z-30 flex size-9 items-center justify-center rounded-lg border border-white/10 bg-card/80 text-muted-foreground backdrop-blur-sm transition-colors hover:bg-white/10 hover:text-foreground"
      >
        {loadingConv ? <Loader2 className="size-4 animate-spin" /> : <PanelLeft className="size-4" />}
      </button>

      {!hasMessages ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-16">
          <h1 className="-mt-[100px] text-center text-3xl font-semibold tracking-tight text-foreground sm:text-4xl">
            Wpisz pytanie, ja zajmę się resztą.
          </h1>
          {inputPanel}
        </div>
      ) : (
        <>
          <div className="w-full max-w-2xl flex-1 space-y-6 pb-4">
            {messages.map((msg) => (
              <div key={msg.id}>
                {msg.role === "user" ? (
                  <div className="flex justify-end">
                    <div className="max-w-[80%] rounded-2xl bg-white/10 px-4 py-3 text-foreground">
                      <p className="whitespace-pre-wrap">{msg.content}</p>
                    </div>
                  </div>
                ) : (
                  <div className="space-y-3">
                    <div className="flex items-start gap-3">
                      <div className="mt-1 flex size-7 shrink-0 items-center justify-center rounded-lg bg-primary/20">
                        <Sparkles className="size-4 text-primary" />
                      </div>
                      <div className="min-w-0 flex-1 space-y-3">
                        {msg.toolActivity && (
                          <span className="inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/5 px-3 py-1 text-xs text-muted-foreground">
                            <Wrench className="size-3.5 animate-pulse text-primary" />
                            {msg.toolActivity}
                          </span>
                        )}
                        {(msg.content || (msg.streaming && !msg.toolActivity)) && (
                          <MessageContent
                            content={msg.content}
                            sources={msg.sources}
                            streaming={msg.streaming}
                            messageId={msg.id}
                            onCiteClick={highlightCite}
                          />
                        )}
                        {msg.failure && (
                          <div
                            role="alert"
                            className="space-y-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm"
                          >
                            <p className="flex items-start gap-2">
                              <TriangleAlert className="mt-0.5 size-4 shrink-0 text-destructive" />
                              <span>
                                {msg.content ? "Odpowiedź jest niepełna." : "Nie udało się uzyskać odpowiedzi."}{" "}
                                {msg.failure.reason}
                              </span>
                            </p>
                            {msg === lastMessage && (
                              <Button onClick={() => retry(msg.failure!.request)}>
                                Wyślij pytanie ponownie
                              </Button>
                            )}
                          </div>
                        )}
                        {(msg.latencyMs != null || msg.serverId) && (
                          <div className="flex items-center gap-2">
                            {msg.latencyMs != null && (
                              <span className="text-xs text-muted-foreground">{msg.latencyMs} ms</span>
                            )}
                            {msg.serverId && (
                              <RateAnswer messageId={msg.serverId} initialRating={msg.rating ?? null} />
                            )}
                          </div>
                        )}
                        {msg.sources && msg.sources.length > 0 && (
                          <SourcesList
                            sources={msg.sources}
                            answer={msg.content}
                            highlighted={highlightedCites[msg.id] ?? null}
                          />
                        )}
                      </div>
                    </div>
                  </div>
                )}
              </div>
            ))}
            <div ref={messagesEndRef} />
          </div>
          {inputPanel}
        </>
      )}
    </div>
  );
}
