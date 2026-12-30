type StudioDocument = Document & {
  oai?: { annotation?: { isActive?(): boolean } };
};

type Bounds = { x: number; y: number; width: number; height: number };
type Target = { id: string; name: string; rect: Bounds };

const START = "yleum:studio:annotation-start";
const TARGETS = "yleum:studio:annotation-targets";
const STOP = "yleum:studio:annotation-stop";
const MAX_TARGETS = 600;
// Effects can reconnect to the same WindowProxy while an old snapshot is in flight.
let sequence = 0;

function readTarget(value: unknown, width: number, height: number): Target | null {
  if (!value || typeof value !== "object") return null;
  const { id, name, rect } = value as Partial<Target>;
  if (typeof id !== "string" || !/^studio-[a-z0-9]{1,24}$/.test(id) ||
      typeof name !== "string" || !rect || typeof rect !== "object") return null;
  const { x, y, width: w, height: h } = rect;
  if (![x, y, w, h].every(Number.isFinite) ||
      x < 0 || y < 0 || x >= width || y >= height || w <= 0 || h <= 0) return null;
  return {
    id,
    name: name.replace(/[\p{Cc}\p{Cf}]/gu, "").trim().slice(0, 80) || "Элемент Studio",
    rect: { x, y, width: Math.min(width - x, w), height: Math.min(height - y, h) },
  };
}

// Codex owns clicks and its comment editor. Give it stable, ordinary DOM targets
// above the cross-origin frame before the pointer arrives. No async click lookup.
export function registerStudioAnnotations(frame: HTMLIFrameElement, origin: string) {
  const api = (document as StudioDocument).oai?.annotation;
  const host = frame.parentElement;
  if (!host || !api) return;

  const layer = document.createElement("div");
  layer.setAttribute("oai-annotation-container", "");
  layer.style.cssText = "position:absolute;inset:0;overflow:hidden;isolation:isolate";
  const nodes = new Map<string, HTMLElement>();
  const bounds = new WeakMap<HTMLElement, string>();
  let active = false;
  let session = 0;

  function clearTargets() {
    layer.replaceChildren();
    nodes.clear();
  }
  function refresh() {
    clearTargets();
    session = ++sequence;
    frame.contentWindow?.postMessage({ type: START, session }, origin);
  }
  function receive(event: MessageEvent) {
    if (!active || event.origin !== origin || event.source !== frame.contentWindow) return;
    if (event.data === "yleum:studio:ready") return refresh();
    const data = event.data;
    if (data?.type !== TARGETS || data.session !== session ||
        !Array.isArray(data.targets) || data.targets.length > MAX_TARGETS) return;
    const width = frame.clientWidth, height = frame.clientHeight;
    if (!width || !height) return;

    const visible = new Set<string>();
    for (const item of data.targets) {
      const target = readTarget(item, width, height);
      if (!target || visible.has(target.id)) continue;
      const { id, name, rect } = target;
      visible.add(id);
      let node = nodes.get(id);
      if (!node) {
        node = document.createElement("div");
        node.id = "yleum-" + id;
        nodes.set(id, node);
        layer.append(node);
      }
      if (node.getAttribute("oai-annotatable") !== name) node.setAttribute("oai-annotatable", name);
      // Rectangles are in the iframe viewport. Later descendants sit above their cards.
      const css = `position:absolute;left:${100 * rect.x / width}%;top:${100 * rect.y / height}%;` +
        `width:${100 * rect.width / width}%;height:${100 * rect.height / height}%;z-index:${visible.size}`;
      if (bounds.get(node) !== css) {
        node.style.cssText = css;
        bounds.set(node, css);
      }
    }
    for (const [id, node] of nodes) {
      if (visible.has(id)) continue;
      node.remove();
      nodes.delete(id);
    }
  }

  function scrollFrame(event: WheelEvent) {
    if (!active || event.ctrlKey || event.defaultPrevented) return;
    const box = frame.getBoundingClientRect();
    if (!box.width || !box.height) return;
    event.preventDefault();
    frame.contentWindow?.postMessage({
      type: "yleum:studio:annotation-scroll",
      x: (event.clientX - box.left) * frame.clientWidth / box.width,
      y: (event.clientY - box.top) * frame.clientHeight / box.height,
      deltaX: event.deltaX, deltaY: event.deltaY, mode: event.deltaMode,
    }, origin);
  }

  function setPicking(enabled: boolean) {
    if (active === enabled) return;
    active = enabled;
    if (active) {
      if (!layer.isConnected) frame.after(layer);
      layer.style.pointerEvents = "";
      refresh();
    } else {
      // Selection may end inside the click that opens the native comment box.
      // Keep its anchor and geometry until the next selection or unmount.
      layer.style.pointerEvents = "none";
      frame.contentWindow?.postMessage(STOP, origin);
    }
  }
  function onModeChange(event: Event) {
    const enabled = (event as CustomEvent<{ active: boolean }>).detail?.active;
    if (typeof enabled === "boolean") setPicking(enabled);
  }

  layer.addEventListener("wheel", scrollFrame, { passive: false });
  window.addEventListener("message", receive);
  document.addEventListener("oaiannotationmodechange", onModeChange);
  setPicking(api.isActive?.() === true);
  return () => {
    setPicking(false);
    layer.remove();
    clearTargets();
    window.removeEventListener("message", receive);
    document.removeEventListener("oaiannotationmodechange", onModeChange);
    layer.removeEventListener("wheel", scrollFrame);
  };
}
