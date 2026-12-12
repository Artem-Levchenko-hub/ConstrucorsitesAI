import { DownloadAnswer } from "@/lib/modular/forms/respond";
import { Editor, LocalTime } from "@/lib/modular/controls";
import Link from "next/link";
import { redirect } from "next/navigation";
import styles from "@/app/module-app.module.css";
import { resolveModuleActor, requireModuleAdmin, type ModuleViewProps } from "@/lib/modular/actor";
import { HistoryPages, SubmissionDate } from "@/lib/modular/forms/view";
import { listFormDefinitions, loadOwnFormSubmission, submissionHistory } from "@/lib/modular/forms/store";
import { sectionHref } from "@/lib/modular/navigation";
import installed from "@/lib/modular/composition.json";
import { AnswerAction } from "@/lib/modular/assistant/controls";
import { TaskEditor } from "./run";
import {
  archivedAnswers,
  prepareRepeat,
  instructionHistory,
  ownTaskRuns,
  readTaskSettings,
  saveTaskSettings,
} from "./store";

async function updateTask(form: FormData) {
  "use server";
  const actor = await requireModuleAdmin();
  const saved = await saveTaskSettings(actor, form);
  redirect(sectionHref("ai_tasks", { settings: saved ? "saved" : "invalid" }));
}

async function repeat(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  const saved = actor && (await prepareRepeat(actor, form));
  redirect(
    sectionHref("ai_tasks", {
      response: String(form.get("submission")),
      repeat: saved ? "ready" : "invalid",
    }),
  );
}

