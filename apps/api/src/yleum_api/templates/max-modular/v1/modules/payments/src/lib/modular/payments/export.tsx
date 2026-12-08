"use client";
import { useState } from "react";
import styles from "@/app/module-app.module.css";

export function ExportPayments({ load }: { load: () => Promise<{ csv?:string; error?:string }> }) {
  const [busy,setBusy] = useState(false);
  const [message,setMessage] = useState("");
  async function download() {
    setBusy(true);
    setMessage("");
    try {
      const result = await load();
      if (!result.csv) {
        setMessage(result.error || "Нет поступлений для выгрузки.");
        return;
      }
      const url = URL.createObjectURL(new Blob([result.csv], { type:"text/csv;charset=utf-8" }));
      const link = document.createElement("a");
      link.download = "payments.csv";
      link.href = url;
      link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 60000);
      setMessage("Файл подготовлен. Если загрузка не началась, откройте кабинет в браузере.");
    } catch {
      setMessage("Не удалось подготовить файл. Попробуйте ещё раз.");
    } finally { setBusy(false); }
  }
  return <div className={styles.form}>
    <button type="button" className={styles.secondaryAction} disabled={busy} onClick={download}>
      {busy ? "Готовим файл…" : "Скачать поступления · CSV"}
    </button>
    {message && <small role="status">{message}</small>}
  </div>;
}
