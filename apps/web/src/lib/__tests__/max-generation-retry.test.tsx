import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { toast } from "sonner";
import { ChatPanel } from "@/components/workspace/ChatPanel";
import { ApiError } from "@/lib/api/client";
import type { GenerationContinuationReference, GenerationRun, Message, PromptResponse } from "@/lib/api/types";

const mocks = vi.hoisted(() => ({
  stream: vi.fn(), submit: vi.fn(), send: vi.fn(), history: vi.fn(), profile: vi.fn(),
  pendingPrompt: null as string | null,
}));
vi.mock("@/hooks/usePromptStream", () => ({ usePromptStream: mocks.stream }));
vi.mock("@/lib/api/messages", () => ({
  listMessages: mocks.history, getLatestGeneration: vi.fn(), sendPrompt: mocks.send, cancelGeneration: vi.fn(),
}));
vi.mock("@/lib/api/mocks", () => ({ USE_MOCKS: false }));
vi.mock("@/lib/api/owner-profile", () => ({ getOwnerProfile: mocks.profile }));
vi.mock("@/lib/api/max-studio", () => ({ getMaxProjectConfig: async () => ({ config_version: 1 }) }));
vi.mock("@/components/workspace/AgentTranscript", () => ({ AgentTranscript: () => null }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("sonner", () => ({ toast: { info: vi.fn(), success: vi.fn(), warning: vi.fn(), error: vi.fn(), dismiss: vi.fn() } }));

const failure: Message = {
  id: "failed-message", project_id: "p", role: "assistant", snapshot_id: null,
  content: "Последний запрос не выполнен", model_id: "model", tokens_in: null, tokens_out: null,
  created_at: "2026-11-06T04:00:00Z", generation_status: "failed",
  generation_failure: { code: "provider_unavailable", message: "Провайдер отклонил запрос (HTTP 422). Автоматический повтор остановлен.", retryable: false },
};
const continuation: GenerationContinuationReference = {
  run_id: "failed-run", assistant_message_id: failure.id, expected_snapshot_id: "saved-draft",
};
const failedRun = (overrides: Partial<GenerationRun> = {}): GenerationRun => ({
  id: continuation.run_id, project_id: "p", assistant_message_id: failure.id,
  status: "failed", response_mode: "build", created_at: failure.created_at,
  started_at: failure.created_at, finished_at: "2026-11-06T04:02:00Z", continuation,
  ...overrides,
});
let client: QueryClient, root: Root, container: HTMLDivElement;
const button = (text: string) => [...container.querySelectorAll("button")].find(b => b.textContent?.trim() === text);

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks(); sessionStorage.clear(); window.history.replaceState(null, "", "/max/p");
  mocks.pendingPrompt = null;
  mocks.stream.mockImplementation(() => ({
    submit: mocks.submit, cancel: vi.fn(), cancelPending: vi.fn(), pendingPrompt: mocks.pendingPrompt,
  }));
  mocks.send.mockReset();
  mocks.submit.mockResolvedValue(true);
  mocks.history.mockResolvedValue([failure]);
  mocks.profile.mockResolvedValue({ id: "owner", email: "qa@example.invalid", user_chat_messages_limit: 1, user_chat_messages_remaining: 1 });
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("Unexpected network call in inert test")));
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  container = document.createElement("div"); document.body.append(container); root = createRoot(container);
});
afterEach(async () => {
  await act(async () => root.unmount()); client.clear(); container.remove();
  vi.unstubAllGlobals(); sessionStorage.clear(); window.history.replaceState(null, "", "/");
});

async function render() {
  await act(async () => root.render(<QueryClientProvider client={client}><ChatPanel projectId="p" projectSlug="p" /></QueryClientProvider>));
  await act(async () => {
    await vi.waitFor(() => {
      expect(client.getQueryState(["owner-profile"])?.status).toBe("success");
      expect(container.textContent).toContain("Последний запрос не выполнен");
    });
  });
}

async function draft(text: string) {
  const input = container.querySelector("textarea")!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(input, text);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
  return input;
}

