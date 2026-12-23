import Link from "next/link";
import { FolderKanban } from "lucide-react";

export type ConstructorPage = "projects" | "modules" | "studio";

export function ConstructorNavigation({ current }: { current: ConstructorPage }) {
  return (
    <nav className="max-constructor-nav" aria-label="Приложения">
      <Link
        href="/max"
        prefetch={false}
        aria-current={current === "studio" ? "page" : undefined}
        onNavigate={event => {
          // The embedded editor can be open while the host URL is already /max.
          event.preventDefault();
          window.location.assign("/max");
        }}
      >
        <FolderKanban aria-hidden="true" />
        Мои приложения
      </Link>
    </nav>
  );
}
