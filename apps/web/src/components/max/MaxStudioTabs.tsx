import Link from "next/link";
import { Blocks, FolderKanban, PanelsTopLeft } from "lucide-react";
import styles from "./max-templates.module.css";

export function MaxStudioTabs({ active }: { active: "projects" | "templates" | "modules" }) {
  return <nav aria-label="Режимы студии" className={styles.tabs}>
    <Link href="/max" aria-current={active === "projects" ? "page" : undefined}>
      <FolderKanban aria-hidden="true" /> Мои приложения
    </Link>
    <Link href="/max/templates" aria-current={active === "templates" ? "page" : undefined}>
      <PanelsTopLeft aria-hidden="true" /> Шаблонные генерации
    </Link>
    <Link href="/max/modules" aria-current={active === "modules" ? "page" : undefined}>
      <Blocks aria-hidden="true" /> Сборка из модулей
    </Link>
  </nav>;
}
