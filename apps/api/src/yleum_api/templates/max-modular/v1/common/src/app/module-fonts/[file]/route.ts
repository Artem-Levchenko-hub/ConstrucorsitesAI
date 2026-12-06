import assets from "@/lib/modular/appearance-font-assets.json";

const fonts: Readonly<Record<string, string>> = assets.fonts;
const { stylesheet, licenses }: { stylesheet: string; licenses?: string } = assets;

const revalidate = "public, max-age=0, must-revalidate";
const immutable = "public, max-age=31536000, immutable";

type Context = { params: Promise<{ file: string }> };

function fontResponse(body: BodyInit, contentType: string, cacheControl: string) {
  return new Response(body, {
    headers: {
      "Content-Type": contentType,
      "Cache-Control": cacheControl,
      "X-Content-Type-Options": "nosniff",
    },
  });
}

export async function GET(_request: Request, { params }: Context) {
  const { file } = await params;
  if (file === "appearance.css") {
    return fontResponse(stylesheet, "text/css; charset=utf-8", revalidate);
  }
  if (file === "licenses.txt" && licenses) {
    return fontResponse(licenses, "text/plain; charset=utf-8", revalidate);
  }
  if (file.endsWith(".woff2") && Object.hasOwn(fonts, file)) {
    const body = Uint8Array.from(Buffer.from(fonts[file], "base64"));
    return fontResponse(body, "font/woff2", immutable);
  }
  return new Response(null, { status: 404 });
}
