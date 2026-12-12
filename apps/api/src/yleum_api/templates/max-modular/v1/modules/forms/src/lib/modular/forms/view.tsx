import { confirmQuote,readDraft,writeDraft,type Draft } from "./policy";
import { customerUpdate,updateRequest,pickup,type Target } from "./workflow";
import { Pickup } from "./workflow-ui";
import { randomUUID } from "node:crypto";
import { redirect } from "next/navigation";
import { resolveModuleActor, type ModuleViewProps } from "@/lib/modular/actor";
import { Editor, LocalTime } from "@/lib/modular/controls";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { ActionRow, WorkStatus } from "@/lib/modular/workflow";
import {
  formsCalculatorInstalled, formsRequestsInstalled, listFormDefinitions,
  documentsInstalled, tasksInstalled, submissionHistory, loadFormDefinition, loadOwnFormSubmissionDetail, saveFormDefinition, saveFormSubmission,
  sendFormRequest, withdrawFormRequest, type FormRecord, type FormSubmissionView, type FormsScreen,
} from "./store";
import plan from "@/lib/modular/composition.json";
import { cleaningStarter, hasFormPricing, requestStatusLabels, type FormAnswer, type FormRequestStatus } from "./model";
import { FormEditor } from "./editor";
import { Consultation, DownloadAnswer, RespondForm, type FormResponseResult } from "./respond";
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

async function submitResponse(screen: FormsScreen, id: string, version: number, expectedActor: string, form: FormData): Promise<FormResponseResult> {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) return { message: "Откройте приложение в MAX и войдите снова." };
  if (actor.id !== expectedActor) return { message: "Учётная запись MAX изменилась. Откройте анкету заново." };
  const result = await saveFormSubmission(actor, id, version, screen, form);
  return "id" in result ? { href: sectionHref(screen, { response: result.id, done: "response" }) } : result;
}

async function saveDraft(id:string,version:number,owner:string,draft:Draft){
  "use server";
  const actor=await resolveModuleActor();
  return !!actor && actor.id===owner && writeDraft(actor,id,version,draft);
}

async function decide(screen:FormsScreen,id:string,origin:Record<string,string>,version:number,action:string,form:FormData){
  "use server";
  const actor=await resolveModuleActor();
  if(!actor)redirect("/");
  const done=action==="confirm" ? await confirmQuote(actor,id) ? "confirmed":"changed"
    : await updateRequest(actor,id,version,action,form);
  redirect(sectionHref(screen,{...origin,response:id,done}));
}

export function targetLabel(target:Target){
  if(target.kind==="order")return target.name+" × "+target.quantity+" · "+rubles.format(target.price*target.quantity/100);
  const start=new Date(target.start).toLocaleString("ru-RU",{timeZone:target.zone,dateStyle:"medium",timeStyle:"short"});
  const end=new Date(target.end).toLocaleTimeString("ru-RU",{timeZone:target.zone,hour:"2-digit",minute:"2-digit"});
  return [target.name,target.host,start+" – "+end,target.zone,rubles.format(target.price/100)].filter(Boolean).join(" · ");
}

async function NextStep({actor,screen,id,origin}:{actor:ModuleViewProps["actor"];screen:FormsScreen;id:string;origin:Record<string,string>}){
  const event=await customerUpdate(actor,id);
  if(!event)return null;
  if(event.reason)return <p>Причина отмены · {event.reason}</p>;
  const target=event.target;
  if(!target)return null;
  const order=target.kind==="order";
  const schedule=order&&!target.result ? await pickup():null;
  const act=decide.bind(null,screen,id,origin,event.version);
  return <section className={ui.notice}>
    <h3>{target.result ? order?"Заказ оформлен":"Запись подтверждена" : order?"Оформить заказ?":"Подтвердить запись?"}</h3>
    <p>{targetLabel(target)}</p>
    {target.result?<a className={styles.scheduleLink}
      href={order?sectionHref(plan.install_order.includes("orders")?"orders":"cart",{order:target.result}):sectionHref("booking",{filter:"mine",focus:target.id})}>
      {order?"Открыть заказ":"Мои записи"}</a>:<>
      <small>Это предложение команды. Сверьте его с расчётом. Наличие проверим при подтверждении. Деньги сейчас не спишутся.</small>
      <form className={styles.form} action={act.bind(null,"convert")}>
        {schedule?.scheduled && (schedule.windows.length ? <Pickup windows={schedule.windows}/> : <p>Нет свободного времени для выдачи. Вернитесь позже.</p>)}
        {target.kind==="booking" && target.seats!==null && <label>Число гостей<input name="guests" type="number" min={1} max={target.seats} required/></label>}
        <button type="submit" disabled={schedule?.scheduled&&!schedule.windows.length}>{order?"Оформить заказ":"Записаться"}</button>
      </form>
      <form action={act.bind(null,"decline")}><button className={styles.secondaryAction} type="submit">Отклонить предложение</button></form>
    </>}
  </section>;
}

