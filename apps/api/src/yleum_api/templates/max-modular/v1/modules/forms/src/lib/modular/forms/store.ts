import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";
import { money } from "@/lib/modular/money";
import { inProjectTransaction } from "@/lib/modular/transaction";
import {
  cleaningStarter, conditionChoices, evaluateForm, formFieldKinds, formRequestStatuses, hasFormPricing,
  maxFormFields, maxFormOptions, requestTransitions,
  type FormAnswer, type FormDefinition, type FormField, type FormRequestStatus, type QuoteLine,
} from "./model";

export type { FormRequestStatus } from "./model";

export const formsCalculatorInstalled = composition.install_order.includes("calculator");
export const formsRequestsInstalled = composition.install_order.includes("requests");
export const formPaymentsInstalled = formsCalculatorInstalled && formsRequestsInstalled
  && composition.composition.integrations.includes("yookassa");
export const maxEstimatePaymentMinor = 100_000_000;

type EstimatePaymentState = "approved" | "pending" | "succeeded";

export type FormRecord = FormDefinition & { id: string; revision: number };
export type FormSubmissionView = {
  id: string;
  title: string;
  answers: FormAnswer[];
  quoteMinor: number | null;
  createdAt: Date;
  status: FormRequestStatus | null;
  paymentState?: EstimatePaymentState | null;
};
export type FormsScreen = "forms" | "calculator";

const uuid = z.string().uuid().transform(value => value.toLowerCase());
const revision = z.number().int().min(0).max(2147483646);
const rup = z.string().trim().pipe(z.union([z.literal("").transform(() => null), money]));
const draft = z.object({
  title: z.string().trim().min(1).max(120),
  description: z.string().trim().max(600),
  fields: z.array(z.object({
    id: uuid,
    label: z.string().trim().min(1).max(120),
    kind: z.enum(formFieldKinds),
    required: z.boolean(),
    optionsText: z.string().max(1200).transform(value => value.split(/\r?\n/).map(line => line.trim()).filter(Boolean))
      .pipe(z.array(z.string().max(80)).max(maxFormOptions)),
    priceRubles: rup,
    showWhen: z.object({ fieldId: uuid, value: z.string().min(1).max(80) }).strict().nullable(),
  }).strict()).min(1).max(maxFormFields),
  basePriceRubles: rup,
  acceptsRequests: z.boolean(),
  published: z.boolean(),
}).strict();

function parseDefinition(raw: unknown): FormDefinition | null {
  const parsed = draft.safeParse(raw);
  if (!parsed.success) return null;
  const { fields, basePriceRubles, ...input } = parsed.data;
  const prior = new Map<string, FormField>();
  for (const { optionsText: options, priceRubles: price, ...field } of fields) {
    if (prior.has(field.id)) return null;
    if (field.kind === "select" && (!options.length || new Set(options).size !== options.length)) return null;
    if (field.showWhen) {
      const source = prior.get(field.showWhen.fieldId);
      if (!source || !conditionChoices(source).some(([value]) => value === field.showWhen?.value)) return null;
    }
    prior.set(field.id, {
      ...field,
      options: field.kind === "select" ? options : [],
      priceMinor: formsCalculatorInstalled && (field.kind === "number" || field.kind === "checkbox") ? price : null,
    });
  }
  return {
    ...input, fields: [...prior.values()], basePriceMinor: formsCalculatorInstalled ? basePriceRubles : null,
    acceptsRequests: formsRequestsInstalled && input.acceptsRequests,
  };
}

const formColumns = `id, revision, title, description, fields, base_price_minor as "basePriceMinor",
  accepts_requests as "acceptsRequests", published`;

export async function listFormDefinitions(actor: ModuleActor): Promise<FormRecord[]> {
  return (await pool.query<FormRecord>(`
    select ${formColumns} from module_forms where published or $1 = 'admin'
    order by created_at desc, id
  `, [actor.role])).rows;
}

export async function loadFormDefinition(actor: ModuleActor, formId: string): Promise<FormRecord | null> {
  if (!uuid.safeParse(formId).success) return null;
  const result = await pool.query<FormRecord>(`
    select ${formColumns} from module_forms where id = $1 and (published or $2 = 'admin')
  `, [formId, actor.role]);
  return result.rows[0] ?? null;
}

function definitionValues(definition: FormDefinition) {
  return [definition.title, definition.description, JSON.stringify(definition.fields),
    definition.basePriceMinor, definition.acceptsRequests, definition.published];
}

export async function saveFormDefinition(actor: ModuleActor, id: string, version: number, raw: unknown) {
  if (actor.role !== "admin" || !uuid.safeParse(id).success || !revision.safeParse(version).success) return "invalid";
  const definition = parseDefinition(raw);
  if (!definition) return "invalid";
  const values = [id, ...definitionValues(definition)];
  const result = version === 0 ? await pool.query(`
    insert into module_forms (id, title, description, fields, base_price_minor, accepts_requests, published)
    values ($1, $2, $3, $4, $5, $6, $7) on conflict (id) do nothing
  `, values) : await pool.query(`
    update module_forms set title = $2, description = $3, fields = $4, base_price_minor = $5,
      accepts_requests = $6, published = $7, revision = revision + 1, updated_at = now()
    where id = $1 and revision = $8
  `, [...values, version]);
  return result.rowCount === 1 ? "saved" : "changed";
}

