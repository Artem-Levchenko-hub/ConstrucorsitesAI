import { afterEach, expect, it, vi } from "vitest";

import { registerStudioAnnotations } from "../studio-annotations";

const origin = "https://studio.dev.yleum.ru";
const target = {
  id: "publication.main.0.1",
  name: "Ссылка опубликованного приложения",
  rect: { x: 10, y: 20, width: 70, height: 15 },
};
type TestSurface = {
  element: HTMLElement;
  hitTest(point: { clientX: number; clientY: number; signal?: AbortSignal }): unknown;
};

function setup(active = false) {
  const host = document.body.appendChild(document.createElement("div"));
  const frame = host.appendChild(document.createElement("iframe"));
  Object.defineProperties(frame, { clientWidth: { value: 100 }, clientHeight: { value: 80 } });
  vi.spyOn(frame, "getBoundingClientRect").mockReturnValue(new DOMRect(50, 100, 200, 160));
  const child = frame.contentWindow!;
  const post = vi.spyOn(child, "postMessage").mockImplementation(() => {});
  const dispose = vi.fn();
  const invalidate = vi.fn();
  const registration = { dispose, invalidate };
  const registerSurface = vi.fn<(surface: TestSurface) => typeof registration>(() => registration);
  Object.defineProperty(document, "oai", { configurable: true, value: { annotation: { registerSurface, isActive: () => active } } });
  const stop = registerStudioAnnotations(frame, origin)!;
  const [surface] = registerSurface.mock.lastCall!;
  const reply = (source = child, from = origin, id = 1) => window.dispatchEvent(new MessageEvent("message", {
    source, origin: from, data: { type: "yleum:studio:annotation-hit", id, target },
  }));
  return { host, frame, child, post, surface, reply, stop, dispose, invalidate };
}

afterEach(() => {
  Reflect.deleteProperty(document, "oai");
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

it("routes only annotation-mode pointing to the host while preserving scrolling and normal clicks", () => {
  const { host, frame, post, stop } = setup();
  const mode = (active: boolean) =>
    document.dispatchEvent(new CustomEvent("oaiannotationmodechange", { detail: { active } }));
  const wheel = (ctrlKey = false) => host.dispatchEvent(new WheelEvent("wheel", {
    clientX: 90, clientY: 150, deltaY: 42, ctrlKey, cancelable: true,
  }));
  frame.style.pointerEvents = "auto";
  try {
    expect(wheel()).toBe(true);
    mode(true);
    mode(true);
    expect(frame.style.pointerEvents).toBe("none");
    expect(wheel(true)).toBe(true);
    expect(post).not.toHaveBeenCalled();
    expect(wheel()).toBe(false);
    expect(post).toHaveBeenCalledWith({
      type: "yleum:studio:annotation-scroll", x: 20, y: 25, deltaX: 0, deltaY: 42, mode: 0,
    }, origin);
    mode(false);
    expect(frame.style.pointerEvents).toBe("auto");
    expect(wheel()).toBe(true);
    expect(post).toHaveBeenCalledTimes(2);
  } finally {
    stop();
  }
});

it("handles a frame mounted in annotation mode and restores it on teardown", () => {
  const { frame, stop } = setup(true);
  expect(frame.style.pointerEvents).toBe("none");
  stop();
  expect(frame.style.pointerEvents).toBe("");
});

it("selects the Studio link at page coordinates only from the matching iframe reply", async () => {
  const { host, child, surface, post, reply, stop } = setup();
  try {
    expect(surface.element).toBe(host);
    const result = Promise.resolve(surface.hitTest({ clientX: 90, clientY: 150 }));
    expect(post).toHaveBeenCalledWith({ type: "yleum:studio:annotation-pick", id: 1, x: 20, y: 25 }, origin);
    const settled = vi.fn();
    void result.then(settled);
    reply(window);
    reply(child, "https://example.org");
    reply(child, origin, 2);
    await Promise.resolve();
    expect(settled).not.toHaveBeenCalled();
    reply();
    await expect(result).resolves.toEqual({ ...target, rect: { x: 70, y: 140, width: 140, height: 30 } });
  } finally {
    stop();
  }
});

it("cancels superseded requests and disposes the pending selection with its frame", async () => {
  const { surface, stop, dispose } = setup();
  const controller = new AbortController();
  const point = { clientX: 110, clientY: 170 };
  const first = surface.hitTest(point);
  const second = surface.hitTest({ ...point, signal: controller.signal });
  controller.abort();
  const last = surface.hitTest(point);
  stop();

  await expect(first).resolves.toBeNull();
  await expect(second).resolves.toBeNull();
  await expect(last).resolves.toBeNull();
  expect(dispose).toHaveBeenCalledOnce();
});

it("invalidates after a Studio layout update and stops updates on annotation exit", () => {
  const { child, post, invalidate, stop } = setup();
  const notify = (source: Window, from: string) => window.dispatchEvent(new MessageEvent("message", {
    source, origin: from, data: "yleum:studio:annotation-invalidate",
  }));
  try {
    notify(window, origin);
    notify(child, "https://example.org");
    expect(invalidate).not.toHaveBeenCalled();
    notify(child, origin);
    expect(invalidate).toHaveBeenCalledOnce();
    document.dispatchEvent(new CustomEvent("oaiannotationmodechange", { detail: { active: false } }));
    expect(post).toHaveBeenCalledWith("yleum:studio:annotation-stop", origin);
  } finally {
    stop();
  }
});
