"use client";

import Link from "./StudioProjectLink";
import { useCallback, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarDays, Check, Clock3, Plus, UsersRound } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/lib/api/client";
import { addBookingSlot, closeBookingSlot, getBookingDesk, updateBookingVisit, type BookingDesk } from "@/lib/api/max-booking";
import { describeApiError } from "@/lib/api/errors";
import { getMaxTeam } from "@/lib/api/max-staff";
import { getLatestGeneration } from "@/lib/api/messages";
import { MaxOwnerConsole } from "./MaxOwnerConsole";
import { MaxSectionShell } from "./MaxSectionShell";
import { MaxStaffQueue } from "./MaxStaffQueue";
import { MaxStaffTeam } from "./MaxStaffTeam";
import { useMaxWorkspaceDraftGuard } from "./use-max-workspace-draft-guard";
import styles from "./max-booking-desk.module.css";

function bookingKey(projectId: string, userKey: string) { return ["max-booking", projectId, userKey]; }

export function MaxBookingManagement({ projectId, projectName, userKey, initialTeam, staff = false, bookingOnly = false }: {
  projectId: string; projectName?: string; userKey: string; initialTeam?: boolean; staff?: boolean; bookingOnly?: boolean;
}) {
  const desk = useQuery({ queryKey: bookingKey(projectId, userKey), queryFn: ({ signal }) => getBookingDesk(projectId, signal),
    retry: false, gcTime: 0, refetchOnWindowFocus: true, refetchInterval: query => query.state.status === "success" ? 15000 : false });
  if (!bookingOnly && desk.error instanceof ApiError && (desk.error.status === 404 || (staff && desk.error.status === 403))) {
    return staff ? <MaxStaffQueue projectId={projectId} userId={userKey} />
      : <MaxOwnerConsole projectId={projectId} projectName={projectName || "Приложение"} initialTeam={initialTeam} />;
  }
  const content = desk.isSuccess ? <Desk key={desk.data.role} projectId={projectId} userKey={userKey} desk={desk.data} initialTeam={initialTeam} />
    : desk.isError ? <div className={styles.empty} role="alert">
      <p>{describeApiError(desk.error, "Расписание временно недоступно.")}</p><Button variant="outline" onClick={() => void desk.refetch()}>Обновить</Button>
    </div> : <p role="status" className={styles.empty}>Открываем управление…</p>;
  return staff ? <div className={styles.staff}><h1>{desk.data?.title || "Рабочий кабинет"}</h1>{content}</div>
    : <MaxSectionShell projectId={projectId} projectName={projectName || "Приложение"} active="manage"
        eyebrow="Ежедневная работа" title={desk.data ? "Онлайн-запись" : "Управление"} lead="Услуги, расписание и визиты клиентов.">
        {content}
      </MaxSectionShell>;
}

const statusLabel = { confirmed: "Подтверждена", completed: "Завершена", cancelled: "Отменена" };

type DeskAction = { kind: "close"; id: string } | { kind: "visit"; id: string; status: "cancelled" | "completed" };

