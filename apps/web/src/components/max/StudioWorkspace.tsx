"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/button";

import { apiFetch } from "@/lib/api/client";
import { DESIGN_ALLOWANCE_CHANGED, notifyDesignAllowance, watchDesignAllowance } from "@/lib/api/design-allowance";

const STUDIO_ORIGIN = "https://studio.dev.yleum.ru";

function StudioFrame({ retry, editor, first }: { first: boolean; retry: () => void; editor?: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [phase, setPhase] = useState<"loading" | "ready" | "delayed">("loading");

  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    let ready = false;
    const unwatch = watchDesignAllowance(() => {
      if (ready) element.contentWindow?.postMessage(DESIGN_ALLOWANCE_CHANGED, STUDIO_ORIGIN);
    });
    let requested = false;
    const timeout = window.setTimeout(() => {
      // Only restart a silent frame. Never replay a sign-in or an editor action.
      if (first && !requested) retry();
      else setPhase("delayed");
    }, 15000);
    let disposed = false;
    let pending = false;
    async function onReady(event: MessageEvent) {
      const target = element?.contentWindow;
      if (!target || event.origin !== STUDIO_ORIGIN || event.source !== target) return;
      if (event.data === "yleum:studio:auth" && !pending) {
        requested = true;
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
      } else if (event.data === DESIGN_ALLOWANCE_CHANGED && ready) {
        notifyDesignAllowance();
      } else if (event.data === "yleum:studio:ready") {
        ready = true;
        window.clearTimeout(timeout);
        setPhase("ready");
      } else if (event.data === "yleum:studio:failed") {
        ready = false;
        window.clearTimeout(timeout);
        setPhase("delayed");
      }
    }
    window.addEventListener("message", onReady);
    // Subscribe before loading. No Yleum credentials or user input go in the URL.
    element.src = STUDIO_ORIGIN + "/?entry=yleum";
    return () => {
      disposed = true;
      unwatch();
      window.clearTimeout(timeout);
      window.removeEventListener("message", onReady);
    };
  }, [editor, first, retry]);

  return (
    <main className="relative min-h-0 flex-1">
      {phase !== "ready" && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-4 text-center" role="status">
          {phase === "loading" ? (
            <><LoaderCircle aria-hidden="true" className="size-6 text-accent motion-safe:animate-spin" />Открываем конструктор…</>
          ) : (
            <>
              <p>Не удалось загрузить конструктор. Попробуйте ещё раз.</p>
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
  const retry = useCallback(() => setAttempt(n => n + 1), []);
  return <StudioFrame editor={editor} key={attempt} first={attempt === 0} retry={retry} />;
}
