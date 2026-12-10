import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { YleumLanding } from "@/components/marketing/YleumLanding";
import { interaction, metricTargets } from "@/lib/product-metrics";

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
  it("offers a real registration link without emitting an event before consent", () => {
    const cta = host.querySelector<HTMLAnchorElement>('[data-marketing="signup_click"][data-placement="hero"]');
    expect(cta).not.toBeNull();
    expect(cta?.getAttribute("href")).toBe("/max/register?next=%2Fmax%2Fmodules");
    cta?.addEventListener("click", event => event.preventDefault(), { once: true });
    cta?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    expect(cta?.dataset.productAction).toBe("signup_hero");
    expect(events).toEqual([]);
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
  it("distinguishes every real section destination and the controls for examples without scanning their copy", () => {
    const destinations = Array.from(host.querySelectorAll<HTMLAnchorElement>('header nav a[href^="#"]'));
    expect(destinations.map(a => a.dataset.productAction)).toEqual([
      "section_examples","section_modules","section_design","section_launch","section_prices","section_faq",
    ]);
    expect([...host.querySelectorAll("#examples button")].map(b=>b.getAttribute("data-product-action")))
      .toEqual(["example_beauty","example_cafe","example_retail"]);
    for (const control of host.querySelectorAll(".ym-tour button, #examples button, header nav a, #faq summary")) {
      expect(metricTargets.landing).toContain(control.getAttribute("data-product-action"));
    }
  });
  it("records the opening and closing of each native FAQ once using only its fixed topic", () => {
    const received: (string|null)[] = [];
    const capture = (e: Event) => received.push(interaction(e,"landing"));
    host.addEventListener("click",capture,true);
    for (const el of host.querySelectorAll<HTMLElement>("#faq summary")) {
      el.click(); el.click();
    }
    host.removeEventListener("click",capture,true);
    expect(received).toEqual(["free","max","team","payments","change","custom"]
      .flatMap(key=>["faq_open_"+key,"faq_close_"+key]));
  });
});
