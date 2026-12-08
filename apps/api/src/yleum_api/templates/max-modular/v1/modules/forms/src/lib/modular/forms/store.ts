import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";
import { money } from "@/lib/modular/money";
import { inProjectTransaction } from "@/lib/modular/transaction";
import {
  conditionChoices, evaluateForm, formFieldKinds, formRequestStatuses, hasFormPricing,
  maxFormFields, maxFormOptions, requestTransitions,
  type FormAnswer, type FormDefinition, type FormField, type FormRequestStatus, type QuoteLine,
} from "./model";

export type { FormRequestStatus } from "./model";

export const formsCalculatorInstalled = composition.install_order.includes("calculator");
export const tasksInstalled = composition.install_order.includes("ai_tasks");
export const documentsInstalled = composition.install_order.includes("documents");
export const formsRequestsInstalled = composition.install_order.includes("requests");

export type FormRecord = FormDefinition & { id: string; revision: number };
export type FormSubmissionView = {
  id: string;
  title: string;
  answers: FormAnswer[];
  quoteMinor: number | null;
  createdAt: Date;
  status: FormRequestStatus | null;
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

const submissionColumns = `s.id, s.title, s.answers, s.quote_minor as "quoteMinor",
  s.created_at as "createdAt", r.status`;
const submissionRequests = `from module_form_submissions s left join module_form_requests r on r.submission_id = s.id`;

async function ownedSubmissions(actor: ModuleActor, kind: "responses" | "requests" | "quotes", limit: number, offset: number): Promise<FormSubmissionView[]> {
  return (await pool.query<FormSubmissionView>(`
    select ${submissionColumns} ${submissionRequests}
    where s.owner_id = $1 and ($2 <> 'requests' or r.status is not null) and ($2 <> 'quotes' or s.quote_minor is not null)
    order by s.created_at desc, s.id limit $3 offset $4
  `, [actor.id, kind, limit, offset])).rows;
}

export async function submissionHistory(actor: ModuleActor, screen: "forms" | "calculator" | "documents" | "requests" | "ai_tasks", rawPage: unknown) {
  const page = typeof rawPage === "string" && /^[1-9]\d{0,6}$/.test(rawPage) ? Number(rawPage) : 1;
  const size = 25;
  const kind = screen === "calculator" ? "quotes" : screen === "requests" ? "requests" : "responses";
  const rows = await ownedSubmissions(actor, kind, size + 1, (page - 1) * size);
  return { page, more: rows.length > size, entries: rows.slice(0, size) };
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
    select ${submissionColumns}, r.created_at as "requestedAt"
    from module_form_requests r join module_form_submissions s on s.id = r.submission_id
    where ($1::text is null or r.status = $1)
    order by r.created_at desc, s.id limit $2 offset $3
  `, [status, teamRequestsPageSize + 1, offset])).rows;
}

// Only an unclaimed request belongs to the customer for withdrawal.
// Check ownership and the current state in the same write as the team transition.
export async function withdrawFormRequest(actor: ModuleActor, id: unknown) {
  const submission = uuid.safeParse(id);
  if (!formsRequestsInstalled || actor.role !== "customer" || !submission.success) return false;
  const result = await pool.query(`
    update module_form_requests r set status = 'cancelled', updated_at = now()
    from module_form_submissions s
    where r.submission_id = s.id and s.id = $1 and s.owner_id = $2 and r.status = 'new'
  `, [submission.data, actor.id]);
  return result.rowCount === 1;
}

export async function changeFormRequestStatus(actor: ModuleActor, id: unknown, from: unknown, to: unknown) {
  if (actor.role === "customer" || !formsRequestsInstalled) return false;
  const submissionId = uuid.safeParse(id);
  const current = z.enum(formRequestStatuses).safeParse(from);
  const next = z.enum(formRequestStatuses).safeParse(to);
  if (!submissionId.success || !current.success || !next.success || !requestTransitions[current.data].some(status => status === next.data)) return false;
  const result = await pool.query(`
    update module_form_requests set status = $3, updated_at = now() where submission_id = $1 and status = $2
  `, [submissionId.data, current.data, next.data]);
  return result.rowCount === 1;
}
