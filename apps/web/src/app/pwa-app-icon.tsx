import { ImageResponse } from "next/og";

import { OG_FONTS } from "./og-fonts";

/** The same brand mark is used for desktop and masked launcher icons. */
const MARK = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="49 56 540 540" fill="none" role="img" aria-label="Yleum"><defs><linearGradient id="yL" x1="75" y1="99" x2="295" y2="294" gradientUnits="userSpaceOnUse"><stop offset="0.0" stop-color="#29cdf8"/><stop offset="0.25" stop-color="#0faff9"/><stop offset="0.5" stop-color="#048cf9"/><stop offset="0.75" stop-color="#0465f7"/><stop offset="1.0" stop-color="#043bd9"/></linearGradient><linearGradient id="yR" x1="354" y1="346" x2="550" y2="87" gradientUnits="userSpaceOnUse"><stop offset="0.25" stop-color="#063fe1"/><stop offset="0.5" stop-color="#3340f9"/><stop offset="0.75" stop-color="#7d4df9"/><stop offset="1.0" stop-color="#d084fa"/></linearGradient><linearGradient id="yB" x1="230" y1="570" x2="381" y2="228" gradientUnits="userSpaceOnUse"><stop offset="0.0" stop-color="#0d6fef"/><stop offset="0.25" stop-color="#0456f7"/><stop offset="0.5" stop-color="#0376f9"/><stop offset="0.75" stop-color="#1eb3fa"/></linearGradient></defs><path d="M 102.0 92.0 C 112.8 91.8 149.7 91.0 166.0 92.0 C 182.3 93.0 187.7 93.8 200.0 98.0 C 212.3 102.2 227.3 107.5 240.0 117.0 C 252.7 126.5 266.5 143.3 276.0 155.0 C 285.5 166.7 293.7 180.7 297.0 187.0 C 300.3 193.3 294.3 187.2 296.0 193.0 C 297.7 198.8 304.8 212.2 307.0 222.0 C 309.2 231.8 309.3 243.7 309.0 252.0 C 308.7 260.3 307.5 264.8 305.0 272.0 C 302.5 279.2 297.8 288.5 294.0 295.0 C 290.2 301.5 286.2 307.8 282.0 311.0 C 277.8 314.2 280.3 313.5 269.0 314.0 C 257.7 314.5 230.5 316.0 214.0 314.0 C 197.5 312.0 182.7 307.7 170.0 302.0 C 157.3 296.3 148.3 289.3 138.0 280.0 C 127.7 270.7 116.0 256.3 108.0 246.0 C 100.0 235.7 95.7 228.7 90.0 218.0 C 84.3 207.3 78.5 195.5 74.0 182.0 C 69.5 168.5 64.8 148.0 63.0 137.0 C 61.2 126.0 61.5 122.2 63.0 116.0 C 64.5 109.8 65.7 103.8 72.0 100.0 C 78.3 96.2 96.0 94.3 101.0 93.0 C 106.0 91.7 91.2 92.2 102.0 92.0 Z" fill="url(#yL)"/><path d="M 501.0 92.0 C 509.3 91.8 538.5 90.7 550.0 92.0 C 561.5 93.3 565.7 96.8 570.0 100.0 C 574.3 103.2 574.8 106.5 576.0 111.0 C 577.2 115.5 577.5 116.3 577.0 127.0 C 576.5 137.7 576.3 160.7 573.0 175.0 C 569.7 189.3 563.0 202.2 557.0 213.0 C 551.0 223.8 561.2 212.5 537.0 240.0 C 512.8 267.5 433.8 353.7 412.0 378.0 C 390.2 402.3 406.0 386.0 406.0 386.0 C 406.0 386.0 403.0 390.8 402.0 384.0 C 401.0 377.2 402.7 357.8 400.0 345.0 C 397.3 332.2 397.5 324.8 386.0 307.0 C 374.5 289.2 340.3 250.7 331.0 238.0 C 321.7 225.3 323.7 241.8 330.0 231.0 C 336.3 220.2 355.0 191.0 369.0 173.0 C 383.0 155.0 400.0 135.2 414.0 123.0 C 428.0 110.8 438.7 105.0 453.0 100.0 C 467.3 95.0 492.0 94.3 500.0 93.0 C 508.0 91.7 492.7 92.2 501.0 92.0 Z" fill="url(#yR)"/><path d="M 295.0 190.0 C 295.0 190.0 292.7 181.8 308.0 201.0 C 323.3 220.2 371.5 281.3 387.0 305.0 C 402.5 328.7 398.0 328.7 401.0 343.0 C 404.0 357.3 405.8 375.2 405.0 391.0 C 404.2 406.8 399.5 425.2 396.0 438.0 C 392.5 450.8 391.3 455.8 384.0 468.0 C 376.7 480.2 361.7 500.2 352.0 511.0 C 342.3 521.8 334.5 527.0 326.0 533.0 C 317.5 539.0 313.3 542.7 301.0 547.0 C 288.7 551.3 267.3 556.8 252.0 559.0 C 236.7 561.2 218.8 561.5 209.0 560.0 C 199.2 558.5 196.2 554.0 193.0 550.0 C 189.8 546.0 190.3 554.8 190.0 536.0 C 189.7 517.2 189.3 459.0 191.0 437.0 C 192.7 415.0 196.0 413.7 200.0 404.0 C 204.0 394.3 203.0 393.3 215.0 379.0 C 227.0 364.7 262.2 329.3 272.0 318.0 C 281.8 306.7 272.2 312.8 274.0 311.0 C 275.8 309.2 278.5 312.5 283.0 307.0 C 287.5 301.5 296.8 289.7 301.0 278.0 C 305.2 266.3 309.0 251.5 308.0 237.0 C 307.0 222.5 297.2 198.8 295.0 191.0 C 292.8 183.2 295.0 190.0 295.0 190.0 Z" fill="url(#yB)"/></svg>`;

export function renderPwaIcon(size: number, variant: "desktop" | "maskable" | "apple") {
  const markSize = Math.round(size * (variant === "maskable" ? 0.6 : variant === "apple" ? 0.72 : 0.86));
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          background: variant === "desktop" ? "transparent" : "#101c3d",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        {/* eslint-disable-next-line @next/next/no-img-element -- ImageResponse renders the SVG mark into a PNG. */}
        <img
          width={markSize}
          height={markSize}
          alt=""
          src={`data:image/svg+xml;base64,${Buffer.from(MARK).toString("base64")}`}
        />
      </div>
    ),
    { width: size, height: size, fonts: OG_FONTS },
  );
}
