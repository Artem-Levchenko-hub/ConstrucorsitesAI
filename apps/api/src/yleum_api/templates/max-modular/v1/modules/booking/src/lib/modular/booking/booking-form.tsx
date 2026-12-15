"use client";

import { useRef, useState, type ReactNode } from "react";
import styles from "@/app/module-app.module.css";

// A saved booking must open the authoritative schedule even when an in-place
// router transition stalls. Never resubmit a write to recover its result.
export function BookingForm({ saveAction, fallbackAction, children }: {
  saveAction: (form: FormData) => Promise<string>;
  fallbackAction: (form: FormData) => Promise<void>;
  children: ReactNode;
}) {
  const submitted = useRef(false);
  const [state, setState] = useState<"idle" | "saving" | "unknown">("idle");
  return <form className={styles.form} data-visual-form="" action={fallbackAction} aria-busy={state === "saving"}
    onSubmit={async event => {
      event.preventDefault();
      if (submitted.current) return;
      const data = new FormData(event.currentTarget);
      submitted.current = true;
      setState("saving");
      try {
        const destination = await saveAction(data);
        window.location.replace(destination);
      } catch {
        setState("unknown");
      }
    }}>
    <div style={{ display: "contents" }} inert={state !== "idle"}>{children}</div>
    {state === "saving" && <p role="status">Обновляем расписание…</p>}
    {state === "unknown" && <p role="status">Проверьте расписание перед повтором. Изменения могли сохраниться.{" "}
      <a className={styles.scheduleLink} href="/?section=booking">Открыть расписание</a></p>}
  </form>;
}
