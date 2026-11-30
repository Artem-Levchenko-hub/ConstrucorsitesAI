"use client";

import { useCallback, useEffect, useState } from "react";
import { useMaxApp } from "@/components/MaxAppProvider";
import { omniaMaxConfig } from "@/lib/omnia/max-config";
import { captureIdentityScope, assertIdentityScope } from "@/lib/omnia/identity-scope";
import { bookingRequest } from "@/lib/booking-client.mjs";
import styles from "./booking.module.css";

type Service = { id: string; title: string; price: string; description: string };
type Slot = { id: string; service_id: string; staff_name: string; starts_at: string; ends_at: string };
type Visit = { id: string; slot: Slot; service_title: string; status: "confirmed" | "cancelled" | "completed" };
type Agenda = { title: string; time_zone: string; services: Service[]; slots: Slot[]; appointments: Visit[] };
type Operation = "agenda" | "reserve" | "move" | "cancel";

function format(value: string, timeZone: string, options: Intl.DateTimeFormatOptions) {
  return new Intl.DateTimeFormat("ru-RU", { timeZone, ...options }).format(new Date(value));
}

function localDate(value: string, timeZone: string) {
  return format(value, timeZone, { day: "numeric", month: "long" });
}

async function call<T>(operation: Operation, payload: Record<string, string> = {}, signal?: AbortSignal): Promise<T> {
  const scope = captureIdentityScope();
  const value = await bookingRequest<T>(fetch, scope.actor, operation, payload, signal);
  assertIdentityScope(scope);
  return value;
}

function actionId(operation: Operation, slot: string, visit?: string) {
  const key = ["yleum", "booking", captureIdentityScope().actor, operation, slot, visit || ""].join(":");
  const id = sessionStorage.getItem(key) || crypto.randomUUID();
  sessionStorage.setItem(key, id);
  return { key, id };
}

function demo(): Agenda {
  const service = { id: "demo-consult", title: "Первая консультация", price: "1 500 ₽", description: "30 минут, чтобы обсудить задачу и выбрать подходящий формат." };
  const slots = Array.from({ length: 9 }, (_, index) => {
    const day = new Date();
    day.setUTCDate(day.getUTCDate() + 1 + Math.floor(index / 3));
    day.setUTCHours(7 + 2 * (index % 3), 30, 0, 0);
    return { id: String(index), service_id: service.id, staff_name: "Анна", starts_at: day.toISOString(), ends_at: new Date(day.getTime() + 1_800_000).toISOString() };
  });
  return { title: omniaMaxConfig.app_name, time_zone: "Europe/Moscow", services: [service], slots, appointments: [] };
}

const statuses = { confirmed: "Подтверждена", cancelled: "Отменена", completed: "Завершена" };

export default function BookingPage() {
  const { mode, user, error } = useMaxApp();
  if (mode === "loading") return <main className={styles.shell}><p className={styles.notice} role="status">Открываем онлайн-запись…</p></main>;
  if (mode === "error") return <main className={styles.shell}><h1>Онлайн-запись</h1><p className={styles.notice} role="alert">{error || "Откройте приложение из чата с ботом в MAX."}</p></main>;
  return <BookingSession key={user?.id ?? mode} isDemo={mode === "preview"} />;
}

