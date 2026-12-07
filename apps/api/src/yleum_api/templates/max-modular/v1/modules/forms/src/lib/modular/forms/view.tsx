import { randomUUID } from "node:crypto";
import { redirect } from "next/navigation";
import { resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkStatus } from "@/lib/modular/workflow";
import {
  createCleaningForm, formsCalculatorInstalled, formsRequestsInstalled, listFormDefinitions,
  listOwnFormQuotes, listOwnFormSubmissions, loadFormDefinition, loadOwnFormSubmissionDetail, saveFormDefinition, saveFormSubmission,
  sendFormRequest, type FormRecord, type FormSubmissionView, type FormsScreen,
} from "./store";
import { hasFormPricing, requestStatusLabels, type FormAnswer, type FormRequestStatus } from "./model";
import { FormEditor } from "./editor";
import { RespondForm, type FormResponseResult } from "./respond";
import styles from "@/app/module-app.module.css";
import ui from "./forms.module.css";

const screenTitles = { forms: "Формы", calculator: "Калькулятор" };

async function saveConfiguration(id: string, version: number, draft: unknown) {
  "use server";
  const actor = await resolveModuleActor();
  if (actor?.role !== "admin") return { message: "Настройка форм доступна администратору." };
  const result = await saveFormDefinition(actor, id, version, draft);
  if (result === "saved") return { href: sectionHref("forms", { edit: id, done: "saved" }) };
  if (result === "changed") return { message: "Форма уже изменилась. Откройте её заново перед сохранением." };
  return { message: "Проверьте название, цены и условия. В каждом списке должно быть от 1 до 12 разных вариантов." };
}

async function addCleaningStarter() {
  "use server";
  const actor = await resolveModuleActor();
  if (actor?.role !== "admin") redirect(sectionHref("forms"));
  const id = await createCleaningForm(actor);
  redirect(sectionHref("forms", id ? { edit: id } : { done: "unavailable" }));
}

async function submitResponse(screen: FormsScreen, id: string, version: number, expectedActor: string, form: FormData): Promise<FormResponseResult> {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) return { message: "Откройте приложение в MAX и войдите снова." };
  if (actor.id !== expectedActor) return { message: "Учётная запись MAX изменилась. Откройте анкету заново." };
  const result = await saveFormSubmission(actor, id, version, screen, form);
  return "id" in result ? { href: sectionHref(screen, { response: result.id, done: "response" }) } : result;
}

async function submitResponseFallback(screen: FormsScreen, id: string, version: number, expectedActor: string, form: FormData) {
  "use server";
  const result = await submitResponse(screen, id, version, expectedActor, form);
  redirect("href" in result ? result.href : sectionHref(screen, { form: id, done: "invalid" }));
}

async function sendRequest(screen: FormsScreen, submissionId: string) {
  "use server";
  const actor = await resolveModuleActor();
  const sent = actor && await sendFormRequest(actor, submissionId);
  redirect(sectionHref(screen, { response: submissionId, done: sent ? "sent" : "unavailable" }));
}

function emptyDefinition(): FormRecord {
  return {
    id: randomUUID(), revision: 0, title: "", description: "", published: false, acceptsRequests: false,
    basePriceMinor: null,
    fields: [{ id: randomUUID(), label: "", kind: "text", required: true, options: [], priceMinor: null, showWhen: null }],
  };
}

