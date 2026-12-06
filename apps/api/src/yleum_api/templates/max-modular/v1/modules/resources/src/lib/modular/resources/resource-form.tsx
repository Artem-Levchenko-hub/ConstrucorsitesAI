"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import styles from "@/app/module-app.module.css";
import ui from "./resources.module.css";

export function ResourceTimeZone() {
  const [zone, setZone] = useState("UTC");
  useEffect(() => {
    setZone(Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC");
  }, []);
  return <input type="hidden" name="timeZone" value={zone} />;
}

export function ResourceForm({ saveAction, fallbackAction, recoveryHref, children }: {
  saveAction: (form: FormData) => Promise<string>;
  fallbackAction: (form: FormData) => Promise<void>;
  recoveryHref: string;
  children: ReactNode;
}) {
  const submitted = useRef(false);
  const [state, setState] = useState<"idle" | "saving" | "unknown">("idle");

  return <form className={styles.form} action={fallbackAction} aria-busy={state === "saving"}
    onSubmit={async event => {
      event.preventDefault();
      if (submitted.current) return;
      const form = new FormData(event.currentTarget);
      submitted.current = true;
      setState("saving");
      try {
        // Load the saved result even when a client-side navigation has stale RSC state.
        const target = new URL(await saveAction(form), window.location.href);
        if (target.pathname === window.location.pathname && target.search === window.location.search) {
          window.location.reload();
        } else {
          window.location.replace(target);
        }
      } catch {
        setState("unknown");
      }
    }}>
    <fieldset className={ui.actionFields} disabled={state !== "idle"}>{children}</fieldset>
    {state === "saving" && <p role="status">Сохраняем…</p>}
    {state === "unknown" && <p role="status">Изменения могли сохраниться. Проверьте результат перед повтором. {" "}
      <a className={styles.scheduleLink} href={recoveryHref}>Проверить</a>
    </p>}
  </form>;
}
