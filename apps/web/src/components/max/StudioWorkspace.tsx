"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Bell, Layers, LoaderCircle } from "lucide-react";
import Link from "next/link";
import { MaxStudioHeader } from "./MaxStudioHeader";
import { Button } from "@/components/ui/button";

import { apiFetch } from "@/lib/api/client";
import { DESIGN_ALLOWANCE_CHANGED, notifyDesignAllowance, watchDesignAllowance } from "@/lib/api/design-allowance";
import { registerStudioAnnotations } from "@/lib/studio-annotations";

const STUDIO_ORIGIN = "https://studio.dev.yleum.ru";

type StudioProps = { email: string; editor?: string; yookassa?: string };

function StudioTools({ plan, showEvents }: { plan: string; showEvents: () => void }) {
  const title = "Тариф " + plan;
  return (
    <>
      <Link href="/billing/plan" className="max-studio-plan" aria-label={title} title={title}>
        <Layers aria-hidden="true" />
        <span className="max-studio-plan-prefix">Тариф</span>
        <span className="max-studio-plan-name">{plan}</span>
      </Link>
      <Button type="button" className="max-studio-events" variant="secondary" size="nav"
        aria-label="Уведомления" aria-haspopup="dialog" title="Уведомления" onClick={showEvents}>
        <Bell aria-hidden="true" />
      </Button>
    </>
  );
}

function StudioFrame({ retry, email, editor, first, yookassa }: StudioProps & { first: boolean; retry: () => void }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [plan, setPlan] = useState("");
  const [phase, setPhase] = useState<"loading" | "ready" | "delayed">("loading");

  useEffect(() => {
    const element = frame.current;
    if (!element) return;
    let ready = false;
    const disposeAnnotations = registerStudioAnnotations(element, STUDIO_ORIGIN);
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
          if (!disposed) target.postMessage({
            type: "yleum:studio:ticket", ticket, editor, sharedHeader: true,
            ...(yookassa ? { yookassa } : {}),
          }, STUDIO_ORIGIN);
        } catch {
          if (!disposed) setPhase("delayed");
        } finally {
          pending = false;
        }
      } else if (requested && event.data?.type === "yleum:studio:header") {
        const name = event.data.plan;
        if (typeof name === "string" && name.trim() && name.length <= 64) setPlan(name.trim());
      } else if (requested && yookassa && event.data?.type === "yleum:studio:yookassa-finished"
        && event.data.attempt === yookassa) {
        const current = new URL(window.location.href);
        if (current.searchParams.get("yookassa") === yookassa) {
          current.searchParams.delete("yookassa");
          window.history.replaceState(window.history.state, "", current);
        }
      } else if (event.data === DESIGN_ALLOWANCE_CHANGED && ready) {
        notifyDesignAllowance();
      } else if (event.data === "yleum:studio:ready") {
        ready = true;
        window.clearTimeout(timeout);
        setPhase("ready");
      } else if (event.data === "yleum:studio:failed") {
        ready = false;
        setPlan("");
        window.clearTimeout(timeout);
        setPhase("delayed");
      }
    }
    window.addEventListener("message", onReady);
    // Subscribe before loading. No Yleum credentials or user input go in the URL.
    element.src = STUDIO_ORIGIN + "/?entry=yleum";
    return () => {
      disposed = true;
      disposeAnnotations?.();
      unwatch();
      window.clearTimeout(timeout);
      window.removeEventListener("message", onReady);
    };
  }, [editor, first, retry, yookassa]);

  return (
    <>
      <MaxStudioHeader email={email} showLearning={false} constructorPage="studio"
        studioTools={phase === "ready" && plan && (
          <StudioTools plan={plan} showEvents={() => {
            frame.current?.contentWindow?.postMessage("yleum:studio:notifications", STUDIO_ORIGIN);
          }} />
        )} />
      <main className="relative min-h-0 flex-1">
        {phase !== "ready" && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 p-4 text-center" role="status">
            {phase === "loading" ? (
              <><LoaderCircle aria-hidden="true" className="size-6 text-accent motion-safe:animate-spin" />Открываем приложения…</>
            ) : (
              <>
                <p>Не удалось загрузить конструктор. Попробуйте ещё раз.</p>
                <Button onClick={retry}>Загрузить ещё раз</Button>
              </>
            )}
          </div>
        )}
        <div className="size-full">
          <iframe ref={frame} title="Мои приложения в Studio" referrerPolicy="no-referrer"
            className="size-full border-0" style={{ visibility: phase === "ready" ? "visible" : "hidden" }}
            allow="clipboard-write" />
        </div>
      </main>
    </>
  );
}

export function StudioWorkspace(props: StudioProps) {
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => setAttempt(n => n + 1), []);
  return <StudioFrame {...props} key={attempt} first={attempt === 0} retry={retry} />;
}
