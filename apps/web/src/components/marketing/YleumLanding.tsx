import {
  ArrowRight,
  CalendarDays,
  ChartNoAxesColumn,
  ClipboardList,
  CreditCard,
  MessagesSquare,
  Store,
} from "lucide-react";
import Link from "next/link";

import { faqMetric } from "@/lib/product-metrics";
import { YleumMark } from "@/components/brand/YleumMark";
import type { BillingPlan } from "@/lib/api/account";
import { BusinessExamples, BookingTour } from "./landing/ModuleTour";
import { LandingPricing } from "./landing/LandingPricing";
import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import "./landing.css";
import "./module-landing.css";

const features = [
  [
    CalendarDays,
    "Запись и бронирование",
    "Откройте часы мастера или время для брони столика. Клиент увидит свободные варианты.",
  ],
  [
    Store,
    "Каталог и заказы",
    "Добавьте позиции, цены и остатки. Подключите корзину, самовывоз и историю заказов.",
  ],
  [
    ClipboardList,
    "Анкеты и заявки",
    "Задайте вопросы, настройте расчёт по ответам и получайте заявки. Для сметы можно добавить PDF.",
  ],
  [
    CreditCard,
    "Оплата",
    "Отмечайте оплату вручную. Для онлайн-платежей подключите свой магазин ЮKassa и проверьте настройки чеков.",
  ],
  [
    ChartNoAxesColumn,
    "Статистика",
    "Смотрите показатели подключённых разделов, например число записей и сумму выданных заказов.",
  ],
  [
    MessagesSquare,
    "Помощник и уведомления",
    "Для чата с ИИ задайте инструкции и подключите свой ключ провайдера. Уведомления в MAX настраиваются отдельно.",
  ],
] as const;

const steps = [
  [
    "Выберите основу",
    "Начните с салона, кафе или магазина. Добавьте нужные модули и посмотрите, как выглядят экраны трёх ролей на примере.",
  ],
  [
    "Заполните приложение",
    "После сборки внесите свои цены, товары или расписание. Добавьте сотрудников и назначьте права. Данные из примера нужны только для знакомства.",
  ],
  [
    "Подключите сервисы",
    "Заполните сведения о владельце, поддержке и документах. Подключите бота MAX. Если принимаете оплату онлайн, настройте магазин.",
  ],
  [
    "Откройте доступ клиентам",
    "Опубликуйте приложение в Yleum, укажите его адрес в кабинете MAX и проверьте запуск из бота. Учитывайте требования и сроки модерации MAX.",
  ],
] as const;

const faqs = [
  [
    "free",
    "Что можно сделать бесплатно?",
    "На Free можно собрать один проект и выделить ему одну публикацию. Бесплатное место для публикации закрепляется за проектом даже после удаления. Условия внешних сервисов действуют отдельно.",
  ],
  [
    "max",
    "Нужен ли бот, чтобы начать?",
    "Для выбора модулей и предпросмотра бот не нужен. Для запуска у клиентов понадобится бот и доступ к кабинету партнёра MAX. Проверьте у MAX требования к вашему бизнесу.",
  ],
  [
    "team",
    "Что увидит сотрудник?",
    "Сотруднику доступны рабочие разделы в пределах назначенных прав. Например, мастер видит свои записи. Администратор управляет расписанием и командой. Возврат через ЮKassa доступен только владельцу проекта в Yleum.",
  ],
  [
    "payments",
    "Можно ли принимать деньги сразу?",
    "Сначала подключите собственный магазин ЮKassa, укажите настройки оплаты и чеков и проверьте путь покупателя. Комиссии и условия обслуживания определяет платёжный сервис.",
  ],
  [
    "change",
    "Как изменить уже опубликованное приложение?",
    "Цены и расписание меняйте в управлении. Для изменения состава модулей или компоновки подготовьте обновление, проверьте его и отдельно опубликуйте новую версию. Если проверка покажет несовместимость, сначала устраните её.",
  ],
  [
    "custom",
    "Можно ли попросить ИИ добавить любую функцию?",
    "ИИ-редактор меняет оформление и расположение элементов в пределах подключённых модулей. Для новой функции проверьте список модулей и совместимых интеграций до запуска.",
  ],
] as const;

function Brand() {
  return (
    <Link data-product-action="landing_home" href="/" className="yl-brand" aria-label="Yleum — главная">
      <YleumMark className="yl-brand-mark" />
      Yleum
    </Link>
  );
}