function BookingSession({ isDemo }: { isDemo: boolean }) {
  const [agenda, setAgenda] = useState<Agenda>();
  const [tab, setTab] = useState<"booking" | "visits">("booking");
  const [choice, setChoice] = useState({ service: "", day: "", slot: "" });
  const [move, setMove] = useState<Visit>();
  const [result, setResult] = useState<Visit>();
  const [confirmCancel, setConfirmCancel] = useState<string>();
  const [failure, setFailure] = useState("");
  const [loading, setLoading] = useState(true);
  const [pending, setPending] = useState(false);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    try {
      const data = isDemo ? demo() : await call<Agenda>("agenda", {}, signal);
      if (!signal?.aborted) { setAgenda(data); setFailure(""); }
    } catch (error) {
      if (!signal?.aborted) setFailure(error instanceof Error ? error.message : "Расписание временно недоступно");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [isDemo]);

  useEffect(() => {
    const abort = new AbortController();
    void refresh(abort.signal);
    return () => abort.abort();
  }, [refresh]);

  const timeZone = agenda?.time_zone || "Europe/Moscow";
  const title = agenda?.title || omniaMaxConfig.app_name;
  const service = agenda?.services.find(item => item.id === choice.service) || agenda?.services[0];
  const available = agenda?.slots.filter(slot => slot.service_id === service?.id) || [];
  const days = Array.from(new Set(available.map(slot => localDate(slot.starts_at, timeZone))));
  const day = days.includes(choice.day) ? choice.day : days[0];
  const slots = available.filter(slot => localDate(slot.starts_at, timeZone) === day);
  const picked = slots.find(slot => slot.id === choice.slot);
  const time = (value: string) => format(value, timeZone, { hour: "2-digit", minute: "2-digit" });

  async function submit() {
    if (!picked || !service || !agenda || pending) return;
    setPending(true);
    setFailure("");
    try {
      let visit: Visit;
      if (isDemo) {
        visit = { id: crypto.randomUUID(), slot: picked, service_title: service.title, status: "confirmed" };
        setAgenda({ ...agenda, slots: agenda.slots.filter(slot => slot.id !== picked.id)
          .concat(move ? [move.slot] : []), appointments: [visit, ...agenda.appointments.map(item =>
            item.id === move?.id ? { ...item, status: "cancelled" as const } : item)] });
      } else {
        const operation = move ? "move" : "reserve";
        const { key, id } = actionId(operation, picked.id, move?.id);
        visit = await call<Visit>(operation, { slot_id: picked.id, request_id: id, ...(move ? { visit_id: move.id } : {}) });
        sessionStorage.removeItem(key);
        await refresh();
      }
      setMove(undefined);
      setResult(visit);
      setChoice({ service: service.id, day: "", slot: "" });
    } catch (error) {
      const message = error instanceof Error ? error.message : "Не удалось сохранить запись";
      if (!isDemo) await refresh();
      setFailure(message);
    } finally { setPending(false); }
  }

  async function cancel(visit: Visit) {
    if (pending || !agenda) return;
    setPending(true);
    setFailure("");
    try {
      if (isDemo) {
        setAgenda({ ...agenda, slots: [...agenda.slots, visit.slot], appointments: agenda.appointments.map(item =>
          item.id === visit.id ? { ...item, status: "cancelled" } : item) });
      } else {
        await call("cancel", { visit_id: visit.id });
        await refresh();
      }
      setConfirmCancel(undefined);
    } catch (error) {
      setFailure(error instanceof Error ? error.message : "Не удалось отменить запись");
    } finally { setPending(false); }
  }

  function switchTab(next: typeof tab) {
    setResult(undefined);
    setMove(undefined);
    setConfirmCancel(undefined);
    setTab(next);
  }

  return <main className={styles.shell}>
    <header className={styles.header}>
      <div className={styles.brand}>{title}</div>
      <div className={styles.nav} aria-label="Разделы">
        <button type="button" aria-pressed={tab === "booking"} onClick={() => switchTab("booking")}>Запись</button>
        <button type="button" aria-pressed={tab === "visits"} onClick={() => switchTab("visits")}>Мои записи</button>
      </div>
    </header>
    {isDemo && <p className={styles.notice}>Демо с примером расписания</p>}
    {loading && <p role="status" className={styles.notice}>Обновляем расписание…</p>}
    {failure && <div role="alert" className={styles.notice}>{failure}{" "}
      {!agenda && <button type="button" onClick={() => void refresh()}>Обновить</button>}
    </div>}
    {result ? <section className={styles.result} role="status">
      <h1>Вы записаны</h1>
      <p>{result.service_title}</p>
      <p>{localDate(result.slot.starts_at, timeZone)}, {time(result.slot.starts_at)} · {result.slot.staff_name}</p>
      <p>Код визита {result.id.slice(0, 8).toUpperCase()}</p>
      <button type="button" className={styles.primary} onClick={() => switchTab("visits")}>Мои записи</button>
    </section> : tab === "visits" ? <section className={styles.content}>
      <h1>Мои записи</h1>
      {agenda && agenda.appointments.length === 0 && <p className={styles.muted}>Здесь появятся подтверждённые визиты.</p>}
      <ul className={styles.list}>
        {agenda?.appointments.map(visit => <li key={visit.id} className={styles.visit}>
          <div><strong>{visit.service_title}</strong><p>{localDate(visit.slot.starts_at, timeZone)}, {time(visit.slot.starts_at)} · {visit.slot.staff_name}</p>
            <p>Код визита {visit.id.slice(0, 8).toUpperCase()}</p></div>
          <span className={styles.tag}>{statuses[visit.status]}</span>
          {visit.status === "confirmed" && new Date(visit.slot.starts_at).getTime() > Date.now() && <div className={styles.actions}>
            {confirmCancel === visit.id ? <>
              <button type="button" disabled={pending} onClick={() => void cancel(visit)}>Да, отменить</button>
              <button type="button" disabled={pending} onClick={() => setConfirmCancel(undefined)}>Оставить запись</button>
            </> : <>
              <button type="button" disabled={pending} onClick={() => {
                setMove(visit); setChoice({ service: visit.slot.service_id, day: "", slot: "" }); setTab("booking");
              }}>Перенести</button>
              <button type="button" disabled={pending} onClick={() => setConfirmCancel(visit.id)}>Отменить</button>
            </>}
          </div>}
        </li>)}
      </ul>
    </section> : <section className={styles.content}>
      <h1>{move ? "Перенос записи" : "Выберите время"}</h1>
      {agenda && agenda.services.length === 0 && <p className={styles.muted}>Услуги скоро появятся. Загляните позже.</p>}
      {service && <div className={styles.service}>
        <label htmlFor="service">Услуга</label>
        <select id="service" value={service.id} disabled={pending || Boolean(move)} onChange={event => setChoice({ service: event.target.value, day: "", slot: "" })}>
          {agenda?.services.map(item => <option value={item.id} key={item.id}>{item.title}</option>)}
        </select>
        <div className={styles.serviceInfo}><p>{service.description}</p>{service.price && <strong>{service.price}</strong>}</div>
      </div>}
      {service && days.length === 0 && <p className={styles.muted}>Свободных окон пока нет.</p>}
      {days.length > 0 && <>
        <div className={styles.group} aria-label="Дата">
          {days.map(date => <button type="button" disabled={pending} key={date} aria-pressed={day === date}
            onClick={() => setChoice({ service: service!.id, day: date, slot: "" })}>{date}</button>)}
        </div>
        <div className={styles.times} aria-label="Время и специалист">
          {slots.map(slot => <button type="button" disabled={pending} key={slot.id} aria-pressed={picked?.id === slot.id} onClick={() =>
            setChoice({ service: slot.service_id, day: day || "", slot: slot.id })}>
            <strong>{time(slot.starts_at)}</strong><span>{slot.staff_name}</span>
          </button>)}
        </div>
        <p className={styles.muted}>Время указано по часовому поясу места записи.</p>
      </>}
    </section>}
    {tab === "booking" && !result && days.length > 0 && <div className={styles.footer}>
      <button type="button" className={styles.primary} disabled={!picked || pending} onClick={() => void submit()}>
        {pending ? "Сохраняем…" : move ? "Подтвердить перенос" : picked ? "Записаться в " + time(picked.starts_at) : "Выберите время"}
      </button>
    </div>}
  </main>;
}
