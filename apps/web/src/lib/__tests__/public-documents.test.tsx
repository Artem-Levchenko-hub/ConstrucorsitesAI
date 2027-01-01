import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";

import ContactPage from "@/app/contact/page";
import RequisitesPage from "@/app/requisites/page";
import { YleumLanding } from "@/components/marketing/YleumLanding";

function render(page: React.ReactElement) {
  const root = document.createElement("div");
  root.innerHTML = renderToStaticMarkup(page);
  return root;
}

it("keeps the public operator and current documents consistent across the site", () => {
  const details = render(<RequisitesPage />);
  const fields = new Map(
    Array.from(details.querySelectorAll("dt"), (label) => [
      label.textContent, label.nextElementSibling?.textContent?.trim(),
    ] as const),
  );
  expect(fields.get("Юридический адрес")).toMatch(/Новосибирск.*Орджоникидзе.*38, офис 808/);
  expect(fields.get("Почтовый адрес")).toMatch(/Барнаул.*Партизанская.*40, офис 102/);
  const identities = ["ИНН", "КПП", "ОГРН"].map((label, index) => {
    const value = fields.get(label);
    expect(value).toMatch([/^\d{10}$/, /^\d{9}$/, /^\d{13}$/][index]);
    return value;
  });
  const landing = render(<YleumLanding signedIn={false} />);
  const footers = [landing, render(<ContactPage />)].map((root) => root.querySelector("footer")!);
  for (const footer of footers) {
    expect(footer.textContent).toContain("ООО «Кортэл»");
    for (const value of identities) expect(footer.textContent).toContain(value);
    expect(footer.querySelector('a[href="/requisites"]')).not.toBeNull();
  }
  for (const root of [...footers, details]) {
    for (const slug of ["offer", "terms", "refunds", "privacy", "personal-data", "cookies", "cookies#analytics"]) {
      expect(root.querySelectorAll('a[href="/legal/' + slug + '"]')).toHaveLength(1);
    }
    expect(root.querySelector('a[href*="/archive/"]')).toBeNull();
  }
  expect(landing.querySelector('[href="/legal/offer"]')?.getAttribute("data-product-action")).toBe("open_offer");
  const settings = '[href="/legal/cookies#analytics"]';
  expect(landing.querySelector(settings)?.hasAttribute("data-metrics-ignore")).toBe(true);
  expect(footers[1].querySelector(settings)?.hasAttribute("data-metrics-ignore")).toBe(false);
});
