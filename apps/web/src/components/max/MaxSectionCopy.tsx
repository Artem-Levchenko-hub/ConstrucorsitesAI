import { useState } from "react";
import { Button } from "@/components/ui/button";
import type { InterfaceRole, InterfaceSection, ModuleInterfaceDesign, ModuleProject } from "@/lib/api/max-module-projects";
import { compileComposition } from "@/lib/max-composer";

export function MaxSectionCopy({ project, role, roleName, section, design, disabled, preview }: {
  project: ModuleProject; role: InterfaceRole; roleName: string; section?: InterfaceSection;
  design: ModuleInterfaceDesign; disabled: boolean; preview: (design: ModuleInterfaceDesign) => void;
}) {
  const options: { id: InterfaceSection; label: string }[] = compileComposition(project.composition).selectedModules
    .filter(m => role === "customer" || m.id !== "cart" || !project.composition.modules.includes("orders"))
    .map(m => ({ id: m.id, label: m.views[role] }));
  if (role === "admin") options.push({ id: "team", label: "Команда" });
  const [open, setOpen] = useState(false);
  const [selected, select] = useState<InterfaceSection>();
  const id = options.find(option => option.id === (selected ?? section))?.id ?? options[0]?.id;
  if (!id) return null;
  const layout = design.roles[role] ?? {};
  const screen = layout.screens?.[id];
  const field = "min-h-11 w-full min-w-0 rounded-xl border bg-white px-3 text-base text-slate-900";
  return <details onToggle={event => setOpen(event.currentTarget.open)} className="my-2 rounded-xl border bg-white px-3 text-sm">
    <summary className="cursor-pointer py-3 font-semibold">Названия и тексты без ИИ · {roleName}</summary>
    {open && <form className="grid gap-3 pb-3" onSubmit={event => {
      event.preventDefault();
      const data = new FormData(event.currentTarget);
      const read = (name: string) => String(data.get(name) ?? "").trim() || undefined;
      const next = { ...screen, nav_label: read("nav_label"), title: read("title"), description: read("description") };
      const updated = { ...layout, screens: { ...layout.screens, [id]: next } };
      preview({ ...design, roles: { ...design.roles, [role]: updated } });
      event.currentTarget.closest("details")?.removeAttribute("open");
    }}>
      <label>Раздел<select className={field} value={id} disabled={disabled}
        onChange={e => select(e.target.value as InterfaceSection)}>
        {options.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
      </select></label>
      <fieldset key={id} className="grid min-w-0 gap-3" disabled={disabled}>
        <label>Название в меню<input className={field} name="nav_label" maxLength={24}
          defaultValue={screen?.nav_label ?? ""} placeholder={id === "booking" ? "Запись на СТО" : "По умолчанию"} /></label>
        <label>Заголовок<input className={field} name="title" defaultValue={screen?.title ?? ""} maxLength={60} /></label>
        <label>Описание<textarea className={field} name="description" defaultValue={screen?.description ?? ""} maxLength={160} /></label>
        <p>Пустые поля вернут стандартные подписи. В собственной вёрстке текст может быть задан отдельно.</p>
        <Button type="submit">Посмотреть изменения</Button>
      </fieldset>
    </form>}
  </details>;
}
