import type { ReactNode } from "react";
import Link from "next/link";
import { redirect } from "next/navigation";
import { revalidatePath } from "next/cache";
import { Clock3, UserRound } from "lucide-react";
import { pool } from "@/lib/db";
import { staffCanWrite } from "@/lib/modular/access";
import { resolveModuleActor, type ModuleActor } from "@/lib/modular/actor";
import { Choices, Editor } from "@/lib/modular/controls";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import styles from "@/app/module-app.module.css";
import { Due, PickupSeries } from "./checkout";
import { assignmentChoices, replacementChoices } from "./fulfillment";
import { editPickup, pickupSchedule } from "./pickup";
import type { Order } from "./store";
import ui from "./queue.module.css";

type Section = "orders" | "cart";
const money = (minor: number) => rubles.format(minor / 100);

async function savePickup(from: Section, form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  const result = await editPickup(actor, form);
  revalidatePath("/");
  redirect(sectionHref(from, { [from]: result }));
}

export async function QueueSettings({ actor, from }: { actor: ModuleActor; from: Section }) {
  if (actor.role !== "admin") return null;
  const { scheduled, lead_minutes, windows } = await pickupSchedule(true);
  const action = savePickup.bind(null, from);
  return (
    <div className={ui.settings}>
      <div>
        <strong>Самовывоз</strong>
        <small>
          {scheduled ? "По интервалам" : "Без записи"}
          {lead_minutes > 0 && ` · подготовка ${lead_minutes} мин`}
        </small>
      </div>
      <Editor label="Настроить выдачу" title="Время самовывоза">
        <form className={styles.form} action={action}>
          <Choices
            label="Как принимать заказы"
            name="mode"
            initial={scheduled ? "scheduled" : "flexible"}
            options={[
              ["flexible", "Без записи"],
              ["scheduled", "По интервалам"],
            ]}
          />
          <label>
            Подготовка заказа, мин
            <input
              type="number"
              inputMode="numeric"
              name="lead"
              min={0}
              max={1440}
              required
              defaultValue={lead_minutes}
            />
          </label>
          <small>
            Без записи это ориентир готовности. При выдаче по времени клиент увидит только интервалы, до
            которых успеете подготовить заказ. Ноль отключает запас времени.
          </small>
          <button type="submit" name="intent" value="policy">
            Сохранить условия
          </button>
        </form>
        <form className={styles.form} action={action}>
          <PickupSeries />
        </form>
        <h4>Ближайшие интервалы</h4>
        {!windows.length && (
          <p>
            {scheduled
              ? "Откройте время или выберите «Без записи», чтобы клиенты могли заказывать."
              : "Интервалов пока нет."}
          </p>
        )}
        <ul className={styles.list}>
          {windows.map((slot) => (
            <li className={ui.slot} key={slot.id}>
              <strong>
                <Due start={slot.starts_at} end={slot.ends_at} />
              </strong>
              <small>
                Занято {slot.booked} из {slot.capacity}
                {slot.closed && " · приём закрыт"}
              </small>
              {!slot.closed && (
                <form className={styles.form} action={action}>
                  <input type="hidden" name="window" value={slot.id} />
                  <button type="submit" name="intent" value="close" className={styles.secondaryAction}>
                    Закрыть для новых заказов
                  </button>
                </form>
              )}
            </li>
          ))}
        </ul>
      </Editor>
    </div>
  );
}

export async function queueAccess(actor: ModuleActor, active: boolean) {
  return {
    write: actor.role !== "customer" && (await staffCanWrite(pool, actor, "orders")),
    people: active && actor.role === "admin" ? await assignmentChoices() : [],
  };
}

