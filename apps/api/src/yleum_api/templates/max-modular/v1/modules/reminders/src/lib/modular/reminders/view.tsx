import { Choices } from "@/lib/modular/controls";
import { redirect } from "next/navigation";
import { requireModuleAdmin, resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { sectionHref } from "@/lib/modular/navigation";
import styles from "@/app/module-app.module.css";
import {
  bookingLeadOptions, loadReminderPreference, loadReminderSettings, reminderSources,
  deliveryLog, retryReminder, subscribed, saveReminderPreference, saveReminderSettings,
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
  const mode = form.get("preference");
  if (mode !== "off" && mode !== "timed" && mode !== "changes") redirect(reminderHref("invalid"));
  redirect(reminderHref(await saveReminderPreference(actor, mode !== "off", mode === "changes") ? "saved" : "invalid"));
}

export async function RemindersSection({ actor, query }: ModuleViewProps) {
  const settings = await loadReminderSettings();
  const optedIn = await loadReminderPreference(actor);
  const changes = optedIn && await subscribed(actor);
  const timed = reminderSources.booking || reminderSources.rental;
  const events = [
    reminderSources.booking && "предложениях переноса, изменениях и отмене записи",
    reminderSources.orders && "готовности и отмене заказа",
  ].filter(Boolean).join(", ");
  const preference = changes ? "changes" : optedIn && timed ? "timed" : "off";
  const lead = bookingLeadOptions.find(([value]) => value === settings.booking_lead_minutes)?.[1];
  const timing = <div>
    {reminderSources.booking && <p>О визите · {lead?.toLowerCase() ?? "перед началом записи"}</p>}
    {reminderSources.rental && <p>О возврате · накануне в {settings.rental_reminder_time} по местному времени</p>}
  </div>;
  return <section className={styles.section} aria-labelledby="reminders-title">
    <h2 id="reminders-title" className={styles.workTitle}>Напоминания</h2>
    {query.reminders === "saved" && <p data-visual-status="" role="status">Настройки сохранены.</p>}
    {query.reminders === "invalid" && <p role="alert">Проверьте настройки и попробуйте ещё раз.</p>}
    {query.reminders === "actor-changed" && <p role="alert">Учётная запись MAX изменилась. Проверьте согласие заново.</p>}
    <div data-visual-card="" className={styles.item}>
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
          <button data-visual-primary="" type="submit">Сохранить</button>
        </form>
      </> : actor.role === "customer" ? <>
        <strong data-visual-status="">{preference !== "off" ? settings.enabled ? "Вы подписаны на напоминания в MAX" : "Подписка сохранена" : "Напоминания для вас выключены"}</strong>
        {timing}
        {!settings.enabled && <p>Когда владелец включит отправку, бот напишет только подписанным клиентам.</p>}
        {events && <p>Дополнительно бот может сообщать о {events}.</p>}
        <form key={preference} className={styles.form} action={updatePreference.bind(null, actor.id)}>
          <Choices label="Что присылать в MAX" name="preference" initial={preference}
            options={[
              ["off","Ничего"],
              ...(timed ? [["timed","Только напоминания по времени"] as const] : []),
              ...(events ? [["changes",timed ? "Напоминания и изменения" : "Изменения заказа"] as const] : []),
            ]} />
          <button data-visual-primary="" type="submit">Сохранить</button>
        </form>
        <nav className={styles.heroActions} aria-label="Что запланировано">
          {reminderSources.booking && <a className={styles.scheduleLink} href={sectionHref("booking", { filter: "mine" })}>Мои записи</a>}
          {reminderSources.rental && <a className={styles.scheduleLink} href={sectionHref("resources", { view: "mine" })}>Мои брони</a>}
        </nav>
      </> : <><p>{settings.enabled ? "Напоминания включены для клиентов, которые дали согласие."
        : "Отправка напоминаний в приложении отключена."}</p>{settings.enabled && timing}</>}
    </div>
    {actor.role !== "customer" && optedIn && <form className={styles.form} action={updatePreference.bind(null,actor.id)}>
      <p>Для вашего личного аккаунта осталась клиентская подписка. Её можно отключить отдельно.</p>
      <input type="hidden" name="preference" value="off" />
      <button type="submit">Отписаться от личных уведомлений</button>
    </form>}
    {actor.role==="admin" && <DeliveryHistory status={query.reminders} />}
  </section>;
}


const labels:Record<string,string>={booking:"Перед визитом",rental:"Возврат аренды",offer:"Предложен перенос",moved:"Визит перенесён",visit_cancelled:"Визит отменён",ready:"Заказ готов",order_cancelled:"Заказ отменён"};
async function retry(form:FormData) {
  "use server";
  redirect(reminderHref(await retryReminder(await requireModuleAdmin(),String(form.get("claim")))?"retry":"stale"));
}
async function DeliveryHistory({status}:{status:unknown}) {
  const rows=await deliveryLog();
  return <section><h3>Отправка в MAX</h3>
    {status==="retry" && <p data-visual-status="" role="status">Повтор поставлен в очередь. Перед отправкой ещё раз проверим срок и согласие клиента.</p>}
    {status==="stale" && <p role="status">Повтор уже недоступен. Проверьте текущий статус.</p>}
    {!rows.length ? <p>Здесь появятся последние 50 попыток отправки.</p> : rows.map(row=>
      <article data-visual-card="" key={row.claim} className={styles.item}>
        <strong>{labels[row.kind]} · № {row.subject}</strong>
        <small>{row.at.toLocaleString("ru-RU",{timeZone:"Europe/Moscow"})} МСК</small>
        <p>{row.sent_at?"MAX принял сообщение":row.reason==="token"?"Проверьте доступ бота в Yleum.":row.reason==="rejected"?"MAX отклонил сообщение. Проверьте доступ к чату.":row.reason==="expired"?"Сообщение потеряло актуальность или истёк срок отправки.":"Подтверждения от MAX пока нет. Повтор отключён, чтобы клиент не получил дубль."}</p>
        {row.retry && <form action={retry}>
          <input type="hidden" name="claim" value={row.claim}/><button type="submit">Проверить и повторить</button>
        </form>}
      </article>)}
  </section>;
}
