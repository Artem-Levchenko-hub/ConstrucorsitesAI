import { redirect } from "next/navigation";
import { resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { formRequestStatuses, requestStatusLabels, requestTransitions, type FormRequestStatus } from "@/lib/modular/forms/model";
import {
  approveFormEstimate, changeFormRequestStatus, formPaymentsInstalled, listOwnFormRequests,
  listTeamFormRequests, maxEstimatePaymentMinor, teamRequestsPageSize,
} from "@/lib/modular/forms/store";
import { FormAnswers, FormRequestBadge, SubmissionDate, SubmissionList } from "@/lib/modular/forms/view";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkflowFilters } from "@/lib/modular/workflow";
import styles from "@/app/module-app.module.css";

const statuses = [["all", "Все"], ...formRequestStatuses.map(status => [status, requestStatusLabels[status]] as const)] as const;
type RequestFilter = typeof statuses[number][0];

const actions: Record<typeof requestTransitions["new" | "in_progress"][number], string> = {
  in_progress: "Взять в работу", completed: "Завершить", cancelled: "Отменить",
};

function queueUrl(filter: RequestFilter, page: number, result?: string) {
  return sectionHref("requests", { filter, page: String(page), ...(result ? { done: result } : {}) });
}

async function moveRequest(id: string, from: FormRequestStatus, to: FormRequestStatus, filter: RequestFilter, page: number) {
  "use server";
  const actor = await resolveModuleActor();
  const updated = actor && await changeFormRequestStatus(actor, id, from, to);
  redirect(queueUrl(filter, page, updated ? "updated" : "changed"));
}

async function approveEstimate(id: string, filter: RequestFilter, page: number) {
  "use server";
  const actor = await resolveModuleActor();
  const approved = actor && await approveFormEstimate(actor, id);
  redirect(queueUrl(filter, page, approved ? "confirmed" : "changed"));
}

const paymentLabels = {
  approved: "Смета подтверждена, ждём оплату",
  pending: "Ждём подтверждения оплаты",
  succeeded: "Оплачено через ЮKassa",
};

export async function RequestsSection({ actor, query }: ModuleViewProps) {
  if (actor.role === "customer") {
    const requests = await listOwnFormRequests(actor);
    return <section className={styles.section}>
      {requests.length ? <SubmissionList submissions={requests} screen="forms" /> : <div className={styles.empty}>
        <p>Откройте форму и отправьте заявку из сохранённого ответа.</p>
        <a className={styles.scheduleLink} href={sectionHref("forms")}>Открыть формы</a>
      </div>}
    </section>;
  }

  const filter = statuses.find(([status]) => status === query.filter)?.[0] ?? "all";
  const page = typeof query.page === "string" && /^[1-9]\d{0,3}$/.test(query.page) ? Number(query.page) : 1;
  const rows = await listTeamFormRequests(actor, filter === "all" ? null : filter, (page - 1) * teamRequestsPageSize);
  const hasNext = rows.length > teamRequestsPageSize;
  return <section className={styles.section}>
    <h2>Очередь заявок</h2>
    <WorkflowFilters section="requests" parameter="filter" options={statuses} current={filter} label="Статус заявок" />
    {query.done === "updated" && <p role="status">Статус обновлён.</p>}
    {query.done === "confirmed" && <p role="status">Смета подтверждена. Клиент может оплатить полную сумму.</p>}
    {query.done === "changed" && <p role="status">Проверьте текущий статус заявки и повторите действие.</p>}
    {rows.length ? <ul className={styles.list}>
      {rows.slice(0, teamRequestsPageSize).map(request => <li key={request.id} className={styles.item}>
        <div className={styles.itemHeader}>
          <div><h3>{request.title}</h3><SubmissionDate date={request.requestedAt} /></div>
          <FormRequestBadge status={request.status} />
        </div>
        <FormAnswers answers={request.answers} />
        {request.quoteMinor !== null && <p className={styles.summaryLine}>Сумма расчёта <strong>{rubles.format(request.quoteMinor / 100)}</strong></p>}
        {request.paymentState && request.status !== "cancelled" && <p>{paymentLabels[request.paymentState]}</p>}
        {formPaymentsInstalled && !request.paymentState && (request.status === "new" || request.status === "in_progress")
          && request.quoteMinor !== null && request.quoteMinor > 0 && request.quoteMinor <= maxEstimatePaymentMinor
          && <form action={approveEstimate.bind(null, request.id, filter, page)}>
            <button type="submit" className={styles.primary}>Подтвердить смету</button>
          </form>}
        {!!requestTransitions[request.status].length && <div className={styles.heroActions}>
          {requestTransitions[request.status].filter(to => to !== "cancelled" || request.paymentState !== "pending" && request.paymentState !== "succeeded")
            .map(to => <form key={to} action={moveRequest.bind(null, request.id, request.status, to, filter, page)}>
            <button type="submit" className={to === "cancelled" ? styles.secondary : styles.primary}>{actions[to]}</button>
          </form>)}
        </div>}
      </li>)}
    </ul> : <div className={styles.empty}>Заявок с таким статусом пока нет.</div>}
    {(page > 1 || hasNext) && <nav className={styles.heroActions} aria-label="Страницы заявок">
      {page > 1 && <a className={styles.secondary} href={queueUrl(filter, page - 1)}>Назад</a>}
      {hasNext && <a className={styles.secondary} href={queueUrl(filter, page + 1)}>Дальше</a>}
    </nav>}
  </section>;
}
