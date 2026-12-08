"use client";
import { useState } from "react";
import { useFormState, useFormStatus } from "react-dom";
import { rubles } from "@/lib/modular/money";
import { readSheet } from "./sheet";
import styles from "@/app/module-app.module.css";

function ImportButton({count}:{count:number}) {
  const {pending} = useFormStatus();
  return <button disabled={!count || pending}>{pending ? "Сохраняем…" : count ? "Добавить позиции ("+count+")" : "Добавить товары"}</button>;
}

export function ProductImport({ submit }: { submit: (previous:string, form:FormData) => Promise<string> }) {
  const [text, setText] = useState("");
  const [visible, setVisible] = useState(false);
  const [error, action] = useFormState(submit, "");
  const rows = readSheet(text, visible);
  const ready = rows.length > 0 && rows.every(row => row.item);
  return <form className={styles.form} action={action}>
    <p>Скопируйте до 100 строк из таблицы без заголовков. Столбцы по порядку — название, цена в рублях, остаток и, по желанию, категория.</p>
    <label>Строки товаров<textarea name="rows" required maxLength={25000} rows={5}
      placeholder={"Капучино 250 мл;190;30;Кофе\\nКапучино 350 мл;240;20;Кофе"}
      value={text} onChange={event => setText(event.target.value)} />
      <small>Разделяйте столбцы табуляцией или точкой с запятой.</small></label>
    {text && !rows.length && <p role="alert">Вставьте от 1 до 100 строк.</p>}
    <ol className={styles.list}>{rows.map(({line,name,item,error}) =>
      <li className={styles.item} key={line}><strong>{line}. {name}</strong>
        <div role={error ? "alert" : undefined}>{item ? [rubles.format(item.price/100), item.stock+" шт.",item.category].filter(Boolean).join(" · ") : error}</div></li>)}</ol>
    <label className={styles.check}><input name="visible" type="checkbox" checked={visible} onChange={e => setVisible(e.target.checked)} />
      Сразу показать клиентам</label>
    {error && <p role="alert">{error}</p>}
    <ImportButton count={ready ? rows.length : 0} />
  </form>;
}
