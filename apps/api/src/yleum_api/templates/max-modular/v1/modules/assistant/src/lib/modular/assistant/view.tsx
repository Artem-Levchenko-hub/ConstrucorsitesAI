import Link from "next/link";
import { redirect } from "next/navigation";
import { resolveModuleActor, requireModuleAdmin, type ModuleViewProps } from "@/lib/modular/actor";
import { sectionHref } from "@/lib/modular/navigation";
import { Choices, Editor, LocalTime } from "@/lib/modular/controls";
import styles from "@/app/module-app.module.css";
import { AssistantChat } from "./chat";
import { AnswerAction } from "./controls";
import { chatPage, contact, createQuestion, savePolicy } from "./store";

const content = { whiteSpace: "pre-wrap", overflowWrap: "anywhere" } as const;
async function save(actor: string, text: string, forward: boolean) {
  "use server";
  const viewer = await resolveModuleActor();
  if (!viewer || viewer.id !== actor || typeof forward !== "boolean") return null;
  return createQuestion(viewer, text, forward);
}
async function edit(form: FormData) {
  "use server";
  const saved = await savePolicy(await requireModuleAdmin(), form);
  redirect(sectionHref("assistant", { result: saved ? "saved" : "stale" }));
}
async function respond(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  const saved = actor && (await contact(actor, form));
  redirect(sectionHref("assistant", { result: saved ? "saved" : "stale" }));
}

