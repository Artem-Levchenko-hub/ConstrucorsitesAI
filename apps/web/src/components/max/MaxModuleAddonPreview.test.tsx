import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it } from "vitest";
import type { ModuleId } from "@/lib/max-composer";
import { AddonPreview, useAddonDemo } from "./MaxModuleAddonPreview";

function Phones({ id }: { id: ModuleId }) {
  const demo = useAddonDemo();
  return (["customer", "staff", "admin"] as const).map(role => <section key={role}>
    <AddonPreview id={id} role={role} demo={demo} has={() => true} navigate={() => {}} />
  </section>);
}

it("shares example data across roles and keeps tasks, documents and notifications local", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  const root = createRoot(host);
  const show = (id: ModuleId) => act(async () => root.render(<Phones id={id} />));
  const click = (index: number, label: string) => act(async () => {
    const button = Array.from(host.children[index].querySelectorAll("button")).find(b => b.textContent?.includes(label));
    expect(button?.disabled).toBe(false);
    button!.click();
  });
  try {
    await show("calculator");
    await click(0, "Больше");
    await show("forms");
    const field = host.querySelector("textarea")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(field, "Праздник");
      field.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await click(0, "Сохранить ответы");
    await show("requests");
    expect(host.children[1].textContent).not.toContain("Праздник");
    await click(0, "Отправить заявку");
    await click(0, "Отозвать заявку");
    await click(0, "Оставить как есть");
    await click(1, "Взять в работу");
    expect(host.children[0].textContent).not.toContain("Отозвать заявку");
    await click(2, "Завершить");
    expect(host.children[0].textContent).toContain("В работе");
    await click(2, "Да, завершить");
    expect(host.children[0].textContent).toContain("Выполнена");
    await show("documents");
    expect(host.textContent).toContain("Итого 1000 ₽");
    await show("ai_tasks");
    await click(0, "Показать пример");
    expect(host.textContent).toContain("Задача клиента — Праздник");
    await show("resources");
    await click(0, "Забронировать");
    expect(host.children[1].textContent).not.toContain("Отменить бронь");
    await click(2, "Отменить бронь");
    await click(2, "Да, отменить");
    expect(host.children[0].textContent).toContain("Бронь отменена");
    await click(0, "Забронировать");
    await click(0, "Отменить бронь");
    await click(0, "Да, отменить");
    expect(host.children[2].textContent).not.toContain("Подтверждена");
    await show("reminders");
    await click(2, "30 мин");
    await click(0, "Получать напоминания в MAX");
    expect(host.children[1].textContent).toContain("За 30 мин");
    expect(host.children[0].textContent).toContain("Отписаться");
    expect(host.children[1].textContent).toContain("Владелец пока не включил");
  } finally {
    await act(async () => root.unmount());
  }
});