async function AdminForms({ actor, query }: ModuleViewProps) {
  const edit = typeof query.edit === "string" ? query.edit : "";
  if (edit) {
    const form = edit === "new" ? emptyDefinition() : await loadFormDefinition(actor, edit);
    return <section className={`${styles.section} ${ui.work}`}>
      <a className={styles.scheduleLink} href={sectionHref("forms")}>Все формы</a>
      <h2>{edit === "new" ? "Новая форма" : "Настройка формы"}</h2>
      {query.done === "saved" && <p role="status">Форма сохранена.</p>}
      {form ? <div className={styles.item}>
        <FormEditor key={`${form.id}:${form.revision}`} form={form} calculator={formsCalculatorInstalled} requests={formsRequestsInstalled}
          saveAction={saveConfiguration.bind(null, form.id, form.revision)} />
      </div> : <div className={styles.empty}>Форма не найдена.</div>}
    </section>;
  }
  const forms = await listFormDefinitions(actor);
  return <section className={`${styles.section} ${ui.work}`}>
    <h2>Управление формами</h2>
    <div className={styles.heroActions}>
      <a className={styles.primary} href={sectionHref("forms", { edit: "new" })}>Новая форма</a>
      <form action={addCleaningStarter}><button className={styles.secondary} type="submit">Добавить готовую форму уборки</button></form>
    </div>
    {query.done === "unavailable" && <p role="alert" className={ui.error}>Не удалось открыть форму уборки.</p>}
    {forms.length ? <ul className={`${styles.list} ${ui.space}`}>
      {forms.map(form => <li className={styles.item} key={form.id}>
        <div className={styles.itemHeader}>
          <h3><a className={styles.productLink} href={sectionHref("forms", { edit: form.id })}>{form.title}</a></h3>
          <WorkStatus tone={form.published ? "done" : "neutral"}>{form.published ? "Открыта клиентам" : "Черновик"}</WorkStatus>
        </div>
        {form.description && <p>{form.description}</p>}
      </li>)}
    </ul> : <div className={styles.empty}>Создайте форму, которую смогут заполнить клиенты.</div>}
  </section>;
}

export function FormAnswers({ answers }: { answers: FormAnswer[] }) {
  return answers.length ? <dl className={ui.answers}>
    {answers.map((answer, index) => <div key={index}><dt>{answer.label}</dt><dd>{answer.value}</dd></div>)}
  </dl> : null;
}

export function FormRequestBadge({ status }: { status: FormRequestStatus }) {
  const tone = status === "completed" ? "done" : status === "cancelled" ? "neutral" : "active";
  return <WorkStatus tone={tone}>{requestStatusLabels[status]}</WorkStatus>;
}

export function SubmissionDate({ date }: { date: Date }) {
  return <time dateTime={date.toISOString()}>{date.toLocaleDateString("ru-RU", { dateStyle: "medium" })}</time>;
}

export function SubmissionList({ submissions, screen }: { submissions: FormSubmissionView[]; screen: FormsScreen }) {
  return <ul className={styles.list}>
    {submissions.map(result => <li className={styles.item} key={result.id}>
      <div className={styles.itemHeader}>
        <div>
          <h3><a className={styles.productLink} href={sectionHref(screen, { response: result.id })}>{result.title}</a></h3>
          <SubmissionDate date={result.createdAt} />
        </div>
        {result.status && <FormRequestBadge status={result.status} />}
      </div>
      {result.quoteMinor !== null && <strong>{rubles.format(result.quoteMinor / 100)}</strong>}
      {result.paymentState && result.status !== "cancelled" && <p>
        <a className={styles.scheduleLink} href={sectionHref("payments", { kind: "estimate", subject: result.id }, "payments-title")}>
          {result.paymentState === "succeeded" ? "Оплачено · статус чека" : result.paymentState === "pending" ? "Проверить оплату" : "Оплатить смету"}
        </a>
      </p>}
    </li>)}
  </ul>;
}

async function ResponseDetail({ actor, screen, response, done }: Pick<ModuleViewProps, "actor"> & {
  screen: FormsScreen; response: string; done: ModuleViewProps["query"][string];
}) {
  const result = await loadOwnFormSubmissionDetail(actor, response);
  return <section className={`${styles.section} ${ui.work}`}>
    <a className={styles.scheduleLink} href={sectionHref(screen, { view: "history" })}>
      {screen === "calculator" ? "Мои расчёты" : "Мои ответы"}
    </a>
    <h2>{result?.title ?? "Сохранённый ответ"}</h2>
    {!result && <div className={styles.empty}>Ответ не найден.</div>}
    {result && <>
      {done === "response" && <p role="status">{result.quoteMinor === null ? "Ответ сохранён." : "Расчёт сохранён."}</p>}
      {done === "sent" && result.status && <p role="status">Заявка отправлена.</p>}
      {done === "unavailable" && <p role="alert" className={ui.error}>Приём заявок по этой форме закрыт.</p>}
      <article className={styles.item}>
        <div className={styles.itemHeader}>
          <SubmissionDate date={result.createdAt} />
          {result.status && <FormRequestBadge status={result.status} />}
        </div>
        <FormAnswers answers={result.answers} />
        {!!result.quoteLines?.length && <ul className={styles.lines} aria-label="Состав расчёта">
          {result.quoteLines.map((line, index) => <li key={index}>{line.label} · {line.quantity.toLocaleString("ru-RU")} × {rubles.format(line.unitMinor / 100)} = {rubles.format(line.totalMinor / 100)}</li>)}
        </ul>}
        {result.quoteMinor !== null && <p className={styles.summaryLine}>Сумма расчёта <strong>{rubles.format(result.quoteMinor / 100)}</strong></p>}
        {formsRequestsInstalled && result.acceptsRequests && !result.status && <form className={styles.form} action={sendRequest.bind(null, screen, result.id)}>
          <button type="submit">Отправить заявку</button>
        </form>}
        {result.status && <a className={styles.scheduleLink} href={sectionHref("requests")}>Мои заявки</a>}
      </article>
    </>}
  </section>;
}

