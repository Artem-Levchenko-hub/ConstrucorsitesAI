import { apiFetch } from "./client";

export type DesignAllowance = {
  plan_code: string;
  limit: number;
  used: number;
  reserved: number;
  remaining: number;
  unlimited?: boolean;
  period: "lifetime" | "subscription";
  resets_at: string | null;
};

export const designAllowanceQuery = {
  queryKey: ["billing-design-allowance"] as const,
  queryFn: ({ signal }: { signal: AbortSignal }) =>
    apiFetch<DesignAllowance>("/api/billing/design-allowance", { cache: "no-store", signal }),
  staleTime: 0,
  gcTime: 0,
  retry: false,
};

// Cross-tab messages are only invalidations. Each tab reads its own authenticated meter.
export const DESIGN_ALLOWANCE_CHANGED = "yleum:design-allowance:changed";
let channel: BroadcastChannel | undefined;
let subscribers = 0;

export function watchDesignAllowance(refresh: () => void) {
  function receive(event: MessageEvent) {
    if (event.data === DESIGN_ALLOWANCE_CHANGED) refresh();
  }
  function stored(event: StorageEvent) {
    if (event.key === DESIGN_ALLOWANCE_CHANGED && event.newValue !== null) refresh();
  }
  if (typeof BroadcastChannel !== "undefined" && !channel) {
    try { channel = new BroadcastChannel(DESIGN_ALLOWANCE_CHANGED); }
    catch { /* Storage events remain available in some restricted browsers. */ }
  }
  subscribers++;
  channel?.addEventListener("message", receive);
  window.addEventListener("storage", stored);
  return () => {
    window.removeEventListener("storage", stored);
    channel?.removeEventListener("message", receive);
    if (--subscribers === 0) {
      channel?.close();
      channel = undefined;
    }
  };
}

export function notifyDesignAllowance() {
  try {
    if (channel) {
      channel.postMessage(DESIGN_ALLOWANCE_CHANGED);
      return;
    }
  } catch { /* The owning tab may have closed during the request. */ }
  try {
    localStorage.setItem(DESIGN_ALLOWANCE_CHANGED, String(Date.now()));
    localStorage.removeItem(DESIGN_ALLOWANCE_CHANGED);
  } catch { /* A blocked browser bus must not turn a completed edit into a retry. */ }
}