export async function AssistantSection({ actor, query }: ModuleViewProps) {
  const answered = query.queue === "answered";
  const page = typeof query.page === "string" && /^\d{1,6}$/.test(query.page) ? Number(query.page) : 0;
  const link = (done: boolean, n = 0) =>
    sectionHref("assistant", { queue: done ? "answered" : "open", page: String(n) });
  const history =
    typeof query.history === "string" && /^\d{1,6}$/.test(query.history) ? Number(query.history) : 0;
  const historyLink = (n: number) => sectionHref("assistant", { history: String(n) }, "conversation");
  const { turns, older, inbox, allowed, admin, days } = await chatPage(actor, answered, page, history);
  return (
    <section className={styles.section} aria-labelledby="assistant-title">
      <h2 id="assistant-title">{allowed ? "Помощник и вопросы клиентов" : "Задать вопрос"}</h2>
      {query.result === "saved" && <p data-visual-status="" role="status">Готово</p>}
      {query.result === "stale" && (
        <p role="alert">Проверьте данные. Возможно, другой сотрудник уже ответил или изменил настройки.</p>
      )}
      {admin && (
        <>
          <div className={styles.itemHeader}>
            <strong>
              Запросы сегодня · {admin.used}
              {admin.config.daily !== null ? " из " + admin.config.daily : ""}
            </strong>
            <Editor label="Настроить" title="Помощник">
              <form className={styles.form} action={edit}>
                <input type="hidden" name="revision" value={admin.config.revision} />
                <p>Провайдера, ключ и роль помощника задайте в Yleum в разделе «Модули и интеграции».</p>
                <label>
                  Что помощнику нужно знать
                  <textarea
                    name="knowledge"
                    rows={7}
                    maxLength={8000}
                    defaultValue={admin.config.knowledge}
                    placeholder="Адрес, часы работы, условия доставки и возврата"
                  />
                  <small>
                    Только сведения для клиентов. Не добавляйте пароли или личные данные. Обновления действуют
                    для новых вопросов.
                  </small>
                </label>
                <label>
                  Запросов в сутки на всё приложение
                  <input
                    type="number"
                    min={0}
                    max={1000000}
                    name="daily"
                    defaultValue={admin.config.daily ?? ""}
                    placeholder="Без дополнительного лимита"
                  />
                </label>
                <label>
                  Из них на одного человека
                  <input
                    type="number"
                    min={0}
                    max={1000000}
                    name="personal"
                    defaultValue={admin.config.personal ?? ""}
                  />
                </label>
                <small>
                  Считаем обращения к модели из чата и анкет с 00:00 UTC, включая запросы без подтверждённого
                  ответа. Цена зависит от тарифа провайдера. Пустое поле снимает этот лимит, ноль
                  останавливает новые обращения.
                </small>
                <Choices
                  name="days"
                  label="Хранить переписку и вопросы сотрудникам"
                  initial={String(admin.config.days)}
                  options={[
                    ["1", "Сутки"],
                    ["7", "Неделя"],
                    ["30", "30 дней"],
                    ["90", "90 дней"],
                  ]}
                />
                <small>
                  Срок отсчитывается от вопроса. При сокращении старая переписка удалится. На результаты анкет
                  и хранение у провайдера настройка не влияет.
                </small>
                <button>Сохранить настройки</button>
              </form>
            </Editor>
          </div>
        </>
      )}
      {allowed && (
        <>
          <nav className={styles.tools} aria-label="Обращения">
            <Link className={answered ? styles.secondary : styles.primary} href={link(false)}>
              Ждут ответа
            </Link>
            <Link className={answered ? styles.primary : styles.secondary} href={link(true)}>
              С ответом
            </Link>
          </nav>
          {!inbox.length && <p>{answered ? "Ответов здесь пока нет." : "Новых вопросов для команды нет."}</p>}
          {inbox.slice(0, 20).map((t) => (
            <article data-visual-card="" key={t.id} className={styles.item}>
              <div><LocalTime iso={t.forwarded.toISOString()} /></div>
              <strong style={content}>{t.question}</strong>
              {t.reply ? (
                <p style={content}>{t.reply}</p>
              ) : (
                <form className={styles.form} action={respond}>
                  <input type="hidden" name="id" value={t.id} />
                  <label>
                    Ответ в приложении
                    <textarea name="reply" required maxLength={4000} />
                  </label>
                  <input type="hidden" name="op" value="answer" />
                  <button data-visual-primary="" type="submit">
                    Ответить клиенту
                  </button>
                </form>
              )}
            </article>
          ))}
          {page > 0 && <Link href={link(answered, page - 1)}>Назад</Link>}
          {inbox.length > 20 && <Link href={link(answered, page + 1)}>Дальше</Link>}
        </>
      )}
      {actor.id === "preview" ? (
        <p>Для обращения откройте приложение в MAX. Переданные команде вопросы появятся здесь.</p>
      ) : (
        <>
          <div className={styles.itemHeader} id="conversation">
            {allowed && <h3>Моя переписка</h3>}
            {history === 0 && turns.length > 0 && <a href="#question">К новому вопросу ↓</a>}
            {history > 0 && <Link href={historyLink(0)}>К последним сообщениям</Link>}
          </div>
          {turns.length > 0 && (
            <Editor label="Очистить историю" title="Удалить всю переписку?">
              <form action={respond} className={styles.form}>
                <input type="hidden" name="op" value="clear" />
                <p>
                  Удалятся и переданные сотрудникам вопросы. Это не отменит уже отправленные запросы к модели.
                </p>
                <input type="hidden" name="confirm" value="yes" />
                <button type="submit">
                  Удалить мою переписку
                </button>
              </form>
            </Editor>
          )}
          {older && (
            <Link className={styles.secondary} href={historyLink(history + 1)}>
              Более ранние вопросы
            </Link>
          )}
          {turns.map((t) => (
            <article data-visual-card="" key={t.id} className={styles.item}>
              <LocalTime iso={t.created_at.toISOString()} />
              <strong style={content}>{t.question}</strong>
              {t.answer ? (
                <p style={content}>{t.answer}</p>
              ) : (
                (!t.shared || t.sent) && <AnswerAction actor={actor.id} id={t.id} chat sent={t.sent} />
              )}
              {t.reply ? (
                <>
                  <strong>Ответ сотрудника</strong>
                  <p style={content}>{t.reply}</p>
                </>
              ) : t.shared ? (
                <p>
                  Передано сотруднику. <a href={historyLink(history)}>Обновить переписку</a>
                </p>
              ) : (
                <form action={respond}>
                  <input type="hidden" name="id" value={t.id} />
                  <input type="hidden" name="op" value="forward" />
                  <button type="submit" className={styles.secondaryAction}>
                    Передать этот вопрос сотруднику
                  </button>
                </form>
              )}
            </article>
          ))}
          {history > 0 ? (
            <Link href={historyLink(history - 1)}>Более новые вопросы</Link>
          ) : (
            <div id="question">
              <AssistantChat key={actor.id} actor={actor.id} days={days} save={save} />
            </div>
          )}
        </>
      )}
    </section>
  );
}
