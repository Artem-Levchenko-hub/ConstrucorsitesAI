"use client";

import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Monitor } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { loginLiveDesktop, type LiveManagement } from "@/lib/api/max-module-projects";
import { moduleLink } from "@/lib/max-module-navigation";
import Link from "./StudioProjectLink";
import styles from "./max-module-composer.module.css";

function submitToFrame(frame: HTMLIFrameElement, url: string, ticket?: string) {
  const form = document.createElement("form");
  form.method = "post";
  form.action = url + "/api/omnia/desktop/" + (ticket ? "open" : "close");
  form.target = frame.name;
  if (ticket) {
    const field = document.createElement("input");
    field.type = "hidden";
    field.name = "ticket";
    field.value = ticket;
    form.append(field);
  }
  document.body.append(form);
  try { form.submit(); } finally { form.remove(); }
}

export function MaxAdminDesktop({ id, data }: { id: string; data: LiveManagement }) {
  const uid = useId();
  const frame = useRef<HTMLIFrameElement>(null);
  const busy = useRef(false);
  const [open, setOpen] = useState(false);
  const [ready, setReady] = useState(false);
  const [code, setCode] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const origin = data.public_url;
  const publication = data.publication_id;
  useEffect(() => {
    if (!open || !origin) return;
    function loaded(event: MessageEvent) {
      if (event.source === frame.current?.contentWindow && event.origin === origin &&
          event.data?.type === "yleum:admin-ready") {
        clearTimeout(deadline);
        setReady(true);
      }
    }
    const deadline = setTimeout(() => {
      setError("Кабинет не ответил. Проверьте соединение и разрешение на использование cookie, затем войдите снова.");
      setOpen(false);
      if (frame.current) submitToFrame(frame.current, origin);
    }, 45_000);
    const endSession = () => {
      navigator.sendBeacon?.(origin + "/api/omnia/desktop/close", "");
    };
    const mountedFrame = frame.current;
    window.addEventListener("pagehide", endSession);
    window.addEventListener("message", loaded);
    const timer = setTimeout(() => {
      setOpen(false);
      setError("Сеанс завершён. Для входа получите новый код в MAX.");
    }, 30 * 60_000);
    return () => {
      window.removeEventListener("pagehide", endSession);
      if (!mountedFrame?.isConnected) endSession();
      window.removeEventListener("message", loaded);
      clearTimeout(deadline);
      clearTimeout(timer);
    };
  }, [open, origin]);
  // Transfer focus once the verified workspace is visible, before the first
  // pointer interaction triggers the embedded app's session revalidation.
  useEffect(() => {
    if (open && ready) frame.current?.focus({ preventScroll: true });
  }, [open, ready]);
  if (!publication || !origin || !/^https:\/\/[a-z0-9.-]+$/.test(origin)) return null;
  if (!data.desktop_available) return <div className={styles.desktopNotice}>
    <Monitor size={20} aria-hidden="true" />
    <p>Для управления с компьютера обновите модули и опубликуйте новую версию приложения.</p>
    <Link href={moduleLink(id, "modules", "update")}>К модулям</Link>
  </div>;
  const normalized = code.trim().toLowerCase();
  const valid = /^[a-f0-9]{20}$/.test(normalized);
  async function login(e: FormEvent) {
    e.preventDefault();
    if (!valid || !origin || !publication || busy.current || !frame.current) return;
    busy.current = true;
    setPending(true);
    setError("");
    try {
      const { ticket } = await loginLiveDesktop(id, publication, normalized);
      if (!frame.current) return;
      if (!/^[0-9a-f]{64}$/.test(ticket)) throw Error();
      submitToFrame(frame.current, origin, ticket);
      setReady(false);
      setOpen(true);
      setCode("");
    } catch {
      setError("Вход не выполнен. Проверьте публикацию, права администратора и получите новый код.");
    } finally {
      busy.current = false;
      setPending(false);
    }
  }
  return <section className={styles.desktopPanel} aria-labelledby={uid}>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h3 id={uid} className="flex items-center gap-2 text-lg font-semibold"><Monitor aria-hidden="true"/>Кабинет администратора</h3>
      {open && <Button variant="outline" type="button" onClick={() => {
        if (frame.current) submitToFrame(frame.current, origin);
        setOpen(false);
      }}>Выйти из кабинета</Button>}
    </div>
    {open ? <p role="status">{ready ? "Рабочие данные. Изменения сразу видны в приложении. Сеанс действует до 30 минут." : "Открываем рабочее приложение…"}</p>
      : !data.admin_count ? <p>Сначала подключите первого администратора. Затем войдите с его аккаунтом MAX.</p>
      : <form className="grid gap-3" onSubmit={login}>
        <p id={uid+"-help"}>В MAX откройте «Мой профиль» → «Получить код для компьютера». Введите его в течение 5 минут. Вход не меняет права.</p>
        <div className="flex flex-wrap items-end gap-3">
          <label className="grid min-w-0 grow gap-1">Код для компьютера
            <Input value={code} type="password" autoComplete="one-time-code" disabled={pending}
              aria-describedby={uid+"-help "+uid+"-message"} onChange={e=>{setCode(e.target.value);setError("");}} />
          </label>
          <Button type="submit" disabled={!valid || pending}>{pending ? "Проверяем…" : "Войти с компьютера"}</Button>
        </div>
        <div id={uid+"-message"} role="status">{error || (code && !valid ? "В коде 20 символов, цифры и буквы от a до f." : "")}</div>
      </form>}
    <iframe ref={frame} hidden={!open || !ready} name={"admin-"+uid} title="Рабочее приложение администратора"
      sandbox="allow-forms allow-same-origin allow-scripts allow-downloads allow-modals allow-popups"
      referrerPolicy="no-referrer" />
  </section>;
}
