"use client";

import { useState, useEffect } from "react";
import { Choices } from "@/lib/modular/controls";
import styles from "@/app/module-app.module.css";
import ui from "./forms.module.css";

export function Deadline({ initial }: { initial: string }) {
  const local = (iso: string) => {
    const date = new Date(iso);
    return new Date(+date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  };
  const [value, setValue] = useState(initial ? local(initial) : "");
  return (
    <label>
      Следующий контакт по вашему времени
      <input type="datetime-local" value={value} onChange={(e) => setValue(e.target.value)} />
      <input type="hidden" name="deadline" value={value ? new Date(value).toISOString() : ""} />
      <small>Очистите поле, чтобы снять срок.</small>
    </label>
  );
}

export function Pickup({ windows }: { windows: { id: string; starts_at: Date; ends_at: Date }[] }) {
  const [zone, setZone] = useState("UTC");
  useEffect(() => setZone(Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"), []);
  return (
    <div>
      <Choices
        label={"Время выдачи · " + zone}
        name="window"
        required
        options={windows.map((w) => [
          w.id,
          w.starts_at.toLocaleString("ru-RU", {
            timeZone: zone,
            day: "numeric",
            month: "short",
            hour: "2-digit",
            minute: "2-digit",
          }) +
            " – " +
            w.ends_at.toLocaleTimeString("ru-RU", { timeZone: zone, hour: "2-digit", minute: "2-digit" }),
        ])}
      />
    </div>
  );
}

// Normalize locally to a bounded RGB strip. PDF never parses user images,
// embeds external URLs, or executes SVG content.
export function Branding({
  issuer,
  initial,
  onBusy,
}: {
  issuer: string;
  initial: string;
  onBusy: (busy: boolean) => void;
}) {
  const [logo, setLogo] = useState(initial);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function load(file: File) {
    setBusy(true);
    onBusy(true);
    setError("");
    try {
      if (!["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 4000000)
        throw Error();
      const image = await createImageBitmap(file);
      const canvas = document.createElement("canvas");
      canvas.width = 160;
      canvas.height = 64;
      const ctx = canvas.getContext("2d");
      if (!ctx) throw Error();
      const scale = Math.min(160 / image.width, 64 / image.height);
      ctx.fillStyle = "#fff";
      ctx.fillRect(0, 0, 160, 64);
      ctx.drawImage(image, 0, (64 - image.height * scale) / 2, image.width * scale, image.height * scale);
      image.close();
      const pixels = ctx.getImageData(0, 0, 160, 64).data;
      let rgb = "";
      for (let i = 0; i < pixels.length; i += 4)
        rgb += String.fromCharCode(pixels[i], pixels[i + 1], pixels[i + 2]);
      setLogo(btoa(rgb));
    } catch {
      setError("Выберите PNG, JPEG или WebP до 4 МБ. Прежний логотип сохранён.");
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }
  return (
    <fieldset className={ui.question}>
      <legend>Шапка PDF</legend>
      <label>
        Компания и реквизиты
        <textarea
          name="issuer"
          rows={3}
          maxLength={500}
          defaultValue={issuer}
          placeholder="Название, ИНН, телефон для связи"
        />
      </label>
      <label>
        Логотип до 4 МБ
        <input
          type="file"
          accept="image/png,image/jpeg,image/webp"
          disabled={busy}
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) void load(file);
            e.target.value = "";
          }}
        />
      </label>
      <input type="hidden" name="logo" value={logo} />
      {busy && <p role="status">Готовим логотип…</p>}
      {error && <p role="alert">{error}</p>}
      {logo && (
        <>
          <canvas
            width={160}
            height={64}
            aria-label="Логотип в PDF"
            ref={(canvas) => {
              const ctx = canvas?.getContext("2d");
              if (!ctx) return;
              const bytes = atob(logo),
                pic = ctx.createImageData(160, 64);
              for (let i = 0; i < bytes.length; i += 3)
                pic.data.set(
                  [bytes.charCodeAt(i), bytes.charCodeAt(i + 1), bytes.charCodeAt(i + 2), 255],
                  (i / 3) * 4,
                );
              ctx.putImageData(pic, 0, 0);
            }}
          />
          <button
            type="button"
            className={styles.secondaryAction}
            disabled={busy}
            onClick={() => setLogo("")}
          >
            Убрать логотип
          </button>
        </>
      )}
      <small>Новые реквизиты появятся только в следующих документах.</small>
    </fieldset>
  );
}
