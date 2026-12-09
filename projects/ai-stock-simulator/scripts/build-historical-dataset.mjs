import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { isOnTick, roundToTick } from '../server/ticks.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const STAGING = resolve(ROOT, 'data/staging');
const OUTPUT = resolve(ROOT, 'data/historical-krx-2016-2025.json');
const STOCK_IDS = ['samsung', 'cjlogistics', 'celltrion', 'naver', 'hyundai', 'kbfinancial', 'hanwhasolutions', 'ncsoft', 'koreanair', 'cjcheiljedang'];
const STOCK_SET = new Set(STOCK_IDS);
const SPOILERS = [/1\s*년\s*뒤/u, /이후\s*급등/u, /이후\s*급락/u, /돌이켜/u, /결국\s*급등/u, /결국\s*급락/u];
const errors = [];
const warnings = [];

function fail(where, message) { errors.push(`${where}: ${message}`); }
function assert(condition, where, message) { if (!condition) fail(where, message); }
function isObject(x) { return x !== null && typeof x === 'object' && !Array.isArray(x); }
function nonEmpty(x) { return typeof x === 'string' && x.trim().length > 0; }
function expectedMonth(turn) {
  const year = 2016 + Math.floor((turn - 1) / 12);
  const month = ((turn - 1) % 12) + 1;
  return `${year}-${String(month).padStart(2, '0')}`;
}
function turnFromMonth(month) {
  const [year, m] = month.split('-').map(Number);
  return (year - 2016) * 12 + m;
}
async function readJson(path, label) {
  try { return JSON.parse(await readFile(path, 'utf8')); }
  catch (error) { fail(label, `읽기/JSON 파싱 실패: ${error.message}`); return null; }
}
function stockMapFromCharts(raw) {
  const candidate = Array.isArray(raw) ? raw : raw?.stocks;
  if (Array.isArray(candidate)) return new Map(candidate.map((s) => [s?.id ?? s?.stockId, s]));
  if (isObject(candidate)) return new Map(Object.entries(candidate));
  return new Map();
}
function candlesFor(stock) {
  if (Array.isArray(stock)) return stock;
  return stock?.candles ?? stock?.monthlyCandles ?? stock?.data;
}
function validateStocks(raw) {
  const map = stockMapFromCharts(raw);
  const canonical = [];
  for (const id of STOCK_IDS) {
    const stock = map.get(id);
    const where = `charts.${id}`;
    assert(stock !== undefined, where, '종목 데이터 누락');
    const candles = candlesFor(stock);
    assert(Array.isArray(candles), where, 'candles 배열 누락');
    if (!Array.isArray(candles)) continue;
    assert(candles.length === 120, where, `월봉 ${candles.length}개, 기대값 120개`);
    const seen = new Set();
    for (const [i, c] of candles.entries()) {
      const row = `${where}.candles[${i}]`;
      assert(isObject(c), row, '객체가 아님');
      if (!isObject(c)) continue;
      const expectedTurn = i + 1;
      assert(c.turn === expectedTurn, row, `turn ${c.turn} 대신 ${expectedTurn} 필요`);
      assert(c.date === expectedMonth(expectedTurn), row, `date ${c.date} 대신 ${expectedMonth(expectedTurn)} 필요`);
      assert(!seen.has(c.turn), row, '중복 turn'); seen.add(c.turn);
      for (const key of ['open', 'high', 'low', 'close']) {
        assert(Number.isSafeInteger(c[key]) && c[key] > 0, row, `${key}는 양의 안전 정수여야 함`);
        if (Number.isSafeInteger(c[key]) && c[key] > 0) assert(isOnTick(c[key]) && roundToTick(c[key]) === c[key], row, `${key}=${c[key]}가 호가 단위에 맞지 않음`);
      }
      if (['open','high','low','close'].every((k) => Number.isFinite(c[k]))) {
        assert(c.low <= Math.min(c.open, c.close), row, 'low가 시가/종가보다 높음');
        assert(c.high >= Math.max(c.open, c.close), row, 'high가 시가/종가보다 낮음');
        assert(c.low <= c.high, row, 'low가 high보다 높음');
      }
      assert(Number.isSafeInteger(c.volume) && c.volume > 0, row, 'volume은 양의 안전 정수여야 함');
    }
    assert(Number.isFinite(stock.annualDividendYield) && stock.annualDividendYield >= 0 && stock.annualDividendYield <= 0.2, where, 'annualDividendYield가 0~0.2 범위를 벗어남');
    assert(Array.isArray(stock.dividendMonths) && stock.dividendMonths.length > 0 && stock.dividendMonths.every((m) => Number.isInteger(m) && m >= 1 && m <= 12), where, 'dividendMonths가 1~12의 비어 있지 않은 정수 배열이 아님');
    canonical.push({ ...stock, id, candles });
  }
  return canonical;
}
function normalizeNews(files) {
  const all = [];
  for (const [label, raw] of files) {
    assert(Array.isArray(raw), label, '뉴스 파일은 JSON 배열이어야 함');
    if (!Array.isArray(raw)) continue;
    raw.forEach((item, i) => {
      const where = `${label}[${i}]`;
      if (!isObject(item)) { fail(where, '객체가 아님'); return; }
      const date = item.date;
      assert(typeof date === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(date) && !Number.isNaN(Date.parse(`${date}T00:00:00Z`)) && new Date(`${date}T00:00:00Z`).toISOString().slice(0, 10) === date, where, 'date가 유효한 YYYY-MM-DD가 아님');
      const year = Number(date?.slice(0, 4));
      assert(year >= 2016 && year <= 2025, where, 'date 연도가 2016~2025 밖임');
      const month = typeof date === 'string' ? date.slice(0, 7) : '';
      const turn = turnFromMonth(month);
      assert(item.month === month, where, `month는 date에서 계산한 ${month}여야 함`);
      assert(item.turn === turn && turn >= 1 && turn <= 120, where, `turn은 ${turn}이어야 함`);
      assert(item.category === 'company' || item.category === 'macro', where, 'category는 company 또는 macro여야 함');
      if (item.category === 'company') assert(STOCK_SET.has(item.stockId), where, 'company stockId가 유효하지 않음');
      if (item.category === 'macro') assert(item.stockId === null, where, 'macro stockId는 null이어야 함');
      for (const key of ['publisher','headline','summary']) assert(nonEmpty(item[key]), where, `${key}가 비어 있음`);
      let validUrl = false;
      try { const u = new URL(item.url); validUrl = ['http:', 'https:'].includes(u.protocol); } catch {}
      assert(validUrl, where, 'url이 유효한 http(s) URL이 아님');
      for (const phrase of SPOILERS) if (phrase.test(item.summary ?? '')) warnings.push(`${where}: 스포일러 표현 확인 필요 (${phrase})`);
      all.push({ ...item, date, month, turn });
    });
  }
  const dedup = new Map();
  for (const item of all.sort((a,b) => a.date.localeCompare(b.date) || String(a.id ?? '').localeCompare(String(b.id ?? '')))) {
    const key = `${item.stockId ?? 'null'}\u0000${item.month}\u0000${item.headline.trim()}`;
    if (!dedup.has(key)) dedup.set(key, item);
  }
  const items = [...dedup.values()];
  const used = new Set();
  for (const item of items) {
    if (nonEmpty(item.id) && !used.has(item.id)) { used.add(item.id); continue; }
    const prefix = `hist-${item.category}-${item.month}-`;
    let n = 1;
    while (used.has(`${prefix}${n}`)) n += 1;
    item.id = `${prefix}${n}`;
    used.add(item.id);
  }
  return items.sort((a,b) => a.date.localeCompare(b.date) || a.id.localeCompare(b.id));
}
function coverage(stocks, news) {
  console.log(`월봉: ${stocks.reduce((sum,s) => sum + s.candles.length, 0)}개 (${stocks.length}종목)`);
  const yearly = Array.from({ length: 10 }, (_, i) => [String(2016+i), { company: 0, macro: 0 }]);
  const byStock = Object.fromEntries(STOCK_IDS.map((id) => [id, 0]));
  for (const item of news) {
    const y = yearly[Number(item.date.slice(0,4)) - 2016]?.[1];
    if (y) y[item.category] += 1;
    if (item.category === 'company') byStock[item.stockId] += 1;
  }
  console.log(`뉴스: ${news.length}개 (매크로 ${news.filter(n => n.category === 'macro').length}개)`);
  console.log('종목별 회사 뉴스:', JSON.stringify(byStock));
  console.log('연도별 뉴스:', JSON.stringify(Object.fromEntries(yearly)));
}

