import type { CSSProperties } from "react";
import { z } from "zod";
import { getYleumServerAppConfig } from "@/lib/omnia/catalog-server";
import { resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { ModuleTeam } from "@/lib/modular/team";
import { ModuleViews } from "@/lib/modular/views";
import theme from "@/lib/modular/theme.json";
import styles from "./module-app.module.css";

export const dynamic = "force-dynamic";

const themePrefix = "module-theme:v1:";
const hex = z.string().regex(/^#[0-9a-f]{6}$/i);
const themeFields = z.object({ accent: hex, surface: hex, radius: z.union([z.literal(4), z.literal(8), z.literal(12), z.literal(16), z.literal(20)]), font: z.enum(["system", "sans", "serif"]) }).strict();

function colorStyle(saved: string): CSSProperties {
  let colors = theme;
  if (saved.startsWith(themePrefix)) {
    try {
      const current = themeFields.safeParse(JSON.parse(saved.slice(themePrefix.length)));
      if (current.success) colors = current.data;
    } catch { /* Older settings need no migration. */ }
  }
  return {
    "--module-accent": colors.accent,
    "--module-surface": colors.surface,
    "--module-radius": `${colors.radius}px`,
    "--module-heading": colors.font === "serif" ? "Georgia, serif" : colors.font === "sans" ? "Arial, sans-serif" : "system-ui, sans-serif",
  } as CSSProperties;
}

const roleLabel = { customer: "Витрина", staff: "Кабинет сотрудника", admin: "Управление" };

type Props = { searchParams: Promise<ModuleViewProps["query"]> };

export default async function ModuleAppPage({ searchParams }: Props) {
  const actor = await resolveModuleActor();
  if (!actor) return <main className={styles.main} style={colorStyle("")}><p>Откройте приложение в MAX.</p></main>;

  const query = await searchParams;
  const { config } = await getYleumServerAppConfig();

  return <main className={styles.main} style={colorStyle(config.brand_colors)}>
    <header className={styles.title}>
      <p>{roleLabel[actor.role]}</p>
      <h1>{config.app_name}</h1>
    </header>
    <ModuleViews actor={actor} query={query} />
    <ModuleTeam actor={actor} saved={query.team === "updated"} />
  </main>;
}
