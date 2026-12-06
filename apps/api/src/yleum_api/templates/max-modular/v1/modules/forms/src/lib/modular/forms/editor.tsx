"use client";

import { useRef, useState, type FormEvent } from "react";
import { conditionChoices, maxFormFields, type FormCondition, type FormField, type FormFieldKind } from "./model";
import type { FormRecord } from "./store";
import styles from "@/app/module-app.module.css";
import ui from "./forms.module.css";

type EditorField = Omit<FormField, "options" | "priceMinor"> & { optionsText: string; priceRubles: string };
type EditorResult = { href: string } | { message: string };

const fieldLabels: Record<FormFieldKind, string> = {
  text: "Текст", number: "Число", select: "Выбор из списка", checkbox: "Флажок",
};

function amount(minor: number | null) {
  return minor === null ? "" : String(minor / 100).replace(".", ",");
}

function toEditorField({ options, priceMinor, ...field }: FormField): EditorField {
  return { ...field, optionsText: options.join("\n"), priceRubles: amount(priceMinor) };
}

function optionsFor(field: EditorField) {
  const options = [...new Set(field.optionsText.split(/\r?\n/).map(line => line.trim()).filter(Boolean))];
  return conditionChoices({ kind: field.kind, options });
}

function canUseCondition(field: EditorField) {
  return field.kind === "checkbox" || field.kind === "select";
}

function ConditionFields({ field, prior, onChange }: {
  field: EditorField; prior: EditorField[]; onChange: (condition: FormCondition | null) => void;
}) {
  const source = prior.find(other => other.id === field.showWhen?.fieldId);
  return <div className={ui.pair}>
    <label>Когда показывать вопрос
      <select value={source?.id ?? ""} onChange={event => {
        const selected = prior.find(other => other.id === event.target.value);
        onChange(selected ? { fieldId: selected.id, value: "" } : null);
      }}>
        <option value="">Всегда</option>
        {prior.map((other, index) => <option key={other.id} value={other.id}>{other.label || `Вопрос ${index + 1}`}</option>)}
      </select>
    </label>
    {source && <label>Ответ на предыдущий вопрос
      <select required value={field.showWhen?.value} onChange={event => onChange({ fieldId: source.id, value: event.target.value })}>
        <option value="">Выберите ответ</option>
        {optionsFor(source).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
    </label>}
  </div>;
}

function QuestionEditor({ field, prior, calculator, remove, update }: {
  field: EditorField; prior: EditorField[]; calculator: boolean;
  remove?: () => void; update: (patch: Partial<EditorField>) => void;
}) {
  const hasPrice = calculator && (field.kind === "number" || field.kind === "checkbox");
  return <fieldset className={ui.question}>
    <legend>{field.label || "Новый вопрос"}</legend>
    <div className={ui.pair}>
      <label>Вопрос
        <input required maxLength={120} value={field.label} onChange={event => update({ label: event.target.value })} />
      </label>
      <label>Тип ответа
        <select value={field.kind} onChange={event => update({ kind: event.target.value as FormFieldKind, priceRubles: "" })}>
          {Object.entries(fieldLabels).map(([kind, label]) => <option key={kind} value={kind}>{label}</option>)}
        </select>
      </label>
    </div>
    {field.kind === "select" && <label>Варианты ответа, каждый с новой строки
      <textarea required rows={3} maxLength={1200} value={field.optionsText} onChange={event => update({ optionsText: event.target.value })} />
    </label>}
    {hasPrice && <label>{field.kind === "number" ? "Цена за единицу, ₽" : "Цена доплаты, ₽"}
      <input inputMode="decimal" maxLength={11} value={field.priceRubles} onChange={event => update({ priceRubles: event.target.value })} />
    </label>}
    <label className={styles.check}>
      <input type="checkbox" checked={field.required} onChange={event => update({ required: event.target.checked })} />Обязательный ответ
    </label>
    {!!prior.length && <ConditionFields field={field} prior={prior} onChange={showWhen => update({ showWhen })} />}
    {remove && <button type="button" className={styles.secondaryAction} onClick={remove}>Удалить вопрос</button>}
  </fieldset>;
}

export function FormEditor({ form, calculator, requests, saveAction }: {
  form: FormRecord; calculator: boolean; requests: boolean; saveAction: (draft: unknown) => Promise<EditorResult>;
}) {
  const [fields, setFields] = useState(() => form.fields.map(toEditorField));
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const saving = useRef(false);

  function changeQuestions(next: EditorField[]) {
    const sources = new Set(next.filter(canUseCondition).map(field => field.id));
    setFields(next.map(field => field.showWhen && !sources.has(field.showWhen.fieldId)
      ? { ...field, showWhen: null } : field));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving.current) return;
    const data = new FormData(event.currentTarget);
    saving.current = true;
    setBusy(true);
    setMessage("");
    try {
      const result = await saveAction({
        title: data.get("title"), description: data.get("description"), fields,
        basePriceRubles: data.get("basePrice") ?? "", acceptsRequests: data.has("acceptsRequests"),
        published: data.has("published"),
      });
      if ("href" in result) {
        window.location.replace(result.href);
        return;
      }
      setMessage(result.message);
    } catch {
      setMessage("Связь прервалась. Проверьте её и попробуйте ещё раз.");
    }
    saving.current = false;
    setBusy(false);
  }

  return <form className={styles.form} method="post" aria-busy={busy} onSubmit={submit}>
    <fieldset className={ui.fields} disabled={busy}>
      <label>Название формы<input name="title" required maxLength={120} defaultValue={form.title} /></label>
      <label>Описание для клиента<textarea name="description" maxLength={600} rows={2} defaultValue={form.description} /></label>
      {calculator && <label>Базовая стоимость, ₽
        <input name="basePrice" inputMode="decimal" maxLength={11} defaultValue={amount(form.basePriceMinor)} />
      </label>}
      {fields.map((field, index) => <QuestionEditor key={field.id} field={field} calculator={calculator}
        prior={fields.slice(0, index).filter(canUseCondition)}
        update={patch => changeQuestions(fields.map(other => other.id === field.id ? { ...other, ...patch } : other))}
        remove={fields.length > 1 ? () => changeQuestions(fields.filter(other => other.id !== field.id)) : undefined} />)}
      <button type="button" className={styles.secondaryAction} disabled={fields.length >= maxFormFields}
        onClick={() => setFields([...fields, {
          id: crypto.randomUUID(), label: "", kind: "text", required: false, optionsText: "", priceRubles: "", showWhen: null,
        }])}>Добавить вопрос</button>
      {requests && <label className={styles.check}>
        <input name="acceptsRequests" type="checkbox" defaultChecked={form.acceptsRequests} />Принимать заявки по этой форме
      </label>}
      <label className={styles.check}>
        <input name="published" type="checkbox" defaultChecked={form.published} />Открыть форму клиентам
      </label>
      <button type="submit">{busy ? "Сохраняем…" : "Сохранить форму"}</button>
    </fieldset>
    {message && <p role="alert" className={ui.error}>{message}</p>}
  </form>;
}
