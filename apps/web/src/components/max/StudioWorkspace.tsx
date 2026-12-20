"use client";

import { useEffect, useRef, useState } from "react";
import { LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/button";

import { apiFetch } from "@/lib/api/client";

const STUDIO_ORIGIN = "https://studio.dev.yleum.ru";

function StudioFrame({ retry, editor }: { retry: () => void; editor?: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [phase, setPhase] = useState<"loading" | "ready" | "delayed">("loading");

  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    const timeout = window.setTimeout(() => setPhase("delayed"), 15000);
    let disposed = false;
    let pending = false;
    async function onReady(event: MessageEvent) {
      const target = element?.contentWindow;
      if (!target || event.origin !== STUDIO_ORIGIN || event.source !== target) return;
      if (event.data === "yleum:studio:auth" && !pending) {
        pending = true;
        try {
          const { ticket } = await apiFetch<{ ticket: string }>("/api/studio/ticket", {
            method: "POST", json: {}, timeoutMs: 10000,
          });
          if (!disposed) target.postMessage({ type: "yleum:studio:ticket", ticket, editor }, STUDIO_ORIGIN);
        } catch {
          if (!disposed) setPhase("delayed");
        } finally {
          pending = false;
        }
      } else if (event.data === "yleum:studio:ready") {
        window.clearTimeout(timeout);
        setPhase("ready");
      } else if (event.data === "yleum:studio:failed") {
        window.clearTimeout(timeout);
        setPhase("delayed");
      }
    }
    window.addEventListener("message", onReady);
    // Subscribe before loading. No Yleum credentials or user input go in the URL.
    element.src = STUDIO_ORIGIN + "/?entry=yleum";
    return () => {
      disposed = true;
      window.clearTimeout(timeout);
      window.removeEventListener("message", onReady);
    };
  }, [editor]);

  return (
    <main className="relative min-h-0 flex-1">
      {phase !== "ready" && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-4 text-center" role="status">
          {phase === "loading" ? (
            <><LoaderCircle aria-hidden="true" className="size-6 text-accent motion-safe:animate-spin" />Открываем конструктор…</>
          ) : (
            <>
              <p>Не удалось открыть конструктор. Проверьте вход в Yleum.</p>
              <Button onClick={retry}>Загрузить ещё раз</Button>
            </>
          )}
        </div>
      )}
      <iframe ref={frame} title="Новый конструктор MAX Studio" referrerPolicy="no-referrer"
        className="size-full border-0" style={{ visibility: phase === "ready" ? "visible" : "hidden" }}
        allow="clipboard-write" />
    </main>
  );
}

export function StudioWorkspace({ editor }: { editor?: string }) {
  const [attempt, setAttempt] = useState(0);
  return <StudioFrame editor={editor} key={attempt} retry={() => setAttempt(n => n + 1)} />;
}
