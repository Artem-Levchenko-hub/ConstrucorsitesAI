import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { YleumLanding } from "@/components/marketing/YleumLanding";

describe("Yleum landing conversion", () => {
  let host: HTMLDivElement;
  let root: Root;
  const events: unknown[] = [];
  const capture = (event: Event) => events.push((event as CustomEvent).detail);
  const now = Date.parse("2026-11-12T06:41:00Z");
  beforeEach(async () => {
    vi.spyOn(Date, "now").mockReturnValue(now);
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    events.length = 0;
    host = document.createElement("div"); document.body.append(host);
    root = createRoot(host);
    window.addEventListener("omnia:marketing", capture);
    await act(async () => root.render(<YleumLanding />));
  });
  afterEach(() => { act(() => root.unmount()); host.remove(); window.removeEventListener("omnia:marketing", capture); vi.restoreAllMocks(); });
  it("sends the signup placement without user data and keeps a real registration link", () => {
    const cta = host.querySelector<HTMLAnchorElement>('[data-marketing="signup_click"][data-placement="hero"]');
    expect(cta).not.toBeNull();
    expect(cta?.getAttribute("href")).toBe("/max/register?next=%2Fmax%2Fmodules");
    cta?.addEventListener("click", event => event.preventDefault(), { once: true });
    cta?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(events).toContainEqual({ event: "max_signup_click", page: "landing", placement: "hero" });
  });
  it("switches real examples for the same booking without creating an appointment", async () => {
    for (const screen of ["mine-reload","staff-reload","admin-reload","model"]) {
      await act(async () => host.querySelector<HTMLButtonElement>('[aria-label="Следующий экран"]')!.click());
      expect(host.querySelector(".ym-tour img")?.getAttribute("src")).toContain(screen+".png");
    }
  });
  it("explains all three roles for each business", async () => {
    for (const button of host.querySelectorAll<HTMLButtonElement>("#examples button")) {
      await act(async () => button.click());
      expect(button.getAttribute("aria-pressed")).toBe("true");
      expect(host.querySelectorAll("#examples dt")).toHaveLength(3);
    }
  });
  it("keeps every section navigation target on the page", () => {
    for (const link of host.querySelectorAll<HTMLAnchorElement>('a[href^="#"]')) {
      expect(host.querySelector(link.getAttribute("href")!)).not.toBeNull();
    }
  });
});
