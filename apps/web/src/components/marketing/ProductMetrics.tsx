"use client";

import { createPortal } from "react-dom";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { choosePreference, collect, preference, preferenceKey, topLevel, type MetricRoute, type Preference } from "@/lib/product-metrics";
import styles from "./product-metrics.module.css";

const ProductMetricsEnabled = createContext(true);

export function ProductMetricsProvider({ enabled, children }: { enabled: boolean; children: ReactNode }) {
  return <ProductMetricsEnabled.Provider value={enabled}>{children}</ProductMetricsEnabled.Provider>;
}

function useChoice() {
  const enabled = useContext(ProductMetricsEnabled);
  const [choice, set] = useState<Preference | null>(null);
  useEffect(() => {
    if (!enabled) return;
    const refresh = () => set(preference());
    refresh();
    window.addEventListener(preferenceKey, refresh);
    window.addEventListener("storage", refresh);
    window.addEventListener("pageshow", refresh);
    return () => {
      window.removeEventListener(preferenceKey, refresh);
      window.removeEventListener("storage", refresh);
      window.removeEventListener("pageshow", refresh);
    };
  }, [enabled]);
  return enabled ? choice : null;
}

function ChoiceButtons() {
  return <div className={styles.actions}>
    <button type="button" onClick={() => choosePreference("deny")}>Не разрешать</button>
    <button type="button" onClick={() => choosePreference("allow")}>Разрешить аналитику</button>
  </div>;
}

// Mount only on explicitly tagged first-party product pages. No URL matching or
// DOM inspection is needed to establish which page the visitor is on.
export function ProductMetricsScreen({ route, showNotice = true }: { route: MetricRoute; showNotice?: boolean }) {
  const choice = useChoice();
  useEffect(() => {
    if (choice !== "allow") return;
    let active = true;
    let stop: (() => void) | null = null;
    queueMicrotask(() => { if (active) stop = collect(route); });
    return () => { active = false; stop?.(); };
  }, [choice, route]);
  if (!showNotice || choice !== "unset") return null;
  return createPortal(<aside aria-label="Выбор аналитики" className={styles.notice} data-metrics-ignore>
    <strong>Помочь улучшить Yleum?</strong>
    <p>С вашего разрешения мы считаем посещения разделов и нажатия. Текст полей и содержимое проектов остаются за пределами аналитики. <a href="/legal/cookies#analytics">Подробнее и настройки</a></p>
    <ChoiceButtons />
  </aside>, document.body);
}

export function ProductMetricsSettings() {
  const enabled = useContext(ProductMetricsEnabled);
  const choice = useChoice();
  if (!enabled) return <p>На демонстрационном сайте продуктовая аналитика отключена.</p>;
  if (choice === null || !topLevel()) return null;
  return <div data-metrics-ignore className={styles.settings}>
    <p aria-live="polite">{choice === "blocked" ? "Аналитика отключена настройками приватности браузера."
      : choice === "allow" ? "Вы разрешили аналитику в этом браузере."
      : choice === "deny" ? "Аналитика выключена по вашему выбору." : "Вы ещё не выбирали, разрешать ли аналитику."}</p>
    {choice === "unset" ? <ChoiceButtons /> : choice !== "blocked" &&
      <button type="button" onClick={() => choosePreference(choice === "allow" ? "deny" : "allow")}>
        {choice === "allow" ? "Отключить аналитику" : "Разрешить аналитику"}</button>}
  </div>;
}