it("a provider rejection requires an explicit click and uses the unchanged normal submit pipeline once", async () => {
  let finish!: (accepted: boolean) => void;
  mocks.submit.mockImplementation(() => new Promise<boolean>(resolve => { finish = resolve; }));
  await render();
  const input = await draft("Мой несохранённый черновик");
  const retry = button("Повторить запрос")!;
  expect(retry).toBeDefined();
  expect(mocks.submit).not.toHaveBeenCalled();
  expect(fetch).not.toHaveBeenCalled();
  await act(async () => { retry.click(); retry.click(); });
  expect(mocks.submit).toHaveBeenCalledTimes(1);
  expect(mocks.submit).toHaveBeenCalledWith("Попробуй ещё раз", "topmix-v1", [], { generationEngine: "sol" });
  expect(retry.disabled).toBe(true);
  await act(async () => finish(false));
  expect(container.textContent).toContain("Запрос пока не принят");
  expect(retry.disabled).toBe(false);
  expect(input.value).toBe("Мой несохранённый черновик");
  expect(fetch).not.toHaveBeenCalled();
});

it.each(["gpt-6.2-sol", "claude-sonnet", "legacy-model"])(
  "continues the exact server draft without inferring an engine from %s", async model => {
    mocks.history.mockResolvedValue([{ ...failure, model_id: model }]);
    client.setQueryData(["generation", "p"], failedRun());
    let finish!: (accepted: boolean) => void;
    mocks.submit.mockImplementation(() => new Promise<boolean>(resolve => { finish = resolve; }));
    await render();
    const input = await draft("Мой новый черновик пока не отправляй");
    expect(container.textContent).toContain("Продолжим с сохранённого черновика");
    expect(button("Повторить запрос")).toBeUndefined();
    const proceed = button("Продолжить сборку")!;
    await act(async () => { proceed.click(); proceed.click(); });
    expect(mocks.submit).toHaveBeenCalledTimes(1);
    expect(mocks.submit).toHaveBeenCalledWith("Продолжи сборку", "topmix-v1", [], {
      continuation, idempotencyKey: "continue:failed-run:failed-message:saved-draft",
    });
    await act(async () => finish(false));
    await act(async () => proceed.click());
    expect(mocks.submit.mock.calls[1]).toEqual(mocks.submit.mock.calls[0]);
    expect(input.value).toBe("Мой новый черновик пока не отправляй");
    await act(async () => finish(false));
    expect(fetch).not.toHaveBeenCalled();
  },
);

it.each([
  { status: 409, code: "source_changed", reason: "continuation_cleanup_pending", notice: "Среда пока не готова" },
  { status: 503, code: "unavailable", reason: "continuation_storage_unavailable", notice: "Сохранённый черновик пока недоступен" },
] as const)("lets the owner retry the same continuation after $reason", async ({ status, code, reason, notice }) => {
  const { usePromptStream } = await vi.importActual<typeof import("@/hooks/usePromptStream")>("@/hooks/usePromptStream");
  mocks.stream.mockImplementation(usePromptStream);
  vi.stubGlobal("WebSocket", class {
    static OPEN = 1;
    static CONNECTING = 0;
    readyState = 1;
    close() { this.readyState = 3; }
  });
  client.setQueryData(["generation", "p"], failedRun());
  let finishHistory!: (messages: Message[]) => void;
  const olderHistory = new Promise<Message[]>(resolve => { finishHistory = resolve; });
  mocks.history.mockResolvedValueOnce([failure]).mockReturnValueOnce(olderHistory);
  let acceptRetry!: (response: PromptResponse) => void;
  const retryResponse = new Promise<PromptResponse>(resolve => { acceptRetry = resolve; });
  mocks.send.mockRejectedValueOnce(new ApiError(status, { code, message: "Raw response", details: { reason } }))
    .mockReturnValueOnce(retryResponse);
  await render();
  const input = await draft("Мой следующий запрос");

  await act(async () => button("Продолжить сборку")!.click());
  await act(async () => {
    await vi.waitFor(() => {
      expect(button("Продолжить сборку")?.disabled).toBe(false);
      expect(toast.info).toHaveBeenCalledWith("Запрос не запущен", expect.objectContaining({ description: expect.stringContaining(notice) }));
      expect(mocks.history).toHaveBeenCalledTimes(2);
    });
  });
  expect(client.getQueryData<Message[]>(["messages", "p"])).toEqual([failure]);
  expect(input.value).toBe("Мой следующий запрос");
  expect(mocks.send).toHaveBeenCalledOnce();

  await act(async () => button("Продолжить сборку")!.click());
  expect(mocks.send).toHaveBeenCalledTimes(2);
  expect(mocks.send).toHaveBeenLastCalledWith("p", "Продолжи сборку", "topmix-v1", [], {
    continuation, idempotencyKey: "continue:failed-run:failed-message:saved-draft",
  });
  expect(mocks.send.mock.calls[1]).toEqual(mocks.send.mock.calls[0]);
  const stopButton = () => container.querySelector('button[aria-label="Прервать генерацию"]');
  // The cache updates synchronously, but React receives the batched notification later.
  // Keep the retry and the stale history unresolved until the pending state is visible.
  await vi.waitFor(() => expect(stopButton()).not.toBeNull());
  await act(async () => {
    finishHistory([failure]);
    await vi.waitFor(() => expect(client.getQueryState(["messages", "p"])?.fetchStatus).toBe("idle"));
  });
  expect(stopButton()).not.toBeNull();
  expect(mocks.send).toHaveBeenCalledTimes(2);

  await act(async () => acceptRetry({
    run_id: "accepted-run", message_id: "accepted-message", snapshot_id: null, run_status: "pending", mode: "build",
  }));
});

