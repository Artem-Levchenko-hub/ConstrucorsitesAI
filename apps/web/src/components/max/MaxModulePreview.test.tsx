
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it } from "vitest";
import { compileComposition } from "@/lib/max-composer";
import { MaxModulePreview } from "./MaxModulePreview";

it("keeps all three role screens visible and shares orders and reservations between them", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  const root = createRoot(host);
  const preset = "cafe";
  const composition = compileComposition({
    preset, modules: ["catalog", "cart", "orders", "booking", "analytics"], integrations: [],
  });
  const role = (name: string) => {
    const screen = host.querySelector<HTMLElement>('[aria-labelledby="preview-role-' + name + '"]');
    if (!screen) throw new Error("Missing role " + name);
    return screen;
  };
  async function press(screen: HTMLElement, label: string) {
    const button = Array.from(screen.querySelectorAll("button")).find(item =>
      (item.getAttribute("aria-label") ?? item.textContent?.trim()) === label);
    if (!button) throw new Error("Missing preview action " + label);
    await act(async () => button.click());
  }
  try {
    await act(async () => root.render(<MaxModulePreview preset={preset} composition={composition} />));
    const customer = role("customer");
    const staff = role("staff");
    const admin = role("admin");
    expect(customer.querySelector("h3")?.textContent).toBe("Клиент");
    expect(staff.querySelector("h3")?.textContent).toBe("Сотрудник");
    expect(admin.querySelector("h3")?.textContent).toBe("Администратор");
    const customerBody = customer.querySelector<HTMLElement>('[aria-label="Экран · Клиент"]')!;
    const staffBody = staff.querySelector<HTMLElement>('[aria-label="Экран · Сотрудник"]')!;
    expect(customerBody.tabIndex).toBe(0);
    customerBody.scrollTop = 90;
    staffBody.scrollTop = 60;
    await press(customer, "Открыть меню");
    expect(customerBody.scrollTop).toBe(0);
    expect(staffBody.scrollTop).toBe(60);
    expect(customerBody.textContent).toContain("Гранола с ягодами");
    await press(customer, "Добавить «Капучино»");
    await press(customer, "Корзина, товаров 1");
    await press(customer, "Оформить заказ 250 ₽");
    await press(staff, "Выдача заказов");
    expect(staff.textContent).toContain("Капучино");
    await press(staff, "Готов к выдаче");
    expect(customer.textContent).toContain("Готов к выдаче");
    expect(admin.querySelector("dd")?.textContent).toBe("1");
    await press(staff, "Ещё");
    expect(staffBody.textContent).toContain("Все разделы");
    await press(staff, "Брони столиков");
    expect(staffBody.querySelector("h4")?.textContent).toBe("Брони столиков");
    expect(staff.querySelector('nav button[aria-pressed="true"]')?.textContent).toBe("Ещё");
    await press(customer, "Главная");
    await press(customer, "Забронировать столик");
    await press(customer, "10:30");
    await press(customer, "Подтвердить запись");
    await press(staff, "Смена");
    expect(Array.from(staff.querySelectorAll("dd"), metric => metric.textContent)).toEqual(["1", "1"]);
    expect(Array.from(admin.querySelectorAll("dd"), metric => metric.textContent)).toEqual(["1", "1"]);
  } finally {
    await act(async () => root.unmount());
  }
});
