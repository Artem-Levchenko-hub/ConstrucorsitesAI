import { afterEach, expect, it, vi } from "vitest";

import { registerStudioAnnotations } from "../studio-annotations";

const origin = "https://yleum.ru";
const target = {
  id: "studio-1",
  name: "Ссылка опубликованного приложения",
  rect: { x: 10, y: 20, width: 70, height: 16 },
};

function mode(active: boolean) {
  document.dispatchEvent(new CustomEvent("oaiannotationmodechange", { detail: { active } }));
}
function setup(active = false) {
  const host = document.body.appendChild(document.createElement("div"));
  const frame = host.appendChild(document.createElement("iframe"));
  Object.defineProperties(frame, { clientWidth: { value: 100 }, clientHeight: { value: 80 } });
  vi.spyOn(frame, "getBoundingClientRect").mockReturnValue(new DOMRect(50, 100, 200, 160));
  const child = frame.contentWindow!;
  const post = vi.spyOn(child, "postMessage").mockImplementation(() => {});
  Object.defineProperty(document, "oai", { configurable: true, value: { annotation: { isActive: () => active } } });
  const stop = registerStudioAnnotations(frame, origin)!;
  const latest = () => [...post.mock.calls].reverse().find(([value]) => value?.type === "yleum:studio:annotation-start")?.[0].session;
  const reply = (targets: unknown[] = [target], session = latest(), source = child, from = origin) =>
    window.dispatchEvent(new MessageEvent("message", {
      source, origin: from, data: { type: "yleum:studio:annotation-targets", session, targets },
    }));
  const pick = () => host.querySelector<HTMLElement>("[oai-annotation-container] [oai-annotatable]");
  return { host, frame, child, post, reply, pick, stop, latest };
}

afterEach(() => {
  Reflect.deleteProperty(document, "oai");
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

it("gives the native editor a real, stable DOM element and leaves its click untouched", () => {
  const { pick, post, reply, stop } = setup();
  try {
    reply();
    expect(pick()).toBeNull();
    mode(true);
    mode(true);
    expect(post).toHaveBeenCalledTimes(1);
    expect(post).toHaveBeenCalledWith({ type: "yleum:studio:annotation-start", session: expect.any(Number) }, origin);
    reply();
    const element = pick()!;
    expect(element.getAttribute("oai-annotatable")).toBe(target.name);
    expect(element.style.left).toBe("10%");
    expect(element.style.top).toBe("25%");
    expect(element.style.width).toBe("70%");
    expect(element.style.height).toBe("20%");
    const click = vi.fn();
    document.addEventListener("click", click, { once: true });
    expect(element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }))).toBe(true);
    expect(click).toHaveBeenCalledOnce();
    reply([{ ...target, rect: { ...target.rect, x: 50 } }]);
    expect(pick()).toBe(element);
    expect(element.style.width).toBe("50%");
    reply([]);
    expect(element.isConnected).toBe(false);
  } finally {
    stop();
  }
});

it("keeps the selected anchor attached when the picker exits during a click", async () => {
  const { pick, reply, stop } = setup(true);
  reply();
  const anchor = pick()!;
  const layer = anchor.parentElement!;
  try {
    const editor = document.body.appendChild(document.createElement("textarea"));
    anchor.addEventListener("click", () => {
      mode(false);
      if (anchor.isConnected) editor.focus();
    });
    anchor.click();
    await Promise.resolve();
    reply([]); // A late snapshot must not detach the comment target.
    expect(document.activeElement).toBe(editor);
    expect(anchor.isConnected).toBe(true);
    expect(anchor.style.width).toBe("70%");
    expect(layer.style.pointerEvents).toBe("none");
    mode(true);
    expect(anchor.isConnected).toBe(false);
    expect(layer.style.pointerEvents).toBe("");
    reply();
    expect(pick()).not.toBeNull();
  } finally {
    stop();
  }
  expect(layer.isConnected).toBe(false);
});

it("ignores other windows, malformed targets and snapshots from a previous selection session", () => {
  const { child, pick, reply, stop, latest } = setup(true);
  try {
    const old = latest();
    reply([target], old, window);
    reply([target], old, child, "https://example.org");
    reply([null, { ...target, id: "bad id" }, { ...target, rect: { ...target.rect, y: NaN } }]);
    reply(Array(601).fill(target));
    expect(pick()).toBeNull();
    reply();
    expect(pick()).not.toBeNull();
    mode(false);
    mode(true);
    reply([target], old);
    expect(pick()).toBeNull();
    reply();
    expect(pick()).not.toBeNull();
  } finally {
    stop();
  }
});

it("forwards scrolling only during selection without swallowing zoom", () => {
  const { post, pick, reply, stop } = setup(true);
  try {
    reply();
    const wheel = (ctrlKey = false) => pick()!.dispatchEvent(new WheelEvent("wheel", {
      bubbles: true, clientX: 90, clientY: 150, deltaY: 42, ctrlKey, cancelable: true,
    }));
    expect(wheel(true)).toBe(true);
    expect(wheel()).toBe(false);
    expect(post).toHaveBeenCalledWith({
      type: "yleum:studio:annotation-scroll", x: 20, y: 25, deltaX: 0, deltaY: 42, mode: 0,
    }, origin);
    mode(false);
    expect(wheel()).toBe(true);
    expect(post).toHaveBeenLastCalledWith("yleum:studio:annotation-stop", origin);
  } finally {
    stop();
  }
});

it("reconnects when Studio becomes ready and cannot intercept the page after teardown", () => {
  const { host, frame, child, pick, reply, post, stop, latest } = setup(true);
  const layer = host.querySelector("[oai-annotation-container]");
  expect(layer).not.toBeNull();
  reply([]);
  expect(layer?.isConnected).toBe(true);
  const old = latest();
  window.dispatchEvent(new MessageEvent("message", { source: child, origin, data: "yleum:studio:ready" }));
  expect(post).toHaveBeenLastCalledWith({ type: "yleum:studio:annotation-start", session: expect.any(Number) }, origin);
  expect(latest()).not.toBe(old);
  expect(layer?.isConnected).toBe(true);
  reply();
  expect(pick()).not.toBeNull();
  stop();
  mode(true);
  reply();
  expect(host.children).toHaveLength(1);
  expect(frame.style.pointerEvents).toBe("");
});

it("rejects a late snapshot after reconnecting to the same iframe", () => {
  const { frame, latest, pick, reply, stop } = setup(true);
  const old = latest();
  stop();
  const dispose = registerStudioAnnotations(frame, origin)!;
  try {
    reply([target], old);
    expect(pick()).toBeNull();
    reply();
    expect(pick()).not.toBeNull();
  } finally {
    dispose();
  }
});

it("does nothing outside the built-in browser", () => {
  const frame = document.body.appendChild(document.createElement("iframe"));
  expect(registerStudioAnnotations(frame, origin)).toBeUndefined();
});
