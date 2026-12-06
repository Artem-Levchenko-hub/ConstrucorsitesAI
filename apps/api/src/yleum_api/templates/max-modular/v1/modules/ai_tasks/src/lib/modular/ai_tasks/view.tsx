import Link from "next/link";
import { redirect } from "next/navigation";
import styles from "@/app/module-app.module.css";
import { requireModuleAdmin, type ModuleViewProps } from "@/lib/modular/actor";
import { listOwnFormSubmissions } from "@/lib/modular/forms/store";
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
  const [config, entries, history] = await Promise.all([
    readTaskSettings(), listOwnFormSubmissions(actor), ownTaskRuns(actor),
  ]);
  return <section className={styles.section} aria-labelledby="ai-tasks-title">
    <h2 id="ai-tasks-title">{config?.title ?? "ИИ по анкете"}</h2>
    {actor.role === "admin" && <form action={updateTask} className={styles.form}>
      <label>Название задачи<input name="title" defaultValue={config?.title} maxLength={100} required /></label>
      <label>Что сделать по ответам<textarea name="instructions" defaultValue={config?.instructions}
        placeholder="Например, составить меню с учётом порций и исключённых продуктов" maxLength={1400} required /></label>
      <label>Результат<select name="format" defaultValue={config?.format ?? "text"}>
        <option value="text">Текст</option>
        <option value="meal_plan">Меню на 30 дней</option>
      </select></label>
      <button type="submit">Сохранить задачу</button>
      {query.settings === "saved" && <p role="status">Задача сохранена</p>}
      {query.settings === "invalid" && <p role="alert">Укажите название и инструкцию для задачи</p>}
    </form>}
    {actor.id === "preview" ? <div className={styles.empty}>
      <p>Запуск доступен в опубликованном приложении MAX после подключения провайдера ИИ-агента в Yleum.</p>
    </div> : !config && !history.size ? <div className={styles.empty}><p>Владелец ещё настраивает задачу.</p></div>
      : !entries.length ? <div className={styles.empty}>
        <p>Сначала заполните анкету.</p><Link href={sectionHref("forms")}>Открыть анкеты</Link>
      </div> : <ul>{entries.map(entry => {
        const run = history.get(entry.id);
        return <li key={entry.id}>
          <strong>{entry.title}</strong>
          {run?.answer ? <>
            <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{run.answer}</p>
            {installed.install_order.includes("documents") && <a
              href={`/api/modules/documents?submission=${encodeURIComponent(entry.id)}`} download>Скачать PDF</a>}
          </> : config && <RunFormTask actor={actor.id} submission={entry.id} />}
        </li>;
      })}</ul>}
  </section>;
}
