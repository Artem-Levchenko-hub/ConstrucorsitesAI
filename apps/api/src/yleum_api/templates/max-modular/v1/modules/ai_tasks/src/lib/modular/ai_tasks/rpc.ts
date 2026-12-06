import { inflateSync } from "node:zlib";
import { z } from "zod";
import { claimTaskDispatch, completeTask, planTask, releaseRefusedDispatch } from "./store";

const actor = z.string().regex(/^[1-9][0-9]{0,19}$/);
const target = { actor, submission: z.string().uuid() };
const requests = z.discriminatedUnion("op", [
  z.object({ ...target, op: z.literal("module-ai-plan") }).strict(),
  z.object({ ...target, op: z.literal("module-ai-dispatch"), attempt: z.string().uuid() }).strict(),
  z.object({ ...target, op: z.literal("module-ai-refused"), attempt: z.string().uuid() }).strict(),
  z.object({ ...target, op: z.literal("module-ai-complete"),
    answer_zlib: z.string().min(1).max(32 * 1024).regex(/^[A-Za-z0-9+/]+={0,2}$/),
    model: z.string().min(1).max(120) }).strict(),
]);

function badRequest() {
  return Response.json({
    error: { code: "invalid_request", message: "Некорректная ИИ-задача" },
  }, { status: 400 });
}

export async function handleModuleAiTask(raw: unknown): Promise<Response | null> {
  if (!raw || typeof raw !== "object" || !("op" in raw) ||
      typeof raw.op !== "string" || !raw.op.startsWith("module-ai-")) return null;
  const parsed = requests.safeParse(raw);
  if (!parsed.success) return badRequest();
  const request = parsed.data;
  const viewer = { id: request.actor, role: "customer" } as const;
  if (request.op === "module-ai-plan") return Response.json(await planTask(viewer, request.submission));
  if (request.op === "module-ai-dispatch") {
    return Response.json({ claimed: await claimTaskDispatch(viewer, request.submission, request.attempt) });
  }
  if (request.op === "module-ai-refused") {
    return Response.json({ released: await releaseRefusedDispatch(viewer, request.submission, request.attempt) });
  }
  let answer: string;
  try {
    answer = new TextDecoder("utf-8", { fatal: true }).decode(
      inflateSync(Buffer.from(request.answer_zlib, "base64"), { maxOutputLength: 96_000 }),
    );
  } catch {
    return badRequest();
  }
  if (!answer.trim() || Array.from(answer).length > 24_000) return badRequest();
  return Response.json(await completeTask(viewer, request.submission, answer, request.model));
}
