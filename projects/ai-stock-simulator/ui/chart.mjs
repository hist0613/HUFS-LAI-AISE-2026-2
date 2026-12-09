import { direction, number, percent, won } from "./utils.mjs";
export const CHART_EMPTY_MESSAGE = "표시할 시세 데이터가 없습니다.";
const axisFont = "11px system-ui, sans-serif", tagFont = "600 " + axisFont;
const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
const snap = value => Math.round(value) + 0.5;
const turnText = turn => number.format(turn) + "턴";
const DATE_PATTERN = /^(\d{4})-(\d{2})/;
// 역사 리플레이 월봉은 "YYYY-MM" 날짜를 싣는다. 날짜가 없으면(가상 시장) 턴 번호로 표시한다.
export function parseYearMonth(date) {
  const match = typeof date === "string" ? DATE_PATTERN.exec(date) : null;
  return match ? { year: Number(match[1]), month: Number(match[2]) } : null;
}
// style: "short" → "16.01"(X축), "dot" → "2016.01"(스크럽 표시), "long" → "2016년 1월"(범례·설명)
export function candleLabel(candle, style = "long") {
  const ym = parseYearMonth(candle?.date);
  if (!ym) return turnText(candle?.turn ?? 0);
  const mm = String(ym.month).padStart(2, "0");
  if (style === "short") return String(ym.year % 100).padStart(2, "0") + "." + mm;
  if (style === "dot") return ym.year + "." + mm;
  return ym.year + "년 " + ym.month + "월";
}
const formats = Array.from({ length: 5 }, (_, digits) => new Intl.NumberFormat("ko-KR", { maximumFractionDigits: digits }));
const price = (value, digits = 0) => formats[digits].format(value);
const numeric = (value, fallback) => value != null && value !== "" && Number.isFinite(Number(value)) ? Number(value) : fallback;
export function normalizeCandles(candles) {
  if (!Array.isArray(candles)) return [];
  return candles.flatMap((raw, index) => {
    const close = numeric(raw?.close, NaN);
    if (!Number.isFinite(close)) return [];
    const open = numeric(raw.open, close), turn = numeric(raw.turn, index + 1);
    return [{ turn, date: typeof raw?.date === "string" ? raw.date : null, open, close, high: Math.max(open, close, numeric(raw.high, close)),
      low: Math.min(open, close, numeric(raw.low, close)), volume: Math.max(0, numeric(raw.volume, 0)) }];
  });
}
export const candleTone = candle => direction(candle?.close - candle?.open) || "flat";
export const previousCloseOf = (candles, index = (candles?.length ?? 0) - 1) => candles?.[index - 1]?.close ?? candles?.[index]?.open ?? 0;
export function formatVolumeScale(value) {
  const volume = Number.isFinite(value) ? Math.max(0, value) : 0;
  if (volume >= 1e8) return price(volume / 1e8, 1) + "억";
  return volume >= 1e4 ? price(volume / 1e4, volume >= 1e6 ? 0 : 1) + "만" : price(volume);
}
export function groupEventsByTurn(events, stockId) {
  const groups = new Map();
  for (const event of Array.isArray(events) ? events : []) {
    const turn = numeric(event?.turn, NaN);
    if (!Number.isFinite(turn) || (event.stockId && event.stockId !== stockId)) continue;
    if (!groups.has(turn)) groups.set(turn, []);
    groups.get(turn).push(event);
  }
  for (const list of groups.values()) list.sort((a, b) => Boolean(b.stockId) - Boolean(a.stockId));
  return groups;
}
// 스포일러 없는 역사 뉴스는 호재·악재 색 대신 중립(회색) 점을 쓴다. 정보 파랑은 하락 파랑과 헷갈린다.
export const eventMarkerTone = event => event?.spoilerFree ? "flat" : eventTone(event);
export const eventTone = event => ({ positive: "up", negative: "down", neutral: "flat" })[event?.sentiment] || direction(Number(event?.changePercent)) || "flat";
export function niceStep(raw) {
  if (!(raw > 0 && Number.isFinite(raw))) return 1;
  const unit = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].find(factor => factor * unit >= raw * (1 - 1e-9)) * unit;
}
export function estimateTextWidth(text, font = axisFont) {
  const units = [...String(text)].reduce((sum, ch) => sum + (ch.codePointAt(0) >= 0x1100 ? 1 : 0.62), 0);
  return units * (Number(/(\d+(?:\.\d+)?)px/.exec(font)?.[1]) || 11) * (/\b(?:[6-9]00|bold)\b/.test(font) ? 1.06 : 1);
}
export function computeChartMetrics({ candles, width, height, measure = estimateTextWidth, hasMarkers = false, currentPrice } = {}) {
  if (!Array.isArray(candles) || !candles.length) return { drawable: false, reason: "empty" };
  const left = 4, top = 20, priceBottom = Math.round(height * 0.72);
  const plotBottom = priceBottom - (hasMarkers ? 10 : 0), volumeTop = priceBottom + 16, volumeBottom = height - 24;
  const tooSmall = { drawable: false, reason: "size" };
  if (!(width > 0 && plotBottom - top >= 24 && volumeBottom - volumeTop >= 8)) return tooSmall;
  const highest = Math.max(...candles.map(c => c.high)), lowest = Math.min(...candles.map(c => c.low));
  const highIndex = candles.findIndex(c => c.high === highest), lowIndex = candles.findIndex(c => c.low === lowest);
  const maxVolume = Math.max(...candles.map(c => c.volume));
  const pad = (highest - lowest) * 0.12 || Math.max(Math.abs(highest) * 0.01, 1);
  const max = highest + pad, min = lowest >= 0 ? Math.max(0, lowest - pad) : lowest - pad;
  const step = niceStep((max - min) / clamp(Math.floor((plotBottom - top) / 34), 2, 6));
  const decimals = [0, 1, 2, 3].find(d => Math.abs(step * 10 ** d - Math.round(step * 10 ** d)) < 1e-6) ?? 4;
  const levels = [], texts = [price(max, decimals), price(min, decimals), price(highest, 2), price(lowest, 2)];
  for (let k = Math.ceil(min / step - 1e-9); k * step <= max + 1e-9 && levels.length < 64; k++) levels.push(k * step);
  if (Number.isFinite(currentPrice)) texts.push(price(currentPrice, 2));
  const widest = Math.max(...texts.map(t => measure(t, tagFont)), measure("거래량", axisFont), measure(formatVolumeScale(maxVolume), axisFont));
  const axisWidth = Math.max(64, Math.ceil(widest + 18)), right = width - axisWidth;
  if (right - left < 24) return tooSmall;
  const slot = (right - left) / candles.length, body = slot >= 5 ? clamp(slot * 0.6, 3, 26) : Math.max(1, slot * 0.7);
  const x = i => left + slot * (i + 0.5), y = val => plotBottom - (plotBottom - top) * (val - min) / (max - min);
  const v = val => volumeBottom - (volumeBottom - volumeTop) * clamp(val, 0, maxVolume) / (maxVolume || 1);
  const priceAt = py => min + (plotBottom - py) / (plotBottom - top) * (max - min);
  const indexAt = px => px >= left && px <= right ? clamp(Math.floor((px - left) / slot), 0, candles.length - 1) : -1;
  const dated = candles.every(c => parseYearMonth(c.date));
  const labels = candles.map((candle, index) => {
    const text = candleLabel(candle, "short"), size = measure(text, axisFont), ym = parseYearMonth(candle.date);
    // 월봉은 달력 월 기준(1월·7월 등)으로 눈금을 고른다.
    const tickKey = dated ? ym.year * 12 + ym.month - 1 : candle.turn;
    return { index, turn: candle.turn, tickKey, text, width: size, x: clamp(x(index), size / 2 + 1, width - size / 2 - 1) };
  });
  const xLabels = [], need = (Math.max(...labels.map(label => label.width)) + 12) / slot;
  const strides = dated ? [1, 2, 3, 6, 12, 24, 36, 60, 120] : [1, 2, 3, 5, 10, 15, 20, 25, 50];
  const stride = strides.find(value => value >= need) ?? Math.ceil(niceStep(need));
  for (const label of labels.reverse()) {
    const next = xLabels.at(-1);
    if (!next || ((stride === 1 || label.tickKey % stride === 0) && next.x - label.x >= (next.width + label.width) / 2 + 12)) xLabels.push(label);
  }
  return { drawable: true, width, height, left, right, top, plotBottom, priceBottom, volumeTop, volumeBottom, axisWidth, hasMarkers,
    min, max, lowest, highest, highIndex, lowIndex, step, decimals, levels, maxVolume, slot, body, xLabels: xLabels.reverse(), x, y, v, priceAt, indexAt };
}
export function summarizeChart({ name, candles, previousClose, eventCount = 0 } = {}) {
  const title = name ? name + " " : "";
  if (!candles?.length) return title + "차트: " + CHART_EMPTY_MESSAGE;
  const first = candles[0], last = candles.at(-1), dated = Boolean(parseYearMonth(last.date));
  const prefix = first.turn === last.turn ? "" : dated ? candleLabel(first) + "~" : number.format(first.turn) + "~";
  const change = previousClose > 0 ? " (" + (dated ? "전월" : "이전 턴") + " 대비 " + percent.format(last.close / previousClose - 1) + ")" : "";
  const events = eventCount > 0 ? " 관련 이벤트 " + number.format(eventCount) + "건." : "";
  const span = dated ? candleLabel(last) + " " + number.format(candles.length) + "개월" : turnText(last.turn) + " " + number.format(candles.length) + "개 턴";
  return title + (dated ? "월봉 " : "") + "캔들 차트, " + prefix + span + ". 최근 종가 " + won(last.close) + change
    + ", 기간 최고 " + won(Math.max(...candles.map(c => c.high))) + ", 최저 " + won(Math.min(...candles.map(c => c.low))) + "." + events;
}
export function createChartController({ canvas, legendEl, rangeButtons = [], rangeSize = 0 } = {}) {
  if (!canvas) throw new TypeError("createChartController: canvas가 필요합니다.");
  const doc = canvas.ownerDocument ?? globalThis.document, buttons = Array.from(rangeButtons ?? []).filter(Boolean), cleanups = [];
  const range = size => Math.max(0, Math.floor(numeric(size, 0)));
  let stock, ctx, metrics, scrub, pressedPointer, frame, destroyed = false;
  let candles = [], visible = [], start = 0, groups = new Map();
  function el(tag, className, ...children) {
    const node = Object.assign(doc.createElement(tag), { className });
    node.append(...children);
    return node;
  }
  function legend() {
    if (!legendEl) return;
    if (!candles.length || !doc) { legendEl.textContent = candles.length ? "" : CHART_EMPTY_MESSAGE; return; }
    const index = scrub?.index ?? candles.length - 1, c = candles[index], base = previousCloseOf(candles, index);
    const parts = [el("strong", "", candleLabel(c))];
    for (const [label, value] of [["시", c.open], ["고", c.high], ["저", c.low], ["종", c.close], ["거래량", c.volume]]) {
      parts.push(el("span", "", label + " ", el("b", label === "거래량" ? "" : direction(value - base), number.format(value))));
    }
    const events = groups.get(c.turn);
    if (events?.length) {
      const primary = events[0], tone = eventMarkerTone(primary), dot = el("b", tone === "up" || tone === "down" ? tone : "", "●");
      dot.setAttribute?.("aria-hidden", "true");
      if (tone === "flat" && dot.style) dot.style.color = "var(--muted)";
      const kind = !primary.stockId || primary.category === "macro" ? "시장" : primary.category === "dividend" ? "배당" : "뉴스";
      const snippet = el("span", "", dot, " " + kind + " · " + (primary.headline ?? "") + (events.length > 1 ? " 외 " + (events.length - 1) + "건" : ""));
      snippet.title = events.map(event => event.headline).filter(Boolean).join("\n");
      if (snippet.style) Object.assign(snippet.style, { maxWidth: "100%", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" });
      parts.push(snippet);
    }
    legendEl.replaceChildren(...parts);
  }
  function draw() {
    if (frame) globalThis.cancelAnimationFrame?.(frame);
    frame = 0;
    if (destroyed) return;
    const { width, height } = canvas.getBoundingClientRect?.() ?? {};
    if (!(width > 0 && height > 0)) { metrics = null; return; }
    ctx ??= canvas.getContext?.("2d");
    if (!ctx) return;
    const ratio = globalThis.devicePixelRatio > 0 ? globalThis.devicePixelRatio : 1;
    for (const [key, size] of [["width", width], ["height", height]]) if (canvas[key] !== Math.round(size * ratio)) canvas[key] = Math.round(size * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.setLineDash([]);
    Object.assign(ctx, { globalAlpha: 1, lineWidth: 1, textBaseline: "middle" });
    const style = globalThis.getComputedStyle?.(canvas);
    const color = (name, fallback) => style?.getPropertyValue?.("--" + name)?.trim() || fallback;
    const up = color("up-solid", "#e0242e"), down = color("down-solid", "#2a6be0"), muted = color("muted", "#5f6b78");
    const ink = color("ink", "#191f28"), panel = color("panel", "#fff"), tones = { up, down, flat: ink };
    const measure = (value, font) => {
      ctx.font = font;
      return ctx.measureText(value)?.width ?? estimateTextWidth(value, font);
    };
    function text(value, x, y, fill, align = "left", font = axisFont) {
      Object.assign(ctx, { fillStyle: fill, textAlign: align, font });
      ctx.fillText(value, x, y);
    }
    function line(x1, y1, x2, y2, stroke) {
      ctx.strokeStyle = stroke;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
    }
    function pill(x, y, w, value, bg, fg, centered = false) {
      ctx.fillStyle = bg;
      ctx.beginPath();
      (ctx.roundRect ?? ctx.rect).call(ctx, x, y - 10, w, 20, 4);
      ctx.fill();
      text(value, x + (centered ? w / 2 : 5), y, fg, centered ? "center" : "left", tagFont);
    }
    const last = candles.at(-1), hasMarkers = visible.some(c => groups.has(c.turn));
    const m = computeChartMetrics({ candles: visible, width, height, measure, hasMarkers, currentPrice: last?.close });
    metrics = m.drawable ? m : null;
    if (m.reason === "empty") text(CHART_EMPTY_MESSAGE, width / 2, height / 2, muted, "center", "13px system-ui, sans-serif");
    if (!metrics) return;
    const { left, right, top, plotBottom, volumeTop, volumeBottom, body, x, y } = m;
    const currentY = snap(y(last.close)), local = scrub ? scrub.index - start : -1;
    const hoverY = scrub?.y == null ? null : clamp(scrub.y, top, plotBottom);
    if (scrub) {
      ctx.fillStyle = color("surface", "#f2f4f6");
      ctx.fillRect(x(local) - m.slot / 2, top - 12, m.slot, volumeBottom - top + 12);
    }
    const grid = color("line", "#e5e8eb");
    for (const level of m.levels) {
      const py = snap(y(level));
      line(left, py, right, py, grid);
      if (Math.abs(py - currentY) >= 17 && (hoverY === null || Math.abs(py - hoverY) >= 17)) text(price(level, m.decimals), right + 8, py, muted);
    }
    line(left, snap(volumeTop - 8), right, snap(volumeTop - 8), grid);
    const scale = m.maxVolume > 0 ? formatVolumeScale(m.maxVolume) : "";
    if (volumeBottom - volumeTop >= 24) {
      if (scale) text(scale, right + 8, volumeTop + 5, muted);
      text("거래량", right + 8, volumeBottom - 5, muted);
    } else text(("거래량 " + scale).trim(), right + 8, (volumeTop + volumeBottom) / 2, muted);
    visible.forEach((c, i) => {
      const tone = candleTone(c), cx = x(i), front = tones[tone], py = y(Math.max(c.open, c.close));
      const h = y(Math.min(c.open, c.close)) - py, vy = m.v(c.volume);
      line(snap(cx), y(c.high), snap(cx), y(c.low), front);
      ctx.fillStyle = front;
      ctx.fillRect(cx - body / 2, h >= 1 ? py : py - 0.5, body, Math.max(1, h));
      if (volumeBottom > vy) {
        Object.assign(ctx, { globalAlpha: 0.45, fillStyle: tone === "flat" ? muted : front });
        ctx.fillRect(cx - body / 2, vy, body, volumeBottom - vy);
        ctx.globalAlpha = 1;
      }
    });
    visible.forEach((c, i) => {
      const event = groups.get(c.turn)?.[0];
      if (!event) return;
      Object.assign(ctx, { globalAlpha: 0.9, fillStyle: ({ ...tones, flat: muted })[eventMarkerTone(event)] });
      ctx.beginPath();
      ctx.arc(x(i), m.priceBottom - 5, clamp(m.slot * 0.3, 1.5, 3), 0, Math.PI * 2);
      ctx.fill();
      ctx.globalAlpha = 1;
    });
    for (const [index, label, value, fill, dy] of [[m.highIndex, "최고", m.highest, up, -10], [m.lowIndex, "최저", m.lowest, down, 10]]) {
      const desired = y(value) + dy, py = clamp(desired, top + 8, plotBottom - 8), end = x(index) > (left + right) / 2;
      const shift = Math.abs(py - desired) > 0.5 ? body / 2 + 4 : 0;
      text(label + " " + price(value, 2), x(index) + (end ? -shift : shift), py, fill, end ? "right" : "left", tagFont);
    }
    const change = direction(last.close - previousCloseOf(candles)), tagColor = tones[change || "flat"];
    ctx.setLineDash([3, 3]);
    line(left, currentY, right, currentY, tagColor);
    ctx.setLineDash([]);
    pill(right + 2, currentY, m.axisWidth - 2, price(last.close, 2), tagColor, change ? "#fff" : panel);
    let tag;
    if (scrub) {
      ctx.setLineDash([2, 3]);
      line(snap(x(local)), top - 12, snap(x(local)), volumeBottom, muted);
      if (hoverY !== null) line(left, snap(hoverY), right, snap(hoverY), muted);
      ctx.setLineDash([]);
      if (hoverY !== null) pill(right + 2, hoverY, m.axisWidth - 2, price(m.priceAt(hoverY), m.decimals), ink, panel);
      const label = candleLabel(visible[local], "dot"), w = measure(label, tagFont) + 12;
      tag = { label, w, x: clamp(x(local) - w / 2, 0, width - w) };
    }
    for (const label of m.xLabels) {
      if (!tag || label.x + label.width / 2 <= tag.x - 4 || label.x - label.width / 2 >= tag.x + tag.w + 4) text(label.text, label.x, height - 9, muted, "center");
    }
    if (tag) pill(tag.x, height - 10, tag.w, tag.label, ink, panel, true);
  }
  const schedule = () => { if (!destroyed && !frame) frame = globalThis.requestAnimationFrame ? requestAnimationFrame(draw) : draw(); };
  function render() {
    start = Math.max(0, candles.length - (rangeSize || candles.length));
    visible = candles.slice(start);
    if (scrub && (scrub.index < start || scrub.index >= candles.length)) scrub = null;
    const eventCount = [...new Set(visible.map(c => c.turn))].reduce((sum, turn) => sum + (groups.get(turn)?.length ?? 0), 0);
    canvas.setAttribute?.("aria-label", summarizeChart({ name: stock?.name, candles: visible, previousClose: previousCloseOf(candles), eventCount }));
    for (const button of buttons) button.setAttribute?.("aria-pressed", String(range(button.dataset?.size) === rangeSize));
    legend();
    draw();
  }
  function setScrub(next) {
    const changed = scrub?.index !== next?.index;
    scrub = next;
    if (changed) legend();
    schedule();
  }
  function move(event) {
    const rect = canvas.getBoundingClientRect(), py = event.clientY - rect.top, index = metrics?.indexAt(event.clientX - rect.left) ?? -1;
    setScrub(index < 0 || !(py >= 0 && py <= metrics.height) ? null : { index: start + index, y: py >= metrics.top && py <= metrics.plotBottom ? py : null });
  }
  function listen(target, type, handler) {
    const args = target?.addEventListener ? [type, handler] : [handler];
    const [add, remove] = args.length === 2 ? ["addEventListener", "removeEventListener"] : ["addListener", "removeListener"];
    if (!target?.[add]) return;
    target[add](...args);
    cleanups.push(() => target[remove](...args));
  }
  listen(canvas, "pointermove", move);
  listen(canvas, "pointerdown", event => { pressedPointer = event.pointerType !== "mouse" ? event.pointerId : null; move(event); });
  listen(canvas, "pointerup", event => {
    if (event.pointerType !== "mouse" && event.pointerId === pressedPointer && scrub) setScrub({ ...scrub, y: null, sticky: true });
    pressedPointer = null;
  });
  listen(canvas, "pointerleave", () => { if (!scrub?.sticky) setScrub(null); });
  listen(canvas, "pointercancel", () => { pressedPointer = null; setScrub(null); });
  listen(doc, "pointerdown", event => { if (scrub?.sticky && event.target !== canvas) setScrub(null); });
  function setRange(size) {
    if (destroyed) return;
    scrub = null;
    rangeSize = range(size);
    render();
  }
  function update({ stock: next = null, events = [], rangeSize: size = rangeSize } = {}) {
    if (destroyed) return;
    if (!next || (stock?.id ?? stock?.name) !== (next.id ?? next.name) || range(size) !== rangeSize) scrub = null;
    rangeSize = range(size);
    stock = next;
    candles = normalizeCandles(stock?.candles);
    groups = groupEventsByTurn(events, stock?.id);
    render();
  }
  for (const button of buttons) listen(button, "click", () => setRange(button.dataset?.size));
  const observer = globalThis.ResizeObserver && new ResizeObserver(schedule);
  observer?.observe(canvas);
  listen(globalThis.matchMedia?.("(prefers-color-scheme: dark)"), "change", schedule);
  function destroy() {
    destroyed = true;
    if (frame) globalThis.cancelAnimationFrame?.(frame);
    observer?.disconnect();
    cleanups.splice(0).forEach(cleanup => cleanup());
  }
  setRange(rangeSize);
  return { update, setRange, redraw: draw, destroy };
}
