"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import composition from "@/lib/modular/composition.json";
import styles from "@/app/module-app.module.css";

const titles: Record<string, string> = { moysklad: "МойСклад", iiko: "iikoCloud" };

export function CatalogImport({ actor }: { actor: string }) {
  const router = useRouter();
  const [pending, setPending] = useState(false);
  const [status, setStatus] = useState("");
  const sources = composition.composition.integrations.filter(id => Object.hasOwn(titles, id));

  async function importItems(provider: string) {
    setPending(true);
    setStatus("");
    try {
      const request = await fetch("/api/omnia/integrations/module-catalog", {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expectedActor: actor, payload: { provider } }),
      });
      if (!request.ok) throw new Error("Источник каталога недоступен. Проверьте подключение в Yleum.");
      const { items } = await request.json();
      const result = await fetch("/api/modules/catalog/import", {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ actor, provider, items }),
      });
      if (!result.ok) throw new Error("Не удалось импортировать каталог.");
      const { imported, skipped } = await result.json();
      setStatus(`Добавлено: ${imported}. Пропущено: ${skipped}.`);
      router.refresh();
    } catch (error) {
      setStatus(error instanceof Error ? error.message : "Не удалось импортировать каталог.");
    } finally { setPending(false); }
  }

  return <section className={styles.section} aria-labelledby="external-catalog-title">
    <h2 id="external-catalog-title">Импорт каталога</h2>
    {actor === "preview" ? <p>Подключите сервис в студии и откройте опубликованное приложение в MAX под администратором.</p>
      : <><p>Импорт добавляет новые позиции. Цены и остатки уже добавленных позиций сохраняются.</p>
        <div className={styles.form}>{sources.map(source => <button key={source} type="button" disabled={pending} onClick={() => void importItems(source)}>{titles[source]}</button>)}</div></>}
    {status && <p role="status">{status}</p>}
  </section>;
}
