import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { apiFetch } from "@/lib/api/client";
import { MaxModuleRefunds } from "./MaxModuleRefunds";

vi.mock("@/lib/api/client", async original => ({
  ...await original<typeof import("@/lib/api/client")>(), apiFetch: vi.fn(),
}));

it.each([true, false])("checks settlement before offering confirmation, blocked=%s", async blocked => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const api = vi.mocked(apiFetch);
  api.mockReset();
  api.mockResolvedValueOnce({ items: [{ id: "local", number: "provider", created: "2026-01-01" }] })
    .mockResolvedValueOnce({ number: "provider", shop: "123", test: true, status: "succeeded",
      total: 13000, returned: 1000, version: "checked", refunds: [], lines: [],
      blocked: blocked ? "Проверьте возврат" : "" })
    .mockResolvedValueOnce({ id: "refund", status: "pending", amount: 12000 });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const client = new QueryClient();
  const button = (text: string) => Array.from(document.querySelectorAll("button")).find(b => b.textContent?.includes(text));
  const settle = async () => { await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)); }); };
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxModuleRefunds project="project"/></QueryClientProvider>));
    await settle();
    await act(async () => button("provider")!.click());
    await settle();
    expect(host.textContent).toContain("Тестовый платёж");
    expect(api).toHaveBeenCalledTimes(2);
    if (blocked) {
      expect(host.textContent).toContain("Проверьте возврат");
      expect(button("Проверить возврат")).toBeUndefined();
      return;
    }
    await act(async () => button("Проверить возврат")!.click());
    expect(document.querySelector('[role="dialog"] h2')?.textContent).toContain("120");
    expect(button("Подтвердить возврат")?.textContent).toContain("120");
    expect(api).toHaveBeenCalledTimes(2);
    await act(async () => button("Подтвердить возврат")!.click());
    await settle();
    expect(api).toHaveBeenCalledTimes(3);
    expect(api).toHaveBeenLastCalledWith("/api/max/module-projects/project/refunds/local", expect.objectContaining({
      method: "POST", json: { version: "checked", amount: 12000, automatic_receipt: false },
    }));
    expect(host.textContent).toContain("Возврат обрабатывается");
  } finally {
    await act(async () => root.unmount());
    client.clear();
    host.remove();
  }
});

it("links an unconnected owner directly to project integrations without an empty search", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.mocked(apiFetch).mockReset().mockResolvedValueOnce({ connected: false, items: [], more: false });
  const host = document.createElement("div");
  const root = createRoot(host);
  const client = new QueryClient();
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxModuleRefunds project="shop"/></QueryClientProvider>));
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 10)); });
    expect(host.querySelector("a")?.getAttribute("href")).toBe("/max/modules/shop?view=modules&section=services");
    expect(host.querySelector("input")).toBeNull();
  } finally {
    await act(async () => root.unmount());
    client.clear();
  }
});
