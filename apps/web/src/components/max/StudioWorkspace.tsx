"use client";

import { useEffect, useRef, useState } from "react";
import { LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/button";

const STUDIO_ORIGIN = "https://studio.dev.yleum.ru";

function StudioFrame({ retry }: { retry: () => void }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [phase, setPhase] = useState<"loading" | "ready" | "delayed">("loading");

  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    const timeout = window.setTimeout(() => setPhase("delayed"), 15000);
    function onReady(event: MessageEvent) {
      if (event.origin !== STUDIO_ORIGIN || !event.source ||
          event.source !== frame.current?.contentWindow || event.data !== "yleum:studio:ready") return;
      window.clearTimeout(timeout);
      setPhase("ready");
    }
    window.addEventListener("message", onReady);
    // Subscribe before loading. No Yleum credentials or user input go in the URL.
    element.src = STUDIO_ORIGIN + "/?entry=yleum";
    return () => {
      window.clearTimeout(timeout);
      window.removeEventListener("message", onReady);
    };
  }, []);

  return (
    <main className="relative min-h-0 flex-1">
      {phase !== "ready" && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-4 text-center" role="status">
          {phase === "loading" ? (
            <><LoaderCircle aria-hidden="true" className="size-6 text-accent motion-safe:animate-spin" />Открываем конструктор…</>
          ) : (
            <>
              <p>Конструктор загружается дольше обычного.</p>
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

export function StudioWorkspace() {
  const [attempt, setAttempt] = useState(0);
  return <StudioFrame key={attempt} retry={() => setAttempt(n => n + 1)} />;
}
