// "내 계좌"의 작은 총자산 추이 차트. equityHistory를 원금 기준선과 함께 선 그래프로 그린다.
// computeEquityChartMetrics는 DOM 없이 테스트할 수 있는 순수 함수다.
import { number, percent, won } from "./utils.mjs";

const axisFont = "10.5px system-ui, sans-serif";
const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
const snap = value => Math.round(value) + 0.5;
const finite = value => typeof value === "number" && Number.isFinite(value);

// 날짜("YYYY-MM")가 있으면 "2021.06", 없으면 "8턴"
export function equityPointLabel(point) {
  const match = typeof point?.date === "string" ? /^(\d{4})-(\d{2})/.exec(point.date) : null;
  return match ? `${match[1]}.${match[2]}` : `${number.format(point?.turn ?? 0)}턴`;
}

// 축 눈금용 짧은 금액: 1.34억, 1,342만, 9,800
export function compactWon(value) {
  const abs = Math.abs(value), sign = value < 0 ? "-" : "";
  if (abs >= 1e8) return sign + (abs / 1e8).toFixed(abs >= 1e10 ? 0 : 2).replace(/\.?0+$/, "") + "억";
  if (abs >= 1e4) return sign + number.format(Math.round(abs / 1e4)) + "만";
  return sign + number.format(Math.round(abs));
}

export function formatEquityMeta(point, initialCash) {
  if (!point) return "";
  const rate = finite(point.returnRate) ? point.returnRate : initialCash > 0 ? point.equity / initialCash - 1 : 0;
  return `${equityPointLabel(point)} · 총자산 ${won(Math.round(point.equity))} (${percent.format(rate)})`;
}

export function computeEquityChartMetrics({ points, initialCash, width, height } = {}) {
  const series = (Array.isArray(points) ? points : []).filter(point => finite(point?.equity));
  if (!series.length) return { drawable: false, reason: "empty" };
  // 오른쪽 여백에 원금·최고·최저 금액을 그 높이에 맞춰 적는다.
  const left = 6, gutter = 50, right = width - gutter, top = 12, bottom = height - 20;
  if (!(right - left >= 24 && bottom - top >= 24)) return { drawable: false, reason: "size" };
  const base = finite(initialCash) && initialCash > 0 ? initialCash : series[0].equity;
  const values = series.map(point => point.equity);
  const lowest = Math.min(...values), highest = Math.max(...values);
  const low = Math.min(lowest, base), high = Math.max(highest, base);
  const pad = (high - low) * 0.12 || Math.max(Math.abs(base) * 0.02, 1);
  const min = low - pad, max = high + pad;
  const span = series.length - 1;
  const x = i => span === 0 ? (left + right) / 2 : left + (right - left) * i / span;
  const y = value => bottom - (bottom - top) * (value - min) / (max - min);
  const indexAt = px => {
    if (!(px >= left - 6 && px <= right + 6)) return -1;
    return span === 0 ? 0 : clamp(Math.round((px - left) / (right - left) * span), 0, span);
  };
  const latest = series.at(-1);
  // 원금 → 최고 → 최저 순으로, 이미 놓인 라벨과 11px 이내로 겹치면 건너뛴다.
  const yLabels = [];
  for (const [kind, value, text] of [["base", base, "원금"], ["high", highest, compactWon(highest)], ["low", lowest, compactWon(lowest)]]) {
    const py = clamp(y(value), top, bottom);
    if (yLabels.every(label => Math.abs(label.y - py) >= 11)) yLabels.push({ kind, text, y: py });
  }
  return {
    drawable: true, width, height, left, right, top, bottom, min, max, base, series,
    lowest, highest, lowIndex: values.indexOf(lowest), highIndex: values.indexOf(highest),
    tone: latest.equity >= base ? "up" : "down",
    baselineY: y(base), x, y, indexAt, yLabels,
    labels: { start: equityPointLabel(series[0]), end: equityPointLabel(latest), high: compactWon(highest), low: compactWon(lowest) },
  };
}