function Desk({ projectId, userKey, desk, initialTeam }: {
  projectId: string; userKey: string; desk: BookingDesk; initialTeam?: boolean;
}) {
  const cache = useQueryClient();
  const owner = desk.role === "owner";
  const [view, setView] = useState<"visits" | "hours" | "team">(initialTeam && owner ? "team" : "visits");
  const [staffDirty, setStaffDirty] = useState(false);
  const [confirmation, setConfirmation] = useState<DeskAction>();
  const [saved, setSaved] = useState("");
  const onDirtyChange = useCallback((value: boolean) => setStaffDirty(value), []);
  useMaxWorkspaceDraftGuard(staffDirty);
  const refresh = () => cache.invalidateQueries({ queryKey: bookingKey(projectId, userKey) });
  const team = useQuery({ queryKey: ["max-team", projectId, "booking"], queryFn: ({ signal }) => getMaxTeam(projectId, signal, true),
    enabled: owner && view === "team", retry: false, gcTime: 0 });
  const assembly = useQuery({ queryKey: ["booking-assembly", projectId], queryFn: () => getLatestGeneration(projectId),
    enabled: owner, retry: false, refetchInterval: query => {
      const state = query.state.data?.status;
      return state === "completed" || state === "failed" || state === "cancelled" ? false : 5000;
    } });
  const update = useMutation({
    mutationFn: async (action: DeskAction) => {
      if (action.kind === "close") await closeBookingSlot(projectId, action.id);
      else await updateBookingVisit(projectId, action.id, action.status);
    }, retry: false,
    onSuccess: async (_data, action) => {
      setConfirmation(undefined);
      setSaved(action.kind === "close" ? "Окно закрыто" : action.status === "completed" ? "Визит завершён" : "Запись отменена");
      await refresh();
    },
  });
  const menu = [
    { id: "visits", icon: CalendarDays, label: "Записи" },
    { id: "hours", icon: Clock3, label: "Расписание" },
    ...(owner ? [{ id: "team", icon: UsersRound, label: "Команда" } as const] : []),
  ] as const;
  const time = new Intl.DateTimeFormat("ru-RU", { timeZone: desk.time_zone, hour: "2-digit", minute: "2-digit" });
  const day = new Intl.DateTimeFormat("ru-RU", { timeZone: desk.time_zone, day: "numeric", month: "long", weekday: "short" });
  const bySlot = new Set(desk.appointments.filter(visit => visit.status === "confirmed").map(visit => visit.slot.id));
  const base = `/max/${encodeURIComponent(projectId)}`;
  const state = assembly.data?.status;
  const active = state === "pending" || state === "running" || state === "queued_for_capacity";
  const visits = [...desk.appointments].sort((a, b) => Number(b.status === "confirmed") - Number(a.status === "confirmed")
    || (a.status === "confirmed" && b.status === "confirmed"
      ? Date.parse(a.slot.starts_at) - Date.parse(b.slot.starts_at) : Date.parse(b.slot.starts_at) - Date.parse(a.slot.starts_at)));

  function ask(action: DeskAction) { setSaved(""); update.reset(); setConfirmation(action); }
  function confirmRow(id: string) {
    return confirmation?.id === id && <div className={styles.confirm}>
      <p>{confirmation.kind === "close" ? "Закрыть это окно для новых записей?" : "Отменить запись клиента?"}</p>
      <Button size="sm" disabled={update.isPending} onClick={() => update.mutate(confirmation)}>Подтвердить</Button>
      <Button size="sm" variant="ghost" disabled={update.isPending} onClick={() => { update.reset(); setConfirmation(undefined); }}>Назад</Button>
    </div>;
  }

  return <div className={styles.desk}>
    {owner && (active || state === "failed" || state === "cancelled") && <div className={styles.install} role="status">
      <span>{active ? "Устанавливаем шаблон. Услуги и расписание уже можно настроить." : "Установка прервалась. Проверьте состояние шаблона в редакторе."}</span>
      <Link href={base}>Открыть редактор</Link>
    </div>}
    <div className={styles.toolbar}>
      <nav aria-label="Кабинет онлайн-записи" className={styles.menu}>
        {menu.map(({ id, icon: Icon, label }) => <Button key={id} type="button" variant="ghost" aria-pressed={view === id}
          onClick={() => {
            if (view === id || update.isPending || (staffDirty && !window.confirm("Отменить несохранённые правки?"))) return;
            setView(id); setConfirmation(undefined); setSaved(""); update.reset();
          }}><Icon aria-hidden="true" />{label}</Button>)}
      </nav>
      {owner && <Button asChild variant="outline"><Link href={`${base}/catalog`}>Настроить услуги</Link></Button>}
    </div>
    {update.isError && <p className={styles.notice} role="alert">{describeApiError(update.error, "Изменение не сохранилось.")}</p>}
    {saved && <p className={styles.notice} role="status"><Check aria-hidden="true" />{saved}</p>}
    {view === "team" ? <MaxStaffTeam projectId={projectId} team={team} bookings onDirtyChange={onDirtyChange} />
      : view === "hours" ? <div className={styles.layout}>
        <section className={styles.panel} aria-labelledby="booking-hours"><h2 id="booking-hours">Окна расписания</h2>
          {!desk.slots.length && <p className={styles.muted}>Свободное время ещё не добавлено.</p>}
          <ul className={styles.rows}>{desk.slots.map(slot => <li key={slot.id}>
            <div className={styles.rowBody}>
              <div><strong>{day.format(new Date(slot.starts_at))} · {time.format(new Date(slot.starts_at))}</strong>
              <p>{desk.services.find(item => item.id === slot.service_id)?.title || "Услуга скрыта"} · {slot.staff_name}</p></div>
              {bySlot.has(slot.id) ? <span className={styles.badge}>Занято</span> : owner &&
                <Button size="sm" variant="ghost" disabled={update.isPending} onClick={() => ask({ kind: "close", id: slot.id })}>Закрыть окно</Button>}
            </div>{confirmRow(slot.id)}
          </li>)}</ul>
        </section>
        {owner && <ScheduleForm projectId={projectId} desk={desk} refresh={refresh} />}
      </div> : <section className={styles.panel} aria-labelledby="booking-visits">
        <h2 id="booking-visits">{owner ? "Записи клиентов" : "Мои визиты"}</h2>
        {!visits.length && <div className={styles.empty}><CalendarDays aria-hidden="true" /><h3>Записей пока нет</h3>
          <p>{owner ? "Добавьте свободное время, чтобы клиенты могли записаться в MAX." : "Здесь появятся записи к вам."}</p>
          {owner && <Button variant="outline" onClick={() => setView("hours")}>Открыть расписание</Button>}
        </div>}
        <ul className={styles.rows}>{visits.map(visit => <li key={visit.id}>
          <div className={styles.rowBody}>
            <div><strong>{visit.service_title}</strong><p>{day.format(new Date(visit.slot.starts_at))} · {time.format(new Date(visit.slot.starts_at))} · {visit.slot.staff_name}</p>
              <p>Код визита {visit.id.slice(0, 8).toUpperCase()}</p></div>
            <span className={styles.badge} data-status={visit.status}>{statusLabel[visit.status]}</span>
            {visit.status === "confirmed" && <div className={styles.rowActions}>
              {Date.parse(visit.slot.starts_at) <= Date.parse(desk.server_time) && <Button size="sm" variant="outline" disabled={update.isPending}
                onClick={() => { setSaved(""); setConfirmation(undefined); update.mutate({ kind: "visit", id: visit.id, status: "completed" }); }}>Завершить</Button>}
              <Button size="sm" variant="ghost" disabled={update.isPending} onClick={() => ask({ kind: "visit", id: visit.id, status: "cancelled" })}>Отменить</Button>
            </div>}
          </div>{confirmRow(visit.id)}
        </li>)}</ul>
      </section>}
  </div>;
}

