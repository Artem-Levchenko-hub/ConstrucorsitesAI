import { redirect } from "next/navigation";
import { resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { formRequestStatuses, requestStatusLabels, requestTransitions, type FormRequestStatus } from "@/lib/modular/forms/model";
import { changeFormRequestStatus, submissionHistory, listTeamFormRequests, teamRequestsPageSize } from "@/lib/modular/forms/store";
import { HistoryPages, RequestNumber, FormAnswers, FormRequestBadge, SubmissionDate, SubmissionList } from "@/lib/modular/forms/view";
import { Editor } from "@/lib/modular/controls";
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

export async function RequestsSection({ actor, query }: ModuleViewProps) {
  if (actor.role === "customer") {
    const archive = await submissionHistory(actor, "requests", query.page);
    return <section className={styles.section}>
      {archive.entries.length ? <SubmissionList submissions={archive.entries} screen="forms" page={archive.page} requests /> : <div className={styles.empty}>
        <p>Откройте форму и отправьте заявку из сохранённого ответа.</p>
        <a className={styles.scheduleLink} href={sectionHref("forms")}>Открыть формы</a>
      </div>}
      <HistoryPages screen="requests" {...archive} />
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
    {query.done === "changed" && <p role="status">Проверьте текущий статус заявки и повторите действие.</p>}
    {rows.length ? <ul className={styles.list}>
      {rows.slice(0, teamRequestsPageSize).map(request => <li key={request.id} className={styles.item}>
        <div className={styles.itemHeader}>
          <div><h3>{request.title}</h3><RequestNumber id={request.id} /><SubmissionDate date={request.requestedAt} /></div>
          <FormRequestBadge status={request.status} />
        </div>
        <FormAnswers answers={request.answers} />
        {request.quoteMinor !== null && <p className={styles.summaryLine}>Сумма расчёта <strong>{rubles.format(request.quoteMinor / 100)}</strong></p>}
        {!!requestTransitions[request.status].length && <div className={styles.heroActions}>
          {requestTransitions[request.status].map(to => {
            const action = moveRequest.bind(null, request.id, request.status, to, filter, page);
            if (to === "in_progress") return <form key={to} action={action}>
              <button type="submit" className={styles.primary}>{actions[to]}</button>
            </form>;
            const cancel = to === "cancelled";
            return <Editor key={to} label={actions[to]} title={cancel ? "Отменить заявку?" : "Завершить заявку?"}>
              <p>{request.title} · <SubmissionDate date={request.requestedAt} /></p>
              <p>Клиент увидит новый статус. Вернуть заявку в работу уже не получится.</p>
              <form action={action}><button type="submit" className={cancel ? styles.secondaryAction : styles.primary}>
                {cancel ? "Да, отменить" : "Да, завершить"}
              </button></form>
            </Editor>;
          })}
        </div>}
      </li>)}
    </ul> : <div className={styles.empty}>Заявок с таким статусом пока нет.</div>}
    {(page > 1 || hasNext) && <nav className={styles.heroActions} aria-label="Страницы заявок">
      {page > 1 && <a className={styles.secondary} href={queueUrl(filter, page - 1)}>Назад</a>}
      {hasNext && <a className={styles.secondary} href={queueUrl(filter, page + 1)}>Дальше</a>}
    </nav>}
  </section>;
}