export async function CustomerForms({ actor, query, screen }: ModuleViewProps & { screen: FormsScreen }) {
  const calculator = screen === "calculator";
  const historyTitle = calculator ? "Мои расчёты" : "Мои ответы";
  if (typeof query.response === "string") {
    return <ResponseDetail actor={actor} screen={screen} response={query.response} done={query.done} />;
  }
  if (typeof query.form === "string") {
    const form = await loadFormDefinition(actor, query.form);
    const priced = !!form && formsCalculatorInstalled && hasFormPricing(form);
    return <section className={`${styles.section} ${ui.work}`}>
      <a className={styles.scheduleLink} href={sectionHref(screen)}>{calculator ? "Все расчёты" : "Все формы"}</a>
      {form && (!calculator || priced) && <h2>{form.title}</h2>}
      {query.done === "invalid" && <p role="alert" className={ui.error}>Проверьте ответы и отправьте форму ещё раз.</p>}
      {form && (!calculator || priced) ? <article className={styles.item}>
        {form.description && <p>{form.description}</p>}
        <RespondForm key={`${form.id}:${form.revision}`} fields={form.fields} priced={priced} submissionKey={randomUUID()}
          submitAction={submitResponse.bind(null, screen, form.id, form.revision, actor.id)}
          fallbackAction={submitResponseFallback.bind(null, screen, form.id, form.revision, actor.id)} />
      </article> : <div className={styles.empty}>Эта форма сейчас недоступна.</div>}
    </section>;
  }

  const history = query.view === "history";
  const submissions = history ? await (calculator ? listOwnFormQuotes(actor) : listOwnFormSubmissions(actor)) : [];
  const forms = history ? [] : (await listFormDefinitions(actor)).filter(form => !calculator || hasFormPricing(form));
  const title = screenTitles[screen];
  return <section className={`${styles.section} ${ui.work}`}>
    {history && <h2>{historyTitle}</h2>}
    <a className={styles.scheduleLink} href={sectionHref(screen, history ? {} : { view: "history" })}>{history ? title : historyTitle}</a>
    {history && (submissions.length ? <SubmissionList submissions={submissions} screen={screen} /> :
      <div className={styles.empty}>{calculator ? "Сохранённых расчётов пока нет." : "Сохранённых ответов пока нет."}</div>)}
    {!history && (forms.length ? <ul className={styles.list}>
      {forms.map(form => <li className={styles.item} key={form.id}>
        <h3><a className={styles.productLink} href={sectionHref(screen, { form: form.id })}>{form.title}</a></h3>
        {form.description && <p>{form.description}</p>}
      </li>)}
    </ul> : <div className={styles.empty}>{calculator ? "Пока нет доступных расчётов." : "Пока нет доступных форм."}</div>)}
  </section>;
}

export function FormsSection(props: ModuleViewProps) {
  if (props.actor.role === "admin") return <AdminForms {...props} />;
  if (props.actor.role === "customer") return <CustomerForms {...props} screen="forms" />;
  return <section className={styles.section}>
    <div className={styles.empty}>Формы для клиентов настраивает администратор.</div>
    {formsRequestsInstalled && <a className={styles.scheduleLink} href={sectionHref("requests")}>Открыть заявки</a>}
  </section>;
}