function archiveOrigin(requests: boolean, page: unknown) {
  const origin: Record<string, string> = {};
  if (requests) origin.from = "requests";
  if (typeof page === "string" && /^[1-9]\d{0,7}$/.test(page) && page !== "1") origin.page = page;
  return origin;
}

async function sendRequest(screen: FormsScreen, submissionId: string, origin: Record<string, string>) {
  "use server";
  const actor = await resolveModuleActor();
  const sent = actor && await sendFormRequest(actor, submissionId);
  redirect(sectionHref(screen, { ...archiveOrigin(false, origin.page), response: submissionId, done: sent ? "sent" : "unavailable" }));
}

const preset = plan.composition.preset;
const exampleName = preset === "cafe" ? "Заявка на мероприятие"
  : preset === "beauty" ? "Консультация перед записью" : "Уборка квартиры";

async function withdraw(screen: FormsScreen, submissionId: string, origin: Record<string, string>) {
  "use server";
  const actor = await resolveModuleActor();
  const changed = actor && await withdrawFormRequest(actor, submissionId);
  redirect(sectionHref(screen, { ...archiveOrigin(origin.from === "requests", origin.page), response: submissionId, done: changed ? "withdrawn" : "check-status" }));
}

function newDefinition(example: boolean): FormRecord {
  const draft: FormRecord = {
    id: randomUUID(), revision: 0, title: "", description: "", published: false, acceptsRequests: false,
    basePriceMinor: null,
    fields: [{ id: randomUUID(), label: "", kind: "text", required: true, options: [], priceMinor: null, showWhen: null }],
  };
  if (!example) return draft;
  if (preset !== "beauty" && preset !== "cafe") {
    return { ...draft, ...cleaningStarter(formsCalculatorInstalled, formsRequestsInstalled), published: false };
  }
  const field = (label: string, required = true): FormRecord["fields"][number] => ({
    ...draft.fields[0], id: randomUUID(), label, required,
  });
  const gathering = preset === "cafe";
  return {
    ...draft, title: exampleName, acceptsRequests: formsRequestsInstalled,
    description: gathering ? "Расскажите о встрече. Дату и меню согласуем отдельно." : "Расскажите, какую услугу вы хотите. Время визита выбирается отдельно.",
    fields: gathering ? [
      { ...field("Сколько будет гостей?"), kind: "number", priceMinor: formsCalculatorInstalled ? 150000 : null },
      field("Желаемая дата и время"), field("Пожелания к меню", false),
    ] : [field("Какая услуга вас интересует?"), field("Что важно учесть?", false)],
  };
}

