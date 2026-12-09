"use client";

import { useState, useSyncExternalStore } from "react";
import { useFormStatus } from "react-dom";
import { Choices } from "@/lib/modular/controls";
import { rubles } from "@/lib/modular/money";
import type { CatalogItem, extraChoices } from "./store";
import styles from "@/app/module-app.module.css";
import ui from "./commerce.module.css";

type Submit = (form: FormData) => Promise<void>;
type Identity = { id: string; revision: number };
const key = (item: Identity) => item.id + ":" + item.revision;

function Save({ label, disabled = false }: { label: string; disabled?: boolean }) {
  const { pending } = useFormStatus();
  return (
    <button type="submit" disabled={disabled || pending}>
      {pending ? "Сохраняем…" : label}
    </button>
  );
}

const operations = [
  ["pause", "В стоп-лист"],
  ["resume", "Снять со стоп-листа"],
  ["show", "Показать клиентам"],
  ["hide", "Скрыть"],
  ["price", "Назначить цену"],
  ["stock", "Указать остаток"],
  ["category", "Сменить категорию"],
  ["family", "Объединить варианты"],
] as const;

const subscribe = () => () => {};

export function PauseTime({ until }: { until: Date }) {
  const instant = until.toISOString();
  const label = useSyncExternalStore(
    subscribe,
    () =>
      until.toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }),
    () => instant.slice(0, 16).replace("T", " ") + " UTC",
  );
  return <time dateTime={instant}>{label}</time>;
}

function localDate(date: Date) {
  return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}

export function BatchEditor({
  items,
  admin,
  submit,
}: {
  items: Pick<
    CatalogItem,
    "id" | "revision" | "name" | "service" | "visible" | "paused_until" | "in_stock" | "price_minor"
  >[];
  admin: boolean;
  submit: Submit;
}) {
  const [operation, setOperation] = useState(admin ? "hide" : "pause");
  const [selected, setSelected] = useState<string[]>([]);
  const [until, setUntil] = useState("");
  const end = until ? new Date(until) : null;
  const validEnd = end && Number.isFinite(end.getTime()) && localDate(end) === until;
  const goodsOnly = ["pause", "resume", "stock", "family"].includes(operation);
  const choices = items.filter((item) => !goodsOnly || !item.service);
  const checked = choices.filter((item) => selected.includes(item.id));
  const options = operations.filter(([name]) => admin || name === "pause" || name === "resume");
  return (
    <form action={submit} className={styles.form}>
      <Choices
        name="operation"
        label="Что изменить"
        initial={operation}
        options={options}
        onPick={setOperation}
      />
      {operation === "pause" && (
        <>
          <label>
            Когда вернуть в продажу по вашему времени
            <input
              type="datetime-local"
              value={until}
              required
              onChange={(event) => setUntil(event.target.value)}
            />
          </label>
          <div className={styles.tools}>
            {[1, 2, 4, 8].map((hours) => (
              <button
                key={hours}
                type="button"
                className={styles.secondaryAction}
                onClick={() => setUntil(localDate(new Date(Date.now() + hours * 3600000)))}
              >
                На {hours} ч
              </button>
            ))}
          </div>
          <input type="hidden" name="value" value={validEnd ? end.toISOString() : ""} />
          <small>
            После паузы товар снова можно купить, если он открыт и есть в наличии. Остатки сохранятся.
          </small>
        </>
      )}
      {operation === "price" && (
        <label>
          Новая цена каждой позиции, ₽<input key="price" name="value" inputMode="decimal" required />
        </label>
      )}
      {operation === "stock" && (
        <label>
          Новый остаток каждого товара, шт.
          <input key="stock" name="value" type="number" min={0} max={1000000} required />
        </label>
      )}
      {operation === "category" && (
        <label>
          Категория
          <input key="category" name="value" maxLength={48} />
          <small>Пустое поле уберёт категорию.</small>
        </label>
      )}
      {operation === "family" && (
        <label>
          Общее название карточки
          <input key="family" name="value" maxLength={120} placeholder="Капучино" />
          <small>
            Товары с одинаковым общим названием появятся в одной карточке. Для разделения оставьте поле
            пустым.
          </small>
        </label>
      )}
      <strong>Позиции на этой странице</strong>
      {!choices.length ? (
        <p>Подходящих товаров на странице нет.</p>
      ) : (
        <>
          <button
            type="button"
            className={styles.secondaryAction}
            onClick={() => setSelected(checked.length === choices.length ? [] : choices.map((i) => i.id))}
          >
            {checked.length === choices.length ? "Снять выделение" : "Выбрать все на странице"}
          </button>
          {choices.map((item) => (
            <label className={ui.pick} key={item.id}>
              <input
                type="checkbox"
                name="selected"
                value={key(item)}
                checked={selected.includes(item.id)}
                onChange={(e) =>
                  setSelected(
                    e.target.checked ? [...selected, item.id] : selected.filter((id) => id !== item.id),
                  )
                }
              />
              <span>
                {item.name}
                <small>
                  {rubles.format(item.price_minor / 100)}
                  {!item.service && " · " + item.in_stock + " шт."}
                  {!item.visible && " · скрыт"}
                  {!item.service && item.paused_until && (
                    <>
                      {" "}
                      · пауза до <PauseTime until={item.paused_until} />
                    </>
                  )}
                </small>
              </span>
            </label>
          ))}
          <Save
            disabled={!checked.length || (operation === "pause" && !validEnd)}
            label={options.find(([name]) => name === operation)?.[1] + " · " + checked.length}
          />
        </>
      )}
    </form>
  );
}

export function ExtrasEditor({
  data,
  submit,
}: {
  data: NonNullable<Awaited<ReturnType<typeof extraChoices>>>;
  submit: Submit;
}) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(() => data.options.filter((o) => o.selected).map((o) => o.id));
  const shown = data.options.filter(
    (o) => selected.includes(o.id) || o.name.toLowerCase().includes(query.trim().toLowerCase()),
  );
  return (
    <form action={submit} className={styles.form}>
      <input type="hidden" name="main" value={key(data.main)} />
      <p>
        Выберите до 20 дополнений к «{data.main.name}». Например, сироп или десерт. Покупатель добавляет их
        отдельно. Списывается собственный остаток каждого товара.
      </p>
      {!data.options.length ? (
        <p>Сначала добавьте другие товары в каталог.</p>
      ) : (
        <>
          <label>
            Найти дополнение
            <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} />
          </label>
          {shown.map((item) => (
            <label key={item.id} className={ui.pick}>
              <input
                type="checkbox"
                name="extra"
                value={key(item)}
                checked={selected.includes(item.id)}
                disabled={selected.length >= 20 && !selected.includes(item.id)}
                onChange={(e) =>
                  setSelected(
                    e.target.checked ? [...selected, item.id] : selected.filter((id) => id !== item.id),
                  )
                }
              />
              <span>
                {item.name}
                <small>
                  {rubles.format(item.price_minor / 100)}
                  {!item.visible && " · скрыт"}
                </small>
              </span>
            </label>
          ))}
          {!shown.length && <p>Подходящих товаров нет.</p>}
          <small>Клиент увидит только доступные дополнения в карточке товара.</small>
          <Save label={"Сохранить дополнения · " + selected.length} />
        </>
      )}
    </form>
  );
}
