import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { afterEach, test } from "node:test";
import { setImmediate } from "node:timers/promises";

// Just enough of React to call the hook without a DOM: state lives in `cells`, in call order.
const cells = [];
let cursor = 0;
globalThis.fakeReact = {
  useState(initial) {
    const i = cursor++;
    if (!(i in cells)) cells[i] = initial;
    const set = (next) => {
      cells[i] = typeof next === "function" ? next(cells[i]) : next;
    };
    return [cells[i], set];
  },
  useRef: (initial) => (cells[cursor++] ??= { current: initial }),
  useCallback: (fn) => fn,
  useEffect: () => {},
};

// Node does not read the "@/" alias from tsconfig.json.
registerHooks({
  resolve(specifier, context, next) {
    if (specifier === "react") {
      const source = "export const { useState, useRef, useCallback, useEffect } = fakeReact;";
      return { url: `data:text/javascript,${encodeURIComponent(source)}`, shortCircuit: true };
    }
    if (specifier.startsWith("@/")) {
      return next(new URL(`../${specifier.slice(2)}.ts`, import.meta.url).href, context);
    }
    return next(specifier, context);
  },
});

const { api, ApiError } = await import("./api.ts");
const { useChatStream: callHook } = await import("./useChatStream.ts");

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
  cells.length = 0;
});

const sse = (event, data) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const delta = (content) => sse("delta", { content });
const DONE = sse("done", { latency_ms: 42 });

/** Replaces fetch. Like the real one, an aborted request fails the read with an AbortError. */
function serve(chunks, { keepOpen = false } = {}) {
  globalThis.fetch = async (_url, { signal }) =>
    new Response(
      new ReadableStream({
        start(controller) {
          for (const chunk of chunks) {
            controller.enqueue(typeof chunk === "string" ? new TextEncoder().encode(chunk) : chunk);
          }
          if (keepOpen) signal.addEventListener("abort", () => controller.error(signal.reason));
          else controller.close();
        },
      }),
    );
}

/** Runs chatStream and records its callbacks in order. */
async function collect() {
  const events = [];
  const record = (name) => (value) => events.push([name, value]);
  const callbacks = {
    onConversationId: record("conversation"),
    onTool: record("tool"),
    onDelta: record("delta"),
    onSources: record("sources"),
    onDone: record("done"),
  };
  const error = await api
    .chatStream({ question: "?" }, callbacks, new AbortController().signal)
    .then(() => null, (e) => e);
  return { events, error };
}

function render() {
  cursor = 0;
  return callHook({ onConversationId: () => {} });
}

test("a connection closed before `done` is an error, not a finished answer", async () => {
  serve([delta("Pół")]);
  const { events, error } = await collect();
  assert.deepEqual(events, [["delta", "Pół"]]);
  assert.ok(error instanceof ApiError);
});

test("events survive any split into network chunks", async () => {
  const stream = sse("conversation", { id: "c1" }) + delta("Zażółć") + delta(" gęślą") + DONE;
  const expected = [["conversation", "c1"], ["delta", "Zażółć"], ["delta", " gęślą"], ["done", 42]];

  serve([stream]);
  assert.deepEqual(await collect(), { events: expected, error: null });

  // Every cut point, including the middle of a two-byte letter.
  const bytes = new TextEncoder().encode(stream);
  for (let cut = 1; cut < bytes.length; cut++) {
    serve([bytes.slice(0, cut), bytes.slice(cut)]);
    assert.deepEqual(await collect(), { events: expected, error: null }, `cut at byte ${cut}`);
  }
});

test("a server error event reaches the caller with its message", async () => {
  serve([delta("Pół"), sse("error", { detail: "Model nie odpowiada." })]);
  const { error } = await collect();
  assert.ok(error instanceof ApiError);
  assert.equal(error.message, "Model nie odpowiada.");
});

test("a cut-off answer keeps its text and is marked as failed", async () => {
  serve([delta("Pół")]);
  const request = { question: "?" };
  await render().send(request);

  const { messages, isStreaming } = render();
  assert.equal(isStreaming, false);
  assert.equal(messages[1].content, "Pół");
  assert.equal(messages[1].streaming, false);
  assert.equal(messages[1].failure?.request, request);
});

test("Stop is not a failure and does not end the next answer", { timeout: 5000 }, async () => {
  serve([delta("Pół")], { keepOpen: true });
  const first = render().send({ question: "1" });
  while (!render().messages[1].content) await setImmediate();

  render().stop();
  const second = render().send({ question: "2" });
  await first;

  const { messages, isStreaming } = render();
  assert.equal(messages[1].content, "Pół");
  assert.equal(messages[1].streaming, false);
  assert.equal(messages[1].failure, undefined);
  assert.equal(isStreaming, true);
  assert.equal(messages[3].streaming, true);

  render().stop();
  await second;
});
