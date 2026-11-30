import { resolve } from "node:path";
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { createMaxTemplateLoader } from "./helpers/max-template-loader";

type Session = { id: string } | null;
type Input = { title: string };
type ActionContext = {
  userId: string;
  operationKey: string;
  withDatabase: <T>(work: (tx: object) => Promise<T>) => Promise<T>;
};
type Submit = {
  pending: boolean;
  error: { code: string; fields: Record<string, string[]> } | null;
  submit: (path: string, input: Input) => Promise<unknown>;
  retry: () => Promise<unknown>;
};

const key = "3544aade-bdb4-4271-b86a-62a096cc4a89";
const starter = resolve(process.cwd(), "../orchestrator/templates/max-portable-starter/src/lib/omnia");
const schema = {
  safeParse(input: unknown) {
    const title = (input as Partial<Input> | null)?.title;
    return typeof title === "string" && title.trim()
      ? { success: true, data: { title: title.trim() } }
      : { success: false, error: { flatten: () => ({ fieldErrors: { title: ["Введите название"] } }) } };
  },
};

function harness(session: Session = { id: "verified" }) {
  const tx = {};
  const withMaxUser = vi.fn((_id: string, run: (connection: object) => Promise<unknown>) => run(tx));
  const fetch = vi.fn<typeof globalThis.fetch>();
  const browser = Object.create(window) as Window;
  Object.defineProperty(browser, "fetch", { value: fetch });
  const loader = createMaxTemplateLoader({
    "@/lib/max/session": { getMaxUser: async () => session },
    "@/lib/db/index": { withMaxUser },
  }, browser);
  const identity = loader.load("lib/omnia/identity-scope") as unknown as {
    createIdentityController: () => {
      begin: () => number;
      commit: (id: number, principal: { actor: string; mode: "max" }) => boolean;
    };
  };
  const controller = identity.createIdentityController();
  const signIn = (actor: string) => controller.commit(controller.begin(), { actor, mode: "max" });
  signIn("verified");
  return { loader, withMaxUser, tx, fetch, signIn };
}

const writeRequest = (data: unknown, expected = "verified") => new Request("https://max.example/api/notes", {
  method: "POST",
  headers: { "Content-Type": "application/json", "X-Max-Expected-Actor": expected },
  body: JSON.stringify({ operationKey: key, data }),
});

it("validates input and opens a transaction only for the verified MAX actor", async () => {
  const { loader, withMaxUser, tx } = harness();
  const { maxJsonWrite } = loader.load(resolve(starter, "app-api")) as unknown as {
    maxJsonWrite: (input: typeof schema, write: (data: Input, context: ActionContext) => Promise<unknown>) =>
      (request: Request) => Promise<Response>;
  };
  const write = vi.fn((data: Input, ctx: ActionContext) => ctx.withDatabase(async connection => ({
    ...data, key: ctx.operationKey, sameConnection: connection === tx,
  })));
  const route = maxJsonWrite(schema, write);
  expect((await route(writeRequest({ title: "Недоступно" }, "other"))).status).toBe(409);
  const rejected = await route(writeRequest({ title: "" }));
  expect(rejected.status).toBe(422);
  expect(await rejected.json()).toMatchObject({ error: { fields: { title: ["Введите название"] } } });
  expect(write).not.toHaveBeenCalled();
  expect(withMaxUser).not.toHaveBeenCalled();

  const response = await route(writeRequest({ title: "  Заметка  " }));
  expect(response.headers.get("Cache-Control")).toBe("no-store");
  expect(await response.json()).toEqual({ data: { title: "Заметка", key, sameConnection: true } });
  expect(withMaxUser).toHaveBeenCalledExactlyOnceWith("verified", expect.any(Function));

  const noResult = maxJsonWrite(schema, async () => {});
  expect(await (await noResult(writeRequest({ title: "Заметка" }))).json()).toEqual({ data: null });
});

