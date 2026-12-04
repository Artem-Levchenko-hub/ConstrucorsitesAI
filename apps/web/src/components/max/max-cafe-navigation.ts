import type { InterfaceRoleDesign, InterfaceSection } from "@/lib/api/max-module-projects";
import type { ComposerRole, PresetId } from "@/lib/max-composer";

export function cafeTaskHome(preset: PresetId, design?: InterfaceRoleDesign) {
  return preset === "cafe" && !design?.primary && design?.home_layout !== "sections-first";
}

export function cafePriority(role: ComposerRole, design?: InterfaceRoleDesign): InterfaceSection[] {
  const preferred: InterfaceSection[] = role === "staff" ? ["orders", "booking", "catalog"]
    : role === "customer" ? ["booking", "cart", "orders"] : ["orders", "booking", "catalog"];
  return [...new Set([...(design?.navigation ?? []), ...preferred])];
}
