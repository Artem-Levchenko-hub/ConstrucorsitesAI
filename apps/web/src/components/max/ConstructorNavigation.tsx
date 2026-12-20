import Link from "next/link";
import { FolderKanban, PanelsTopLeft } from "lucide-react";

export type ConstructorPage = "projects" | "modules" | "studio";

export function ConstructorNavigation({ current }: { current: ConstructorPage }) {
  return (
    <nav className="max-constructor-nav" aria-label="Конструкторы Yleum">
      <Link href="/max" aria-current={current === "projects" ? "page" : undefined}>
        <FolderKanban aria-hidden="true" />
        Мои приложения
      </Link>
      <Link href="/max/studio" prefetch={false} aria-current={current === "studio" ? "page" : undefined}>
        <PanelsTopLeft aria-hidden="true" />
        Новый конструктор
      </Link>
    </nav>
  );
}