it("rejects external paths and data from a previous identity", async () => {
  const { loader, fetch, signIn } = harness();
  const { requestMaxJson } = loader.load(resolve(starter, "app-client")) as unknown as {
    requestMaxJson: (path: string) => Promise<unknown>;
  };
  await expect(requestMaxJson("//elsewhere.example/api/notes")).rejects.toMatchObject({ code: "invalid_request" });
  expect(fetch).not.toHaveBeenCalled();
  let reply!: (value: Response) => void;
  fetch.mockImplementationOnce(() => new Promise(resolve => { reply = resolve; }));
  const pending = requestMaxJson("/api/notes");
  expect(fetch).toHaveBeenCalledExactlyOnceWith("/api/notes", expect.objectContaining({
    headers: expect.objectContaining({ "X-Max-Expected-Actor": "verified" }),
    redirect: "error",
  }));
  signIn("new-visitor");
  reply(Response.json({ data: ["previous visitor"] }));
  await expect(pending).rejects.toMatchObject({ code: "actor_changed" });
});

let root: Root | undefined;
afterEach(async () => {
  await act(async () => root?.unmount());
  root = undefined;
});

it("suppresses concurrent submits and preserves an operation key through an explicit retry", async () => {
  const { loader, fetch } = harness();
  const { useMaxSubmit } = loader.load(resolve(starter, "use-max-submit")) as unknown as { useMaxSubmit: () => Submit };
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  let state!: Submit;
  function Form() { state = useMaxSubmit(); return null; }
  root = createRoot(document.createElement("div"));
  await act(async () => root?.render(createElement(Form)));

  let rejectNetwork!: (error: Error) => void;
  fetch.mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectNetwork = reject; }));
  const input = { title: "Заметка" };
  let attempt!: Promise<unknown>;
  await act(async () => {
    attempt = state.submit("/api/notes", input);
    await state.submit("/api/notes", input);
  });
  expect(state.pending).toBe(true);
  expect(fetch).toHaveBeenCalledTimes(1);
  await act(async () => { rejectNetwork(new Error("Reply lost")); await attempt; });
  expect(state.error?.code).toBe("unavailable");

  const sent = (index: number) => JSON.parse(String(fetch.mock.calls[index]?.[1]?.body)) as { operationKey: string; data: Input };
  fetch.mockResolvedValueOnce(Response.json({ data: { id: "saved" } }));
  await act(async () => expect(await state.retry()).toEqual({ id: "saved" }));
  expect(sent(1)).toEqual(sent(0));
  expect(state.error).toBeNull();

  fetch.mockResolvedValueOnce(Response.json({ data: { id: "new" } }));
  await act(async () => { await state.submit("/api/notes", input); });
  expect(sent(2).operationKey).not.toBe(sent(1).operationKey);

  fetch.mockRejectedValueOnce(new Error("Reply lost"));
  await act(async () => { await state.submit("/api/notes", input); });
  fetch.mockResolvedValueOnce(Response.json({ data: { id: "new after loss" } }));
  await act(async () => { await state.submit("/api/notes", input); });
  expect(sent(4).operationKey).not.toBe(sent(3).operationKey);
});

it("cannot submit a previous visitor's form after the provider remounts its children", async () => {
  const { loader, fetch, signIn } = harness();
  const { useMaxSubmit } = loader.load(resolve(starter, "use-max-submit")) as unknown as { useMaxSubmit: () => Submit };
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  let state!: Submit;
  function Form() { state = useMaxSubmit(); return null; }

  root = createRoot(document.createElement("div"));
  await act(async () => root?.render(createElement(Form, { key: "verified" })));
  const oldSubmit = state.submit;
  signIn("new-visitor");
  await act(async () => root?.render(createElement(Form, { key: "new-visitor" })));
  fetch.mockImplementation(async () => Response.json({ data: { id: "saved" } }));

  await act(async () => { await oldSubmit("/api/notes", { title: "Предыдущий посетитель" }); });
  expect(fetch).not.toHaveBeenCalled();
  await act(async () => { await state.submit("/api/notes", { title: "Текущий посетитель" }); });
  expect(fetch).toHaveBeenCalledExactlyOnceWith("/api/notes", expect.objectContaining({
    headers: expect.objectContaining({ "X-Max-Expected-Actor": "new-visitor" }),
  }));
});
