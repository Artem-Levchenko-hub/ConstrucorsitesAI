type Bounds = { x: number; y: number; width: number; height: number };
type Target = { id: string; name: string; rect: Bounds };
type HitTest = {
  clientX: number;
  clientY: number;
  signal?: AbortSignal;
};
type AnnotationSurface = {
  dispose(): void;
  invalidate?(): void;
};
type StudioAnnotationDocument = Document & {
  oai?: {
    annotation?: {
      isActive?(): boolean;
      registerSurface(options: {
        element: HTMLElement;
        hitTest(point: HitTest): Target | null | Promise<Target | null>;
      }): AnnotationSurface;
    };
  };
};

const PICK = "yleum:studio:annotation-pick";
const HIT = "yleum:studio:annotation-hit";
const INVALIDATE = "yleum:studio:annotation-invalidate";
const STOP = "yleum:studio:annotation-stop";

function readTarget(value: unknown, frame: HTMLIFrameElement): Target | null {
  if (!value || typeof value !== "object") return null;
  const { id, name, rect } = value as Partial<Target>;
  if (typeof id !== "string" || !/^[a-z0-9.-]{1,80}$/.test(id) ||
      typeof name !== "string" || !rect || typeof rect !== "object") return null;
  const { x, y, width, height } = rect;
  if (![x, y, width, height].every(Number.isFinite) ||
      x < 0 || y < 0 || width <= 0 || height <= 0) return null;

  const innerWidth = frame.clientWidth, innerHeight = frame.clientHeight;
  const box = frame.getBoundingClientRect();
  const right = Math.min(innerWidth, x + width), bottom = Math.min(innerHeight, y + height);
  if (right <= x || bottom <= y || !box.width || !box.height) return null;
  const scaleX = box.width / innerWidth, scaleY = box.height / innerHeight;
  return {
    id,
    name: name.replace(/[\p{Cc}\p{Cf}]/gu, "").trim().slice(0, 80) || "Элемент Studio",
    rect: {
      x: box.left + x * scaleX,
      y: box.top + y * scaleY,
      width: (right - x) * scaleX,
      height: (bottom - y) * scaleY,
    },
  };
}

export function registerStudioAnnotations(frame: HTMLIFrameElement, origin: string) {
  const api = (document as StudioAnnotationDocument).oai?.annotation;
  const host = frame.parentElement;
  if (!host || typeof api?.registerSurface !== "function") return;

  let sequence = 0;
  let pending: { id: number; finish: (target: Target | null) => void } | undefined;
  function receive(event: MessageEvent) {
    if (event.origin !== origin || event.source !== frame.contentWindow) return;
    if (event.data === INVALIDATE) registration.invalidate?.();
    if (pending && event.data?.type === HIT && event.data.id === pending.id) {
      pending.finish(readTarget(event.data.target, frame));
    }
  }
  function stopWatching() {
    pending?.finish(null);
    frame.contentWindow?.postMessage(STOP, origin);
  }
  function framePoint(clientX: number, clientY: number) {
    const box = frame.getBoundingClientRect();
    if (!box.width || !box.height) return null;
    const x = (clientX - box.left) * frame.clientWidth / box.width;
    const y = (clientY - box.top) * frame.clientHeight / box.height;
    return x >= 0 && x < frame.clientWidth && y >= 0 && y < frame.clientHeight ? { x, y } : null;
  }
  function scrollFrame(event: WheelEvent) {
    if (event.ctrlKey || event.defaultPrevented) return;
    const point = framePoint(event.clientX, event.clientY);
    if (!point) return;
    event.preventDefault();
    frame.contentWindow?.postMessage({
      type: "yleum:studio:annotation-scroll", ...point,
      deltaX: event.deltaX, deltaY: event.deltaY, mode: event.deltaMode,
    }, origin);
  }

  // The picker must hit the registered top-level surface, not the child browsing context.
  let previousPointerEvents: string | undefined;
  function setPicking(active: boolean) {
    if (active && previousPointerEvents === undefined) {
      previousPointerEvents = frame.style.pointerEvents;
      frame.style.pointerEvents = "none";
      host?.addEventListener("wheel", scrollFrame, { passive: false });
    } else if (!active && previousPointerEvents !== undefined) {
      frame.style.pointerEvents = previousPointerEvents;
      previousPointerEvents = undefined;
      host?.removeEventListener("wheel", scrollFrame);
    }
  }
  function onModeChange(event: Event) {
    const active = (event as CustomEvent<{ active: boolean }>).detail?.active;
    if (typeof active !== "boolean") return;
    setPicking(active);
    if (!active) stopWatching();
  }

  let registration: AnnotationSurface;
  try {
    registration = api.registerSurface({
      // Cross-origin iframe elements cannot themselves host native annotation surfaces.
      element: host,
      hitTest({ clientX, clientY, signal }) {
        const target = frame.contentWindow;
        const point = framePoint(clientX, clientY);
        if (!target || signal?.aborted || !point) return null;

        pending?.finish(null);
        return new Promise(resolve => {
          const id = ++sequence;
          const cancel = () => finish(null);
          const timeout = window.setTimeout(cancel, 180);
          function finish(hit: Target | null) {
            window.clearTimeout(timeout);
            signal?.removeEventListener("abort", cancel);
            if (pending?.id === id) pending = undefined;
            resolve(hit);
          }
          pending = { id, finish };
          signal?.addEventListener("abort", cancel, { once: true });
          try {
            target.postMessage({ type: PICK, id, ...point }, origin);
          } catch {
            finish(null);
          }
        });
      },
    });
  } catch {
    // The editor remains usable without desktop browser annotation support.
    return;
  }
  window.addEventListener("message", receive);
  document.addEventListener("oaiannotationmodechange", onModeChange);
  setPicking(api.isActive?.() === true);
  return () => {
    setPicking(false);
    stopWatching();
    window.removeEventListener("message", receive);
    document.removeEventListener("oaiannotationmodechange", onModeChange);
    registration.dispose();
  };
}
