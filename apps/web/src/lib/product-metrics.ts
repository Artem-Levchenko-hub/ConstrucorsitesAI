// Only these application-authored names may cross the browser boundary.
export const planMetric = { free: "plan_free", pro: "plan_pro", business: "plan_business" } as const;
export function planMetricFor(code: string) {
  return Object.hasOwn(planMetric, code) ? planMetric[code as keyof typeof planMetric] : "choose_plan";
}
export const faqMetric = {
  free: { open: "faq_open_free", close: "faq_close_free" },
  max: { open: "faq_open_max", close: "faq_close_max" },
  team: { open: "faq_open_team", close: "faq_close_team" },
  payments: { open: "faq_open_payments", close: "faq_close_payments" },
  change: { open: "faq_open_change", close: "faq_close_change" },
  custom: { open: "faq_open_custom", close: "faq_close_custom" },
} as const;
const faqCloseByOpen = new Map<string,string>(Object.values(faqMetric).map(({ open, close }) => [open, close]));
const landingControls = [
  "section_examples", "section_modules", "section_design", "section_launch",
  "section_faq", "section_prices", "skip_to_content", "landing_home",
  "open_projects", "open_changelog", "open_contacts", "open_requisites",
  "open_security", "open_terms", "open_offer", "open_privacy",
  "open_refunds", "open_quickstart", "example_beauty", "example_cafe",
  "example_retail", "tour_prev", "tour_next", "signup_hero",
  "signup_final", "builder_hero", "builder_final",
  ...Object.values(faqMetric).flatMap(({open,close}) => [open,close]),
] as const;
const planTargets = Object.values(planMetric);
const pricing = [...planTargets, "open_plan_account", "start_builder", "open_signup", "open_pricing", "open_login", "choose_plan"] as const;
const auth = ["submit_signup", "start_vk", "start_yandex", "open_signup", "open_login", "submit_login"] as const;
const project = [
  "open_preview", "open_management", "open_publish", "publish_project", "edit_design",
  "open_appearance", "open_modules", "open_documents", "open_bot", "save_settings",
  "prepare_design", "apply_design", "apply_update", "cancel_update", "choose_palette", "choose_typography",
] as const;
const publicPage = ["start_builder", "open_signup", "open_pricing", "open_login"] as const;
export const metricTargets = {
  landing: [...pricing, ...landingControls, "view_example", "open_help", "open_company"], pricing,
  help: publicPage, company: publicPage, onboarding: publicPage,
  register: auth, login: auth, oauth_complete: auth,
  projects: ["start_builder", "open_project"],
  builder: [
    "next_step", "previous_step", "select_preset", "select_module", "open_preview", "create_project",
    "stage_basics", "stage_modules", "stage_addons", "stage_appearance", "stage_preview",
    "preset_retail", "preset_beauty", "preset_cafe",
    "module_catalog", "module_cart", "module_orders", "module_booking", "module_payments",
    "module_analytics", "module_assistant", "module_forms", "module_calculator", "module_requests",
    "module_documents", "module_resources", "module_ai_tasks", "module_reminders",
    "integration_max_notifications", "integration_yookassa", "integration_moysklad", "integration_iiko",
    "choose_palette", "choose_typography",
  ],
  project, management: project, publish: project,
  billing: [...planTargets,
    "renewal_disable", "renewal_enable", "manage_subscription", "test_payment_select",
    "checkout_start", "checkout_resume", "checkout_provider", "checkout_refresh",
    "open_transactions", "choose_plan"], account: ["open_billing"],
} as const;
export type MetricRoute = keyof typeof metricTargets;
export const generalMetricTargets = ["other_button", "other_link", "other_form", "other_choice", "expand_section"] as const;
type Target = (typeof metricTargets)[MetricRoute][number] | (typeof generalMetricTargets)[number];
type Interaction = { action: "view"; target: "page" } | { action: "click"; target: Target };
type Item = { id: string; route: MetricRoute } & Interaction;
export type Preference = "allow" | "deny" | "unset" | "blocked";
export const preferenceKey = "yleum.metrics.choice.v1";
const sessionKey = "yleum.metrics.session.v1";
const uuid4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export function topLevel() {
  try { return window.self === window.top; } catch { return false; }
}
function forgetSession() {
  try { if (sessionStorage.getItem(sessionKey) !== null) sessionStorage.removeItem(sessionKey); } catch { /* Storage may be disabled. */ }
}
export function preference(): Preference {
  if (!topLevel()) return "blocked";
  const nav = navigator as Navigator & { globalPrivacyControl?: boolean; msDoNotTrack?: string };
  if (nav.globalPrivacyControl || [nav.doNotTrack, nav.msDoNotTrack, (window as Window & { doNotTrack?: string }).doNotTrack]
    .some(signal => signal === "1" || signal === "yes")) {
    forgetSession();
    return "blocked";
  }
  try {
    const stored = localStorage.getItem(preferenceKey);
    if (stored !== "allow") forgetSession();
    return stored === "allow" || stored === "deny" ? stored : "unset";
  } catch { return "blocked"; }
}
export function choosePreference(choice: "allow" | "deny"): Preference {
  if (preference() === "blocked") return "blocked";
  try {
    localStorage.setItem(preferenceKey, choice);
    if (choice === "deny") forgetSession();
    window.dispatchEvent(new Event(preferenceKey));
    return choice;
  } catch { return "blocked"; }
}
function sessionId() {
  try {
    const stored = sessionStorage.getItem(sessionKey);
    if (stored && uuid4.test(stored)) return stored;
    const id = crypto.randomUUID();
    sessionStorage.setItem(sessionKey, id);
    return id;
  } catch { return null; }
}
function allowed(route: MetricRoute, target: string | null): target is Target {
  return target !== null && ((generalMetricTargets as readonly string[]).includes(target)
    || (metricTargets[route] as readonly string[]).includes(target));
}
// Only reads fixed UI markers, tag semantics and disabled state. Input, text,
// href, aria-label, dataset objects and business record identifiers are off limits.
export function interaction(event: Event, route: MetricRoute): Target | null {
  const el = event.target;
  if (!(el instanceof Element) || el.closest("[data-metrics-ignore],[inert],[disabled],[aria-disabled=true],[contenteditable=true]")) return null;
  let node: Element | null;
  let fallback: Target;
  if (event.type === "submit") {
    if (!(el instanceof HTMLFormElement)) return null;
    node = el;
    fallback = "other_form";
  } else if (event.type === "change") {
    node = el.closest('select,input[type="checkbox"],input[type="radio"]');
    if (!node || (node.closest("form") && ["register","oauth_complete","login","billing","account"].some(r => r === route))) return null;
    fallback = "other_choice";
  } else if (event.type === "click") {
    node = el.closest('a,button,summary,[role="button"],[role="tab"],input[type="submit"]');
    if (!node || (node instanceof HTMLButtonElement && node.form && node.type === "submit")
      || (node instanceof HTMLInputElement && node.type === "submit")) return null;
    fallback = node.matches("a") ? "other_link" : node.matches("summary") ? "expand_section" : "other_button";
  } else return null;
  let declared = node.getAttribute("data-product-action");
  // A native summary's click is captured immediately before its open state toggles.
  if (route === "landing" && declared && node.matches("summary") && node.parentElement instanceof HTMLDetailsElement && node.parentElement.open) {
    declared = faqCloseByOpen.get(declared) ?? declared;
  }
  return declared === null ? fallback : allowed(route, declared) ? declared : null;
}
const endpoint = "/api/product-metrics/events";
type Delivery = ReturnType<typeof createDelivery>;
let delivery: Delivery | undefined;