export function PromiseTime({ order, customer }: { order: Order; customer: boolean }) {
  const active = order.status === "submitted" || order.status === "ready";
  return (
    <>
      {order.due_at && (order.ends_at || active) && (
        <div className={ui.when} data-late={!customer && order.overdue}>
          <Clock3 size={17} aria-hidden="true" />
          <div>
            <small>{order.ends_at ? "Самовывоз" : "Ориентир готовности"}</small>
            <strong>
              <Due start={order.due_at} end={order.ends_at} />
            </strong>
            {order.overdue && (
              <small>
                {customer ? "Готовим дольше обычного. Дождитесь подтверждения." : "Срок подготовки прошёл"}
              </small>
            )}
          </div>
        </div>
      )}
      {!customer && (active || order.responsible) && (
        <p className={ui.person}>
          <UserRound size={16} aria-hidden="true" />
          {order.responsible ? "Отвечает · " + order.responsible : "Пока никто не взял"}
        </p>
      )}
      {order.reason && (
        <p>
          <strong>Причина отмены</strong> · {order.reason}
        </p>
      )}
    </>
  );
}

type Context = {
  order: Order;
  actor: ModuleActor;
  from: Section;
  access: Awaited<ReturnType<typeof queueAccess>>;
  action: (form: FormData) => Promise<void>;
  fields: ReactNode;
  focused?: boolean;
  open?: boolean;
  search: string;
};

function Action({
  ctx,
  intent,
  children,
  body,
  secondary = false,
}: {
  ctx: Context;
  intent: string;
  children: ReactNode;
  body?: ReactNode;
  secondary?: boolean;
}) {
  return (
    <form className={styles.form} action={ctx.action}>
      {ctx.fields}
      <input type="hidden" name="intent" value={intent} />
      {body}
      <button className={secondary ? styles.secondaryAction : undefined} type="submit">
        {children}
      </button>
    </form>
  );
}

function Assignment({ ctx }: { ctx: Context }) {
  const { actor, order, access } = ctx;
  return (
    <div className={ui.actions}>
      {!order.assignee && (
        <Action ctx={ctx} intent="claim" secondary>
          Взять заказ
        </Action>
      )}
      {actor.role === "admin" && access.people.length > 0 && (
        <Editor label={order.assignee ? "Сменить исполнителя" : "Назначить сотрудника"}>
          <Action
            ctx={ctx}
            intent="assign"
            body={
              <Choices
                label="Кто отвечает"
                name="assignee"
                required
                options={access.people.map((person) => [person.id, person.name])}
              />
            }
          >
            Назначить
          </Action>
        </Editor>
      )}
      {order.assignee && (
        <Action ctx={ctx} intent="release" secondary>
          Вернуть в очередь
        </Action>
      )}
    </div>
  );
}