it("shows the reason and concrete unfinished work above the addressed continuation on reload", async () => {
  const remaining = ["Подключить отправку заявки в магазин.", "Проверить выгрузку PDF."];
  mocks.history.mockResolvedValue([{ ...failure, generation_failure: {
    code: "product_work_remaining", message: "Часть функций ещё требует доработки.",
    retryable: false, draft_saved: true, remaining_work: remaining,
  } }]);
  client.setQueryData(["generation", "p"], failedRun());
  await render();
  const list = container.querySelector('[aria-label="Что осталось сделать"]')!;
  expect(Array.from(list.querySelectorAll("li"), li => li.textContent)).toEqual(remaining);
  const next = button("Продолжить сборку")!;
  expect(list.compareDocumentPosition(next) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(container.textContent).toContain("Часть функций ещё требует доработки.");
  expect(mocks.submit).not.toHaveBeenCalled();
});

it("keeps addressed continuation on the real failed build after a full window of questions", async () => {
  const questions = Array.from({ length: 25 }, (_, index): Message[] => [
    { ...failure, id: `q-${index}`, role: "user", content: "Как проверить меню?", chat_question: true,
      generation_status: null, generation_failure: null, tokens_out: 0 },
    { ...failure, id: `a-${index}`, content: "Откройте меню в предпросмотре.", chat_question: true,
      generation_status: null, generation_failure: null, tokens_out: 0 },
  ]).flat();
  mocks.history.mockResolvedValue([failure, ...questions]);
  client.setQueryData(["generation", "p"], failedRun());
  await render();
  const proceed = button("Продолжить сборку");
  expect(proceed).toBeDefined();
  await act(async () => proceed!.click());
  expect(mocks.submit).toHaveBeenCalledExactlyOnceWith("Продолжи сборку", "topmix-v1", [], {
    continuation, idempotencyKey: "continue:failed-run:failed-message:saved-draft",
  });
});

it("allows clarification of an oversized request without spending or discarding the draft", async () => {
  mocks.history.mockResolvedValue([{ ...failure, generation_failure: {
    code: "request_too_large", message: "Запрос к модели превысил допустимый размер.", retryable: false,
  } }]);
  client.setQueryData(["generation", "p"], failedRun());
  await render();
  const input = await draft("Моё уточнение");
  await act(async () => button("Уточнить задачу в чате")!.click());
  expect(document.activeElement).toBe(input);
  expect(input.value).toBe("Моё уточнение");
  expect(mocks.submit).not.toHaveBeenCalled();
});

it("keeps the same addressed identity after remount and preserves a null source snapshot", async () => {
  client.setQueryData(["generation", "p"], failedRun({ continuation: { ...continuation, expected_snapshot_id: null } }));
  mocks.submit.mockResolvedValue(false);
  await render();
  await act(async () => button("Продолжить сборку")!.click());
  const first = mocks.submit.mock.calls[0];
  await act(async () => root.unmount());
  root = createRoot(container);
  client.setQueryData(["generation", "p"], failedRun({ continuation: { ...continuation, expected_snapshot_id: null } }));
  await render();
  await act(async () => button("Продолжить сборку")!.click());
  expect(mocks.submit.mock.calls[1]).toEqual(first);
  expect(first[3]).toEqual({ continuation: { ...continuation, expected_snapshot_id: null },
    idempotencyKey: "continue:failed-run:failed-message:none" });
});

it.each([
  { project_id: "foreign" }, { assistant_message_id: "different-message" },
  { continuation: { ...continuation, run_id: "older-run" } },
  { continuation: { ...continuation, assistant_message_id: "older-message" } },
  { continuation: null }, { continuation: undefined },
])("does not advertise an unbound or missing server draft %j", async override => {
  client.setQueryData(["generation", "p"], failedRun(override));
  await render();
  expect(button("Продолжить сборку")).toBeUndefined();
  expect(button("Повторить запрос")).toBeDefined();
  expect(mocks.submit).not.toHaveBeenCalled();
});

it("refuses a stale clicked descriptor without sending or changing the composed draft", async () => {
  client.setQueryData(["generation", "p"], failedRun());
  await render();
  const input = await draft("Не теряй мой текст");
  const proceed = button("Продолжить сборку")!;
  await act(async () => {
    client.setQueryData(["generation", "p"], failedRun({ continuation: { ...continuation, expected_snapshot_id: "new-head" } }));
    proceed.click();
  });
  expect(mocks.submit).not.toHaveBeenCalled();
  expect(input.value).toBe("Не теряй мой текст");
});

it("does not derive continuation authority from an optimistic assistant row", async () => {
  const optimistic = { ...failure, id: "__opt_asst_pending" };
  mocks.history.mockResolvedValue([optimistic]);
  client.setQueryData(["generation", "p"], failedRun({ assistant_message_id: optimistic.id,
    continuation: { ...continuation, assistant_message_id: optimistic.id } }));
  await render();
  expect(button("Продолжить сборку")).toBeUndefined();
  expect(mocks.submit).not.toHaveBeenCalled();
});

it("a recovery-required failure returns focus without sending or changing the draft", async () => {
  mocks.history.mockResolvedValue([{ ...failure,
    generation_failure: { code: "runtime_unavailable", message: "Требуется восстановление среды на стороне сервиса.", retryable: false },
  }]);
  await render();
  const input = await draft("Сохрани мой текст");
  const back = button("Вернуться к запросу")!;
  expect(button("Продолжить сборку")).toBeUndefined();
  await act(async () => { back.focus(); back.click(); });
  expect(document.activeElement).toBe(input);
  expect(input.value).toBe("Сохрани мой текст");
  expect(mocks.submit).not.toHaveBeenCalled();
  expect(fetch).not.toHaveBeenCalled();
});

it.each(["quota", "queued", "active"])("does not expose a new retry while %s blocks it", async mode => {
  if (mode === "quota") mocks.profile.mockResolvedValue({ id: "owner", user_chat_messages_limit: 1, user_chat_messages_remaining: 0 });
  if (mode === "queued") mocks.pendingPrompt = "Уже поставленный запрос";
  if (mode === "active") client.setQueryData<GenerationRun>(["generation", "p"], {
    id: "new-run", project_id: "p", assistant_message_id: "not-in-history-yet",
    status: "running", response_mode: "edit", created_at: "2026-11-06T04:01:00Z",
    started_at: "2026-11-06T04:01:00Z", finished_at: null,
  });
  await render();
  expect(button("Продолжить сборку")).toBeUndefined();
  expect(mocks.submit).not.toHaveBeenCalled();
  expect(fetch).not.toHaveBeenCalled();
});

it("an older failure never retries a different last message", async () => {
  mocks.history.mockResolvedValue([failure, { ...failure, id: "completed-message", content: "Новая версия готова", generation_status: "completed", generation_failure: null }]);
  await render();
  expect(button("Продолжить сборку")).toBeUndefined();
  expect(button("Вернуться к запросу")).toBeUndefined();
  expect(mocks.submit).not.toHaveBeenCalled();
});
