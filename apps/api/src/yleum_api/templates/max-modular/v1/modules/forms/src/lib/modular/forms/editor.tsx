"use client";

import { useRef, useState, type FormEvent } from "react";
import { conditionChoices, maxFormFields, type FormCondition, type FormField, type FormFieldKind } from "./model";
import type { FormRecord } from "./store";
import { Branding } from "./workflow-ui";
import { Choices } from "@/lib/modular/controls";
import styles from "@/app/module-app.module.css";
import ui from "./forms.module.css";

type EditorField = Omit<FormField, "options" | "priceMinor" | "tiers"> & {
  tiers?: { from: string; rubles: string }[];
  optionsText: string;
  priceRubles: string;
};
type EditorResult = { href: string } | { message: string };

const fieldLabels: Record<FormFieldKind, string> = {
  text: "Текст",
  number: "Число",
  select: "Выбор из списка",
  checkbox: "Флажок",
};

function amount(minor: number | null) {
  return minor === null ? "" : String(minor / 100).replace(".", ",");
}

function toEditorField({ options, priceMinor, tiers, ...field }: FormField): EditorField {
  return {
    ...field,
    tiers: tiers?.map((t) => ({ from: String(t.from), rubles: amount(t.minor) })),
    optionsText: options.join("\n"),
    priceRubles: amount(priceMinor),
  };
}

function optionsFor(field: EditorField) {
  const options = [
    ...new Set(
      field.optionsText
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean),
    ),
  ];
  return conditionChoices({ kind: field.kind, options });
}

function canUseCondition(field: EditorField) {
  return field.kind === "checkbox" || field.kind === "select";
}

function ConditionFields({
  field,
  prior,
  onChange,
}: {
  field: EditorField;
  prior: EditorField[];
  onChange: (condition: FormCondition | null) => void;
}) {
  const source = prior.find((other) => other.id === field.showWhen?.fieldId);
  if (!prior.length) return null;
  const options = source ? optionsFor(source) : [];
  return (
    <div className={ui.pair}>
      <Choices
        label="Когда показывать вопрос"
        name={"when-" + field.id}
        initial={source?.id ?? "always"}
        options={[
          ["always", "Всегда"],
          ...prior.map((other, index) => [other.id, other.label || "Вопрос " + (index + 1)] as const),
        ]}
        onPick={(id) => onChange(id === "always" ? null : { fieldId: id, value: "" })}
      />
      {source &&
        (options.length ? (
          <Choices
            key={source.id + JSON.stringify(options)}
            name={"condition-" + field.id}
            label="При каком ответе"
            required
            options={options}
            initial={options.some(([value]) => value === field.showWhen?.value) ? field.showWhen?.value : undefined}
            onPick={(value) => onChange({ fieldId: source.id, value })}
          />
        ) : (
          <p>Сначала добавьте варианты ответа в предыдущем вопросе.</p>
        ))}
    </div>
  );
}

function QuestionEditor({
  field,
  prior,
  calculator,
  remove,
  update,
}: {
  field: EditorField;
  prior: EditorField[];
  calculator: boolean;
  remove?: () => void;
  update: (patch: Partial<EditorField>) => void;
}) {
  const hasPrice = calculator && (field.kind === "number" || field.kind === "checkbox");
  return (
    <fieldset className={ui.question}>
      <legend>{field.label || "Новый вопрос"}</legend>
      <div className={ui.pair}>
        <label>
          Вопрос
          <input
            required
            maxLength={120}
            value={field.label}
            onChange={(event) => update({ label: event.target.value })}
          />
        </label>
        <Choices
          label="Тип ответа"
          name={`kind-${field.id}`}
          initial={field.kind}
          options={Object.entries(fieldLabels)}
          onPick={(kind) => update({ kind: kind as FormFieldKind, tiers: [], priceRubles: "" })}
        />
      </div>
      {field.kind === "select" && (
        <label>
          Варианты ответа, каждый с новой строки
          <textarea
            required
            rows={3}
            maxLength={1200}
            value={field.optionsText}
            onChange={(event) => update({ optionsText: event.target.value })}
          />
        </label>
      )}
      {hasPrice && (
        <label>
          {field.kind === "number" ? "Цена за единицу, ₽" : "Цена доплаты, ₽"}
          <input
            inputMode="decimal"
            maxLength={11}
            value={field.priceRubles}
            onChange={(event) => update({ priceRubles: event.target.value })}
          />
        </label>
      )}
      {calculator && field.kind === "number" && (
        <>
          {(field.tiers ?? []).map((tier, index) => (
            <div key={index} className={ui.pair}>
              <label>
                Начиная с количества
                <input
                  type="number"
                  min={index ? Number(field.tiers![index - 1].from) + 1 : 1}
                  max={99999}
                  required
                  value={tier.from}
                  onChange={(e) =>
                    update({ tiers: field.tiers!.map((t, i) => (i === index ? { ...t, from: e.target.value } : t)) })
                  }
                />
              </label>
              <label>
                Цена единицы, ₽
                <input
                  inputMode="decimal"
                  required
                  value={tier.rubles}
                  onChange={(e) =>
                    update({ tiers: field.tiers!.map((t, i) => (i === index ? { ...t, rubles: e.target.value } : t)) })
                  }
                />
              </label>
              <button
                type="button"
                className={styles.secondaryAction}
                onClick={() => update({ tiers: field.tiers!.filter((_, i) => i !== index) })}
              >
                Убрать диапазон
              </button>
            </div>
          ))}
          {(field.tiers?.length ?? 0) < 12 && (
            <button
              type="button"
              className={styles.secondaryAction}
              onClick={() => update({ tiers: [...(field.tiers ?? []), { from: "", rubles: "" }] })}
            >
              Добавить цену от количества
            </button>
          )}
          {!!field.tiers?.length && (
            <small>
              Укажите обычную цену и пороги по возрастанию. Цена последнего достигнутого порога применяется ко всему
              количеству.
            </small>
          )}
        </>
      )}
      <label className={styles.check}>
        <input
          type="checkbox"
          checked={field.required}
          onChange={(event) => update({ required: event.target.checked })}
        />
        Обязательный ответ
      </label>
      {!!prior.length && <ConditionFields field={field} prior={prior} onChange={(showWhen) => update({ showWhen })} />}
      {remove && (
        <button type="button" className={styles.secondaryAction} onClick={remove}>
          Удалить вопрос
        </button>
      )}
    </fieldset>
  );
}

