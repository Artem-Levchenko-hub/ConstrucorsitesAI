import { pool } from "@/lib/db";
import { staffCanWrite } from "@/lib/modular/access";
import { redirect } from "next/navigation";
import { resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { formRequestStatuses, requestStatusLabels } from "@/lib/modular/forms/model";
import {
  type TeamFormRequest,
  submissionHistory,
  listTeamFormRequests,
  teamRequestsPageSize,
} from "@/lib/modular/forms/store";
import { teamDetail, updateRequest, offers, token, people } from "@/lib/modular/forms/workflow";
import { Deadline } from "@/lib/modular/forms/workflow-ui";
import plan from "@/lib/modular/composition.json";
import ui from "@/lib/modular/forms/forms.module.css";
import {
  HistoryPages,
  targetLabel,
  RequestNumber,
  FormAnswers,
  FormRequestBadge,
  SubmissionDate,
  SubmissionList,
} from "@/lib/modular/forms/view";
import { Editor, Choices } from "@/lib/modular/controls";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkflowFilters } from "@/lib/modular/workflow";
import styles from "@/app/module-app.module.css";

const statuses = [
  ["all", "Все"],
  ["mine", "Мои"],
  ["late", "Просрочены"],
  ...formRequestStatuses.map((status) => [status, requestStatusLabels[status]] as const),
] as const;
type RequestFilter = (typeof statuses)[number][0];

function queueUrl(filter: RequestFilter, page: number, result?: string) {
  return sectionHref("requests", { filter, page: String(page), ...(result ? { done: result } : {}) });
}

async function act(id: string, version: number, filter: RequestFilter, page: number, action: string, form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  const result = actor ? await updateRequest(actor, id, version, action, form) : "changed";
  redirect(queueUrl(filter, page, result) + "#request-" + id);
}

const labels: Record<string, string> = {
  take: "Взяли в работу",
  assign: "Назначили исполнителя",
  note: "Заметка команды",
  deadline: "Изменили срок",
  completed: "Завершили заявку",
  cancelled: "Отказали",
  propose: "Отправили предложение",
  withdraw: "Отозвали предложение",
  convert: "Клиент подтвердил",
  decline: "Клиент отклонил предложение",
};

