import type { InterfaceRoleDesign, InterfaceSection, ModuleInterfaceDesign } from "@/lib/api/max-module-projects";
import type { ComposerRole, PresetId } from "@/lib/max-composer";
import { hasVisualHome } from "@/lib/max-module-visual/interface-visual";

export function cafeTaskHome(preset: PresetId, design?: InterfaceRoleDesign) {
  return preset === "cafe" && !design?.primary && !hasVisualHome(design) && design?.home_layout !== "sections-first";
}

// An AI menu illustration can repeat "catalog" as the main action. On a
// menu-first cafe this would insert a second, generic cover ahead of the menu.
export function keepCafeMenuLanding(
  preset: PresetId, current: ModuleInterfaceDesign, proposal: ModuleInterfaceDesign,
): ModuleInterfaceDesign {
  const before = current.roles.customer;
  const next = proposal.roles.customer;
  if (!cafeTaskHome(preset, before) || next?.primary !== "catalog" || next.primary_label || next.primary_art ||
    next.home_title || next.home_description || next.home_layout === "compact" || next.home_layout === "direct") return proposal;
  const changedStyle = next.visual_style && next.visual_style !== before?.visual_style;
  const menuPresentation = (role?: InterfaceRoleDesign) => {
    const screen = role?.screens?.catalog;
    return JSON.stringify([
      role?.direction, role?.components, screen?.direction, screen?.components, screen?.artwork, screen?.spec,
      screen?.frontend, screen?.item_frontend,
    ]);
  };
  if (!changedStyle && menuPresentation(next) === menuPresentation(before)) return proposal;
  const menu = { ...next, primary: null };
  return cafeTaskHome(preset, menu) ? { roles: { ...proposal.roles, customer: menu } } : proposal;
}

export function cafePriority(role: ComposerRole, design?: InterfaceRoleDesign): InterfaceSection[] {
  const preferred: InterfaceSection[] = role === "staff" ? ["orders", "booking", "catalog"]
    : role === "customer" ? ["booking", "cart", "orders"] : ["orders", "booking", "catalog"];
  return [...new Set([...(design?.navigation ?? []), ...preferred])];
}
