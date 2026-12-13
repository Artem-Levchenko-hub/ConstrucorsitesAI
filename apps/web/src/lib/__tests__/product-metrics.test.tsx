import { act, StrictMode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProductMetricsProvider, ProductMetricsScreen, ProductMetricsSettings } from "@/components/marketing/ProductMetrics";
import { collect, choosePreference, preferenceKey, type MetricRoute } from "@/lib/product-metrics";

type Packet = { consent: true; session_id: string; events: {id:string;route:string;action:string;target:string}[] };
describe("consented first-party product metrics", () => {
  let host: HTMLDivElement, root: Root;
  const post = vi.fn(async (_url: string, _init: RequestInit) => ({ status: 204 }));
  const packets = (): Packet[] => post.mock.calls.map(([,init]) => JSON.parse(String(init.body)) as Packet);
  const all = () => packets().flatMap(p => p.events);
  const render = async (route: MetricRoute | null, settings = false) => act(async () => {
    root.render(<StrictMode>{route && <ProductMetricsScreen route={route} />}{settings && <ProductMetricsSettings />}</StrictMode>);
  });
  const flush = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(2000); }); };
  beforeEach(() => {
    localStorage.clear(); sessionStorage.clear(); post.mockClear();
    vi.useFakeTimers({ toFake: ["setTimeout","clearTimeout"] });
    vi.stubGlobal("fetch", post);
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
    host = document.createElement("div"); document.body.append(host); root = createRoot(host);
  });
  afterEach(() => {
    act(() => root.unmount()); document.body.replaceChildren(); vi.useRealTimers(); vi.unstubAllGlobals();
    delete (navigator as {globalPrivacyControl?:boolean}).globalPrivacyControl;
    delete (navigator as {doNotTrack?:string}).doNotTrack;
    localStorage.clear(); sessionStorage.clear();
  });
  it("does not collect demo activity even with consent already in storage", async () => {
    choosePreference("allow");
    await act(async () => root.render(
      <ProductMetricsProvider enabled={false}>
        <ProductMetricsScreen route="landing" />
        <ProductMetricsSettings />
      </ProductMetricsProvider>,
    ));
    document.body.click();
    await flush();
    expect(document.querySelector("aside")).toBeNull();
    expect(host.textContent).toContain("аналитика отключена");
    expect(post).not.toHaveBeenCalled();
  });

  it("sends nothing before a choice or after refusal, including clicks on the consent panel", async () => {
    await render("landing"); expect(document.querySelector("aside")?.textContent).toContain("Не разрешать");
    expect(sessionStorage.length).toBe(0);
    await act(async () => document.querySelector("aside button")!.dispatchEvent(new MouseEvent("click",{bubbles:true})));
    await flush(); expect(localStorage.getItem(preferenceKey)).toBe("deny");
    await render("pricing"); await flush(); expect(post).not.toHaveBeenCalled(); expect(sessionStorage.length).toBe(0);
  });
  it("keeps the workspace private until consent and follows changes in the settings tab", async () => {
    await act(async () => root.render(<ProductMetricsScreen route="builder" showNotice={false} />));
    const changeInSettings = async (choice: "allow" | "deny") => {
      localStorage.setItem(preferenceKey, choice);
      await act(async () => { window.dispatchEvent(new Event("storage")); });
      await flush();
    };
    document.body.click();
    await flush();
    expect(post).not.toHaveBeenCalled();
    expect(localStorage.getItem(preferenceKey)).toBeNull();
    expect(sessionStorage.length).toBe(0);
    await changeInSettings("allow");
    expect(all().map(e => [e.route, e.action])).toEqual([["builder", "view"]]);
    await changeInSettings("deny");
    document.body.click();
    await flush();
    expect(all()).toHaveLength(1);
    expect(sessionStorage.length).toBe(0);
  });
  it("counts SPA views once, does not instrument an unmarked admin page and stops on withdrawal", async () => {
    await render("landing");
    await act(async () => (document.querySelectorAll("aside button")[1] as HTMLButtonElement).click());
    await flush(); await render("register"); await flush(); await render(null);
    document.body.click(); await flush();
    await render(null,true);
    await act(async () => host.querySelector("button")!.click());
    expect(sessionStorage.length).toBe(0); await render("projects"); await flush();
    expect(all().map(e => [e.route,e.action,e.target])).toEqual([["landing","view","page"],["register","view","page"]]);
    expect(new Set(packets().map(p => p.session_id)).size).toBe(1);
    expect(document.querySelector("aside")).toBeNull();
  });
  it.each(["globalPrivacyControl","doNotTrack"] as const)("honors %s even over prior consent", async signal => {
    choosePreference("allow"); Object.defineProperty(navigator,signal,{configurable:true,value:signal==="doNotTrack"?"1":true});
    await render("landing",true); await flush(); expect(post).not.toHaveBeenCalled();
    expect(host.textContent).toContain("настройками приватности"); expect(host.querySelector("button")).toBeNull();
    expect(choosePreference("allow")).toBe("blocked");
  });
  it("never enables tracking inside an iframe even with stored consent", () => {
    choosePreference("allow"); const top = Object.getOwnPropertyDescriptor(window,"top")!;
    try { Object.defineProperty(window,"top",{configurable:true,value:{}}); expect(collect("builder")).toBeNull(); }
    finally { Object.defineProperty(window,"top",top); }
    expect(sessionStorage.length).toBe(0); expect(post).not.toHaveBeenCalled();
  });
  it("records allowlisted actions and one submit without reading values, business labels, URL or DOM", async () => {
    choosePreference("allow"); const secret = "PRIVATE_example";
    history.replaceState(null,"","/hidden/"+secret+"?email="+secret);
    const controls = document.createElement("div"); controls.innerHTML =
      '<button data-product-action="module_booking" aria-label="'+secret+'">'+secret+'</button>'
      +'<button data-product-action="'+secret+'">unknown</button>'
      +'<form data-product-action="create_project"><input name="'+secret+'" value="'+secret+'"><button>go</button></form>'
      +'<div data-metrics-ignore><button>secret</button></div><select><option>private</option></select>';
    document.body.append(controls); controls.querySelector("form")!.onsubmit = e => e.preventDefault();
    await render("builder"); controls.querySelectorAll("button").forEach(b=>b.click());
    for (const tag of ["input","select"]) controls.querySelector(tag)!.dispatchEvent(new Event("change",{bubbles:true}));
    await flush();
    expect(all().map(e=>e.target)).toEqual(["page","module_booking","create_project","other_choice"]);
    expect(JSON.stringify(post.mock.calls)).not.toContain(secret);
    expect(post).toHaveBeenCalledWith(window.location.origin+"/api/product-metrics/events",expect.objectContaining({credentials:"omit",referrerPolicy:"no-referrer",redirect:"error",mode:"cors"}));
    expect(Object.keys(packets()[0]).sort()).toEqual(["consent","events","session_id"]);
    expect(Object.keys(all()[0]).sort()).toEqual(["action","id","route","target"]);
    history.replaceState(null,"","/");
  });
  it("limits each batch to 20 and forgets unsent events on cross-tab revocation", async () => {
    choosePreference("allow"); await render("builder");
    const b=document.createElement("button"); document.body.append(b);
    for (let i=0;i<42;i++) b.click();
    await flush(); await flush();
    expect(all()).toHaveLength(43); expect(packets().every(p=>p.events.length<=20)).toBe(true);
    b.click(); localStorage.setItem(preferenceKey,"deny");
    await act(async()=>window.dispatchEvent(new Event("storage"))); await flush(); expect(all()).toHaveLength(43); expect(sessionStorage.length).toBe(0);
  });
  it("rejects untracked routes before allocating an identifier", () => {
    choosePreference("allow"); expect(collect("admin" as MetricRoute)).toBeNull(); expect(sessionStorage.length).toBe(0);
  });
  it("drains a navigation click exactly once before the next view even when the previous POST is slow", async () => {
    let finish!: (value: {status:number}) => void;
    post.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    choosePreference("allow"); await render("projects"); await flush();
    const b = document.createElement("button"); b.dataset.productAction="open_project"; document.body.append(b); b.click();
    await render("project"); await flush(); expect(post).toHaveBeenCalledTimes(1);
    await act(async () => finish({status:204})); await flush();
    expect(all().map(e => [e.route,e.target])).toEqual([["projects","page"],["projects","open_project"],["project","page"]]);
    expect(new Set(all().map(e=>e.id)).size).toBe(3);
  });
  it("aborts an in-flight batch and drops the queue on withdrawal during a route transition", async () => {
    let finish!: (value: {status:number}) => void;
    post.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    choosePreference("allow"); await render("projects"); await flush();
    const b=document.createElement("button"); document.body.append(b); b.click();
    await render(null,true);
    await act(async () => host.querySelector("button")!.click());
    expect(post.mock.calls[0][1].signal?.aborted).toBe(true);
    await act(async () => finish({status:204})); await flush();
    expect(all().map(e=>e.target)).toEqual(["page"]);
  });
});