async function Desk({
  actor,
  request,
  writable,
  filter,
  page,
  show,
  offset,
}: {
  actor: ModuleViewProps["actor"];
  request: TeamFormRequest;
  writable: boolean;
  filter: RequestFilter;
  page: number;
  show: boolean;
  offset: number;
}) {
  const events = await teamDetail(actor, request.id);
  const last = events[0];
  const submit = act.bind(null, request.id, last?.version ?? 0, filter, page);
  const active = request.status === "new" || request.status === "in_progress";
  const edit = writable && active && (actor.role === "admin" || !last?.assignee || last.assignee === actor.id);
  const choices = edit ? await people(actor) : [];
  const move = edit && request.status === "in_progress" && !last?.target;
  const href = (index: number) =>
    sectionHref(
      "requests",
      { filter, page: String(page), propose: request.id, offset: String(index) },
      "request-" + request.id,
    );
  const targets = move && show ? await offers(actor, offset) : null;
  return (
    <>
      {request.confirmed && (
        <p>
          Клиент подтвердил стоимость · <SubmissionDate date={request.confirmed} />
        </p>
      )}
      {last?.person && (
        <p>
          Отвечает · <strong>{last.person}</strong>
        </p>
      )}
      {active && last?.deadline && (
        <p className={last.late ? styles.lineWarning : undefined}>
          {last.late ? "Связь просрочена" : "Связаться до"} · <SubmissionDate date={last.deadline} />
        </p>
      )}
      {last?.reason && <p>Причина отказа · {last.reason}</p>}
      {last?.target && (
        <div className={ui.notice}>
          <strong>{last.target.result ? "Создано по заявке" : "Ждём подтверждения клиента"}</strong>
          <p>{targetLabel(last.target)}</p>
          {last.target.result && (
            <a
              className={styles.scheduleLink}
              href={
                last.target.kind === "order"
                  ? sectionHref(plan.install_order.includes("orders") ? "orders" : "cart", {
                      order: last.target.result,
                    })
                  : sectionHref("booking", { filter: "schedule", focus: last.target.id })
              }
            >
              Открыть в приложении
            </a>
          )}
          {edit && (
            <form action={submit.bind(null, "withdraw")}>
              <button className={styles.secondaryAction}>Отозвать предложение</button>
            </form>
          )}
        </div>
      )}
      {edit && (
        <div className={styles.heroActions}>
          {!last?.assignee && (
            <form action={submit.bind(null, "take")}>
              <button data-visual-primary="" className={styles.primary}>Взять в работу</button>
            </form>
          )}
          {!!choices.length && (
            <Editor label={last?.assignee ? "Передать коллеге" : "Назначить"}>
              <form className={styles.form} action={submit.bind(null, "assign")}>
                <Choices label="Кто отвечает" name="assignee" required options={choices.map((x) => [x.id, x.name])} />
                <button>Назначить</button>
              </form>
            </Editor>
          )}
          <Editor label="Срок связи">
            <form className={styles.form} action={submit.bind(null, "deadline")}>
              <Deadline initial={last?.deadline?.toISOString() ?? ""} />
              <button>Сохранить срок</button>
            </form>
          </Editor>
          <Editor label="Заметка">
            <form className={styles.form} action={submit.bind(null, "note")}>
              <label>
                Только для команды
                <textarea name="note" maxLength={800} required rows={3} />
              </label>
              <button>Добавить в историю</button>
            </form>
          </Editor>
          {move && plan.install_order.some((id) => id === "cart" || id === "booking") && (
            <a className={styles.scheduleLink} href={href(0)}>
              Предложить заказ или запись
            </a>
          )}
          {move && (
            <Editor label="Завершить">
              <form className={styles.form} action={submit.bind(null, "completed")}>
                <p>Клиент увидит выполненную заявку. Изменить статус позже нельзя.</p>
                <button>Завершить заявку</button>
              </form>
            </Editor>
          )}
          <Editor label="Отказать">
            <form className={styles.form} action={submit.bind(null, "cancelled")}>
              <label>
                Причина для клиента
                <textarea name="reason" maxLength={300} required rows={3} />
              </label>
              <button className={styles.secondaryAction}>Отменить заявку</button>
            </form>
          </Editor>
        </div>
      )}
      {targets && (
        <section className={ui.notice}>
          <h4>Что предложить клиенту?</h4>
          <p>
            После подтверждения в заявке появится заказ или запись. До этого остаток и время свободны. Итоговая цена
            может отличаться от расчёта.
          </p>
          {[...targets.items, ...targets.visits].map((target) => (
            <Editor key={target.kind + target.id} label={targetLabel(target)}>
              <form className={styles.form} action={submit.bind(null, "propose")}>
                <input type="hidden" name="kind" value={target.kind} />
                <input type="hidden" name="item" value={target.id} />
                <input type="hidden" name="token" value={token(target)} />
                {target.kind === "order" && (
                  <label>
                    Количество
                    <input name="quantity" type="number" defaultValue={1} required min={1} max={99} />
                  </label>
                )}
                <button>Отправить на согласование</button>
              </form>
            </Editor>
          ))}
          {!targets.items.length && !targets.visits.length && (
            <p>Свободных вариантов здесь пока нет. Проверьте расписание и наличие.</p>
          )}
          {offset > 0 && <a href={href(offset - 1)}>Предыдущие варианты</a>}
          {targets.more && <a href={href(offset + 1)}>Следующие варианты</a>}
          <a href={queueUrl(filter, page) + "#request-" + request.id}>Закрыть выбор</a>
        </section>
      )}
      {!!events.length && (
        <Editor label="История команды">
          {events.length === 100 && <p>Последние 100 действий</p>}
          <ol className={ui.timeline}>
            {events.map((e) => (
              <li key={e.version}>
                <strong>{labels[e.action] ?? e.action}</strong> · <SubmissionDate date={e.created_at} />
                <small>Участник · {e.author === "preview" ? "Владелец" : e.author}</small>
                {e.action === "assign" && e.person && <p>{e.person}</p>}
                {e.action === "deadline" && <p>{e.deadline ? <SubmissionDate date={e.deadline} /> : "Срок снят"}</p>}
                {e.note && <p>{e.note}</p>}
                {e.reason && <p>{e.reason}</p>}
                {e.action === "propose" && e.target && <p>{targetLabel(e.target)}</p>}
              </li>
            ))}
          </ol>
        </Editor>
      )}
    </>
  );
}

