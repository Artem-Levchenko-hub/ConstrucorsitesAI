import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { getMaxProjectConfig, saveMaxProjectConfig, saveMaxProjectContent } from "../api/max-studio";
import type { MaxProjectConfigPayload } from "../api/types";

const fetchMock = vi.fn<typeof fetch>();
const busy = () => Response.json({ error: { code: "generation_draining", message: "Deploy" } }, { status: 503 });

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", fetchMock.mockReset());
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("retains the submitted version and payload until the API is ready", async () => {
  fetchMock.mockResolvedValueOnce(busy()).mockResolvedValueOnce(new Response("", { status: 502 }))
    .mockResolvedValueOnce(Response.json({ config_version: 6 }));
  const config = { app_name: "Initial" } as MaxProjectConfigPayload;
  const result = saveMaxProjectConfig("owned", config, 5);
  config.app_name = "Unsaved";
  await vi.runAllTimersAsync();
  await expect(result).resolves.toEqual({ config_version: 6 });
  expect(fetchMock).toHaveBeenCalledTimes(3);
  for (const [url, options] of fetchMock.mock.calls) {
    expect(url).toBe("/api/projects/owned/max/config");
    expect(options?.headers).toMatchObject({ "X-Max-Config-Version": "5" });
    expect(options?.body).toBe('{"app_name":"Initial"}');
  }
});

it("survives a restart during the catalog preflight and stops on a concurrent change", async () => {
  fetchMock.mockResolvedValueOnce(new Response("", { status: 503 }))
    .mockResolvedValueOnce(Response.json({ config_version: 2 }))
    .mockResolvedValueOnce(busy()).mockResolvedValueOnce(new Response("", { status: 409 }));
  const read = getMaxProjectConfig("owned");
  await vi.runAllTimersAsync();
  expect((await read).config_version).toBe(2);
  const check = expect(saveMaxProjectContent("owned", 2, [])).rejects.toMatchObject({ status: 409 });
  await vi.runAllTimersAsync();
  await check;
  expect(fetchMock).toHaveBeenCalledTimes(4);
  expect(fetchMock.mock.calls[3][1]?.body).toBe('{"expected_config_version":2,"content":[]}');
});

it("does not replay an unversioned save or an acknowledged save with a delivery issue", async () => {
  fetchMock.mockResolvedValueOnce(busy()).mockResolvedValueOnce(Response.json({
    error: { code: "orchestrator_unavailable", message: "Saved" },
  }, { status: 503 }));
  const config = {} as MaxProjectConfigPayload;
  await expect(saveMaxProjectConfig("owned", config)).rejects.toMatchObject({ status: 503 });
  await expect(saveMaxProjectConfig("owned", config, 1)).rejects.toMatchObject({ code: "orchestrator_unavailable" });
  expect(fetchMock).toHaveBeenCalledTimes(2);
});

it("bounds the wait for an unavailable API", async () => {
  fetchMock.mockImplementation(async () => new Response("", { status: 502 }));
  const check = expect(saveMaxProjectContent("owned", 0, [])).rejects.toMatchObject({ status: 502 });
  await vi.advanceTimersByTimeAsync(91_000);
  await check;
  expect(vi.getTimerCount()).toBe(0);
});
