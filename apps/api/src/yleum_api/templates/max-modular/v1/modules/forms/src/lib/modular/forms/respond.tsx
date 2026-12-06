"use client";

import { useRef, useState, type FormEvent } from "react";
import { maxAnswerLength, quantityPattern, visibleFormFields, type FormField } from "./model";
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

export function RespondForm({ fields, submissionKey, priced, submitAction, fallbackAction }: {
  fields: FormField[]; submissionKey: string; priced: boolean;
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
      {visibleFormFields(fields, id => answers[id]).map(field =>
        <ResponseInput key={field.id} field={field} answer={answers[field.id] ?? ""} error={errors[field.id]}
          update={answer => setAnswers(current => ({ ...current, [field.id]: answer }))} />)}
      <button type="submit">{busy ? "Сохраняем…" : priced ? "Рассчитать и сохранить" : "Сохранить ответ"}</button>
    </fieldset>
    {message && <p className={ui.error} role="alert">{message}</p>}
  </form>;
}
