"use client";

import type { Draft } from "./policy";
import { Fragment, useContext, useEffect, useRef, useState, type FormEvent } from "react";
import { FormDesignContext, FormOrderContext } from "@/lib/modular/form-design-context";
import { formPages, orderedFields, orderedFormBlocks } from "@/lib/modular/interface-visual";
import visual from "@/lib/modular/interface-visual.module.css";
import { rubles } from "@/lib/modular/money";
import {
  evaluateForm,
  type FormDefinition,
  maxAnswerLength,
  quantityPattern,
  visibleFormFields,
  type FormField,
} from "./model";
import styles from "@/app/module-app.module.css";
import ui from "./forms.module.css";

export type FormResponseResult = { href: string } | { message: string; errors?: Record<string, string> };

function ResponseInput({
  field,
  answer,
  error,
  update,
}: {
  field: FormField;
  answer: string;
  error?: string;
  update: (answer: string) => void;
}) {
  const description = error ? `error-${field.id}` : undefined;
  const attributes = {
    name: field.id,
    required: field.required,
    "aria-invalid": !!error,
    "aria-describedby": description,
  };
  const prompt = (
    <span>
      {field.label}
      {field.required && <strong aria-hidden="true"> *</strong>}
    </span>
  );
  if (field.kind === "select") {
    return (
      <fieldset className={ui.options} aria-describedby={description}>
        <legend>{prompt}</legend>
        {[...field.options, ...(field.required ? [] : [""])].map((value) => (
          <label key={value}>
            <input
              {...attributes}
              type="radio"
              value={value}
              checked={answer === value}
              onChange={() => update(value)}
            />
            <span>{value || "Пропустить"}</span>
          </label>
        ))}
        {error && (
          <span id={description} className={ui.error}>
            {error}
          </span>
        )}
      </fieldset>
    );
  }
  return (
    <div className={ui.answer}>
      {field.kind === "checkbox" ? (
        <label className={styles.check}>
          <input
            {...attributes}
            type="checkbox"
            value="yes"
            checked={answer === "yes"}
            onChange={(event) => update(event.target.checked ? "yes" : "no")}
          />
          {prompt}
        </label>
      ) : (
        <label>
          {prompt}
          {field.kind === "text" && (
            <textarea
              {...attributes}
              rows={2}
              maxLength={maxAnswerLength}
              value={answer}
              onChange={(event) => update(event.target.value)}
            />
          )}
          {field.kind === "number" && (
            <input
              {...attributes}
              inputMode="decimal"
              pattern={quantityPattern}
              maxLength={8}
              value={answer}
              onChange={(event) => update(event.target.value)}
            />
          )}
        </label>
      )}
      {error && (
        <span id={description} className={ui.error}>
          {error}
        </span>
      )}
    </div>
  );
}

function LiveQuote({ definition, answers }: { definition: FormDefinition; answers: Record<string, string> }) {
  const data = new FormData();
  for (const field of definition.fields) {
    const value = answers[field.id];
    if (value && (field.kind !== "checkbox" || value === "yes")) data.set(field.id, value);
  }
  const quote = evaluateForm(definition, data, true);
  return (
    <div className={ui.quote} aria-live="polite">
      {quote.quoteMinor === null ? (
        <p>{quote.errors.form || "Заполните обязательные поля, чтобы увидеть стоимость."}</p>
      ) : (
        <>
          {quote.quoteLines?.map((line, index) => (
            <div key={index}>
              <span>
                {line.label} · {line.quantity.toLocaleString("ru-RU")} × {rubles.format(line.unitMinor / 100)}
              </span>
              <span>{rubles.format(line.totalMinor / 100)}</span>
            </div>
          ))}
          <strong data-visual-price="">Итого {rubles.format(quote.quoteMinor / 100)}</strong>
        </>
      )}
    </div>
  );
}

function AnswerFields({
  definition,
  answers,
  update,
  errors,
  priced,
}: {
  definition: FormDefinition;
  answers: Record<string, string>;
  update: (id: string, value: string) => void;
  errors: Record<string, string>;
  priced: boolean;
}) {
  return (
    <>
      {visibleFormFields(definition.fields, (id) => answers[id]).map((field) => (
        <ResponseInput
          key={field.id}
          field={field}
          answer={answers[field.id] ?? ""}
          error={errors[field.id]}
          update={(answer) => update(field.id, answer)}
        />
      ))}
      {priced && <LiveQuote definition={definition} answers={answers} />}
    </>
  );
}

