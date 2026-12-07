export const moduleSteps = [
  ["app", "Приложение"],
  ["appearance", "Оформление"],
  ["modules", "Модули"],
  ["operations", "Управление"],
  ["documents", "Документы"],
  ["bot", "Бот MAX"],
  ["publish", "Публикация"],
] as const;

export type ModuleStep = typeof moduleSteps[number][0];

export function moduleLink(id: string, view: ModuleStep, section?: string) {
  const params = new URLSearchParams({ view });
  if (section) params.set("section", section);
  return `/max/modules/${encodeURIComponent(id)}?${params}`;
}

// Resolve old bookmarks only after the server has checked ownership and project type.
export function moduleDestination(id: string, path: string) {
  const url = new URL(path, "https://yleum.ru");
  const section = url.searchParams.get("section");
  switch (url.pathname.split("/").at(-1)) {
    case "settings":
      if (url.searchParams.get("tab") === "vps") return moduleLink(id, "publish");
      if (url.searchParams.get("tab") !== "app") return moduleLink(id, "bot");
      return moduleLink(id, "documents", section === "owner" || section === "policies" ? section : "details");
    case "integrations":
      if (!url.search) return moduleLink(id, "bot");
      // Preserve the allowlisted provider callback fields, never arbitrary query data.
      return moduleLink(id, "modules", "services")
        + (url.searchParams.get("integration") === "moysklad" ? "&integration=moysklad" : "")
        + (["connected", "cancelled", "error", "conflict"].includes(url.searchParams.get("oauth") ?? "")
          ? "&oauth=" + url.searchParams.get("oauth") : "");
    case "publish": return moduleLink(id, "publish");
    case "catalog": return moduleLink(id, "operations", "catalog");
    case "manage": return moduleLink(id, "operations", section === "catalog" ? "catalog" : "team");
    case "dashboard": return moduleLink(id, "operations", "today");
    case "preview": return moduleLink(id, "app");
    default: return moduleLink(id, "app");
  }
}