export async function createCleaningForm(actor: ModuleActor): Promise<string | null> {
  if (actor.role !== "admin") return null;
  const definition = cleaningStarter(formsCalculatorInstalled, formsRequestsInstalled);
  const added = await pool.query<{ id: string }>(`
    insert into module_forms (title, description, fields, base_price_minor, accepts_requests, published, starter_key)
    values ($1, $2, $3, $4, $5, $6, 'cleaning') on conflict (starter_key) do nothing returning id
  `, definitionValues(definition));
  if (added.rows[0]) return added.rows[0].id;
  const existing = await pool.query<{ id: string }>("select id from module_forms where starter_key = 'cleaning'");
  return existing.rows[0]?.id ?? null;
}

const submissionColumns = `s.id, s.title, s.answers, s.quote_minor as "quoteMinor",
  s.created_at as "createdAt", r.status`;
const submissionRequests = `from module_form_submissions s left join module_form_requests r on r.submission_id = s.id`;
const paymentColumn = ', payment.state as "paymentState"';
const paymentJoin = "left join module_form_payments payment on payment.submission_id = r.submission_id";

async function ownedSubmissions(actor: ModuleActor, kind: "responses" | "requests" | "quotes"): Promise<FormSubmissionView[]> {
  const includePayment = formPaymentsInstalled && kind === "requests";
  return (await pool.query<FormSubmissionView>(`
    select ${submissionColumns}${includePayment ? paymentColumn : ""} ${submissionRequests}
    ${includePayment ? paymentJoin : ""}
    where s.owner_id = $1 and ($2 <> 'requests' or r.status is not null) and ($2 <> 'quotes' or s.quote_minor is not null)
    order by s.created_at desc, s.id limit 100
  `, [actor.id, kind])).rows;
}

export async function listOwnFormSubmissions(actor: ModuleActor): Promise<FormSubmissionView[]> {
  return ownedSubmissions(actor, "responses");
}

export async function listOwnFormRequests(actor: ModuleActor): Promise<FormSubmissionView[]> {
  return formsRequestsInstalled ? ownedSubmissions(actor, "requests") : [];
}

export async function listOwnFormQuotes(actor: ModuleActor): Promise<FormSubmissionView[]> {
  return formsCalculatorInstalled ? ownedSubmissions(actor, "quotes") : [];
}

type SubmissionDetail = FormSubmissionView & { quoteLines: QuoteLine[] | null; acceptsRequests: boolean };

export async function loadOwnFormSubmissionDetail(actor: ModuleActor, submissionId: string): Promise<SubmissionDetail | null> {
  if (!uuid.safeParse(submissionId).success) return null;
  const result = await pool.query<SubmissionDetail>(`
    select ${submissionColumns}, s.quote_lines as "quoteLines",
      (f.published and f.accepts_requests and s.accepts_requests) as "acceptsRequests"
    ${submissionRequests} join module_forms f on f.id = s.form_id where s.owner_id = $1 and s.id = $2
  `, [actor.id, submissionId]);
  return result.rows[0] ?? null;
}

export async function loadOwnFormSubmission(actor: ModuleActor, submissionId: string): Promise<FormSubmissionView | null> {
  if (!uuid.safeParse(submissionId).success) return null;
  const result = await pool.query<FormSubmissionView>(`
    select ${submissionColumns} ${submissionRequests} where s.owner_id = $1 and s.id = $2
  `, [actor.id, submissionId]);
  return result.rows[0] ?? null;
}

export type FormSubmitResult = { id: string } | { message: string; errors?: Record<string, string> };