const [chartsRaw, groupA, groupB, macro] = await Promise.all([
  readJson(resolve(STAGING, 'charts.json'), 'charts.json'),
  readJson(resolve(STAGING, 'news-group-a.json'), 'news-group-a.json'),
  readJson(resolve(STAGING, 'news-group-b.json'), 'news-group-b.json'),
  readJson(resolve(STAGING, 'news-macro.json'), 'news-macro.json'),
]);
const stocks = chartsRaw ? validateStocks(chartsRaw) : [];
const news = normalizeNews([['news-group-a.json', groupA], ['news-group-b.json', groupB], ['news-macro.json', macro]]);
if (warnings.length) for (const warning of warnings) console.warn(`경고: ${warning}`);
if (errors.length) {
  console.error(`검증 실패 ${errors.length}건:`);
  for (const error of errors) console.error(`- ${error}`);
  process.exitCode = 1;
} else {
  const dataset = {
    schemaVersion: '1.0.0', id: 'krx-2016-2025', title: '한국 대표주 10년 역사 리플레이 (2016~2025)',
    generatedAt: new Date().toISOString(), source: 'KOSPI/KRX monthly historical data and verified news staging sources',
    currency: 'KRW', priceBasis: 'split-adjusted-monthly-ohlcv',
    period: { start: '2016-01', initialEnd: '2016-12', end: '2025-12', initialHistoryMonths: 12, totalMonths: 120 },
    initialCash: 10000000, stocks, news,
  };
  await mkdir(dirname(OUTPUT), { recursive: true });
  await writeFile(OUTPUT, `${JSON.stringify(dataset, null, 2)}\n`);
  console.log(`생성 완료: ${OUTPUT}`);
  coverage(stocks, news);
}
