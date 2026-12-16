import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { inspectFrame } from "./inspect-frame";

const expected = { id: "current", role: "customer", section: "catalog", scopes: ["item"] };
const geometry = (node: Element, left = 0, width = 320, height = 720) => {
  Object.defineProperties(node, {
    clientWidth: { value: width },
    clientHeight: { value: height },
    getBoundingClientRect: { value: () => new DOMRect(left, 0, width, height) },
  });
};

let body: HTMLElement;
let region: HTMLElement;
let fonts: { status: string }[];
beforeEach(() => {
  vi.stubGlobal("innerWidth", 320);
  vi.stubGlobal("innerHeight", 720);
  vi.stubGlobal("requestAnimationFrame", (fn: FrameRequestCallback) => fn(1));
  fonts = [];
  Object.defineProperty(document, "fonts", {
    configurable: true, value: Object.assign(fonts, { ready: Promise.resolve(), status: "loaded" }),
  });
  document.body.innerHTML = '<main data-measure-id="current" style="--yleum-measure-ready:1">' +
    '<div data-measure-screen><div data-role="customer"><div data-visual-content="catalog">' +
    '<div data-yleum-ui="item" style="contain:paint">Товары</div></div></div></div></main>';
  geometry(document.querySelector("[data-measure-screen]")!);
  body = document.querySelector("[data-visual-content]")!;
  region = document.querySelector("[data-yleum-ui]")!;
  body.innerText = "Товары";
  geometry(body);
  geometry(region);
});

afterEach(() => {
  vi.unstubAllGlobals();
  Reflect.deleteProperty(document, "fonts");
  document.body.replaceChildren();
});

it("requires the exact variant, role, section, mounted CSS and visible content", async () => {
  expect(await inspectFrame(expected)).toMatchObject({ issues: [] });
  for (const mismatch of [{ id: "old" }, { role: "staff" }, { section: "home" }, { scopes: ["old"] }]) {
    expect(await inspectFrame({ ...expected, ...mismatch })).toBeNull();
  }
  region.style.contain = "none";
  expect(await inspectFrame(expected)).toBeNull();
  region.style.contain = "paint";
  body.innerText = "  ";
  expect(await inspectFrame(expected)).toBeNull();
});

it("rejects skeletons, broken artwork and fallback fonts", async () => {
  region.setAttribute("data-skeleton", "");
  expect(await inspectFrame(expected)).toBeNull();
  region.removeAttribute("data-skeleton");
  region.innerHTML = "<span data-visual-image='photo'></span>";
  expect(await inspectFrame(expected)).toBeNull();
  region.replaceChildren();
  fonts.push({ status: "error" });
  expect(await inspectFrame(expected)).toBeNull();
});

it("waits for decoding and detects an image replaced during the wait", async () => {
  const image = document.createElement("img");
  region.append(image);
  Object.defineProperties(image, {
    complete: { value: true }, naturalWidth: { value: 40 }, naturalHeight: { value: 80 },
    decode: { value: vi.fn(async () => { image.replaceWith(document.createElement("img")); }) },
  });
  expect(await inspectFrame(expected)).toBeNull();
  expect(image.decode).toHaveBeenCalledOnce();
});

it("reports clipped and overlapping actions to the designer", async () => {
  region.innerHTML = "<button data-go>Открыть</button><button data-go>Дальше</button>";
  geometry(region.children[0], 140, 160, 48);
  geometry(region.children[1], 270, 100, 48);
  expect((await inspectFrame(expected))?.issues).toEqual(expect.arrayContaining([
    "действие скрыто или обрезано", "элементы управления перекрывают друг друга",
  ]));
});
