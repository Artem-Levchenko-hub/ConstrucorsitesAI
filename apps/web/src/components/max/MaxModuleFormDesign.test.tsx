import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it } from "vitest";
import type { InterfaceScreen } from "@/lib/api/max-module-projects";
import { directionProps, type VisualDirection } from "@/lib/max-module-visual/interface-visual";
import { AddonPreview, useAddonDemo } from "./MaxModuleAddonPreview";

const roleDirection: VisualDirection = {
  form: { columns: 2, padding: 18, gap: 12, action_align: "right", surface: "tinted" },
};
const screen: InterfaceScreen = {
  direction: { form: { padding: 0, gap: null, action_width: 65, field_style: "underline" } },
  form_blocks: ["actions", "fields", "total"],
  form_steps: [{ title: "О заказе", fields: 2 }, { title: "Контакты", fields: 2 }],
};

it("inherits form settings independently and preserves the ambient visual direction", () => {
  const props = directionProps(roleDirection, screen.direction);
  expect(props).toMatchObject({
    "data-visual-form-design": "",
    "data-visual-form-columns": 2,
    "data-visual-form-align": "right",
    "data-visual-form-surface": "tinted",
    "data-visual-form-field-style": "underline",
    style: {
      "--direction-form-action-width": "65%",
      "--direction-form-gap": "12px",
      "--direction-form-padding": "0px",
    },
  });
  expect(props["data-visual-direction"]).toBeUndefined();
  expect(directionProps(undefined, { form: {} })["data-visual-form-design"]).toBeUndefined();
  expect(directionProps(undefined, { form: { action_width: 50 } })["data-visual-form-align"]).toBe("stretch");
});

function CustomerForm() {
  const demo = useAddonDemo();
  return <div {...directionProps(roleDirection, screen.direction)} data-role="customer">
    <main data-visual-content="forms">
      <AddonPreview id="forms" role="customer" demo={demo} screen={screen} has={() => true} navigate={() => {}} />
    </main>
  </div>;
}

it("keeps the working actions together in DOM order and retains answers when returning to a step", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  const root = createRoot(host);
  const actions = () => [...host.querySelectorAll<HTMLButtonElement>("[data-visual-form-actions] button")];
  const fields = () => [...host.querySelectorAll<HTMLTextAreaElement>("[data-visual-form-fields] textarea")];
  const fill = (field: HTMLTextAreaElement, value: string) => act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(field, value);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  });
  try {
    await act(async () => root.render(<CustomerForm />));
    const form = host.querySelector("[data-visual-form]")!;
    expect(form.children[1].hasAttribute("data-visual-form-actions")).toBe(true);
    expect(form.children[2].hasAttribute("data-visual-form-fields")).toBe(true);
    expect(actions()[0].textContent).toBe("Дальше");
    expect(actions()[0].disabled).toBe(true);
    await fill(fields()[0], "Хрупкое");
    await fill(fields()[1], "Две коробки");
    await act(async () => actions()[0].click());
    expect(actions().map(button => button.textContent)).toEqual(["Назад", "Сохранить ответы · 500 ₽"]);
    expect(actions()[1].disabled).toBe(true);
    await act(async () => actions()[0].click());
    expect(fields().map(field => field.value)).toEqual(["Хрупкое", "Две коробки"]);
    expect(actions()[0].disabled).toBe(false);
    await act(async () => actions()[0].click());
    await fill(fields()[0], "Утром");
    await fill(fields()[1], "В чате");
    await act(async () => actions()[1].click());
    expect(host.querySelector("[data-visual-status]")?.textContent).toContain("Анкета №1 сохранена");
  } finally {
    await act(async () => root.unmount());
  }
});
