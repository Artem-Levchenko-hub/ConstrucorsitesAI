import { useState } from "react";
import type { ComposerRole, ModuleId } from "@/lib/max-composer";
import styles from "./max-module-composer.module.css";

type Response = { id: number; answer: string; total?: number; status: "Черновик" | "Получена" | "В работе" | "Готово" };

export function useAddonDemo() {
  const [answer, setAnswer] = useState("");
  const [units, setUnits] = useState(1);
  const [rate, setRate] = useState(500);
  const [entries, setEntries] = useState<Response[]>([]);
  const [reserved, setReserved] = useState<string[]>([]);
  const [open, setOpen] = useState(true);
  const [lead, setLead] = useState(60);
  const [subscribed, setSubscribed] = useState(false);
  const [example, setExample] = useState("");
  return { answer, setAnswer, units, setUnits, rate, setRate, entries, setEntries,
    reserved, setReserved, open, setOpen, lead, setLead, subscribed, setSubscribed, example, setExample };
}

export function AddonPreview({ id, role, demo: d, has, navigate }: {
  id: ModuleId; role: ComposerRole; demo: ReturnType<typeof useAddonDemo>;
  has: (id: ModuleId) => boolean; navigate: (id: ModuleId) => void;
}) {
  const customer = role === "customer";
  const admin = role === "admin";
  const latest = d.entries.at(-1);
  const requests = customer ? d.entries : d.entries.filter(row => row.status !== "Черновик");
  const amount = d.units * d.rate;
  const link = (target: ModuleId, label: string) => has(target) &&
    <button type="button" onClick={() => navigate(target)}>{label}</button>;
  function advance(entry: Response, status: Response["status"]) {
    d.setEntries(rows => rows.map(row => row.id === entry.id ? { ...row, status } : row));
  }
  function content() {
    switch (id) {
      case "forms":
        return customer ? <>
          <label>Что вам нужно?<textarea value={d.answer} placeholder="Опишите задачу"
            onChange={e => d.setAnswer(e.target.value)} /></label>
          {link("calculator", "Рассчитать стоимость")}
          <button type="button" className={styles.previewPrimary} disabled={!d.answer.trim()} onClick={() => {
            d.setEntries(rows => [...rows, { id: rows.length + 1, answer: d.answer.trim(),
              total: has("calculator") ? amount : undefined, status: "Черновик" }]);
            d.setAnswer(""); d.setExample("");
          }}>Сохранить ответы{has("calculator") && ` · ${amount} ₽`}</button>
          {latest && <><p role="status">Анкета №{latest.id} сохранена в примере.</p>
            {link("requests", "Перейти к заявке")}{link("documents", "Открыть документ")}{link("ai_tasks", "Задача по анкете")}</>}
        </> : d.entries.length ? d.entries.map(row => <p key={row.id}>Анкета №{row.id} · {row.answer}</p>) : <p>Заполните анкету на экране клиента. Здесь появятся ответы.</p>;
      case "calculator":
        return <>
          {admin && <label>Цена за единицу, ₽<input type="number" min="1" max="1000000" value={d.rate || ""}
            onChange={e => d.setRate(Math.min(1000000, Math.max(0, Math.floor(Number(e.target.value)))))} /></label>}
          <p>{d.units} × {d.rate} ₽</p>
          {customer && <div className={styles.timeOptions}>
            <button type="button" disabled={d.units <= 1} onClick={() => d.setUnits(d.units - 1)}>Меньше</button>
            <button type="button" onClick={() => d.setUnits(d.units + 1)}>Больше</button>
          </div>}
          <strong aria-live="polite">Итого {amount} ₽</strong>{link("forms", "К анкете")}
        </>;
      case "requests":
        return <>{!requests.length && <p>Заявка начинается с заполненной анкеты.</p>}
          {customer && link("forms", "Заполнить анкету")}
          {requests.map(row => <article key={row.id}>
            <strong>№{row.id} · {row.status}</strong><p>{row.answer}</p>
            {row.total !== undefined && <p>{row.total} ₽</p>}
            {customer && row.status === "Черновик" && <button type="button" onClick={() => advance(row, "Получена")}>Отправить заявку</button>}
            {!customer && row.status === "Получена" && <button type="button" onClick={() => advance(row, "В работе")}>Взять в работу</button>}
            {!customer && row.status === "В работе" && <button type="button" onClick={() => advance(row, "Готово")}>Завершить</button>}
          </article>)}</>;
      case "documents":
        return <>{!latest && <p>Сначала сохраните ответы клиента.</p>}
          {d.entries.map(row => <article key={row.id}><strong>Образец документа №{row.id}</strong>
            <p>{row.answer}</p>{row.total !== undefined && <p>Итого {row.total} ₽</p>}
            <small>Скачать PDF можно в установленном приложении.</small></article>)}
          {link("forms", "К анкетам")}</>;
      case "resources":
        return <>
          {admin && <button type="button" onClick={() => d.setOpen(!d.open)}>{d.open ? "Закрыть новые брони" : "Принимать брони"}</button>}
          <strong>Пример ресурса · зал 1</strong>
          {["10:00", "12:00", "16:00"].map(slot => {
            const busy = d.reserved.includes(slot);
            return <button key={slot} type="button" disabled={!busy && (!customer || !d.open)}
              onClick={() => d.setReserved(busy ? d.reserved.filter(t => t !== slot) : [...d.reserved, slot])}>
              {slot} · {busy ? "Отменить бронь" : !d.open ? "Закрыто" : customer ? "Забронировать" : "Свободно"}
            </button>;
          })}
        </>;
      case "reminders":
        return <>
          <strong>За {d.lead} мин до визита</strong>
          {admin && [30, 60, 120].map(n => <button key={n} type="button" aria-pressed={n === d.lead}
            onClick={() => d.setLead(n)}>{n} мин</button>)}
          <p>{d.subscribed ? "Клиент выбрал напоминание" : "Напоминание выключено"}. Сообщения в MAX не отправляются.</p>
          {customer && <button type="button" onClick={() => d.setSubscribed(!d.subscribed)}>{d.subscribed ? "Отключить" : "Напомнить о визите"}</button>}
        </>;
      case "ai_tasks":
        return <>{!latest && <p>Сначала заполните анкету клиента.</p>}<p>Пример ответа по последней анкете. Модель не вызывается.</p>
          {latest && <button type="button" onClick={() => d.setExample(latest.answer)}>Показать пример</button>}
          {d.example && <p>Задача клиента — {d.example}. Уточните удобное время и согласуйте детали.</p>}
          {link("forms", "К анкетам")}</>;
    }
  }
  return <div className={styles.addonDemo}><small>Пример · изменения видны только в предпросмотре</small>{content()}</div>;
}
