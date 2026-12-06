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

const customerDescription = reminderSources.booking && reminderSources.rental
  ? "Бот MAX напомнит о ваших записях и возврате арендованных ресурсов."
  : reminderSources.booking ? "Бот MAX напомнит о ваших записях."
    : "Бот MAX напомнит о возврате арендованных ресурсов.";

export async function RemindersSection({ actor, query }: ModuleViewProps) {
  const settings = await loadReminderSettings();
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
          {reminderSources.booking && <label>Перед началом записи
            <select name="booking_lead_minutes" defaultValue={settings.booking_lead_minutes}>
              {bookingLeadOptions.map(([minutes, label]) => <option key={minutes} value={minutes}>{label}</option>)}
            </select>
          </label>}
          {reminderSources.rental && <label>Накануне возврата по местному времени
            <input type="time" name="rental_reminder_time" defaultValue={settings.rental_reminder_time} required />
          </label>}
          <button type="submit">Сохранить</button>
        </form>
      </> : actor.role === "customer" ? <>
        <p>{customerDescription}</p>
        {!settings.enabled && <p>Отправка напоминаний в приложении пока отключена.</p>}
        <form className={styles.form} action={updatePreference.bind(null, actor.id)}>
          <label className={styles.check}>
            <input type="checkbox" name="opt_in" value="yes" defaultChecked={await loadReminderPreference(actor)} />
            Получать напоминания в MAX
          </label>
          <button type="submit">Сохранить</button>
        </form>
      </> : <p>{settings.enabled ? "Напоминания включены для клиентов, которые дали согласие."
        : "Отправка напоминаний в приложении отключена."}</p>}
    </div>
  </section>;
}
