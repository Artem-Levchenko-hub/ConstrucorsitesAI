import { z } from "zod";
import { expireStandalone, lockResponses } from "./policy";
import { lockAdmin } from "@/lib/modular/access";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";
import { money } from "@/lib/modular/money";
import { inProjectTransaction } from "@/lib/modular/transaction";
import {
  conditionChoices, visibleFormFields, evaluateForm, formFieldKinds, hasFormPricing,
  maxFormFields, maxFormOptions,
  type FormAnswer, type FormDefinition, type FormField, type FormRequestStatus, type QuoteLine,
} from "./model";

export type { FormRequestStatus } from "./model";

export const formsCalculatorInstalled = composition.install_order.includes("calculator");
export const tasksInstalled = composition.install_order.includes("ai_tasks");
export const documentsInstalled = composition.install_order.includes("documents");
export const formsRequestsInstalled = composition.install_order.includes("requests");

export type FormRecord = FormDefinition & { id: string; revision: number; hasDraft?:boolean };
export type FormSubmissionView = {
  id: string;
  title: string;
  answers: FormAnswer[];
  quoteMinor: number | null;
  createdAt: Date;
  version:number; hasReceipt:boolean; expires:Date|null; confirmed:Date|null; expired:boolean;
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
    tiers:z.array(z.object({ from:z.coerce.number().int().min(1).max(99999), rubles:money })).max(12).default([]),
    showWhen: z.object({ fieldId: uuid, value: z.string().min(1).max(80) }).strict().nullable(),
  }).strict()).min(1).max(maxFormFields),
  basePriceRubles: rup,
  minimumRubles:rup.optional(),
  validDays:z.coerce.number().int().min(0).max(365).default(0),
  retainDays:z.coerce.number().int().min(0).max(3650).default(0),
  issuer:z.string().trim().max(500).default(""),
  logo:z.string().regex(/^(?:[A-Za-z0-9+/]{40960})?$/).default(""),
  acceptsRequests: z.boolean(),
  published: z.boolean(),
}).strict();

function parseDefinition(raw: unknown): FormDefinition | null {
  const parsed = draft.safeParse(raw);
  if (!parsed.success) return null;
  const { fields, basePriceRubles, minimumRubles, ...input } = parsed.data;
  const prior = new Map<string, FormField>();
  for (const { optionsText: options, priceRubles: price, tiers, ...field } of fields) {
    if (prior.has(field.id)) return null;
    if (field.kind === "select" && (!options.length || new Set(options).size !== options.length)) return null;
    if (field.showWhen) {
      const source = prior.get(field.showWhen.fieldId);
      if (!source || !conditionChoices(source).some(([value]) => value === field.showWhen?.value)) return null;
    }
    if (tiers.length && (!formsCalculatorInstalled || field.kind!=="number" || price===null ||
      tiers.some((tier,index)=>index>0 && tier.from<=tiers[index-1].from))) return null;
    prior.set(field.id, {
      tiers:tiers.map(({from,rubles})=>({from,minor:rubles})),
      ...field,
      options: field.kind === "select" ? options : [],
      priceMinor: formsCalculatorInstalled && (field.kind === "number" || field.kind === "checkbox") ? price : null,
    });
  }
  return {
    ...input, minimumMinor:formsCalculatorInstalled ? minimumRubles ?? 0 : 0, fields: [...prior.values()], basePriceMinor: formsCalculatorInstalled ? basePriceRubles : null,
    acceptsRequests: formsRequestsInstalled && input.acceptsRequests,
  };
}

const basicColumns = `id, revision, title, description, fields, base_price_minor as "basePriceMinor",
  accepts_requests as "acceptsRequests", published,
  (select minimum_minor from module_form_policy where form_id=module_forms.id) as "minimumMinor",
  (select valid_days from module_form_policy where form_id=module_forms.id) as "validDays",
  (select retain_days from module_form_policy where form_id=module_forms.id) as "retainDays"`;
const formColumns = `${basicColumns},
  (select issuer from module_form_policy where form_id=module_forms.id) as issuer,
  (select logo from module_form_policy where form_id=module_forms.id) as logo`;

