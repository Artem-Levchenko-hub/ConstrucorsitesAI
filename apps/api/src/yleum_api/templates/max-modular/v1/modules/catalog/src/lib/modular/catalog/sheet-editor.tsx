"use client";
import { useState } from "react";
import { useFormState, useFormStatus } from "react-dom";
import { rubles } from "@/lib/modular/money";
import { readSheet } from "./sheet";
import styles from "@/app/module-app.module.css";

function ImportButton({ count }: { count: number }) {
  const { pending } = useFormStatus();
  return (
    <button disabled={!count || pending}>
      {pending ? "Сохраняем…" : count ? "Добавить позиции (" + count + ")" : "Добавить товары"}
    </button>
  );
}

export function ProductImport({ submit }: { submit: (previous: string, form: FormData) => Promise<string> }) {
  const [text, setText] = useState("");
  const [fileError, setFileError] = useState("");
  const [loading, setLoading] = useState(false);
  const [visible, setVisible] = useState(false);
  const [error, action] = useFormState(submit, "");
  const rows = readSheet(text, visible);
  const ready = !loading && !fileError && rows.length > 0 && rows.every((row) => row.item);
  return (
    <form className={styles.form} action={action}>
      <p>
        Выберите файл UTF-8 или вставьте до 100 строк. Столбцы по порядку — название, цена в рублях, остаток
        и, по желанию, категория.
      </p>
      <a download="catalog.csv" href={"data:text/csv;charset=utf-8," + encodeURIComponent("Капучино 250 мл;190;30;Кофе\r\nКапучино 350 мл;240;20;Кофе\r\n")}>
        Скачать пример CSV
      </a>
      <label>
        Файл CSV или TSV
        <input
          type="file"
          accept=".csv,.tsv,.txt"
          disabled={loading}
          onChange={async (event) => {
            const file = event.target.files?.[0];
            event.target.value = "";
            if (!file) return;
            setFileError("");
            setText("");
            setLoading(true);
            try {
              if (file.size > 100000) throw new Error();
              const source = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
              if (source.length > 25000) throw new Error();
              setText(source);
            } catch {
              setFileError("Проверьте кодировку UTF-8 и размер таблицы до 25 000 символов.");
            } finally {
              setLoading(false);
            }
          }}
        />
      </label>
      {fileError && <p role="alert">{fileError}</p>}
      <label>
        Строки товаров
        <textarea
          name="rows"
          required
          maxLength={25000}
          rows={5}
          placeholder={"Капучино 250 мл;190;30;Кофе\\nКапучино 350 мл;240;20;Кофе"}
          disabled={loading}
          value={text}
          onChange={(event) => {
            setFileError("");
            setText(event.target.value);
          }}
        />
        <small>
          Разделители — табуляция, точка с запятой или запятая. Если разделитель встречается в названии или
          цене, заключите поле в двойные кавычки.
        </small>
      </label>
      {text && !rows.length && <p role="alert">Вставьте от 1 до 100 строк.</p>}
      <ol className={styles.list}>
        {rows.map(({ line, name, item, error }) => (
          <li className={styles.item} key={line}>
            <strong>
              {line}. {name}
            </strong>
            <div role={error ? "alert" : undefined}>
              {item
                ? [rubles.format(item.price / 100), item.stock + " шт.", item.category]
                    .filter(Boolean)
                    .join(" · ")
                : error}
            </div>
          </li>
        ))}
      </ol>
      <label className={styles.check}>
        <input
          name="visible"
          type="checkbox"
          checked={visible}
          onChange={(e) => setVisible(e.target.checked)}
        />
        Сразу показать клиентам
      </label>
      {error && <p role="alert">{error}</p>}
      <ImportButton count={ready ? rows.length : 0} />
    </form>
  );
}
