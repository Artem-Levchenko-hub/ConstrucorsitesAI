import { DownloadAnswer } from "@/lib/modular/forms/respond";
import { Choices } from "@/lib/modular/controls";
import Link from "next/link";
import { redirect } from "next/navigation";
import styles from "@/app/module-app.module.css";
import { requireModuleAdmin, type ModuleViewProps } from "@/lib/modular/actor";
import { HistoryPages, SubmissionDate } from "@/lib/modular/forms/view";
import { loadOwnFormSubmission, submissionHistory } from "@/lib/modular/forms/store";
import { sectionHref } from "@/lib/modular/navigation";
import installed from "@/lib/modular/composition.json";
import { RunFormTask } from "./run";
import { ownTaskRuns, readTaskSettings, saveTaskSettings } from "./store";

async function updateTask(form: FormData) {
  "use server";
  const actor = await requireModuleAdmin();
  const saved = await saveTaskSettings(actor, form);
  redirect(sectionHref("ai_tasks", { settings: saved ? "saved" : "invalid" }));
}

export async function AiTasksSection({ actor, query }: ModuleViewProps) {
  const focus = typeof query.response === "string" ? query.response : "";
  const archive = focus ? null : await submissionHistory(actor, "ai_tasks", query.page);
  const entry = focus ? await loadOwnFormSubmission(actor, focus) : null;
  const entries = archive?.entries ?? (entry ? [entry] : []);
  const [config, history] = await Promise.all([
    readTaskSettings(), ownTaskRuns(actor, entries.map(item => item.id)),
  ]);
  return <section className={styles.section} aria-labelledby="ai-tasks-title">
    <h2 id="ai-tasks-title" className={actor.role === "customer" && (!config?.title || config.title === "ИИ по анкете") ? styles.srOnly : undefined}>
      {config?.title || "ИИ по анкете"}
    </h2>
    {actor.role === "admin" && <p>Подключите провайдера в Yleum и откройте анкету клиентам. Каждый получит результат только по своим ответам.</p>}
    {actor.role === "admin" && <form action={updateTask} className={styles.form}>
      <label>Название задачи<input name="title" defaultValue={config?.title} maxLength={100} required /></label>
      <label>Что сделать по ответам<textarea name="instructions" defaultValue={config?.instructions}
        placeholder="Например, составить меню с учётом порций и исключённых продуктов" maxLength={1400} required /></label>
      <Choices label="Формат ответа" name="format" initial={config?.format ?? "text"}
        options={[["text", "Свободный текст"], ["meal_plan", "Меню на 30 дней"]]} />
      <button type="submit">Сохранить задачу</button>
      {query.settings === "saved" && <p role="status">Задача сохранена</p>}
      {query.settings === "invalid" && <p role="alert">Укажите название и инструкцию для задачи</p>}
    </form>}
    {focus && <Link className={styles.secondary} href={sectionHref("ai_tasks")}>Все результаты</Link>}
    {actor.id === "preview" ? <div className={styles.empty}>
      <p>Запуск доступен в опубликованном приложении MAX после подключения провайдера ИИ-агента в Yleum.</p>
    </div> : actor.role !== "customer" && !entries.length ? <Link className={styles.scheduleLink} href={sectionHref("forms")}>Перейти к анкетам</Link> : !config && !history.size ? <div className={styles.empty}>
      <p>Задача пока недоступна. Можно сохранить ответы и вернуться к ним позже.</p>
      <Link className={styles.scheduleLink} href={sectionHref("forms", focus ? { response: focus } : {})}>
        {focus ? "Вернуться к ответам" : "Открыть анкеты"}
      </Link>
    </div>
      : !entries.length ? <div className={styles.empty}>
        <p>{focus ? "Этот ответ недоступен." : "Сначала заполните анкету."}</p><Link href={sectionHref("forms")}>Открыть анкеты</Link>
      </div> : <ul className={styles.list}>{entries.map(entry => {
        const run = history.get(entry.id);
        return <li key={entry.id} className={styles.item}>
          <div className={styles.itemHeader}><strong>{entry.title}</strong><SubmissionDate date={entry.createdAt} /></div>
          {actor.role === "customer" && <Link className={styles.scheduleLink}
            href={sectionHref("forms", { response: entry.id })}>Посмотреть ответы</Link>}
          {run?.answer ? <>
            <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{run.answer}</p>
            {installed.install_order.includes("documents") && <DownloadAnswer id={entry.id} />}
          </> : config && <RunFormTask actor={actor.id} submission={entry.id} />}
        </li>;
      })}</ul>}
    {archive && <HistoryPages screen="ai_tasks" {...archive} />}
  </section>;
}
