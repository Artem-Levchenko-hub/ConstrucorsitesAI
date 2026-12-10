"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { LockKeyhole, LogOut, RefreshCw } from "lucide-react";
import { YleumMark } from "@/components/brand/YleumMark";
import { ApiError } from "@/lib/api/client";
import { enterMetrics, getMetricsSession, getProductMetrics, leaveMetrics, type Period, type ProductMetrics } from "@/lib/api/product-metrics";
import { Breakdown, MetricsChart } from "./MetricsReport";
import s from "./metrics.module.css";

const periods = [[1, "Сегодня"], [7, "7 дней"], [30, "30 дней"]] as const;
const denied = (error: unknown) => error instanceof ApiError && error.status === 401;

function Retry({ message, retry }: { message: string; retry: () => void }) {
  return <div className={s.notice}><p role="alert">{message}</p><button className={s.secondary} onClick={retry}>Попробовать ещё раз</button></div>;
}

function PasswordForm({ onLogin, message }: { onLogin: () => void; message: string }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const passwordRef = useRef<HTMLInputElement>(null);
  const submitting = useRef(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    const input = passwordRef.current;
    if (!input || !input.value || submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    try {
      await enterMetrics(input.value);
      input.value = "";
      onLogin();
    } catch (e) {
      if (denied(e)) { input.value = ""; input.focus(); }
      setError(denied(e) ? "Пароль не подошёл. Проверьте ввод." : e instanceof ApiError && e.status === 429
        ? "Слишком много попыток. Попробуйте позже." : "Не удалось выполнить вход. Попробуйте позже.");
    } finally { submitting.current = false; setBusy(false); }
  }
  return <section className={s.entry}><LockKeyhole size={27} aria-hidden="true"/><h1>Продуктовая аналитика</h1>
    <p>{message || "Введите пароль аналитики, чтобы открыть отчёт."}</p>
    <form onSubmit={submit}><label htmlFor="metrics-password">Пароль аналитики</label>
      <input id="metrics-password" ref={passwordRef} type="password" autoComplete="current-password" maxLength={128}
        required aria-invalid={Boolean(error)} aria-describedby={error ? "metrics-access-error" : undefined}/>
      {error && <p role="alert" id="metrics-access-error">{error}</p>}
      <button className={s.primary} disabled={busy}>{busy ? "Входим…" : "Открыть отчёт"}</button>
    </form></section>;
}

function Report({ period, expired }: { period: Period; expired: () => void }) {
  const [data, setData] = useState<ProductMetrics | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    getProductMetrics(period, controller.signal).then(result => {
      if (!controller.signal.aborted) setData(result);
    }).catch((e: unknown) => {
      if (controller.signal.aborted) return;
      if (denied(e)) expired(); else setFailed(true);
    });
    return () => controller.abort();
  }, [period, attempt, expired]);
  function retry() { setFailed(false); setAttempt(value => value + 1); }
  if (failed) return <Retry message="Не удалось загрузить показатели за выбранный период." retry={retry}/>;
  if (!data) return <p className={s.notice} role="status">Загружаем показатели…</p>;
  return <><MetricsChart data={data}/><Breakdown data={data}/></>;
}

type Access = "checking" | "guest" | "allowed" | "unavailable" | "leaving" | "logout-error";
export function MetricsDashboard() {
  const [access, setAccess] = useState<Access>("checking");
  const [attempt, setAttempt] = useState(0);
  const [notice, setNotice] = useState("");
  const [period, setPeriod] = useState<Period>(7);
  const [refresh, setRefresh] = useState(0);
  const checkSession = useCallback(() => { setAccess("checking"); setAttempt(n => n + 1); }, []);
  const expired = useCallback(() => { setAccess("guest"); setNotice("Сеанс завершён. Введите пароль ещё раз."); }, []);
  useEffect(() => {
    const c = new AbortController();
    getMetricsSession(c.signal).then(result => {
      if (!c.signal.aborted) setAccess(result.authenticated ? "allowed" : "guest");
    }).catch((e: unknown) => {
      if (!c.signal.aborted) setAccess(denied(e) ? "guest" : "unavailable");
    });
    return () => c.abort();
  }, [attempt]);
  useEffect(() => {
    const restore = (e: PageTransitionEvent) => { if (e.persisted) checkSession(); };
    window.addEventListener("pageshow", restore);
    return () => window.removeEventListener("pageshow", restore);
  }, [checkSession]);
  async function logout() {
    setAccess("leaving"); // Remove the report immediately, even when the network fails.
    setNotice("");
    try { await leaveMetrics(); setAccess("guest"); }
    catch (e) { setAccess(denied(e) ? "guest" : "logout-error"); }
  }
  return <main className={s.shell}><div className={s.wrap}>
    <header className={s.top}><span className={s.brand}><YleumMark/> Yleum</span>
      {access === "allowed" && <button className={s.out} onClick={logout}><LogOut size={15} aria-hidden="true"/>Выйти</button>}
    </header>
    {access === "checking" || access === "leaving" ? <p className={s.notice} role="status">{access === "checking" ? "Проверяем доступ…" : "Завершаем сеанс…"}</p>
      : access === "unavailable" ? <Retry message="Не удалось проверить доступ к аналитике." retry={checkSession}/>
      : access === "logout-error" ? <Retry message="Отчёт скрыт. Не удалось завершить сеанс на сервере." retry={logout}/>
      : access === "guest" ? <PasswordForm onLogin={checkSession} message={notice}/>
      : <><div className={s.heading}><div><h1>Продуктовая аналитика</h1><p>Посещения сайта и регистрация в Yleum</p></div>
        <div className={s.controls}><div className={s.periods} role="group" aria-label="Период отчёта">
          {periods.map(([value, label]) => <button key={value} aria-pressed={period === value} onClick={() => setPeriod(value)}>{label}</button>)}
        </div><button className={s.reload} aria-label="Обновить показатели" title="Обновить показатели" onClick={() => setRefresh(n => n + 1)}><RefreshCw size={17} aria-hidden="true"/></button></div>
      </div><Report key={period + "-" + refresh} period={period} expired={expired}/></>}
  </div></main>;
}
