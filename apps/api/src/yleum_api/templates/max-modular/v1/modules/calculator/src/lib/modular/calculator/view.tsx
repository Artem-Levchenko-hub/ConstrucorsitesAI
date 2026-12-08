import type { ModuleViewProps } from "@/lib/modular/actor";
import { CustomerForms, TeamForms } from "@/lib/modular/forms/view";

export function CalculatorSection(props: ModuleViewProps) {
  const View = props.actor.role === "customer" ? CustomerForms : TeamForms;
  return <View {...props} screen="calculator" />;
}
