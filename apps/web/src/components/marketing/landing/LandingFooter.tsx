import Link from "next/link";

import { YleumMark } from "@/components/brand/YleumMark";

export function LandingBrand() {
  return (
    <Link data-product-action="landing_home" href="/" className="yl-brand" aria-label="Yleum — главная">
      <YleumMark className="yl-brand-mark" />
      Yleum
    </Link>
  );
}

export function LandingFooter({ guideHref, showAnalytics = true }: { guideHref: string; showAnalytics?: boolean }) {
  return (
    <footer className="yl-footer">
      <div className="yl-wrap">
        <div className="yl-footer-grid">
          <div className="yl-footer-brand">
            <LandingBrand />
            <p>Приложения для бизнеса внутри MAX.</p>
          </div>
          <div>
            <h3>Продукт</h3>
            <nav aria-label="Продукт">
              <Link data-product-action="open_help" href={guideHref}>Руководство</Link>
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
              {showAnalytics && <Link data-metrics-ignore href="/legal/cookies#analytics">Настройки аналитики</Link>}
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
  );
}
