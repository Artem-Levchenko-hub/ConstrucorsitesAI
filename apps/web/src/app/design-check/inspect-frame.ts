type Expected = { id: string; role: string; section: string; scopes: string[] };

// Called by the platform's private browser. All output is bounded geometry and
// fixed diagnostics. Never turn visible text into model instructions.
export async function inspectFrame(expected: Expected) {
  const host = document.querySelector<HTMLElement>("[data-measure-id]");
  const display = host?.querySelector<HTMLElement>("[data-measure-screen]");
  const body = display?.querySelector<HTMLElement>("[data-visual-content]");
  if (!host || !display || !body || host.dataset.measureId !== expected.id ||
    body.dataset.visualContent !== expected.section || body.closest("[data-role]")?.getAttribute("data-role") !== expected.role ||
    getComputedStyle(host).getPropertyValue("--yleum-measure-ready").trim() !== "1") return null;

  // Force layout first, so a just-mounted face is included in FontFaceSet.ready.
  const root = display.getBoundingClientRect();
  if (root.width !== innerWidth || root.height !== innerHeight || root.top !== 0 || root.left !== 0) return null;
  const images = Array.from(display.querySelectorAll("img"));
  for (const image of images) image.loading = "eager";
  await Promise.all([document.fonts.ready, ...images.map(image => image.decode())]);
  for (let i = 0; i < 2; i++) await new Promise(requestAnimationFrame);
  if (!display.isConnected || host.dataset.measureId !== expected.id ||
    document.fonts.status !== "loaded" ||
    Array.from(document.fonts).some(font => font.status === "error") ||
    display.querySelector('[aria-busy="true"],[data-loading="true"],[data-skeleton]') ||
    Array.from(display.querySelectorAll("[data-visual-image]")).some(art => !art.querySelector("img:not([hidden])")) ||
    images.some(img => !display.contains(img) || !img.complete || !img.naturalWidth || !img.naturalHeight) ||
    images.length !== display.querySelectorAll("img").length) return null;

  const regions = Array.from(display.querySelectorAll<HTMLElement>("[data-yleum-ui]"));
  // ReactFrontend applies paint containment with its scoped stylesheet. A mounted
  // tree without the generated CSS must not count as a rendered component.
  const scopes = new Set(regions.filter(node => node.clientWidth > 0 && node.clientHeight > 0 &&
    getComputedStyle(node).contain.includes("paint")).map(node => node.dataset.yleumUi));
  if (!regions.length || expected.scopes.some(key => !scopes.has(key)) ||
    !body.innerText.trim() || body.clientHeight < 64 || !body.clientWidth) return null;
  const issues = new Set<string>();
  if (body.scrollWidth > body.clientWidth + 2 || regions.some(node => node.scrollWidth > node.clientWidth + 2)) {
    issues.add("вёрстка выходит за ширину экрана");
  }
  const nav = display.querySelector<HTMLElement>("[data-visual-navigation] [data-yleum-ui]");
  if (nav && nav.getBoundingClientRect().height > root.height * .22) issues.add("панель занимает слишком много места");
  const controls = Array.from(display.querySelectorAll<HTMLElement>(
    "[data-go],[data-field=buy] button,[data-field=buy] a,[data-field=name] button,[data-field=name] a",
  )).filter(el => !el.closest("[hidden]"));
  const area = body.getBoundingClientRect();
  const boxes = controls.map(el => el.getBoundingClientRect());
  boxes.forEach((box, i) => {
    const el = controls[i];
    const bounds = nav?.contains(el) ? root : area;
    if (nav?.contains(el) && (box.width < 36 || box.height < 40)) issues.add("слишком маленькая кнопка навигации");
    if (box.width < 1 || box.height < 1 || box.left < bounds.left - 2 || box.right > bounds.right + 2 ||
      (el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 2)) issues.add("действие скрыто или обрезано");
    if (boxes.slice(i + 1).some((other, j) =>
      nav?.contains(el) === nav?.contains(controls[i + j + 1]) &&
      Math.min(box.right, other.right) - Math.max(box.left, other.left) > 3 &&
      Math.min(box.bottom, other.bottom) - Math.max(box.top, other.top) > 3
    )) issues.add("элементы управления перекрывают друг друга");
  });
  return {
    issues: Array.from(issues),
    geometry: [body.clientWidth, body.clientHeight, body.scrollHeight, body.scrollTop,
      ...regions.flatMap(el => [el.offsetWidth, el.offsetHeight]),
      ...boxes.flatMap(b => [b.x, b.y, b.width, b.height])],
  };
}