function Offer({ ctx }: { ctx: Context }) {
  const { order, actor } = ctx;
  const p = order.proposal;
  if (!p) return null;
  const pending = p.state === "pending";
  const total = Number(order.total_minor) + (p.replacement_price - p.original_price) * p.quantity;
  const labels = {
    accepted: "Покупатель согласовал замену",
    declined: "Покупатель отклонил замену",
    withdrawn: "Предложение отозвано",
    pending: actor.role === "customer" ? "Согласны на замену?" : "Ждём решения покупателя",
  };
  return (
    <div className={ui.offer}>
      <strong>{labels[p.state]}</strong>
      <p>
        {p.original_name} × {p.quantity} → {p.replacement_name} × {p.quantity}
      </p>
      {pending && (
        <>
          <p>
            Если заменить, весь заказ будет стоить <strong>{money(total)}</strong>.
          </p>
          {actor.role === "customer" ? (
            <>
              <small>
                До вашего согласия состав и сумма сохраняются. Наличие проверим при подтверждении.
              </small>
              <Action ctx={ctx} intent="accept" body={<input type="hidden" name="proposal" value={p.id} />}>
                Согласиться · {money(total)}
              </Action>
              <Action
                ctx={ctx}
                intent="decline"
                secondary
                body={<input type="hidden" name="proposal" value={p.id} />}
              >
                Оставить как было
              </Action>
            </>
          ) : (
            <>
              <small>До решения покупателя оплата и выдача приостановлены.</small>
              {ctx.access.write && (
                <Action
                  ctx={ctx}
                  intent="withdraw"
                  secondary
                  body={<input type="hidden" name="proposal" value={p.id} />}
                >
                  Отозвать предложение
                </Action>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}

async function Replacement({ ctx }: { ctx: Context }) {
  const { from, order, search } = ctx;
  if (!ctx.focused)
    return (
      <Link
        className={styles.scheduleLink}
        prefetch={false}
        href={sectionHref(from, { order: order.id, replace: "1" }, "replacement")}
      >
        Предложить замену
      </Link>
    );
  const { lines, items, more } = await replacementChoices(order.id, search);
  const options = lines.map(
    (row) => [row.id, `${row.name} × ${row.quantity} · ${money(row.price_minor * row.quantity)}`] as const,
  );
  return (
    <Editor id="replacement" initial={ctx.search !== "" || ctx.open} label="Предложить замену">
      <p>
        Заменится вся выбранная строка. Покупатель увидит предложение в своём заказе и сам подтвердит новую
        сумму.
      </p>
      <form method="get" action="/" className={styles.form}>
        <input type="hidden" name="section" value={from} />
        <input type="hidden" name="order" value={order.id} />
        <input type="hidden" name="replace" value="1" />
        <label>
          Найти замену в наличии
          <input type="search" name="replacement" defaultValue={search} maxLength={120} />
        </label>
        <button type="submit" className={styles.secondaryAction}>
          Искать
        </button>
      </form>
      {more && <small>Показаны первые 60 позиций. Уточните название, если нужной нет.</small>}
      {items.length ? (
        <Action
          ctx={ctx}
          intent="propose"
          body={
            <>
              <Choices
                label="Что заменить"
                name="original"
                required
                options={options}
                initial={lines.length === 1 ? lines[0].id : undefined}
              />
              <Choices
                label="Что предложить взамен"
                name="replacement"
                required
                options={items.map((row) => [
                  row.id,
                  `${row.name} · ${money(row.price_minor)} за шт. · осталось ${row.quantity}`,
                ])}
              />
            </>
          }
        >
          Предложить покупателю
        </Action>
      ) : (
        <p>Других подходящих позиций в наличии нет. Можно изменить поиск.</p>
      )}
    </Editor>
  );
}

export async function Operations(ctx: Context & { needsPayment: boolean }) {
  const { actor, order, access } = ctx;
  const customer = actor.role === "customer";
  const active = order.status === "submitted" || order.status === "ready";
  const pending = order.proposal?.state === "pending";
  const writable = access.write && (actor.role === "admin" || !order.assignee || order.assignee === actor.id);
  const guarded = { ...ctx, access: { ...access, write: writable } };
  return (
    <>
      <Offer ctx={guarded} />
      {active &&
        !customer &&
        (!writable ? (
          <small>
            {access.write
              ? "Заказ уже в работе у другого сотрудника."
              : "У вас доступ только к просмотру заказов."}
          </small>
        ) : (
          <>
            {!pending && order.status === "submitted" && (
              <Action ctx={ctx} intent="advance">
                Готов к выдаче
              </Action>
            )}
            {!pending && order.status === "ready" && !ctx.needsPayment && (
              <Editor label="Выдать заказ" title={`Выдать заказ № ${order.id.slice(0, 8)}?`}>
                <p>Сверьте номер и состав с покупателем. Подтвердите после передачи заказа.</p>
                <ul className={styles.lines}>
                  {order.names.map((line, index) => (
                    <li key={index}>{line}</li>
                  ))}
                </ul>
                <Action
                  ctx={ctx}
                  intent="advance"
                  body={<input type="hidden" name="handover" value={order.id} />}
                >
                  Подтвердить выдачу
                </Action>
              </Editor>
            )}
            <Assignment ctx={ctx} />
            {!pending && !order.paid && order.status === "submitted" && <Replacement ctx={ctx} />}
          </>
        ))}
      {!order.paid && ((writable && active) || (customer && order.status === "submitted")) && (
        <Editor label="Отменить заказ" title={`Отменить заказ № ${order.id.slice(0, 8)}?`}>
          <p>Товары вернутся в наличие. Место для самовывоза освободится.</p>
          <Action
            ctx={ctx}
            intent="cancel"
            secondary
            body={
              <label>
                {customer ? "Причина отмены (необязательно)" : "Что сообщить покупателю?"}
                <textarea name="reason" maxLength={300} required={!customer} rows={3} />
              </label>
            }
          >
            Подтвердить отмену
          </Action>
        </Editor>
      )}
    </>
  );
}
