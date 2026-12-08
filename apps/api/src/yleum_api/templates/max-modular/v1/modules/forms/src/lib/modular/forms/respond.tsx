"use client";

import { useRef, useState, type FormEvent } from "react";
import { rubles } from "@/lib/modular/money";
import { evaluateForm, type FormDefinition, maxAnswerLength, quantityPattern, visibleFormFields, type FormField } from "./model";
import styles from "@/app/module-app.module.css";
import ui from "./forms.module.css";

export type FormResponseResult = { href: string } | { message: string; errors?: Record<string, string> };

function ResponseInput({ field, answer, error, update }: {
  field: FormField; answer: string; error?: string; update: (answer: string) => void;
}) {
  const description = error ? `error-${field.id}` : undefined;
  const attributes = { name: field.id, required: field.required, "aria-invalid": !!error, "aria-describedby": description };
  const prompt = <span>{field.label}{field.required && <strong aria-hidden="true"> *</strong>}</span>;
  return <div className={ui.answer}>
    {field.kind === "checkbox" ? <label className={styles.check}>
      <input {...attributes} type="checkbox" value="yes" checked={answer === "yes"} onChange={event => update(event.target.checked ? "yes" : "no")} />
      {prompt}
    </label> : <label>
      {prompt}
      {field.kind === "select" && <select {...attributes} value={answer} onChange={event => update(event.target.value)}>
        <option value="">Выберите вариант</option>
        {field.options.map(option => <option key={option} value={option}>{option}</option>)}
      </select>}
      {field.kind === "text" && <textarea {...attributes} rows={2} maxLength={maxAnswerLength} value={answer}
        onChange={event => update(event.target.value)} />}
      {field.kind === "number" && <input {...attributes} inputMode="decimal" pattern={quantityPattern} maxLength={8}
        value={answer} onChange={event => update(event.target.value)} />}
    </label>}
    {error && <span id={description} className={ui.error}>{error}</span>}
  </div>;
}

function LiveQuote({ definition, answers }: { definition: FormDefinition; answers: Record<string, string> }) {
  const data = new FormData();
  for (const field of definition.fields) {
    const value = answers[field.id];
    if (value && (field.kind !== "checkbox" || value === "yes")) data.set(field.id, value);
  }
  const quote = evaluateForm(definition, data, true);
  return <div className={ui.quote} aria-live="polite">
    {quote.quoteMinor === null ? <p>{quote.errors.form || "Заполните обязательные поля, чтобы увидеть стоимость."}</p> : <>
      {quote.quoteLines?.map((line, index) => <div key={index}>
        <span>{line.label}</span><span>{rubles.format(line.totalMinor / 100)}</span>
      </div>)}
      <strong>Итого {rubles.format(quote.quoteMinor / 100)}</strong>
    </>}
  </div>;
}

function AnswerFields({ definition, answers, update, errors, priced }: {
  definition: FormDefinition; answers: Record<string, string>; update: (id: string, value: string) => void;
  errors: Record<string, string>; priced: boolean;
}) {
  return <>
    {visibleFormFields(definition.fields, id => answers[id]).map(field =>
      <ResponseInput key={field.id} field={field} answer={answers[field.id] ?? ""} error={errors[field.id]}
        update={answer => update(field.id, answer)} />)}
    {priced && <LiveQuote definition={definition} answers={answers} />}
  </>;
}

export function Consultation({ definition, priced }: { definition: FormDefinition; priced: boolean }) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  return <div className={styles.form}>
    <p>Можно заполнить вместе с клиентом. Ответы здесь не сохраняются.</p>
    <AnswerFields definition={definition} answers={answers} priced={priced} errors={{}}
      update={(id, value) => setAnswers(current => ({ ...current, [id]: value }))} />
    <button className={styles.secondary} type="button" onClick={() => setAnswers({})}>Очистить ответы</button>
  </div>;
}

export function RespondForm({ definition, submissionKey, priced, submitAction, fallbackAction }: {
  definition: FormDefinition; submissionKey: string; priced: boolean;
  submitAction: (data: FormData) => Promise<FormResponseResult>; fallbackAction: (data: FormData) => Promise<void>;
}) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const saving = useRef(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving.current) return;
    const data = new FormData(event.currentTarget);
    saving.current = true;
    setBusy(true);
    setMessage("");
    setErrors({});
    try {
      const result = await submitAction(data);
      if ("href" in result) {
        window.location.replace(result.href);
        return;
      }
      setMessage(result.message);
      setErrors(result.errors ?? {});
    } catch {
      setMessage("Связь прервалась. Повторите отправку, чтобы открыть сохранённый результат или отправить форму.");
    }
    saving.current = false;
    setBusy(false);
  }

  return <form className={styles.form} action={fallbackAction} aria-busy={busy} onSubmit={submit}>
    <fieldset className={ui.fields} disabled={busy}>
      <input type="hidden" name="submissionKey" value={submissionKey} />
      <AnswerFields definition={definition} answers={answers} errors={errors} priced={priced}
        update={(id, value) => {
          setAnswers(current => ({ ...current, [id]: value }));
          setErrors(current => ({ ...current, [id]: "" }));
        }} />
      <button type="submit">{busy ? "Сохраняем…" : priced ? "Рассчитать и сохранить" : "Сохранить ответ"}</button>
    </fieldset>
    {message && <p className={ui.error} role="alert">{message}</p>}
  </form>;
}

// Use the same authenticated transport as the other in-app requests. A native
// download can bypass the webview's fetch wrapper and silently save an error.
export function DownloadAnswer({ id }: { id: string }) {
  const running = useRef(false);
  const [state, setState] = useState<"idle" | "loading" | "error">("idle");
  async function download() {
    if (running.current) return;
    running.current = true;
    setState("loading");
    try {
      const response = await fetch(`/api/modules/documents?submission=${encodeURIComponent(id)}`, {
        cache: "no-store", credentials: "same-origin", signal: AbortSignal.timeout(30000),
      });
      if (!response.ok || response.headers.get("content-type")?.split(";")[0] !== "application/pdf") {
        throw new Error("Document unavailable");
      }
      const file = await response.blob();
      if (await file.slice(0, 5).text() !== "%PDF-") throw new Error("Invalid document");
      const url = URL.createObjectURL(file);
      try {
        const link = document.createElement("a");
        link.href = url;
        link.download = `yleum-${id}.pdf`;
        document.body.append(link);
        link.click();
        link.remove();
        setState("idle");
      } finally {
        window.setTimeout(() => URL.revokeObjectURL(url), 60000);
      }
    } catch {
      setState("error");
    } finally {
      running.current = false;
    }
  }
  return <div>
    <button type="button" className={styles.secondary} disabled={state === "loading"} onClick={download}>
      {state === "loading" ? "Готовим PDF…" : "Скачать PDF"}
    </button>
    {state === "error" && <p role="status">Не удалось скачать документ. Откройте свои ответы заново и попробуйте ещё раз.</p>}
  </div>;
}
