import { Crown, Layers, Sprout, Zap } from "lucide-react";
import "./account-plans.css";

export function PlanMark({ code }: { code: string }) {
  const Icon = code === "free" ? Sprout : code === "business" ? Crown : code === "pro" ? Zap : Layers;
  return <span className="plan-mark" aria-hidden="true"><Icon size={22} strokeWidth={2.1} /></span>;
}