function ScheduleForm({ projectId, desk, refresh }: { projectId: string; desk: BookingDesk; refresh: () => Promise<void> }) {
  const [start, setStart] = useState("");
  const [service, setService] = useState("");
  const [staff, setStaff] = useState("");
  const [duration, setDuration] = useState(30);
  const serviceId = desk.services.some(item => item.id === service) ? service : desk.services[0]?.id;
  const staffId = desk.specialists.some(item => item.id === staff) ? staff : desk.specialists[0]?.id;
  const add = useMutation({ mutationFn: () => addBookingSlot(projectId, { service_id: serviceId!, staff_id: staffId!, local_start: start, duration_minutes: duration }),
    retry: false, onSuccess: async () => { setStart(""); await refresh(); } });
  return <form className={`${styles.panel} ${styles.form}`} onSubmit={event => {
    event.preventDefault(); if (start && staffId && serviceId && !add.isPending) add.mutate();
  }}>
    <h2>Добавить время</h2>
    {!serviceId && <p className={styles.muted}>Сначала добавьте активную услугу в каталоге.</p>}
    <fieldset disabled={add.isPending || !serviceId}>
      <label>Услуга<select required value={serviceId || ""} onChange={event => setService(event.target.value)}>
        {!serviceId && <option value="">Нет услуг</option>}
        {desk.services.map(item => <option value={item.id} key={item.id}>{item.title}</option>)}
      </select></label>
      <label>Специалист<select required value={staffId || ""} onChange={event => setStaff(event.target.value)}>
        {desk.specialists.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
      </select></label>
      <label>Дата и время <span className={styles.muted}>{desk.time_zone}</span>
        <Input type="datetime-local" required value={start} onChange={event => { setStart(event.target.value); add.reset(); }} />
      </label>
      <label>Длительность в минутах <Input type="number" min={15} max={480} required value={Number.isNaN(duration) ? "" : duration} onChange={event => setDuration(event.target.valueAsNumber)} /></label>
      <Button type="submit" disabled={!start || !staffId}><Plus aria-hidden="true" />{add.isPending ? "Добавляем…" : "Добавить окно"}</Button>
    </fieldset>
    {add.isError && <p role="alert">{describeApiError(add.error, "Не удалось добавить окно.")}</p>}
    {add.isSuccess && <p role="status">Окно доступно для записи.</p>}
  </form>;
}
