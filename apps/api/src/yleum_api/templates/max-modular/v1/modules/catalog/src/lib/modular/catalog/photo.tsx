"use client";

import { validPhoto } from "./sheet";
import Image from "next/image";
import { useState } from "react";
import styles from "./commerce.module.css";

type Crop = { focus_x: number; focus_y: number; zoom: number };
const center: Crop = { focus_x: 50, focus_y: 50, zoom: 100 };

export function ProductPhoto({
  src,
  detail = false,
  crop = center,
  warn = false,
}: {
  src: string;
  detail?: boolean;
  crop?: Crop;
  warn?: boolean;
}) {
  const [failed, setFailed] = useState("");
  if (!validPhoto(src) || failed === src)
    return warn ? <small>Проверьте ссылку. Фото не загрузилось.</small> : null;
  const point = crop.focus_x + "% " + crop.focus_y + "%";
  return (
    <span className={detail ? styles.fullPhoto : styles.photo}>
      <Image
        unoptimized
        src={src}
        alt=""
        width={detail ? 640 : 112}
        height={detail ? 400 : 112}
        style={{ objectPosition: point, transformOrigin: point, transform: "scale(" + crop.zoom / 100 + ")" }}
        referrerPolicy="no-referrer"
        onError={() => setFailed(src)}
      />
    </span>
  );
}

export function PhotoEditor({ initial = "", framing = center }: { initial?: string; framing?: Crop }) {
  const [src, setSrc] = useState(initial);
  const [crop, setCrop] = useState<Crop>({
    focus_x: framing.focus_x,
    focus_y: framing.focus_y,
    zoom: framing.zoom,
  });
  return (
    <>
      <label>
        Фото по ссылке
        <input
          name="photo"
          type="url"
          pattern="https://.*"
          maxLength={2048}
          value={src}
          onChange={(event) => setSrc(event.target.value)}
          placeholder="https://…"
        />
        <small>Используйте открытую ссылку на изображение. Чтобы убрать фото, очистите поле.</small>
      </label>
      {src && (
        <fieldset className={styles.crop}>
          <legend>Кадрирование</legend>
          <ProductPhoto src={src} crop={crop} detail warn />
          <div className={styles.sample}>
            <ProductPhoto src={src} crop={crop} />
            <small>Так выглядит миниатюра в списке</small>
          </div>
          {(
            [
              ["zoom", "Масштаб", "zoom"],
              ["focus_x", "По горизонтали", "focusX"],
              ["focus_y", "По вертикали", "focusY"],
            ] as const
          ).map(([field, label, name]) => (
            <label key={field}>
              {label} · {crop[field]} %
              <input
                type="range"
                min={field === "zoom" ? 100 : 0}
                max={field === "zoom" ? 250 : 100}
                name={name}
                value={crop[field]}
                onChange={(e) => setCrop({ ...crop, [field]: Number(e.target.value) })}
              />
            </label>
          ))}
          <button type="button" onClick={() => setCrop(center)}>
            По центру без увеличения
          </button>
        </fieldset>
      )}
    </>
  );
}
