"use client";

import { useState } from "react";
import { Choices } from "@/lib/modular/controls";
import styles from "@/app/module-app.module.css";
import type { TaskSettings } from "./store";

export function TaskEditor({
  initial,
  revision,
  save,
  forms,
}: {
  initial: TaskSettings | null;
  revision: string;
  save: (form: FormData) => Promise<void>;
  forms: { id: string; title: string; fields: string[] }[];
}) {
  const [format, setFormat] = useState<string>(initial?.format ?? "text");
  const [title, setTitle] = useState(initial?.title ?? "");
  const [selected, setSelected] = useState(forms[0]?.id);
  const form = forms.find((item) => item.id === selected);
  return (
    <form className={styles.form} action={save}>
      <input type="hidden" name="revision" value={revision} />
      <label>
        Как назвать результат
        <input
          name="title"
          value={title}
          onChange={(event) => setTitle(event.target.value)}
          maxLength={100}
          required
          placeholder="Например, рекомендации по уходу"
        />
      </label>
      {form ? (
        <>
          <Choices
            name="sample"
            label="Откуда берутся данные"
            initial={form.id}
            onPick={setSelected}
            options={forms.map((f) => [f.id, f.title])}
          />
          <small>
            Задача общая для всех анкет. Выбирая анкету здесь, вы смотрите её поля. Провайдер получит название
            и сохранённые ответы клиента.
          </small>
          <ul>
            {form.fields.map((field, index) => (
              <li key={index}>{field}</li>
            ))}
          </ul>
        </>
      ) : (
        <p>Сначала добавьте анкету, чтобы увидеть поля для ответа.</p>
      )}
      <label>
        Что сделать по ответам
        <textarea
          name="instructions"
          defaultValue={initial?.instructions}
          rows={5}
          placeholder="Например, предложи три варианта с учётом предпочтений и объясни выбор"
          maxLength={1400}
          required
        />
      </label>
      <Choices
        label="Формат ответа"
        name="format"
        initial={format}
        onPick={setFormat}
        options={[
          ["text", "Свободный текст"],
          ["meal_plan", "Меню на 30 дней"],
        ]}
      />
      <article className={styles.item}>
        <small>Пример оформления без обращения к модели</small>
        <strong>{title || "Ваш результат"}</strong>
        {format === "meal_plan" ? (
          <>
            <b>День 1 из 30</b>
            <p>
              Завтрак · Каша с ягодами
              <br />
              Обед · Овощной суп
              <br />
              Ужин · Рис с овощами
            </p>
          </>
        ) : (
          <p>
            По вашим ответам подойдёт индивидуальная консультация. Вы предпочитаете вечернее время и хотите
            обсудить вопросы лично.
          </p>
        )}
      </article>
      <button data-visual-primary="">Сохранить для новых запросов</button>
    </form>
  );
}
