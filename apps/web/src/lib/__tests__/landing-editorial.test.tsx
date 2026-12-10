import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { YleumLanding } from "@/components/marketing/YleumLanding";

function landing(signedIn = false) {
  const host = document.createElement("div");
  host.innerHTML = renderToStaticMarkup(<YleumLanding signedIn={signedIn} />);
  return host;
}

describe("landing explanations and examples", () => {
  it("takes visitors into modular setup and explains the publication requirement", () => {
    const guest = landing();
    expect(guest.querySelector(".ym-actions a")?.getAttribute("href")).toBe(
      "/max/register?next=%2Fmax%2Fmodules",
    );
    expect(landing(true).querySelector(".ym-actions a")?.getAttribute("href")).toBe("/max/modules");
    expect(guest.textContent).toContain("понадобится бот MAX");
    expect(guest.textContent).toContain("свой магазин ЮKassa");
    expect(guest.textContent).toContain("только владельцу проекта");
    expect(guest.querySelector("#design")?.textContent).toContain("остаётся в модулях");
    expect(guest.textContent).not.toMatch(/бонусы|курс английского|Описать идею/i);
  });

  it("does not advertise unavailable external integrations", () => {
    const host = landing();
    for (const name of [
      "amoCRM",
      "Битрикс24",
      "МойСклад",
      "YCLIENTS",
      "r_keeper",
      "iiko",
      "СДЭК",
      "Яндекс Метрика",
    ]) {
      expect(host.textContent).not.toContain(name);
    }
    expect(host.querySelector('[data-marketing-section="proof"]')).toBeNull();
  });
});
