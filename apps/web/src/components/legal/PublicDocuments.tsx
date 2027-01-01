import Link from "next/link";

import { company } from "@/lib/company";

export function CompanyDetails() {
  return (
    <div className="grid gap-1 text-[13px] leading-5 tabular-nums">
      <strong className="text-sm font-semibold">{company.name}</strong>
      <div className="flex flex-wrap gap-x-3">
        <span>ИНН {company.inn}</span>
        <span>КПП {company.kpp}</span>
      </div>
      <span>ОГРН {company.ogrn}</span>
      <span className="max-w-[310px]">{company.registeredAddress}</span>
    </div>
  );
}

const documents = [
  ["/legal/offer", "Публичная оферта", "open_offer"],
  ["/legal/terms", "Условия использования", "open_terms"],
  ["/legal/refunds", "Оплата и возвраты", "open_refunds"],
  ["/legal/privacy", "Политика конфиденциальности", "open_privacy"],
  ["/legal/personal-data", "Согласие на обработку персональных данных", null],
  ["/legal/cookies", "Использование cookie", null],
  ["/legal/cookies#analytics", "Настройки аналитики", null],
] as const;

export function DocumentLinks({ landing = false }: { landing?: boolean }) {
  return documents.map(([href, title, action]) => (
    <Link
      key={href}
      href={href}
      data-product-action={landing && action ? action : undefined}
      data-metrics-ignore={(landing && action === null) || undefined}
    >
      {title}
    </Link>
  ));
}
