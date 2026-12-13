import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import type { Metadata } from "next";
import {
  ArrowRight,
  Bot,
  Check,
  FileCheck2,
  Rocket,
  ShieldCheck,
  Smartphone,
} from "lucide-react";
import Link from "next/link";

import { MaxHelpHeader } from "@/components/max/MaxHelpHeader";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";
import { getMaxHelpBrandProps } from "@/lib/max-help-brand";
import "@/components/max/max-studio.css";
import "@/components/marketing/max-public.css";
import "./quick-start.css";

export const metadata: Metadata = {
  title: "Быстрый старт — Yleum",
  description: "Шесть шагов от идеи до рабочего приложения в MAX.",
  alternates: { canonical: "/max/start" },
};

type Step = { number: string; title: string; text: string; demoText?: string; chapter: string; icon: typeof Smartphone };

const steps: readonly Step[] = [
  {
    number: "01",
    title: "Создайте проект",
    text: "Выберите салон, кафе или магазин. Назовите проект и отметьте нужные модули.",
    demoText: "Назовите приложение и одним предложением опишите, что сможет делать пользователь.",
    chapter: "project",
    icon: Smartphone,
  },
  {
    number: "02",
    title: "Проверьте сборку",
    text: "Выберите оформление, посмотрите три роли в предпросмотре и запустите сборку из модулей.",
    demoText: "Откройте основные экраны в мобильном предпросмотре и попросите агента исправить найденное.",
    chapter: "builder",
    icon: Check,
  },
  {
    number: "03",
    title: "Заполните данные",
    text: "Добавьте товары или услуги, цены, сотрудников и расписание. Укажите владельца, контакты поддержки и проверьте документы.",
    demoText: "Добавьте сведения о продукте, владельце, поддержке, контенте и реальных функциях.",
    chapter: "settings",
    icon: FileCheck2,
  },
  {
    number: "04",
    title: "Подключите безопасный вход MAX",
    text: "Создайте и промодерируйте бота в MAX Partner, затем один раз добавьте его секрет через защищённую форму Yleum.",
    chapter: "max-bot",
    icon: Bot,
  },
  {
    number: "05",
    title: "Опубликуйте",
    text: "Проверьте готовность в разделе публикации, опубликуйте проект и скопируйте адрес приложения.",
    demoText: "Запустите production-развёртывание и дождитесь постоянного HTTPS-адреса.",
    chapter: "publish",
    icon: Rocket,
  },
  {
    number: "06",
    title: "Проверьте запуск в MAX",
    text: "Укажите адрес приложения в кабинете MAX. Откройте его из бота и пройдите путь клиента.",
    demoText: "Вставьте production URL в MAX Partner и откройте приложение в реальном клиенте. Webhook Yleum подготовит автоматически.",
    chapter: "acceptance",
    icon: ShieldCheck,
  },
];

export default async function MaxQuickStartPage() {
  const brand = await getMaxHelpBrandProps("/max/product");
  const openCodeDemo = isMaxOpenCodeDemo();
  return (
    <main data-max-studio className="max-docs max-help-page max-quick-start min-h-screen">
      <ProductMetricsScreen route="help" />
      <MaxHelpHeader brand={brand} />

      <section className="border-b border-[#2b2d32] bg-[#121519] text-white">
        <div className="mx-auto max-w-[1120px] px-5 py-14 sm:px-8 sm:py-20">
          <p className="omnia-kicker max-start-kicker text-accent">Быстрый старт</p>
          <h1 className="mt-4 max-w-[760px] text-[42px] font-semibold leading-[1.04] tracking-[-.05em] sm:text-[62px]">
            От идеи до запуска за шесть шагов
          </h1>
          <p className="mt-5 max-w-[700px] text-sm leading-7 text-white/55 sm:text-base">
            Идите по порядку от создания проекта до проверки приложения в MAX.
            {!openCodeDemo && " Для онлайн-оплаты отдельно подключите магазин ЮKassa и проверьте чеки."}
          </p>
        </div>
      </section>

      <section className="mx-auto max-w-[1120px] px-5 py-10 sm:px-8 sm:py-14">
        <ol className="max-start-grid">
          {steps.map((step) => {
            const Icon = step.icon;
            return (
              <li key={step.number} className="max-start-card">
                <div className="max-start-card-heading">
                  <span className="max-start-icon">
                    <Icon size={19} aria-hidden="true" />
                  </span>
                  <span className="max-start-number">{step.number}<span> / 06</span></span>
                </div>
                <div className="max-start-copy">
                  <h2>{step.title}</h2>
                  <p>{openCodeDemo ? step.demoText ?? step.text : step.text}</p>
                </div>
                <Link href={`/max/guide#${openCodeDemo ? "" : "modules-"}${step.chapter}`} className="max-start-instruction" aria-label={`Подробная инструкция: ${step.title}`}>
                  Подробная инструкция
                  <ArrowRight size={17} aria-hidden="true" />
                </Link>
              </li>
            );
          })}
        </ol>
      </section>
    </main>
  );
}