export async function AiTasksSection({ actor, query }: ModuleViewProps) {
  const focus = typeof query.response === "string" ? query.response : "";
  const archive = focus ? null : await submissionHistory(actor, "ai_tasks", query.page);
  const entry = focus ? await loadOwnFormSubmission(actor, focus) : null;
  const entries = archive?.entries ?? (entry ? [entry] : []);
  const ids = entries.map((item) => item.id);
  const [config, history, versions, forms, previous] = await Promise.all([
    readTaskSettings(),
    ownTaskRuns(actor, ids),
    instructionHistory(actor),
    actor.role === "admin" ? listFormDefinitions(actor) : [],
    archivedAnswers(actor, ids),
  ]);
  const chosen = versions.find((v) => v.id === query.version);
  const source = chosen ?? config;
  return (
    <section className={styles.section} aria-labelledby="ai-tasks-title">
      <h2
        id="ai-tasks-title"
        className={
          actor.role === "customer" && (!config?.title || config.title === "ИИ по анкете")
            ? styles.srOnly
            : undefined
        }
      >
        {config?.title || "ИИ по анкете"}
      </h2>
      {actor.role === "admin" && (
        <p>
          Подключите провайдера в Yleum и откройте анкету клиентам. Каждый получит результат только по своим
          ответам.
        </p>
      )}
      {actor.role === "admin" && (
        <>
          {query.settings === "saved" && (
            <p data-visual-status="" role="status">Новые запросы получат эту инструкцию. Готовые ответы сохранены.</p>
          )}
          {query.settings === "invalid" && <p role="alert">Проверьте поля и актуальную версию инструкции.</p>}
          {chosen && (
            <p>Открыта сохранённая инструкция. Чтобы использовать её снова, сохраните новую версию.</p>
          )}
          <TaskEditor
            key={chosen?.id ?? versions[0]?.id ?? "first"}
            save={updateTask}
            revision={versions[0]?.id ?? ""}
            initial={
              source
                ? { title: source.title, instructions: source.instructions, format: source.format }
                : null
            }
            forms={forms.map((f) => ({
              id: f.id,
              title: f.title + (f.published ? "" : " · черновик"),
              fields: f.fields.map((field) => field.label),
            }))}
          />
          {versions.length > 0 && (
            <Editor label="История инструкций" title="Открыть версию">
              <ul data-visual-list="" className={styles.list}>
                {versions.map((v, n) => (
                  <li key={v.id} className={styles.item}>
                    <strong>
                      {v.title}
                      {n === 0 ? " · действует" : ""}
                    </strong>
                    <LocalTime iso={v.created_at.toISOString()} />
                    <p>{v.instructions}</p>
                    <Link className={styles.secondary} href={sectionHref("ai_tasks", { version: v.id })}>
                      Открыть для редактирования
                    </Link>
                  </li>
                ))}
              </ul>
            </Editor>
          )}
        </>
      )}
      {query.repeat === "ready" && (
        <p data-visual-status="" role="status">Предыдущий ответ сохранён. Подтвердите новый запрос ниже.</p>
      )}
      {query.repeat === "invalid" && <p role="alert">Обновите страницу и проверьте последний ответ.</p>}
      {focus && (
        <Link className={styles.secondary} href={sectionHref("ai_tasks")}>
          Все результаты
        </Link>
      )}
      {actor.id === "preview" ? (
        <div className={styles.empty}>
          <p>
            Запуск доступен в опубликованном приложении MAX после подключения провайдера ИИ-агента в Yleum.
          </p>
        </div>
      ) : actor.role !== "customer" && !entries.length ? (
        <Link className={styles.scheduleLink} href={sectionHref("forms")}>
          Перейти к анкетам
        </Link>
      ) : !config && !history.size ? (
        <div className={styles.empty}>
          <p>Задача пока недоступна. Можно сохранить ответы и вернуться к ним позже.</p>
          <Link className={styles.scheduleLink} href={sectionHref("forms", focus ? { response: focus } : {})}>
            {focus ? "Вернуться к ответам" : "Открыть анкеты"}
          </Link>
        </div>
      ) : !entries.length ? (
        <div className={styles.empty}>
          <p>{focus ? "Этот ответ недоступен." : "Сначала заполните анкету."}</p>
          <Link href={sectionHref("forms")}>Открыть анкеты</Link>
        </div>
      ) : (
        <ul className={styles.list}>
          {entries.map((entry) => {
            const run = history.get(entry.id);
            return (
              <li data-visual-card="" key={entry.id} className={styles.item}>
                <div className={styles.itemHeader}>
                  <strong>{entry.title}</strong>
                  <SubmissionDate date={entry.createdAt} />
                </div>
                {actor.role === "customer" && (
                  <Link className={styles.scheduleLink} href={sectionHref("forms", { response: entry.id })}>
                    Посмотреть ответы
                  </Link>
                )}
                <Editor label="Что получит помощник" title={entry.title}>
                  {entry.answers.map((field, index) => (
                    <div key={index}>
                      <strong>{field.label}</strong>
                      <p>{field.value}</p>
                    </div>
                  ))}
                </Editor>
                {run?.answer ? (
                  <>
                    <strong>{run.title}</strong>
                    <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{run.answer}</p>
                    {installed.install_order.includes("documents") && <DownloadAnswer id={entry.id} />}
                    {config && run.dispatch_id && (
                      <Editor label="Подготовить другой ответ" title="Новый запрос по тем же данным">
                        <form action={repeat} className={styles.form}>
                          <input type="hidden" name="submission" value={entry.id} />
                          <input type="hidden" name="dispatch" value={run.dispatch_id} />
                          <p>
                            Положим этот ответ в историю и подготовим новый запрос по текущей инструкции. На
                            следующем шаге можно подтвердить отправку провайдеру.
                          </p>
                          <label className={styles.check}>
                            <input type="checkbox" name="consent" value="yes" required />
                            Сохранить текущий ответ и перейти к подтверждению нового запроса
                          </label>
                          <button type="submit">
                            Сохранить ответ и продолжить
                          </button>
                        </form>
                      </Editor>
                    )}
                  </>
                ) : (
                  config && (
                    <AnswerAction
                      actor={actor.id}
                      id={entry.id}
                      chat={false}
                      generation={run?.generation}
                      hasRun={Boolean(run)}
                      sent={Boolean(run?.dispatch_id)}
                    />
                  )
                )}
                {previous
                  .filter((old) => old.submission_id === entry.id)
                  .map((old, n) => (
                    <Editor key={old.id} label={"Предыдущий ответ · " + (n + 1)} title={old.title}>
                      <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{old.answer}</p>
                    </Editor>
                  ))}
              </li>
            );
          })}
        </ul>
      )}
      {archive && <HistoryPages screen="ai_tasks" {...archive} />}
    </section>
  );
}
