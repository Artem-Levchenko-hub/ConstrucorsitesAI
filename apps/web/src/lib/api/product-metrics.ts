import { apiFetch } from "./client";

const BASE = "/api/admin/product-metrics";
export type Period = 1 | 7 | 30;
export type Metric = "sessions" | "views" | "clicks" | "registrations";
export type Counts = Record<Metric, number>;
export type FunnelStage = "landing_view" | "signup_open" | "signup_submit";
export type BuilderStage = "builder_open" | "create_project" | "preview_open" | "publish_request";
export interface ProductMetrics {
  days: Period;
  from_utc: string;
  until_utc: string;
  collection_started_at: string;
  totals: Counts;
  daily: ({ date: string } & Counts)[];
  pages: { route: string; views: number; sessions: number }[];
  actions: { route: string; target: string; clicks: number }[];
  funnel: { stage: FunnelStage; sessions: number }[];
  builder_funnel: { stage: BuilderStage; sessions: number }[];
  registration_sources: { source: string; registrations: number }[];
}
const read = (signal?: AbortSignal) => ({
  cache: "no-store", mode: "same-origin", redirect: "error", referrerPolicy: "no-referrer",
  timeoutMs: 12000, signal,
} as const);
// Both POST routes require an Origin. Only the origin, without any path, may be sent.
const submit = () => ({ ...read(), method: "POST", referrerPolicy: "strict-origin" } as const);
export const getMetricsSession = (signal?: AbortSignal) =>
  apiFetch<{ authenticated: boolean }>(BASE + "/session", read(signal));
export const enterMetrics = (password: string) =>
  apiFetch<void>(BASE + "/login", { ...submit(), json: { password } });
export const leaveMetrics = () =>
  apiFetch<void>(BASE + "/logout", submit());
export const getProductMetrics = (days: Period, signal?: AbortSignal) =>
  apiFetch<ProductMetrics>(BASE + "/summary?days=" + days, read(signal));