export function FormEditor({
  form,
  calculator,
  requests,
  documents,
  saveAction,
}: {
  form: FormRecord;
  calculator: boolean;
  requests: boolean;
  documents: boolean;
  saveAction: (draft: unknown) => Promise<EditorResult>;
}) {
  const [fields, setFields] = useState(() => form.fields.map(toEditorField));
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const saving = useRef(false);
  const [uploading, setUploading] = useState(false);

  function changeQuestions(next: EditorField[]) {
    const sources = new Set(next.filter(canUseCondition).map((field) => field.id));
    setFields(
      next.map((field) =>
        field.showWhen && !sources.has(field.showWhen.fieldId) ? { ...field, showWhen: null } : field,
      ),
    );
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving.current || uploading) return;
    const data = new FormData(event.currentTarget);
    saving.current = true;
    setBusy(true);
    setMessage("");
    try {
      const result = await saveAction({
        title: data.get("title"),
        description: data.get("description"),
        fields,
        basePriceRubles: data.get("basePrice") ?? "",
        acceptsRequests: data.has("acceptsRequests"),
        published: data.has("published"),
        minimumRubles: data.get("minimum") ?? "",
        validDays: data.get("valid") ?? 0,
        retainDays: data.get("retention"),
        issuer: data.get("issuer") ?? form.issuer ?? "",
        logo: data.get("logo") ?? form.logo ?? "",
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

  return (
    <form className={styles.form} method="post" aria-busy={busy} onSubmit={submit}>
      <fieldset className={ui.fields} disabled={busy}>
        <label>
          Название формы
          <input name="title" required maxLength={120} defaultValue={form.title} />
        </label>
        <label>
          Описание для клиента
          <textarea name="description" maxLength={600} rows={2} defaultValue={form.description} />
        </label>
        {calculator && (
          <label>
            Базовая стоимость, ₽
            <input name="basePrice" inputMode="decimal" maxLength={11} defaultValue={amount(form.basePriceMinor)} />
          </label>
        )}
        {fields.map((field, index) => (
          <QuestionEditor
            key={field.id}
            field={field}
            calculator={calculator}
            prior={fields.slice(0, index).filter(canUseCondition)}
            update={(patch) =>
              changeQuestions(fields.map((other) => (other.id === field.id ? { ...other, ...patch } : other)))
            }
            remove={
              fields.length > 1 ? () => changeQuestions(fields.filter((other) => other.id !== field.id)) : undefined
            }
          />
        ))}
        <button
          type="button"
          className={styles.secondaryAction}
          disabled={fields.length >= maxFormFields}
          onClick={() =>
            setFields([
              ...fields,
              {
                id: crypto.randomUUID(),
                label: "",
                kind: "text",
                required: false,
                optionsText: "",
                priceRubles: "",
                showWhen: null,
              },
            ])
          }
        >
          Добавить вопрос
        </button>
        {calculator && (
          <fieldset className={ui.question}>
            <legend>Условия расчёта</legend>
            <label>
              Минимальная сумма, ₽
              <input name="minimum" inputMode="decimal" defaultValue={amount(form.minimumMinor || null)} />
            </label>
            <label>
              Срок предложения в днях
              <input name="valid" type="number" min={0} max={365} defaultValue={form.validDays ?? 0} />
            </label>
            <small>Ноль означает бессрочный расчёт. Новый тариф не изменит уже сохранённые сметы.</small>
          </fieldset>
        )}
        {documents && <Branding onBusy={setUploading} issuer={form.issuer ?? ""} initial={form.logo ?? ""} />}
        <label>
          Хранение отдельных ответов, дней
          <input name="retention" type="number" min={0} max={3650} defaultValue={form.retainDays ?? 0} />
          <small>
            Ноль сохраняет ответы бессрочно. Иначе новые ответы и PDF удаляются при открытии анкет после срока. Заявки и
            историю ИИ это не затрагивает.
          </small>
        </label>
        {requests && (
          <label className={styles.check}>
            <input name="acceptsRequests" type="checkbox" defaultChecked={form.acceptsRequests} />
            Принимать заявки по этой форме
          </label>
        )}
        <label className={styles.check}>
          <input name="published" type="checkbox" defaultChecked={form.published} />
          Открыть форму клиентам
        </label>
        <button data-visual-primary="" type="submit" disabled={uploading}>
          {busy ? "Сохраняем…" : "Сохранить форму"}
        </button>
      </fieldset>
      {message && (
        <p role="alert" className={ui.error}>
          {message}
        </p>
      )}
    </form>
  );
}