// Keep one ordered transport across SPA mounts. A navigation detaches its DOM
// listener immediately; any already accepted clicks stay ahead of the next view.
function createDelivery(session_id: string) {
  let pending: Item[] = [], consumers = 0, draining = false, disposed = false;
  let sending: AbortController | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const clearTimer = () => { clearTimeout(timer); timer = undefined; };
  function dispose() {
    if (disposed) return;
    disposed = true;
    clearTimer();
    pending = [];
    sending?.abort();
    window.removeEventListener(preferenceKey, consentChanged);
    window.removeEventListener("storage", consentChanged);
    if (delivery?.id === session_id) delivery = undefined;
  }
  function consentChanged() { if (preference() !== "allow") dispose(); }
  function complete() {
    if (disposed) return;
    if (!pending.length) { draining = false; if (!consumers) dispose(); }
    else if (draining || pending.length >= 20) flush();
    else schedule();
  }
  function schedule() {
    if (!timer && !sending && !disposed && pending.length) {
      timer = setTimeout(() => { timer = undefined; flush(); }, 1800);
    }
  }
  function flush() {
    if (disposed) return;
    if (preference() !== "allow") { dispose(); return; }
    if (sending || !pending.length) return;
    clearTimer();
    const events = pending.splice(0, 20);
    const controller = new AbortController();
    sending = controller;
    // Hard-bind our origin regardless of a document base tag. Do not send cookies or a Referer.
    void fetch(new URL(endpoint, window.location.origin).href, {
      method: "POST", credentials: "omit", mode: "cors", referrerPolicy: "no-referrer",
      cache: "no-store", keepalive: true, redirect: "error", signal: controller.signal,
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ consent: true, session_id, events }),
    }).catch(() => undefined).finally(() => { sending = null; complete(); });
  }
  function drain() { draining = true; flush(); }
  function add(route: MetricRoute, event: Interaction) {
    if (disposed || preference() !== "allow" || pending.length >= 60) return;
    pending.push({ id: crypto.randomUUID(), route, ...event });
    if (pending.length >= 20) flush(); else schedule();
  }
  window.addEventListener("storage", consentChanged);
  window.addEventListener(preferenceKey, consentChanged);
  return {
    id: session_id, add, drain, dispose,
    attach() { consumers++; },
    detach() {
      consumers--;
      if (disposed) return;
      if (pending.length || sending) drain(); else if (!consumers) dispose();
    },
  };
}

export function collect(route: MetricRoute): (() => void) | null {
  if (!Object.hasOwn(metricTargets, route) || preference() !== "allow") return null;
  const session_id = sessionId();
  if (!session_id || typeof crypto.randomUUID !== "function" || typeof fetch !== "function") return null;
  if (delivery?.id !== session_id) { delivery?.dispose(); delivery = createDelivery(session_id); }
  const queue = delivery;
  queue.attach();
  const handle = (event: Event) => { const target = interaction(event, route); if (target) queue.add(route, { action: "click", target }); };
  const visible = () => { if (document.visibilityState === "hidden") queue.drain(); };
  for (const type of ["click", "submit", "change"]) document.addEventListener(type, handle, true);
  document.addEventListener("visibilitychange", visible);
  window.addEventListener("pagehide", queue.drain);
  queue.add(route, { action: "view", target: "page" });
  let active = true;
  return () => {
    if (!active) return;
    active = false;
    for (const type of ["click", "submit", "change"]) document.removeEventListener(type, handle, true);
    document.removeEventListener("visibilitychange", visible);
    window.removeEventListener("pagehide", queue.drain);
    queue.detach();
  };
}
