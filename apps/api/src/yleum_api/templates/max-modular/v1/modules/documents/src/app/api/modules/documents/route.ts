import { resolveModuleActor } from "@/lib/modular/actor";
import { makeDocumentPdf } from "@/lib/modular/documents/pdf";
import { loadOwnFormSubmissionDetail } from "@/lib/modular/forms/store";
import installed from "@/lib/modular/composition.json";
import { pool } from "@/lib/db";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

function price(amountMinor: number) {
  return `${(amountMinor / 100).toLocaleString("ru-RU")} руб.`;
}

export async function GET(request: Request) {
  const actor = await resolveModuleActor();
  if (!actor) return new Response("Откройте приложение в MAX", { status: 401 });
  const id = new URL(request.url).searchParams.get("submission");
  const entry = id && await loadOwnFormSubmissionDetail(actor, id);
  if (!entry) return new Response("Документ не найден", { status: 404 });

  const total = entry.quoteMinor === null ? "" : `Итого ${price(entry.quoteMinor)}`;
  const date = entry.createdAt.toLocaleDateString("ru-RU", { timeZone: "UTC" });
  const quote = (entry.quoteLines ?? []).map(line =>
    `${line.label} — ${line.quantity.toLocaleString("ru-RU")} по ${price(line.unitMinor)} = ${price(line.totalMinor)}`);
  const paragraphs = [
    ...(entry.issuer?[entry.issuer,""]:[]),
    `Документ № ${entry.id.slice(0,8)} · версия формы ${entry.version}`,
    `Дата: ${date} (UTC)`,
    ...(entry.expires?["Стоимость действует до "+entry.expires.toLocaleString("ru-RU",{timeZone:"UTC"})+" UTC"]:[]),
    ...(entry.confirmed?["Стоимость подтверждена "+entry.confirmed.toLocaleString("ru-RU",{timeZone:"UTC"})+" UTC"]:[]),
    "",
    ...entry.answers.map(({ label, value }) => `${label}: ${value}`),
    ...(quote.length ? ["", "Состав расчёта", ...quote] : []),
    ...(total ? ["", total] : []),
  ];
  if (installed.install_order.includes("ai_tasks")) {
    const result = await pool.query<{ answer: string | null }>(
      "select answer from module_ai_task_runs where submission_id = $1 and actor_id = $2",
      [entry.id, actor.id],
    );
    if (result.rows[0]?.answer) paragraphs.push("", "Результат ИИ", result.rows[0].answer);
  }
  const pdf = makeDocumentPdf(entry.title, paragraphs, entry.logo);
  return new Response(new Uint8Array(pdf), { headers: {
    "Content-Type": "application/pdf",
    "Content-Disposition": `attachment; filename="yleum-${entry.id}.pdf"`,
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
  } });
}