export async function saveFormSubmission(actor: ModuleActor, formId: string, version: number, screen: FormsScreen,
  data: FormData): Promise<FormSubmitResult> {
  if (actor.role !== "customer") return { message: "Заполните форму в клиентском кабинете." };
  const key = uuid.safeParse(data.get("submissionKey"));
  const id = uuid.safeParse(formId);
  if (!key.success || !id.success || !revision.safeParse(version).success) {
    return { message: "Обновите страницу и откройте форму ещё раз." };
  }
  return inProjectTransaction(async client => {
    // A repeat uses its original snapshot, even after the form was edited or hidden.
    const identity = [id.data, actor.id, key.data];
    await client.query(`select pg_advisory_xact_lock(hashtextextended('module-form:' || $1 || ':' || $2 || ':' || $3, 0))`, identity);
    const previous = await client.query<{ id: string }>(`
      select id from module_form_submissions where form_id = $1 and owner_id = $2 and submission_key = $3
    `, identity);
    if (previous.rows[0]) return previous.rows[0];
    const current = await client.query<FormRecord>(`select ${formColumns} from module_forms where id = $1 for share`, [id.data]);
    const form = current.rows[0];
    if (!form?.published || (screen === "calculator" && (!formsCalculatorInstalled || !hasFormPricing(form)))) {
      return { message: "Эта форма сейчас недоступна." };
    }
    if (form.revision !== version) return { message: "Форма обновилась. Откройте её заново и проверьте условия." };
    const { answers, errors, quoteMinor, quoteLines } = evaluateForm(form, data, formsCalculatorInstalled);
    if (Object.keys(errors).length) return { message: errors.form ?? "Проверьте выделенные ответы.", errors };

    const saved = await client.query<{ id: string }>(`
      insert into module_form_submissions
        (form_id, owner_id, submission_key, form_revision, title, answers, quote_minor, quote_lines, accepts_requests)
      values ($1, $2, $3, $4, $5, $6, $7, $8, $9) returning id
    `, [...identity, form.revision, form.title, JSON.stringify(answers), quoteMinor,
      quoteLines === null ? null : JSON.stringify(quoteLines), formsRequestsInstalled && form.acceptsRequests]);
    return saved.rows[0];
  });
}

export async function sendFormRequest(actor: ModuleActor, submissionId: string): Promise<boolean> {
  if (actor.role !== "customer" || !formsRequestsInstalled || !uuid.safeParse(submissionId).success) return false;
  const identity = [submissionId, actor.id];
  const result = await pool.query(`
    with eligible as (
      select s.id from module_form_submissions s join module_forms f on f.id = s.form_id
      where s.id = $1 and s.owner_id = $2 and s.accepts_requests and f.accepts_requests and f.published
      for share of f
    )
    insert into module_form_requests (submission_id) select id from eligible on conflict do nothing
  `, identity);
  if (result.rowCount === 1) return true;
  const existing = await pool.query(`
    select 1 from module_form_requests r join module_form_submissions s on s.id = r.submission_id
    where s.id = $1 and s.owner_id = $2
  `, identity);
  return existing.rowCount === 1;
}

export type TeamFormRequest = Omit<FormSubmissionView, "status"> & { status: FormRequestStatus; requestedAt: Date };
export const teamRequestsPageSize = 25;

export async function listTeamFormRequests(actor: ModuleActor, status: FormRequestStatus | null,
  offset: number): Promise<TeamFormRequest[]> {
  if (actor.role === "customer" || !formsRequestsInstalled) return [];
  return (await pool.query<TeamFormRequest>(`
    select ${submissionColumns}, r.created_at as "requestedAt"${formPaymentsInstalled ? paymentColumn : ""}
    from module_form_requests r join module_form_submissions s on s.id = r.submission_id
    ${formPaymentsInstalled ? paymentJoin : ""}
    where ($1::text is null or r.status = $1)
    order by r.created_at desc, s.id limit $2 offset $3
  `, [status, teamRequestsPageSize + 1, offset])).rows;
}

export async function approveFormEstimate(actor: ModuleActor, id: unknown): Promise<boolean> {
  if (actor.role === "customer" || !formPaymentsInstalled) return false;
  const submission = uuid.safeParse(id);
  if (!submission.success) return false;
  return inProjectTransaction(async client => {
    const payable = await client.query<{ amount: number }>(`
      select s.quote_minor as amount
      from module_form_requests r join module_form_submissions s on s.id = r.submission_id
      where r.submission_id = $1 and r.status in ('new', 'in_progress')
        and s.quote_minor between 1 and $2
      for update of r
    `, [submission.data, maxEstimatePaymentMinor]);
    const estimate = payable.rows[0];
    if (!estimate) return false;
    await client.query(`
      insert into module_form_payments (submission_id, amount_minor, approved_by)
      values ($1, $2, $3) on conflict (submission_id) do nothing
    `, [submission.data, estimate.amount, actor.id]);
    return true;
  });
}

export async function changeFormRequestStatus(actor: ModuleActor, id: unknown, from: unknown, to: unknown) {
  if (actor.role === "customer" || !formsRequestsInstalled) return false;
  const submissionId = uuid.safeParse(id);
  const current = z.enum(formRequestStatuses).safeParse(from);
  const next = z.enum(formRequestStatuses).safeParse(to);
  if (!submissionId.success || !current.success || !next.success || !requestTransitions[current.data].some(status => status === next.data)) return false;
  const update = `
    update module_form_requests set status = $3, updated_at = now() where submission_id = $1 and status = $2
  `;
  const values = [submissionId.data, current.data, next.data];
  if (!formPaymentsInstalled || next.data !== "cancelled") return (await pool.query(update, values)).rowCount === 1;
  return inProjectTransaction(async client => {
    await client.query("select 1 from module_form_requests where submission_id = $1 for update", [submissionId.data]);
    const payment = await client.query("select 1 from module_form_payments where submission_id = $1 and state <> 'approved'", [submissionId.data]);
    return !payment.rowCount && (await client.query(update, values)).rowCount === 1;
  });
}