export function YleumLanding({
  plans = null,
  signedIn = false,
}: {
  plans?: BillingPlan[] | null;
  signedIn?: boolean;
}) {
  const destination = signedIn ? "/max/modules" : "/max/register?next=%2Fmax%2Fmodules";
  const start = (placement: "hero" | "final") => (
    <Link
      className="yl-cta ym-primary"
      href={destination}
      data-product-action={signedIn ? (placement === "hero" ? "builder_hero" : "builder_final") : (placement === "hero" ? "signup_hero" : "signup_final")}
      data-marketing={signedIn ? undefined : "signup_click"}
      data-placement={placement}
    >
      {signedIn ? "Открыть конструктор" : "Начать бесплатно"} <ArrowRight size={19} aria-hidden="true" />
    </Link>
  );
  return (
    <main data-max-studio className="yl ym">
      <ProductMetricsScreen route="landing" />
      <a data-product-action="skip_to_content" className="yl-skip" href="#main-content">
        К содержимому
      </a>
      <header className="yl-header">
        <div className="yl-header__inner">
          <Brand />
          <nav aria-label="Разделы страницы">
            <a data-product-action="section_examples" href="#examples">Для бизнеса</a>
            <a data-product-action="section_modules" href="#stack">Модули</a>
            <a data-product-action="section_design" href="#design">ИИ-дизайн</a>
            <a data-product-action="section_launch" href="#process">Запуск</a>
            <a data-product-action="section_prices" href="#pricing">Тарифы</a>
            <a data-product-action="section_faq" href="#faq">Вопросы</a>
          </nav>
          <a className="ym-mobile-price" data-product-action="section_prices" href="#pricing">
            Тарифы
          </a>
          <Link
            data-product-action={signedIn ? "open_projects" : "open_login"} className="yl-login"
            href={signedIn ? "/max" : "/login?next=%2Fmax"}
            data-marketing={signedIn ? undefined : "login_click"}
            data-placement="header"
          >
            {signedIn ? "Мои приложения" : "Войти"}
          </Link>
        </div>
      </header>
      <section id="main-content" className="ym-hero" data-marketing-section="hero">
        <div className="yl-wrap ym-split">
          <div className="ym-intro">
            <p className="ym-kicker">Конструктор для бизнеса</p>
            <h1>
              Соберите приложение <em>для MAX</em>
            </h1>
            <p>
              Клиенты открывают приложение в мессенджере, записываются на услуги и оформляют заказы. Вы
              выбираете готовые модули и управляете работой команды без кода.
            </p>
            <div className="ym-actions">
              {start("hero")}
              <a data-product-action="section_examples" href="#examples">
                Что можно собрать <ArrowRight size={16} />
              </a>
            </div>
            <small>Начните с одного проекта. Для публикации понадобится бот MAX.</small>
          </div>
          <div className="ym-stage" aria-label="Пример интерфейса">
            <svg
              className="ym-wave"
              viewBox="0 0 640 720"
              preserveAspectRatio="xMidYMid slice"
              aria-hidden="true"
            >
              <defs>
                <linearGradient id="ocean" x1="0" y1="0" x2="1" y2="1">
                  <stop stopColor="#52e4ff" />
                  <stop offset=".47" stopColor="#095fff" />
                  <stop offset="1" stopColor="#3628e9" />
                </linearGradient>
              </defs>
              <path fill="url(#ocean)" d="M-50 528C110 555 125 64 380 73S531 376 720 85V760H-50Z" />
              <path fill="#1326c8" d="M-30 705C98 233 439 708 710 118V760H-30Z" />
              <path fill="url(#ocean)" d="M-30 745C110 312 452 781 710 250V760H-30Z" />
            </svg>
            <BookingTour />
          </div>
        </div>
      </section>
      <BusinessExamples />
      <section id="stack" className="ym-soft" data-marketing-section="stack">
        <div className="yl-wrap ym-block">
          <h2>Выберите, что нужно бизнесу</h2>
          <p className="ym-lead">
            Состав можно менять. Конструктор покажет, какие функции зависят друг от друга. Для сборки из
            модулей ИИ не нужен.
          </p>
          <div className="ym-grid" oai-annotation-container="">
            {features.map(([Icon, title, description]) => (
              <article key={title} oai-annotatable={title}>
                <Icon size={28} aria-hidden="true" />
                <h3>{title}</h3>
                <p>{description}</p>
              </article>
            ))}
          </div>
        </div>
      </section>
      <section id="design" className="yl-wrap ym-block ym-split" data-marketing-section="design">
        <div>
          <p className="ym-kicker">ИИ-редактор</p>
          <h2>Настройте экран под свою задачу</h2>
          <p className="ym-lead">
            Опишите правку своими словами. ИИ предложит порядок разделов, главное действие, подписи и вид
            списка. Отдельно можно подобрать цвета, шрифт и скругления.
          </p>
          <p className="ym-lead">
            ИИ-правки входят в тариф. Вы увидите остаток до отправки запроса и сможете посмотреть
            готовый вариант перед применением. Оформлять вручную можно в любое время.
          </p>
          <p className="ym-lead">
            Сравните варианты для нужной роли, проверьте сборку и примените изменения. Чтобы их увидели
            клиенты, обновите публикацию. Логика заказов, оплаты и доступа остаётся в модулях.
          </p>
        </div>
        <figure className="ym-design">
          <figcaption>Пример правки для кафе</figcaption>
          <blockquote>«Покажи блюда плиткой, а корзину вынеси в нижнее меню рядом с меню кафе»</blockquote>
          <div className="ym-pair">
            {["До", "Предложение"].map((label, i) => (
              <div key={label}>
                <strong>{label}</strong>
                <div
                  className="ym-wire"
                  aria-label={i ? "Блюда плиткой, корзина внизу" : "Блюда списком, корзина в другом разделе"}
                >
                  <b>Меню</b>
                  <div>
                    {["Капучино", "Круассан", "Фильтр", "Чизкейк"].map((name) => (
                      <span key={name}>{name}</span>
                    ))}
                  </div>
                  <small>Меню　{i ? "Корзина" : "Заказы"}　Ещё</small>
                </div>
              </div>
            ))}
          </div>
        </figure>
      </section>
      <section id="process" className="ym-soft" data-marketing-section="process">
        <div className="yl-wrap ym-block ym-split">
          <div>
            <h2>Как запустить приложение</h2>
            <Link
              className="yl-quiet"
              data-product-action="open_quickstart" href="/max/start"
              data-marketing="guide_click"
              data-placement="process"
            >
              Инструкция по запуску <ArrowRight size={17} />
            </Link>
          </div>
          <ol className="ym-steps">
            {steps.map(([title, text]) => (
              <li key={title}>
                <h3>{title}</h3>
                <p>{text}</p>
              </li>
            ))}
          </ol>
        </div>
      </section>
      <LandingPricing plans={plans} signedIn={signedIn} />
      <section id="faq" className="yl-section yl-section--white" data-marketing-section="faq">
        <div className="yl-wrap yl-faq-layout">
          <h2>Вопросы о запуске</h2>
          <div className="yl-faq">
            {faqs.map(([id, q, a]) => (
              <details key={id} data-faq={id}>
                <summary data-product-action={faqMetric[id].open}>
                  {q}
                  <span aria-hidden="true">+</span>
                </summary>
                <p>{a}</p>
              </details>
            ))}
          </div>
        </div>
      </section>
      <section className="ym-final" data-marketing-section="final">
        <div className="yl-wrap">
          <h2>С чего начнёт ваш клиент?</h2>
          {start("final")}
        </div>
      </section>
      <footer className="yl-footer">
        <div className="yl-wrap">
          <div className="yl-footer-grid">
            <div className="yl-footer-brand">
              <Brand />
              <p>Приложения для бизнеса внутри MAX.</p>
            </div>
            <div>
              <h3>Продукт</h3>
              <nav aria-label="Продукт">
                <Link data-product-action="open_help" href="/max/guide#modules">Руководство</Link>
                <Link data-product-action="open_quickstart" href="/max/start">Быстрый старт</Link>
                <Link data-product-action="open_pricing" href="/pricing">Тарифы</Link>
                <Link data-product-action="open_changelog" href="/changelog">Что нового</Link>
              </nav>
            </div>
            <div>
              <h3>Компания</h3>
              <nav aria-label="Компания">
                <Link data-product-action="open_company" href="/about">О нас</Link>
                <Link data-product-action="open_contacts" href="/contact">Контакты</Link>
                <Link data-product-action="open_requisites" href="/requisites">Реквизиты</Link>
                <Link data-product-action="open_security" href="/security">Безопасность</Link>
              </nav>
            </div>
            <div>
              <h3>Документы</h3>
              <nav aria-label="Документы">
                <Link data-product-action="open_terms" href="/legal/terms">Условия</Link>
                <Link data-product-action="open_offer" href="/legal/offer">Оферта</Link>
                <Link data-product-action="open_privacy" href="/legal/privacy">Конфиденциальность</Link>
                <Link data-metrics-ignore href="/legal/cookies#analytics">Настройки аналитики</Link>
                <Link data-product-action="open_refunds" href="/legal/refunds">Оплата и возвраты</Link>
              </nav>
            </div>
          </div>
          <div className="yl-footer-bottom">
            <span>© {new Date().getFullYear()} Yleum</span>
            <span>Не является официальным продуктом MAX.</span>
          </div>
        </div>
      </footer>
    </main>
  );
}
