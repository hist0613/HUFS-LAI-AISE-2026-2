export const byId = (id) => document.getElementById(id);
export function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children);
  return node;
}

const format = (options) => new Intl.NumberFormat("ko-KR", options);
export const number = format();
export const signed = format({ signDisplay: "exceptZero" });
export const percent = format({ style: "percent", signDisplay: "exceptZero", minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const won = (value) => number.format(value) + "원";
export const direction = (value) => value > 0 ? "up" : value < 0 ? "down" : "";
export const arrow = (value) => value > 0 ? "▲" : value < 0 ? "▼" : "";
export function movement(value, base) {
  const delta = value - base;
  return arrow(delta) + number.format(Math.abs(delta)) + " (" + (base > 0 ? percent.format(delta / base) : "—") + ")";
}

export const currentCandle = (stock) => stock?.candles?.at(-1) ?? null;
export const currentPrice = (stock) => currentCandle(stock)?.close ?? 0;
export function previousClose(stock) {
  const candles = stock?.candles;
  return candles?.at(-2)?.close ?? candles?.[0]?.open ?? candles?.[0]?.close ?? 0;
}

const tickBands = [[2_000, 1], [5_000, 5], [20_000, 10], [50_000, 50], [200_000, 100], [500_000, 500]];
export const tick = (value) => tickBands.find(([limit]) => value < limit)?.[1] ?? 1_000;
export const tickUp = value => Math.max(1, (Math.floor(value / tick(value)) + 1) * tick(value));
export function tickDown(value) {
  const below = Math.ceil(value) - 1;
  return Math.max(1, below - below % tick(below));
}
export const isValidTick = (value) => Number.isSafeInteger(value) && value > 0 && value % tick(value) === 0;

export function priceLimits(prevClose, limitRatio = 0.30) {
  if (!(prevClose > 0) || !Number.isFinite(prevClose)) return { lower: 1, upper: 1 };
  const span = prevClose * limitRatio;
  const low = Math.max(1, prevClose - span), high = prevClose + span;
  return { lower: Math.ceil(low / tick(low)) * tick(low), upper: Math.floor(high / tick(high)) * tick(high) };
}

export function estimateOrder({ side, price, quantity, commissionRate = 0, sellTaxRate = 0 }) {
  const gross = price * quantity, fee = Math.round(gross * commissionRate);
  const tax = side === "sell" ? Math.round(gross * sellTaxRate) : 0;
  return { gross, fee, tax, net: side === "buy" ? gross + fee : Math.max(0, gross - fee - tax) };
}

export function maxBuyQuantity({ availableCash, unitPrice, commissionRate = 0 }) {
  if (!Number.isFinite(availableCash) || availableCash <= 0 || !Number.isSafeInteger(unitPrice)
    || unitPrice <= 0 || !Number.isFinite(commissionRate) || commissionRate < 0) return 0;
  let low = 0, high = Math.min(Number.MAX_SAFE_INTEGER, Math.floor(availableCash / unitPrice));
  while (low < high) {
    const mid = low + Math.ceil((high - low) / 2);
    const { net } = estimateOrder({ side: "buy", price: unitPrice, quantity: mid, commissionRate });
    if (net <= availableCash) low = mid;
    else high = mid - 1;
  }
  return low;
}

const compact = format({ notation: "compact", maximumFractionDigits: 1 });
export const formatCompactVolume = (value) => compact.format(value);