export async function RequestsSection({ actor, query }: ModuleViewProps) {
  if (actor.role === "customer") {
    const archive = await submissionHistory(actor, "requests", query.page);
    return (
      <section className={styles.section}>
        {archive.entries.length ? (
          <SubmissionList submissions={archive.entries} screen="forms" page={archive.page} requests />
        ) : (
          <div className={styles.empty}>
            <p>Откройте форму и отправьте заявку из сохранённого ответа.</p>
            <a className={styles.scheduleLink} href={sectionHref("forms")}>
              Открыть формы
            </a>
          </div>
        )}
        <HistoryPages screen="requests" {...archive} />
      </section>
    );
  }

  const writable = await staffCanWrite(pool, actor, "requests");
  const filter = statuses.find(([status]) => status === query.filter)?.[0] ?? "all";
  const page = typeof query.page === "string" && /^[1-9]\d{0,3}$/.test(query.page) ? Number(query.page) : 1;
  const rows = await listTeamFormRequests(actor, filter === "all" ? null : filter, (page - 1) * teamRequestsPageSize);
  const hasNext = rows.length > teamRequestsPageSize;
  return (
    <section className={styles.section}>
      <h2>Очередь заявок</h2>
      {!writable && <p>Можно смотреть заявки. Чтобы менять статус, попросите администратора открыть доступ.</p>}
      <WorkflowFilters
        section="requests"
        parameter="filter"
        options={statuses}
        current={filter}
        label="Статус заявок"
      />
      {query.done === "updated" && <p data-visual-status="" role="status">Заявка обновлена. Если она исчезла из списка, откройте «Все».</p>}
      {query.done === "unavailable" && <p role="status">Вариант изменился. Проверьте цену, количество и время.</p>}
      {query.done === "changed" && <p role="status">Проверьте текущий статус заявки и повторите действие.</p>}
      {rows.length ? (
        <ul className={styles.list}>
          {rows.slice(0, teamRequestsPageSize).map((request) => (
            <li data-visual-card="" id={"request-" + request.id} key={request.id} className={styles.item}>
              <div className={styles.itemHeader}>
                <div>
                  <h3>{request.title}</h3>
                  <RequestNumber id={request.id} />
                  <SubmissionDate date={request.requestedAt} />
                </div>
                <FormRequestBadge status={request.status} />
              </div>
              <FormAnswers answers={request.answers} />
              {request.quoteMinor !== null && (
                <p className={styles.summaryLine}>
                  Сумма расчёта <strong data-visual-price="">{rubles.format(request.quoteMinor / 100)}</strong>
                </p>
              )}
              <Desk
                actor={actor}
                request={request}
                writable={writable}
                filter={filter}
                page={page}
                show={query.propose === request.id}
                offset={typeof query.offset === "string" && /^\d{1,4}$/.test(query.offset) ? Number(query.offset) : 0}
              />
            </li>
          ))}
        </ul>
      ) : (
        <div className={styles.empty}>Заявок с таким статусом пока нет.</div>
      )}
      {(page > 1 || hasNext) && (
        <nav className={styles.heroActions} aria-label="Страницы заявок">
          {page > 1 && (
            <a className={styles.secondary} href={queueUrl(filter, page - 1)}>
              Назад
            </a>
          )}
          {hasNext && (
            <a className={styles.secondary} href={queueUrl(filter, page + 1)}>
              Дальше
            </a>
          )}
        </nav>
      )}
    </section>
  );
}
