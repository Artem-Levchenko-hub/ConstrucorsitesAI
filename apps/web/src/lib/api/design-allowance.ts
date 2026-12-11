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