export function Consultation({ definition, priced }: { definition: FormDefinition; priced: boolean }) {
  const [answers, setAnswers] = useState<Record<string, string>>({});
  return (
    <div className={styles.form}>
      <p>Можно заполнить вместе с клиентом. Ответы здесь не сохраняются.</p>
      <AnswerFields
        definition={definition}
        answers={answers}
        priced={priced}
        errors={{}}
        update={(id, value) => setAnswers((current) => ({ ...current, [id]: value }))}
      />
      <button className={styles.secondary} type="button" onClick={() => setAnswers({})}>
        Очистить ответы
      </button>
    </div>
  );
}

function body(definition: FormDefinition, answers: Record<string, string>, key: string) {
  const data = new FormData();
  data.set("submissionKey", key);
  for (const field of visibleFormFields(definition.fields, (id) => answers[id])) {
    const value = answers[field.id];
    if (value && (field.kind !== "checkbox" || value === "yes")) data.set(field.id, value);
  }
  return data;
}

export function RespondForm({
  definition,
  initial,
  priced,
  submitAction,
  saveAction,
}: {
  definition: FormDefinition;
  initial: Draft;
  priced: boolean;
  submitAction: (data: FormData) => Promise<FormResponseResult>;
  saveAction: (draft: Draft) => Promise<boolean>;
}) {
  const [draft, setDraft] = useState(initial);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");
  const [status, setStatus] = useState(
    initial.sequence
      ? "Черновик открыт"
      : Object.keys(initial.answers).length
        ? "Форма обновилась. Мы перенесли подходящие ответы. Проверьте вопросы и стоимость."
        : "",
  );
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const latest = useRef(initial.sequence);
  const { answers } = draft;
  const plan = useContext(FormDesignContext);
  const order = useContext(FormOrderContext);
  const visible = visibleFormFields(definition.fields, (id) => answers[id]);
  const groups = formPages(definition.fields, visible, plan).map(group => ({
    ...group, fields: orderedFields(definition.fields, order?.fields, group.fields),
  }));
  const pages = groups.length;
  const step = Math.min(draft.step, pages - 1);
  const last = step === pages - 1;
  const { fields: page, title, description } = groups[step];

  useEffect(() => {
    if (!draft.sequence || draft.sequence === initial.sequence) return;
    let sent = false;
    const flush = () => {
      if (sent || lock.current) return;
      sent = true;
      void saveAction(draft)
        .catch(() => false)
        .then((ok) => {
          if (latest.current === draft.sequence && !lock.current)
            setStatus(ok ? "Черновик сохранён" : "Не удалось сохранить черновик. Оставьте страницу открытой.");
        });
    };
    const hidden = () => {
      if (document.visibilityState === "hidden") flush();
    };
    const timer = setTimeout(flush, 350);
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("pagehide", flush);
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("pagehide", flush);
    };
  }, [draft, initial.sequence, saveAction]);

  function update(values: Record<string, string>, next: number) {
    const shown = visibleFormFields(definition.fields, (id) => values[id]);
    const answers = Object.fromEntries(shown.filter((q) => q.id in values).map((q) => [q.id, values[q.id]]));
    const sequence = ++latest.current;
    setDraft({ key: draft.key, sequence, step: next, answers });
    setMessage("");
    setStatus("Сохраняем черновик…");
    if (next !== step) requestAnimationFrame(() => heading.current?.focus());
  }
  function showErrors(problems: Record<string, string>, text: string) {
    const group = groups.findIndex(entry => entry.fields.some(field => problems[field.id]));
    const first = group >= 0 ? groups[group].fields.find(field => problems[field.id]) : undefined;
    if (group >= 0 && group !== step) update(answers, group);
    setErrors(problems);
    setMessage(text);
    if (first) requestAnimationFrame(() => document.getElementsByName(first.id)[0]?.focus());
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current) return;
    const data = body(definition, answers, draft.key);
    const checked = evaluateForm(definition, data, priced);
    if (page.some((q) => checked.errors[q.id]) || (last && Object.keys(checked.errors).length)) {
      showErrors(
        last
          ? checked.errors
          : Object.fromEntries(page.filter((q) => checked.errors[q.id]).map((q) => [q.id, checked.errors[q.id]])),
        checked.errors.form ?? "Проверьте выделенные ответы.",
      );
      return;
    }
    setErrors({});
    if (!last) {
      update(answers, step + 1);
      return;
    }
    lock.current = true;
    setBusy(true);
    setMessage("");
    try {
      const result = await submitAction(data);
      if ("href" in result) {
        window.location.replace(result.href);
        return;
      }
      showErrors(result.errors ?? {}, result.message);
    } catch {
      setMessage("Не получили подтверждение. Отправьте ещё раз, повторный ответ не создастся.");
    }
    lock.current = false;
    setBusy(false);
    updateAfterFailure();
  }
  function updateAfterFailure() {
    const sequence = ++latest.current;
    setDraft((current) => ({ ...current, sequence }));
  }
  const blocks = {
    fields: page.length > 0 && (
      <div className={visual.formContents} data-visual-form-fields="">
        {page.map((field) => (
          <div key={field.id}>
            <ResponseInput
              field={field}
              answer={answers[field.id] ?? ""}
              error={errors[field.id]}
              update={(value) => {
                update({ ...answers, [field.id]: value }, step);
                setErrors((prev) => ({ ...prev, [field.id]: "" }));
              }}
            />
            {priced && field.priceMinor !== null && (
              <small>
                {rubles.format(field.priceMinor / 100)} {field.kind === "number" ? "за единицу" : "дополнительно"}
                {field.tiers?.map((tier) => " · от " + tier.from + " по " + rubles.format(tier.minor / 100)).join("")}
              </small>
            )}
          </div>
        ))}
      </div>
    ),
    total: last && priced && <LiveQuote definition={definition} answers={answers} />,
    actions: <>
      {message && <p role="alert" className={ui.error}>{message}</p>}
      <div className={ui.pair} data-visual-form-actions="">
        {step > 0 && (
          <button type="button" className={styles.secondaryAction} onClick={() => {
            setErrors({});
            update(answers, step - 1);
          }}>
            Назад
          </button>
        )}
        <button data-visual-primary="" type="submit">
          {busy ? "Сохраняем…" : !last ? "Дальше" : priced ? "Рассчитать и сохранить" : "Сохранить ответ"}
        </button>
      </div>
    </>,
  };
  return (
    <form className={styles.form} data-visual-form="" noValidate aria-busy={busy} onSubmit={submit} method="post">
      <header className={title ? visual.formStep : undefined}>
        {title && pages > 1 && <small>Шаг {step + 1} из {pages}</small>}
        <h3 ref={heading} tabIndex={-1}>
          {title ?? (pages > 1 ? "Шаг " + (step + 1) + " из " + pages : "Ваши ответы")}
        </h3>
        {description && <p>{description}</p>}
      </header>
      {pages > 1 && <progress className={ui.progress} aria-label="Заполнение анкеты" value={step + 1} max={pages} />}
      <small>
        Черновик хранится 7 дней после последнего изменения. В очередь команды попадёт только отправленная заявка.
      </small>
      {!!definition.retainDays && (
        <small>
          Отдельные ответы и PDF храним {definition.retainDays} дн. Для заявок и истории ИИ срок может отличаться.
        </small>
      )}
      {priced && !!definition.validDays && <small>Сохранённая стоимость действует {definition.validDays} дн.</small>}
      {priced && !!definition.minimumMinor && (
        <small>Минимальная стоимость · {rubles.format(definition.minimumMinor / 100)}</small>
      )}
      <fieldset className={ui.fields} data-visual-form-blocks="" disabled={busy}>
        {orderedFormBlocks(order?.blocks).map(id => <Fragment key={id}>{blocks[id]}</Fragment>)}
      </fieldset>
      <small role="status">{status}</small>
    </form>
  );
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
        cache: "no-store",
        credentials: "same-origin",
        signal: AbortSignal.timeout(30000),
      });
      if (!response.ok || response.headers.get("content-type")?.split(";")[0] !== "application/pdf") {
        throw new Error("Document unavailable");
      }
      const file = await response.blob();
      if ((await file.slice(0, 5).text()) !== "%PDF-") throw new Error("Invalid document");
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
  return (
    <div>
      <button type="button" className={styles.secondary} disabled={state === "loading"} onClick={download}>
        {state === "loading" ? "Готовим PDF…" : "Скачать PDF"}
      </button>
      {state === "error" && (
        <p role="status">Не удалось скачать документ. Откройте свои ответы заново и попробуйте ещё раз.</p>
      )}
    </div>
  );
}
