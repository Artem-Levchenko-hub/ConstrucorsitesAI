"use client";

import { useRef, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { Button } from "@/components/ui/button";

export function MaxCustomerLink({ url }: { url: string }) {
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState("");
  const field = useRef<HTMLInputElement>(null);
  const code = useRef<HTMLDivElement>(null);
  if (!/^https:\/\/max\.ru\/[a-zA-Z0-9_-]+\?startapp$/.test(url)) return null;

  async function copy() {
    try {
      await navigator.clipboard.writeText(url);
      setNotice("Ссылка скопирована");
    } catch {
      field.current?.focus();
      field.current?.select();
      setNotice("Скопируйте выделенную ссылку вручную.");
    }
  }
  function download() {
    const svg = code.current?.querySelector("svg");
    if (!svg) return;
    const link = document.createElement("a");
    link.download = "max-qr.svg";
    link.href = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(svg));
    link.click();
  }
  return <details onToggle={event => setOpen(event.currentTarget.open)} className="mt-3 min-w-0 border-t pt-2 text-sm">
    <summary className="cursor-pointer py-3 font-semibold focus-visible:outline-2">Ссылка для клиентов и QR-код</summary>
    {open && <div className="grid min-w-0 gap-3">
      <p>Проверьте запуск в MAX перед рассылкой. Ссылку можно переслать друзьям, добавить на сайт или в рекламу. Если бот ещё не виден в поиске, откройте его по ссылке.</p>
      <input ref={field} readOnly value={url} aria-label="Ссылка для клиентов" onFocus={e => e.currentTarget.select()}
        className="min-h-11 w-full min-w-0 rounded-xl border bg-white px-3 text-base text-slate-900"/>
      <Button variant="outline" type="button" onClick={copy}>Скопировать ссылку</Button>
      {notice && <p role="status">{notice}</p>}
      <div ref={code} className="justify-self-center">
        <QRCodeSVG value={url} size={164} marginSize={4} title="Открыть приложение в MAX" />
      </div>
      <Button variant="outline" type="button" onClick={download}>Скачать QR-код для печати</Button>
    </div>}
  </details>;
}