async function AdminForms({ actor, query }: ModuleViewProps) {
  const edit = typeof query.edit === "string" ? query.edit : "";
  if (edit) {
    const form = edit === "new" ? newDefinition(query.example === "1") : await loadFormDefinition(actor, edit);
    return <section className={`${styles.section} ${ui.work}`}>
      <a className={styles.scheduleLink} href={sectionHref("forms")}>Все формы</a>
      <h2>{edit === "new" ? "Новая форма" : "Настройка формы"}</h2>
      {edit === "new" && query.example === "1" && <p>Это пример. Проверьте вопросы и условия перед публикацией. Пока клиенты его не видят.</p>}
      {query.done === "saved" && <p data-visual-status="" role="status">Форма сохранена.</p>}
      {form ? <div data-visual-card="" className={styles.item}>
        <FormEditor key={`${form.id}:${form.revision}`} form={form} calculator={formsCalculatorInstalled} requests={formsRequestsInstalled} documents={documentsInstalled}
          saveAction={saveConfiguration.bind(null, form.id, form.revision)} />
      </div> : <div className={styles.empty}>Форма не найдена.</div>}
    </section>;
  }
  const forms = await listFormDefinitions(actor);
  return <section className={`${styles.section} ${ui.work}`}>
    <h2>Управление формами</h2>
    <div className={styles.heroActions}>
      <a data-visual-primary="" className={styles.primary} href={sectionHref("forms", { edit: "new" })}>Новая форма</a>
      <a className={styles.secondary} href={sectionHref("forms", { edit: "new", example: "1" })}>Взять за основу «{exampleName}»</a>
    </div>

    {forms.length ? <ul data-visual-list="" className={`${styles.list} ${ui.space}`}>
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

export function HistoryPages({ screen, page, more }: {
  screen: FormsScreen | "requests" | "documents" | "ai_tasks"; page: number; more: boolean;
}) {
  const link = (n: number) => sectionHref(screen, { view: "history", page: String(n) });
  return page > 1 || more ? <nav className={styles.pagination} aria-label="Страницы истории">
    {page > 1 && <a className={styles.secondary} href={link(page - 1)}>Новее</a>}
    {more && <a className={styles.secondary} href={link(page + 1)}>Раньше</a>}
  </nav> : null;
}

export function RequestNumber({ id }: { id: string }) {
  return <small>Заявка №{id.slice(0, 8).toUpperCase()}</small>;
}

export function SubmissionDate({ date }: { date: Date }) {
  return <LocalTime iso={date.toISOString()} />;
}

export function SubmissionList({ submissions, screen, page, requests = false }: {
  submissions: FormSubmissionView[]; screen: FormsScreen; page: number; requests?: boolean;
}) {
  const origin = archiveOrigin(requests, String(page));
  return <ul className={styles.list}>
    {submissions.map(result => <li key={result.id}>
      <ActionRow href={sectionHref(screen, { response: result.id, ...origin })} title={result.title}
        action={requests ? "Открыть заявку" : screen === "calculator" ? "Посмотреть расчёт" : "Посмотреть ответы"}>
        <div className={styles.itemHeader}>
          <div>№ {result.id.slice(0,8)} · версия {result.version} · <SubmissionDate date={result.createdAt} /></div>
          {result.status && <FormRequestBadge status={result.status} />}
        </div>
        {result.quoteMinor !== null && <strong data-visual-price="">{rubles.format(result.quoteMinor / 100)}</strong>}
      </ActionRow>
    </li>)}
  </ul>;
}

async function ResponseDetail({ actor, screen, response, query }: Pick<ModuleViewProps, "actor" | "query"> & {
  screen: FormsScreen; response: string;
}) {
  const { done } = query;
  const requests = formsRequestsInstalled && query.from === "requests";
  const origin = archiveOrigin(requests, query.page);
  const history = { view: "history", page: origin.page ?? "1" };
  const result = await loadOwnFormSubmissionDetail(actor, response);
  return <section className={`${styles.section} ${ui.work}`}>
    <a className={styles.scheduleLink} href={sectionHref(requests ? "requests" : screen, history)}>
      {requests ? "К моим заявкам" : screen === "calculator" ? "Мои расчёты" : "Мои ответы"}
    </a>
    <h2>{result?.title ?? "Сохранённый ответ"}</h2>
    {!result && <div className={styles.empty}>Ответ не найден.</div>}
    {result && <>
      {done === "response" && <p data-visual-status="" role="status">{result.quoteMinor === null ? "Ответ сохранён." : "Расчёт сохранён."}</p>}
      {done === "sent" && result.status === "new" && <p data-visual-status="" role="status">Заявка отправлена.</p>}
      {done === "withdrawn" && result.status === "cancelled" && <p role="status">Заявка отозвана. Ответы сохранены.</p>}
      {done === "check-status" && result.status === "in_progress" && <p role="status">Команда уже взяла заявку в работу. Для отмены свяжитесь с исполнителем.</p>}
      {done === "unavailable" && <p role="alert" className={ui.error}>Приём заявок по этой форме закрыт.</p>}
      <article data-visual-card="" className={styles.item}>
        <div className={styles.itemHeader}>
          <div>№ {result.id.slice(0,8)} · версия {result.version} · <SubmissionDate date={result.createdAt} /></div>
          {result.status && <FormRequestBadge status={result.status} />}
        </div>
        <FormAnswers answers={result.answers} />
        {!!result.quoteLines?.length && <ul className={styles.lines} aria-label="Состав расчёта">
          {result.quoteLines.map((line, index) => <li key={index}>{line.label} · {line.quantity.toLocaleString("ru-RU")} × {rubles.format(line.unitMinor / 100)} = {rubles.format(line.totalMinor / 100)}</li>)}
        </ul>}
        {result.quoteMinor !== null && <p className={styles.summaryLine}>Сумма расчёта <strong data-visual-price="">{rubles.format(result.quoteMinor / 100)}</strong></p>}
        {done==="changed"&&<p role="status">Условия изменились. Проверьте актуальную заявку.</p>}
        {done==="updated"&&<p data-visual-status="" role="status">Ваш ответ передан команде.</p>}
        {result.status&&<NextStep actor={actor} screen={screen} id={result.id} origin={origin}/>}
        {result.expires&&<p>{result.expired?"Срок расчёта истёк":"Стоимость действует до"} · <SubmissionDate date={result.expires}/>
          {result.expired&&<> · <a href={sectionHref(screen)}>Получить новый расчёт</a></>}</p>}
        {result.confirmed&&<p>Стоимость подтверждена · <SubmissionDate date={result.confirmed}/></p>}
        {result.hasReceipt&&result.quoteMinor!==null&&!result.confirmed&&!result.expired&&
          <form className={styles.form} action={decide.bind(null,screen,result.id,origin,0,"confirm")}>
            <small>Подтверждение сохраняет ваше согласие с суммой. Оплата и отправка заявки выполняются отдельно.</small>
            <button type="submit">Подтвердить сумму · {rubles.format(result.quoteMinor/100)}</button>
          </form>}
        {formsRequestsInstalled && result.acceptsRequests && !result.status && !result.expired &&
          (!result.hasReceipt || result.quoteMinor===null || result.confirmed) && <form className={styles.form} action={sendRequest.bind(null, screen, result.id, origin)}>
          <button data-visual-primary="" type="submit">Отправить заявку</button>
        </form>}
        <div className={styles.heroActions}>
        {tasksInstalled && <a className={styles.scheduleLink}
          href={sectionHref("ai_tasks", { response: result.id })}>ИИ по этой анкете</a>}
        {documentsInstalled && <DownloadAnswer id={result.id} />}
        {actor.role === "customer" && result.status === "new" &&
          <Editor label="Отозвать заявку" title="Отозвать заявку?">
            <p>Команда увидит отмену. Ответы и расчёт останутся у вас.</p>
            <form action={withdraw.bind(null, screen, result.id, origin)}>
              <button type="submit" className={styles.secondaryAction}>Да, отозвать</button>
            </form>
          </Editor>}
        {result.status && !requests && <a className={styles.scheduleLink} href={sectionHref("requests")}>Мои заявки</a>}
        </div>
      </article>
    </>}
  </section>;
}

export async function CustomerForms({ actor, query, screen }: ModuleViewProps & { screen: FormsScreen }) {
  const calculator = screen === "calculator";
  const historyTitle = calculator ? "Мои расчёты" : "Мои ответы";
  if (typeof query.response === "string") {
    return <ResponseDetail actor={actor} screen={screen} response={query.response} query={query} />;
  }
  if (typeof query.form === "string") {
    const form = await loadFormDefinition(actor, query.form);
    const priced = !!form && formsCalculatorInstalled && hasFormPricing(form);
    return <section className={`${styles.section} ${ui.work}`}>
      <a className={styles.scheduleLink} href={sectionHref(screen)}>{calculator ? "Все расчёты" : "Все формы"}</a>
      {form && (!calculator || priced) && <h2>{form.title}</h2>}
      {query.done === "invalid" && <p role="alert" className={ui.error}>Проверьте ответы и отправьте форму ещё раз.</p>}
      {form && (!calculator || priced) ? <article data-visual-card="" className={styles.item}>
        {form.description && <p>{form.description}</p>}
        <RespondForm key={`${actor.id}:${form.id}:${form.revision}`} definition={form} priced={priced} initial={await readDraft(actor,form.id,form.revision)??{key:randomUUID(),sequence:0,step:0,answers:{}}}
          submitAction={submitResponse.bind(null, screen, form.id, form.revision, actor.id)}
          saveAction={saveDraft.bind(null,form.id,form.revision,actor.id)} />
      </article> : <div className={styles.empty}>Эта форма сейчас недоступна.</div>}
    </section>;
  }

  const history = query.view === "history";
  const archive = history ? await submissionHistory(actor, screen, query.page) : null;
  const forms = history ? [] : (await listFormDefinitions(actor)).filter(form => !calculator || hasFormPricing(form));
  const title = screenTitles[screen];
  return <section className={`${styles.section} ${ui.work}`}>
    {history && <h2>{historyTitle}</h2>}
    <a className={styles.scheduleLink} href={sectionHref(screen, history ? {} : { view: "history" })}>{history ? title : historyTitle}</a>
    {archive && (archive.entries.length ? <SubmissionList submissions={archive.entries} screen={screen} page={archive.page} /> :
      <div className={styles.empty}>{calculator ? "Сохранённых расчётов пока нет." : "Сохранённых ответов пока нет."}</div>)}
    {archive && <HistoryPages screen={screen} {...archive} />}
    {!history && (forms.length ? <ul className={styles.list}>
      {forms.map(form => <li key={form.id}>
        <ActionRow href={sectionHref(screen, { form: form.id })} title={form.title}
          action={form.hasDraft ? "Продолжить заполнение" : calculator ? "Рассчитать стоимость" : "Заполнить анкету"}>
          {form.description && <p>{form.description}</p>}
        </ActionRow>
      </li>)}
    </ul> : <div className={styles.empty}>{calculator ? "Пока нет доступных расчётов." : "Пока нет доступных форм."}</div>)}
  </section>;
}

export async function TeamForms({ actor, query, screen }: ModuleViewProps & { screen: FormsScreen }) {
  const calculator = screen === "calculator";
  const forms = (await listFormDefinitions(actor)).filter(form => !calculator || hasFormPricing(form));
  const selected = forms.find(form => form.id === query.form);
  return <section className={styles.section}>
    <h2>{selected?.title ?? (calculator ? "Рассчитать стоимость" : "Анкеты для консультации")}</h2>
    {selected ? <>
      <a className={styles.scheduleLink} href={sectionHref(screen)}>К списку</a>
      {selected.description && <p>{selected.description}</p>}
      <Consultation key={selected.id} definition={selected} priced={formsCalculatorInstalled && hasFormPricing(selected)} />
    </> : forms.length ? <ul className={styles.list}>
      {forms.map(form => <li key={form.id}>
        <ActionRow href={sectionHref(screen, { form: form.id })} title={form.title}
          action={calculator ? "Рассчитать стоимость" : "Открыть анкету"}>
          {!form.published && <small>Черновик</small>}
        </ActionRow>
      </li>)}
    </ul> : <p>{calculator ? "Пока нет анкет с ценами." : "Пока нет опубликованных анкет."}</p>}
    {actor.role === "admin" && <a className={styles.scheduleLink} href={sectionHref("forms")}>Настроить анкеты и цены</a>}
    {formsRequestsInstalled && <a className={styles.scheduleLink} href={sectionHref("requests")}>Открыть заявки</a>}
  </section>;
}

export function FormsSection(props: ModuleViewProps) {
  if (props.actor.role === "admin") return <AdminForms {...props} />;
  return props.actor.role === "customer" ? <CustomerForms {...props} screen="forms" /> : <TeamForms {...props} screen="forms" />;
}