export async function listFormDefinitions(actor: ModuleActor): Promise<FormRecord[]> {
  return (await pool.query<FormRecord>(`
    select ${basicColumns}, ($1='customer' and exists(
      select 1 from module_form_drafts d where d.owner_id=$2 and d.form_id=module_forms.id
        and d.revision=module_forms.revision and d.updated_at>=now()-interval '7 days'
    )) as "hasDraft"
    from module_forms where published or $1 = 'admin'
    order by created_at desc, id
  `, [actor.role,actor.id])).rows;
}

export async function loadFormDefinition(actor: ModuleActor, formId: string): Promise<FormRecord | null> {
  if (!uuid.safeParse(formId).success) return null;
  const columns=actor.role==="admin" ? formColumns : basicColumns;
  const result = await pool.query<FormRecord>(`
    select ${columns} from module_forms where id = $1 and (published or $2 = 'admin')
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
  return inProjectTransaction(async client=>{
    if (!await lockAdmin(client,actor)) return "invalid";
    const previous=version ? (await client.query<{fields:FormField[]}>(
      "select fields from module_forms where id=$1 and revision=$2 for update",[id,version])).rows[0] : null;
    if(version&&!previous)return "changed";
    const result = version === 0 ? await client.query(`
      insert into module_forms (id, title, description, fields, base_price_minor, accepts_requests, published)
      values ($1, $2, $3, $4, $5, $6, $7) on conflict (id) do nothing
    `, values) : await client.query(`
      update module_forms set title = $2, description = $3, fields = $4, base_price_minor = $5,
        accepts_requests = $6, published = $7, revision = revision + 1, updated_at = now()
      where id = $1 and revision = $8
    `, [...values, version]);
    if(result.rowCount!==1) return "changed";
    await client.query(`insert into module_form_policy(form_id,minimum_minor,valid_days,retain_days,issuer,logo)
      values ($1,$2,$3,$4,$5,$6) on conflict(form_id) do update set
      minimum_minor=$2,valid_days=$3,retain_days=$4,issuer=$5,logo=$6`,
      [id,definition.minimumMinor,definition.validDays,definition.retainDays,definition.issuer,definition.logo]);
    // A tariff or branding edit must not erase unrelated answers. Keep values
    // only for unchanged questions that are still visible. Return to step one
    // for review without extending the original seven-day retention clock.
    if(previous){
      const same=new Set(definition.fields.filter(q=>previous.fields.some(old=>
        old.id===q.id && old.label===q.label && old.kind===q.kind)).map(q=>q.id));
      const drafts=await client.query<{owner_id:string;answers:Record<string,string>}>(
        "select owner_id,answers from module_form_drafts where form_id=$1 and revision=$2 and updated_at>=now()-interval '7 days'",[id,version]);
      const changes=drafts.rows.map(({owner_id,answers})=>{
        const read=(key:string)=>same.has(key)?answers[key]:undefined;
        const visible=visibleFormFields(definition.fields,key=>{
          const q=definition.fields.find(field=>field.id===key);
          return q?.kind==="select"&&!q.options.includes(read(key)??"") ? undefined : read(key);
        });
        const keep=visible.filter(q=>read(q.id)!==undefined && (q.kind!=="select"||q.options.includes(answers[q.id])));
        return {owner_id,answers:Object.fromEntries(keep.map(q=>[q.id,answers[q.id]]))};
      });
      if(changes.length)await client.query(`update module_form_drafts d set revision=$2,sequence_no=0,step=0,answers=c.answers
        from jsonb_to_recordset($3::jsonb) as c(owner_id text,answers jsonb)
        where d.form_id=$1 and d.owner_id=c.owner_id`,[id,version+1,JSON.stringify(changes)]);
    }
    return "saved";
  });
}

const submissionColumns = `s.id, s.title, s.answers, s.quote_minor as "quoteMinor",
  s.created_at as "createdAt", r.status, s.form_revision as version,
  d.submission_id is not null as "hasReceipt", d.valid_until as expires, d.confirmed_at as confirmed,
  coalesce(d.valid_until<=now(),false) as expired`;
const submissionRequests = `from module_form_submissions s left join module_form_requests r on r.submission_id = s.id
  left join module_form_receipts d on d.submission_id=s.id`;

async function ownedSubmissions(actor: ModuleActor, kind: "responses" | "requests" | "quotes", limit: number, offset: number): Promise<FormSubmissionView[]> {
  return (await pool.query<FormSubmissionView>(`
    select ${submissionColumns} ${submissionRequests}
    where s.owner_id = $1 and ($2 <> 'requests' or r.status is not null) and ($2 <> 'quotes' or s.quote_minor is not null)
    order by s.created_at desc, s.id limit $3 offset $4
  `, [actor.id, kind, limit, offset])).rows;
}

export async function submissionHistory(actor: ModuleActor, screen: "forms" | "calculator" | "documents" | "requests" | "ai_tasks", rawPage: unknown) {
  const page = typeof rawPage === "string" && /^[1-9]\d{0,6}$/.test(rawPage) ? Number(rawPage) : 1;
  await expireStandalone();
  const size = 25;
  const kind = screen === "calculator" ? "quotes" : screen === "requests" ? "requests" : "responses";
  const rows = await ownedSubmissions(actor, kind, size + 1, (page - 1) * size);
  return { page, more: rows.length > size, entries: rows.slice(0, size) };
}

type SubmissionDetail = FormSubmissionView & { issuer:string|null; logo:string|null; quoteLines: QuoteLine[] | null; acceptsRequests: boolean };

export async function loadOwnFormSubmissionDetail(actor: ModuleActor, submissionId: string): Promise<SubmissionDetail | null> {
  if (!uuid.safeParse(submissionId).success) return null;
  await expireStandalone();
  const result = await pool.query<SubmissionDetail>(`
    select ${submissionColumns}, d.issuer,d.logo,s.quote_lines as "quoteLines",
      (f.published and f.accepts_requests and s.accepts_requests) as "acceptsRequests"
    ${submissionRequests} join module_forms f on f.id = s.form_id where s.owner_id = $1 and s.id = $2
  `, [actor.id, submissionId]);
  return result.rows[0] ?? null;
}

export async function loadOwnFormSubmission(actor: ModuleActor, submissionId: string): Promise<FormSubmissionView | null> {
  if (!uuid.safeParse(submissionId).success) return null;
  await expireStandalone();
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
    await lockResponses(client,id.data,actor.id);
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
    await client.query(`insert into module_form_receipts(submission_id,issuer,logo,valid_until,purge_after)
      values ($1,$2,$3,now()+make_interval(days=>nullif($4::int,0)),now()+make_interval(days=>nullif($5::int,0)))`,
      [saved.rows[0].id,form.issuer ?? "",form.logo ?? "",quoteMinor===null ? 0 : form.validDays ?? 0,form.retainDays ?? 0]);
    await client.query("delete from module_form_drafts where form_id=$1 and owner_id=$2 and submission_key=$3",identity);
    return saved.rows[0];
  });
}

export async function sendFormRequest(actor: ModuleActor, submissionId: string): Promise<boolean> {
  if (actor.role !== "customer" || !formsRequestsInstalled || !uuid.safeParse(submissionId).success) return false;
  await expireStandalone();
  const identity = [submissionId, actor.id];
  const result = await pool.query(`
    with eligible as (
      select s.id from module_form_submissions s join module_forms f on f.id = s.form_id
      left join module_form_receipts d on d.submission_id=s.id
      where s.id = $1 and s.owner_id = $2 and s.accepts_requests and f.accepts_requests and f.published
        and (s.quote_minor is null or d.submission_id is null or (d.confirmed_at is not null and (d.valid_until is null or d.valid_until>now())))
      for share of f,s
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

export async function listTeamFormRequests(actor: ModuleActor, status: FormRequestStatus | "mine" | "late" | null,
  offset: number): Promise<TeamFormRequest[]> {
  if (actor.role === "customer" || !formsRequestsInstalled) return [];
  return (await pool.query<TeamFormRequest>(`
    select ${submissionColumns}, r.created_at as "requestedAt"
    ${submissionRequests}
    left join lateral (select e.assignee,e.assigned_grant,e.deadline from module_request_events e
      where e.submission_id=s.id order by e.version desc limit 1) last_action on true
    where r.status is not null and ($1::text is null or r.status = $1
      or (r.status in ('new','in_progress') and (
        ($1='late' and last_action.deadline<now()) or
        ($1='mine' and last_action.assignee=$4 and ($4='preview' or exists(
          select 1 from module_team t where t.max_user_id=$4 and t.granted_at=last_action.assigned_grant
        )))
      )))
    order by case when r.status in ('new','in_progress') then last_action.deadline end asc nulls last,
      r.created_at desc,s.id limit $2 offset $3
  `, [status, teamRequestsPageSize + 1, offset,actor.id])).rows;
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
