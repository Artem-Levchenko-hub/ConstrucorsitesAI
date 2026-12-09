import { z } from "zod";
import { rpcActor, packedResult, unpackAnswer, badRequest } from "@/lib/modular/assistant/rpc";
import { claimTaskDispatch, completeTask, planTask, releaseRefusedDispatch } from "./store";

const target = { actor: rpcActor, submission: z.string().uuid() };
const selected = { ...target, generation: z.string().uuid().optional() };
const requests = z.discriminatedUnion("op", [
  z.object({ ...target, op: z.literal("module-ai-plan") }).strict(),
  z.object({ ...target, op: z.literal("module-ai-lookup") }).strict(),
  z.object({ ...selected, op: z.literal("module-ai-dispatch"), attempt: z.string().uuid() }).strict(),
  z.object({ ...selected, op: z.literal("module-ai-refused"), attempt: z.string().uuid() }).strict(),
  z.object({ ...selected, op: z.literal("module-ai-complete"), ...packedResult }).strict(),
]);
export async function handleModuleAiTask(raw: unknown): Promise<Response | null> {
  if (
    !raw ||
    typeof raw !== "object" ||
    !("op" in raw) ||
    typeof raw.op !== "string" ||
    !raw.op.startsWith("module-ai-")
  )
    return null;
  const parsed = requests.safeParse(raw);
  if (!parsed.success) return badRequest();
  const r = parsed.data;
  const viewer = { id: r.actor, role: "customer" } as const;
  switch (r.op) {
    case "module-ai-plan":
    case "module-ai-lookup":
      return Response.json(await planTask(viewer, r.submission, r.op === "module-ai-lookup"));
    case "module-ai-dispatch":
      return Response.json(await claimTaskDispatch(viewer, r.submission, r.attempt, r.generation ?? null));
    case "module-ai-refused":
      return Response.json({ released: await releaseRefusedDispatch(viewer, r.submission, r.attempt) });
    case "module-ai-complete": {
      const answer = unpackAnswer(r.answer_zlib);
      return answer
        ? Response.json(await completeTask(viewer, r.submission, answer, r.model, r.generation ?? null))
        : badRequest();
    }
  }
}
