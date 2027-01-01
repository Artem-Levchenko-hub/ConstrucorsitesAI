import type { Metadata } from "next";
import Link from "next/link";

import { LegalPage, LegalSection } from "@/components/legal/LegalPage";
import { DocumentLinks } from "@/components/legal/PublicDocuments";
import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import { company } from "@/lib/company";

export const metadata: Metadata = {
  title: "Реквизиты исполнителя — Yleum",
  description: `Реквизиты ${company.name} — исполнителя сервиса Yleum.`,
};

const details = [
  ["Полное наименование", company.fullName],
  ["ИНН", company.inn],
  ["КПП", company.kpp],
  ["ОГРН", company.ogrn],
  ["Юридический адрес", company.registeredAddress],
  ["Почтовый адрес", company.postalAddress],
] as const;

export default function RequisitesPage() {
  return (
    <LegalPage title="Реквизиты исполнителя" updated="1 января 2027">
      <ProductMetricsScreen route="company" />
      <LegalSection title="Исполнитель сервиса Yleum">
        <p>{company.name}</p>
        <dl className="mt-4 divide-y divide-border-default rounded-[12px] border border-border-default bg-surface">
          {details.map(([label, value]) => (
            <div key={label} className="grid gap-1 p-5 sm:grid-cols-[180px_1fr] sm:gap-6">
              <dt className="text-sm text-fg-secondary">{label}</dt>
              <dd className="font-medium text-fg-primary tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
      </LegalSection>

      <LegalSection title="Услуги">
        <p>
          Доступ к онлайн-сервису Yleum, создание MAX-приложений,
          генерация программного кода, публикация и сопутствующие цифровые
          услуги. Актуальные условия, состав и сумма показываются из действующей
          конфигурации в личном кабинете до оплаты. Общий порядок описан на странице{" "}
          <Link className="font-medium text-accent-secondary" href="/pricing">
            «Тарифы»
          </Link>
          .
        </p>
      </LegalSection>

      <LegalSection title="Заказ, оплата и получение">
        <p>
          Покупатель выбирает пакет в личном кабинете и переходит на защищённую
          страницу ЮKassa. После подтверждения оплаты баланс активируется
          автоматически. Услуга предоставляется полностью онлайн: отдельная
          доставка не требуется, результат доступен в кабинете и по ссылке
          опубликованного проекта.
        </p>
      </LegalSection>

      <LegalSection title="Документы">
        <nav aria-label="Документы" className="flex flex-col items-start gap-2 font-medium text-accent-secondary">
          <DocumentLinks />
        </nav>
      </LegalSection>

      <LegalSection title="Контакты">
        <p>
          Корпоративный телефон {company.name}:{" "}
          <a className="font-medium text-accent-secondary" href="tel:+78007759990">
            8 800 775-99-90
          </a>
          .
        </p>
        <p>
          По вопросам сервиса, документов и платежей:{" "}
          <a
            className="font-medium text-accent-secondary"
            href="mailto:support@yleum.ru"
          >
            support@yleum.ru
          </a>
          .
        </p>
      </LegalSection>
    </LegalPage>
  );
}
