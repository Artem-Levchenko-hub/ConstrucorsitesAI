import type { DeployStatus, MaxIntegration } from "@/lib/api/types";

export function canActivateMaxWebhook(
  integration: Pick<MaxIntegration, "connected" | "app_url"> | null | undefined,
): boolean {
  return Boolean(integration?.connected && integration.app_url);
}

export function httpsAddress(value: string | null | undefined) {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password ? value.replace(/\/+$/, "") : null;
  } catch {
    return null;
  }
}

export function publishedMaxAddress(deploy: DeployStatus | undefined, fallback?: string | null) {
  // An explicit null means there is no live release, even if a past attempt has a URL.
  if (deploy?.active_publication !== undefined) return httpsAddress(deploy.active_publication?.prod_url);
  return httpsAddress(deploy?.prod_url ?? fallback);
}

export function getMaxMiniAppUrl(integration: MaxIntegration | undefined): string | null {
  if (!integration?.connected || !integration.eligible) return null;
  if (integration.status !== "verified" && integration.status !== "active") return null;

  // The API currently returns the bot's profile URL. Older responses may only
  // have the username verified by MAX. Only link to a plain MAX bot path.
  const botName = integration.deep_link == null
    ? /^([a-zA-Z0-9_-]+)$/.exec(integration.bot_username ?? "")?.[1]
    : /^https:\/\/max\.ru\/([a-zA-Z0-9_-]+)(?:\?startapp)?$/.exec(integration.deep_link)?.[1];
  return botName ? `https://max.ru/${botName}?startapp` : null;
}