export function createEquityChartController({ canvas, metaEl } = {}) {
  if (!canvas) throw new TypeError("createEquityChartController: canvas가 필요합니다.");
  const cleanups = [];
  let points = [], initialCash = 0, hover = -1, metrics = null, ctx, frame = 0, destroyed = false;

  function renderMeta() {
    if (!metaEl) return;
    const point = metrics?.series?.[hover] ?? points.at(-1);
    metaEl.textContent = point ? formatEquityMeta(point, initialCash) : "아직 기록된 자산 추이가 없습니다.";
    const rate = point ? point.equity - initialCash : 0;
    metaEl.dataset.tone = rate > 0 ? "up" : rate < 0 ? "down" : "flat";
    metaEl.dataset.hover = String(hover >= 0);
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
    Object.assign(ctx, { globalAlpha: 1, lineWidth: 1, textBaseline: "middle", lineJoin: "round", lineCap: "round" });
    const style = globalThis.getComputedStyle?.(canvas);
    const color = (name, fallback) => style?.getPropertyValue?.("--" + name)?.trim() || fallback;
    const muted = color("muted", "#5f6b78"), grid = color("line", "#e5e8eb"), panel = color("panel", "#fff"), ink = color("ink", "#191f28");
    const text = (value, px, py, fill, align = "left") => {
      Object.assign(ctx, { fillStyle: fill, textAlign: align, font: axisFont });
      ctx.fillText(value, px, py);
    };
    const m = computeEquityChartMetrics({ points, initialCash, width, height });
    metrics = m.drawable ? m : null;
    if (!metrics) {
      if (m.reason === "empty") text("자산 추이 기록이 없습니다.", width / 2, height / 2, muted, "center");
      return;
    }
    const { left, right, top, bottom, x, y, series } = m;
    const stroke = color(m.tone === "up" ? "up-solid" : "down-solid", m.tone === "up" ? "#e0242e" : "#2a6be0");
    const baseY = snap(m.baselineY);

    // 원금 기준선
    ctx.strokeStyle = grid;
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(left, baseY);
    ctx.lineTo(right, baseY);
    ctx.stroke();
    ctx.setLineDash([]);

    // 곡선과 기준선 사이를 옅게 채운다
    const trace = () => series.forEach((point, i) => (i ? ctx.lineTo : ctx.moveTo).call(ctx, x(i), y(point.equity)));
    ctx.beginPath();
    trace();
    ctx.lineTo(x(series.length - 1), baseY);
    ctx.lineTo(x(0), baseY);
    ctx.closePath();
    Object.assign(ctx, { fillStyle: stroke, globalAlpha: 0.12 });
    ctx.fill();
    ctx.globalAlpha = 1;

    Object.assign(ctx, { strokeStyle: stroke, lineWidth: 1.75 });
    ctx.beginPath();
    trace();
    if (series.length === 1) ctx.lineTo(x(0) + 0.01, y(series[0].equity));
    ctx.stroke();
    ctx.lineWidth = 1;

    // 오른쪽 여백: 원금·최고·최저 금액
    for (const label of m.yLabels) text(label.text, right + 8, label.y, label.kind === "base" ? muted : label.kind === "high" ? ink : muted);
    // 시작·현재 날짜(턴)
    text(m.labels.start, left, height - 7, muted, "left");
    if (series.length > 1) text(m.labels.end, right, height - 7, muted, "right");

    const dot = (i, radius, fill, ring) => {
      ctx.beginPath();
      ctx.arc(x(i), y(series[i].equity), radius, 0, Math.PI * 2);
      Object.assign(ctx, { fillStyle: fill, strokeStyle: ring, lineWidth: 2 });
      ctx.fill();
      ctx.stroke();
      ctx.lineWidth = 1;
    };
    if (series.length > 1) dot(0, 2.5, muted, panel);
    dot(series.length - 1, 3.5, stroke, panel);

    if (hover >= 0 && hover < series.length) {
      const hx = snap(x(hover));
      ctx.strokeStyle = muted;
      ctx.setLineDash([2, 3]);
      ctx.beginPath();
      ctx.moveTo(hx, top - 4);
      ctx.lineTo(hx, bottom);
      ctx.stroke();
      ctx.setLineDash([]);
      dot(hover, 3.5, ink, panel);
    }
  }

  const schedule = () => { if (!destroyed && !frame) frame = globalThis.requestAnimationFrame ? requestAnimationFrame(draw) : (draw(), 0); };
  function setHover(index) {
    if (index === hover) return;
    hover = index;
    renderMeta();
    schedule();
  }
  function move(event) {
    const rect = canvas.getBoundingClientRect();
    setHover(metrics ? metrics.indexAt(event.clientX - rect.left) : -1);
  }
  function listen(target, type, handler) {
    const args = target?.addEventListener ? [type, handler] : [handler];
    const [add, remove] = args.length === 2 ? ["addEventListener", "removeEventListener"] : ["addListener", "removeListener"];
    if (!target?.[add]) return;
    target[add](...args);
    cleanups.push(() => target[remove](...args));
  }
  listen(canvas, "pointermove", move);
  listen(canvas, "pointerdown", move);
  listen(canvas, "pointerleave", () => setHover(-1));
  listen(canvas, "pointercancel", () => setHover(-1));
  const observer = globalThis.ResizeObserver && new ResizeObserver(schedule);
  observer?.observe(canvas);
  listen(globalThis.matchMedia?.("(prefers-color-scheme: dark)"), "change", schedule);

  function update({ points: next = [], initialCash: cash = 0 } = {}) {
    if (destroyed) return;
    const lengthChanged = next.length !== points.length;
    points = Array.isArray(next) ? next : [];
    initialCash = cash;
    if (lengthChanged || hover >= points.length) hover = -1;
    const latest = points.at(-1);
    canvas.setAttribute?.("aria-label", latest
      ? `총자산 추이 차트, ${equityPointLabel(points[0])}부터 ${equityPointLabel(latest)}까지 ${number.format(points.length)}개 기록. 현재 ${formatEquityMeta(latest, initialCash)}`
      : "총자산 추이 차트: 기록 없음");
    renderMeta();
    draw();
  }
  function destroy() {
    destroyed = true;
    if (frame) globalThis.cancelAnimationFrame?.(frame);
    observer?.disconnect();
    cleanups.splice(0).forEach(cleanup => cleanup());
  }
  return { update, redraw: draw, destroy };
}
