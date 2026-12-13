import { apiFetch } from "@/lib/api/client";
import { createProject } from "@/lib/api/projects";
import { DemoEntryError, withDemoSession } from "@/lib/demo-session";
import { containsChatSecret } from "@/lib/max-chat-credentials";

export { DemoEntryError };

function appName(prompt: string): string {
  const named = prompt.match(/(?:назови|с названием|под названием)\s+[«"]([^»"\n]{1,48})[»"]/iu);
  const subject = prompt.replace(/^(?:сделай|создай|собери|хочу|мне нужен|нужен)\s+/iu, "")
    .split(/[.!?\n,]/u, 1)[0].trim();
  const name = named?.[1] || Array.from(subject).slice(0, 48).join("").trim();
  return name ? name.charAt(0).toUpperCase() + name.slice(1) : "Моё приложение";
}

/** Only a deliberate submit creates a workspace. ChatPanel owns the idempotent first send. */
export async function startGuestProject(prompt: string): Promise<string> {
  if (containsChatSecret(prompt)) throw new DemoEntryError("Уберите пароли и ключи из описания.");
  return withDemoSession(() => openGuestEditor(prompt), "guest");
}

async function openGuestSession() {
  // Embedded browsers can support IndexedDB before AbortSignal.timeout.
  const controller = new AbortController();
  const deadline = setTimeout(() => controller.abort(), 20_000);
  try {
    return await apiFetch<{ id: string; is_anon: boolean }>("/api/auth/demo-guest", {
      method: "POST", cache: "no-store", signal: controller.signal,
    });
  } finally {
    clearTimeout(deadline);
  }
}

async function openGuestEditor(prompt: string): Promise<string> {
  const guest = await openGuestSession();
  if (!guest.is_anon) throw new DemoEntryError("В этой вкладке изменился аккаунт. Обновите страницу.");
  const project = await createProject({ name: appName(prompt), template: "max_miniapp" });
  if (project.owner_id !== guest.id) throw new DemoEntryError("Сессия изменилась. Обновите страницу.");
  try {
    window.sessionStorage.setItem(`omnia:max:starter:${project.id}`, prompt);
  } catch {
    throw new DemoEntryError("Проект создан. Обновите страницу, откройте «Мои приложения» и вставьте описание в чат.");
  }
  return `/max/${project.id}?starter=1`;
}
