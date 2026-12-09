import { deflateSync } from "node:zlib";
import { compressedFont, fontGlyphs, fontLength } from "./font";

const pageWidth = 595;
const pageHeight = 842;
const margin = 52;
const fallbackCode = 63;
const fontName = "/YleumDocument-Regular";

type Line = { text: string; size: number };

function codePoint(character: string): number {
  const code = character.codePointAt(0) ?? fallbackCode;
  return fontGlyphs[code] ? code : fallbackCode;
}

function wrap(text: string, size: number): Line[] {
  const result: Line[] = [];
  let line = "";
  let width = 0;
  const unitLimit = (pageWidth - margin * 2) * 1000 / size;
  for (const word of text.normalize("NFC").trim().split(/\s+/)) {
    const gap = line ? fontGlyphs[32][1] : 0;
    const wordWidth = Array.from(word).reduce((total, character) => total + fontGlyphs[codePoint(character)][1], 0);
    if (line && width + gap + wordWidth > unitLimit) {
      result.push({ text: line, size });
      line = "";
      width = 0;
    }
    if (line) {
      line += " ";
      width += gap;
    }
    for (const character of word) {
      const advance = fontGlyphs[codePoint(character)][1];
      if (line && width + advance > unitLimit) {
        result.push({ text: line, size });
        line = "";
        width = 0;
      }
      line += character;
      width += advance;
    }
  }
  result.push({ text: line, size });
  return result;
}

function hex(value: number) {
  return value.toString(16).padStart(4, "0");
}

function stream(data: Buffer | string, options = ""): Buffer {
  const bytes = typeof data === "string" ? Buffer.from(data, "ascii") : data;
  return Buffer.concat([
    Buffer.from(`<< /Length ${bytes.length} ${options} >>\nstream\n`, "ascii"),
    bytes,
    Buffer.from("\nendstream", "ascii"),
  ]);
}

function unicodeMap(codes: ReadonlyMap<number, number>) {
  const characters = [...codes].map(([glyph, code]) => `<${hex(glyph)}> <${hex(code)}>`);
  const groups = [];
  for (let index = 0; index < characters.length; index += 100) {
    const group = characters.slice(index, index + 100);
    groups.push(`${group.length} beginbfchar\n${group.join("\n")}\nendbfchar`);
  }
  return [
    "/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
    "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
    "/CMapName /YleumUnicode def", "/CMapType 2 def",
    "1 begincodespacerange", "<0000> <FFFF>", "endcodespacerange",
    ...groups, "endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end",
  ].join("\n");
}

/** Build a downloadable PDF with embedded Cyrillic glyphs and selectable text. */
export function makeDocumentPdf(title: string, paragraphs: readonly string[], logo?:string|null): Buffer {
  const lines = [
    ...wrap(title, 21),
    { text: "", size: 12 },
    ...paragraphs.flatMap(paragraph => paragraph.split(/\r?\n/).flatMap(line => wrap(line, 11))),
  ];
  const used = new Map<number, number>();
  const pages: string[] = [];
  const pixels=logo?.length===40960 ? Buffer.from(logo,"base64") : null;
  const image=pixels?.length===160*64*3 ? pixels : null;
  let content=image ? `q 120 0 0 48 ${margin} ${pageHeight-margin-48} cm /Logo Do Q\n` : "";
  let y = pageHeight - margin - (image ? 72 : 0);
  for (const line of lines) {
    const height = line.size * 1.5;
    if (y - height < margin) {
      pages.push(content);
      content = "";
      y = pageHeight - margin;
    }
    if (line.text) {
      let glyphs = "";
      for (const character of line.text) {
        const code = codePoint(character);
        const [glyph] = fontGlyphs[code];
        if (!used.has(glyph)) used.set(glyph, code);
        glyphs += hex(glyph);
      }
      content += `BT /F1 ${line.size} Tf 0.12 0.17 0.15 rg ${margin} ${y} Td <${glyphs}> Tj ET\n`;
    }
    y -= height;
  }
  pages.push(content);

  const objects: Buffer[] = [];
  function add(value: Buffer | string) {
    return objects.push(typeof value === "string" ? Buffer.from(value, "ascii") : value);
  }
  const catalog = add("<< /Type /Catalog /Pages 2 0 R >>");
  const pageTree = add("");
  const fontFile = add(stream(Buffer.from(compressedFont, "base64"),
    `/Filter /FlateDecode /Length1 ${fontLength}`));
  const descriptor = add(`<< /Type /FontDescriptor /FontName ${fontName} /Flags 32
    /FontBBox [-1000 -500 3000 1300] /ItalicAngle 0 /Ascent 969 /Descent -241 /CapHeight 727
    /StemV 80 /FontFile2 ${fontFile} 0 R >>`);
  const widths = [...used].sort(([first], [second]) => first - second)
    .map(([glyph, code]) => `${glyph} [${fontGlyphs[code][1]}]`).join(" ");
  const cidFont = add(`<< /Type /Font /Subtype /CIDFontType2 /BaseFont ${fontName}
    /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >>
    /CIDToGIDMap /Identity /FontDescriptor ${descriptor} 0 R /DW 1000 /W [${widths}] >>`);
  const toUnicode = add(stream(unicodeMap(used)));
  const font = add(`<< /Type /Font /Subtype /Type0 /BaseFont ${fontName}
    /Encoding /Identity-H /DescendantFonts [${cidFont} 0 R] /ToUnicode ${toUnicode} 0 R >>`);
  const logoId=image ? add(stream(deflateSync(image),
    "/Type /XObject /Subtype /Image /Width 160 /Height 64 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode")) : null;
  const children = pages.map(page => {
    const contents = add(stream(page));
    return add(`<< /Type /Page /Parent ${pageTree} 0 R /MediaBox [0 0 ${pageWidth} ${pageHeight}]
      /Resources << ${logoId?`/XObject << /Logo ${logoId} 0 R >>`:""} /Font << /F1 ${font} 0 R >> >> /Contents ${contents} 0 R >>`);
  });
  objects[pageTree - 1] = Buffer.from(
    `<< /Type /Pages /Count ${children.length} /Kids [${children.map(id => `${id} 0 R`).join(" ")}] >>`,
    "ascii",
  );
  const body = [Buffer.from("%PDF-1.7\n%\xE2\xE3\xCF\xD3\n", "latin1")];
  const offsets = [];
  let position = body[0].length;
  for (const [index, object] of objects.entries()) {
    offsets.push(`${String(position).padStart(10, "0")} 00000 n \n`);
    const value = Buffer.concat([Buffer.from(`${index + 1} 0 obj\n`, "ascii"), object, Buffer.from("\nendobj\n")]);
    body.push(value);
    position += value.length;
  }
  body.push(Buffer.from(`xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${offsets.join("")}trailer
<< /Size ${objects.length + 1} /Root ${catalog} 0 R >>
startxref\n${position}\n%%EOF\n`, "ascii"));
  return Buffer.concat(body);
}
