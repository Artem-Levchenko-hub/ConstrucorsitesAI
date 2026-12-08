import { Choices } from "@/lib/modular/controls";
import { redirect } from "next/navigation";
import { requireModuleAdmin, resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { sectionHref } from "@/lib/modular/navigation";
import styles from "@/app/module-app.module.css";
import {
  bookingLeadOptions, loadReminderPreference, loadReminderSettings, reminderSources,
  saveReminderPreference, saveReminderSettings,
} from "./store";

function reminderHref(status: string) {
  return sectionHref("reminders", { reminders: status }, "reminders-title");
}

async function updateSettings(form: FormData) {
  "use server";
  const actor = await requireModuleAdmin();
  redirect(reminderHref(await saveReminderSettings(actor, form) ? "saved" : "invalid"));
}

async function updatePreference(expectedActor: string, form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  if (actor.id !== expectedActor) redirect(reminderHref("actor-changed"));
  redirect(reminderHref(await saveReminderPreference(actor, form.get("opt_in") === "yes") ? "saved" : "invalid"));
}

export async function RemindersSection({ actor, query }: ModuleViewProps) {
  const settings = await loadReminderSettings();
  const optedIn = actor.role === "customer" && await loadReminderPreference(actor);
  const lead = bookingLeadOptions.find(([value]) => value === settings.booking_lead_minutes)?.[1];
  const timing = <div>
    {reminderSources.booking && <p>О визите · {lead?.toLowerCase() ?? "перед началом записи"}</p>}
    {reminderSources.rental && <p>О возврате · накануне в {settings.rental_reminder_time} по местному времени</p>}
  </div>;
  return <section className={styles.section} aria-labelledby="reminders-title">
    <h2 id="reminders-title" className={styles.workTitle}>Напоминания</h2>
    {query.reminders === "saved" && <p role="status">Настройки сохранены.</p>}
    {query.reminders === "invalid" && <p role="alert">Проверьте настройки и попробуйте ещё раз.</p>}
    {query.reminders === "actor-changed" && <p role="alert">Учётная запись MAX изменилась. Проверьте согласие заново.</p>}
    <div className={styles.item}>
      {actor.role === "admin" ? <>
        <p>Напоминания получают клиенты, которые дали согласие.</p>
        <form className={styles.form} action={updateSettings}>
          <label className={styles.check}>
            <input type="checkbox" name="enabled" value="yes" defaultChecked={settings.enabled} />
            Отправлять через бота MAX
          </label>
          {reminderSources.booking && <Choices label="Когда напомнить о записи" name="booking_lead_minutes"
            initial={String(settings.booking_lead_minutes)} options={bookingLeadOptions.map(([minutes, label]) => [String(minutes), label])} />}
          {reminderSources.rental && <label>Накануне возврата по местному времени
            <input type="time" name="rental_reminder_time" defaultValue={settings.rental_reminder_time} required />
          </label>}
          <button type="submit">Сохранить</button>
        </form>
      </> : actor.role === "customer" ? <>
        <strong>{optedIn ? settings.enabled ? "Вы подписаны на напоминания в MAX" : "Подписка сохранена" : "Напоминания для вас выключены"}</strong>
        {timing}
        {!settings.enabled && <p>Когда владелец включит отправку, бот напишет только подписанным клиентам.</p>}
        <form className={styles.form} action={updatePreference.bind(null, actor.id)}>
          <label className={styles.check}>
            <input type="checkbox" name="opt_in" value="yes" defaultChecked={optedIn} />
            Получать напоминания в MAX
          </label>
          <button type="submit">Сохранить</button>
        </form>
        <nav className={styles.heroActions} aria-label="Что запланировано">
          {reminderSources.booking && <a className={styles.scheduleLink} href={sectionHref("booking", { filter: "mine" })}>Мои записи</a>}
          {reminderSources.rental && <a className={styles.scheduleLink} href={sectionHref("resources", { view: "mine" })}>Мои брони</a>}
        </nav>
      </> : <><p>{settings.enabled ? "Напоминания включены для клиентов, которые дали согласие."
        : "Отправка напоминаний в приложении отключена."}</p>{settings.enabled && timing}</>}
    </div>
  </section>;
}
