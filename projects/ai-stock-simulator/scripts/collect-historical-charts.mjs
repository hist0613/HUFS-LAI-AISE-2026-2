// KOSPI 10종목의 2016-01 ~ 2025-12 월봉(수정주가 OHLCV)과 배당 메타데이터를 수집해
// data/staging/charts.json 을 만든다.
//
// 실행: node scripts/collect-historical-charts.mjs   (Node 20+, 외부 패키지 없음)
//
// 데이터 출처 (모두 Naver Finance)
//  - 가격: fchart siseJson (월봉, 액면분할 반영 수정주가, KRW)
//  - 배당수익률: m.stock.naver.com integration 의 배당수익률(Naver가 게시한 최신 값)
//  - 배당 월: Naver가 배당락 월을 제공하지 않으므로 12월(연말 배당기준일)을 가정한다.
//
// 가격은 호가 단위(server/ticks.mjs)에 맞춰 정규화하고 OHLC·거래량 불변식을 검사한 뒤 저장한다.

import { mkdir, writeFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { roundToTick, isOnTick } from '../server/ticks.mjs';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const OUT_PATH = resolve(ROOT, 'data/staging/charts.json');

const USER_AGENT =
  'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36';

const PERIOD = { start: '2016-01', initialEnd: '2016-12', end: '2025-12', initialHistoryMonths: 12, totalMonths: 120 };
const YEARS = [2016, 2017, 2018, 2019, 2020, 2021, 2022, 2023, 2024, 2025];
const MAX_YIELD = 0.08;
// Naver가 배당락 월을 주지 않으므로 연말 배당기준일(12월)을 기본값으로 쓴다.
const DEFAULT_DIVIDEND_MONTHS = [12];

const STOCKS = [
  { id: 'samsung', code: '005930', yahooSymbol: '005930.KS', name: '삼성전자', sector: '반도체' },
  { id: 'cjlogistics', code: '000120', yahooSymbol: '000120.KS', name: 'CJ대한통운', sector: '물류' },
  { id: 'celltrion', code: '068270', yahooSymbol: '068270.KS', name: '셀트리온', sector: '바이오' },
  { id: 'naver', code: '035420', yahooSymbol: '035420.KS', name: 'NAVER', sector: '플랫폼' },
  { id: 'hyundai', code: '005380', yahooSymbol: '005380.KS', name: '현대차', sector: '자동차' },
  { id: 'kbfinancial', code: '105560', yahooSymbol: '105560.KS', name: 'KB금융', sector: '금융' },
  { id: 'hanwhasolutions', code: '009830', yahooSymbol: '009830.KS', name: '한화솔루션', sector: '에너지' },
  { id: 'ncsoft', code: '036570', yahooSymbol: '036570.KS', name: '엔씨소프트', sector: '게임' },
  { id: 'koreanair', code: '003490', yahooSymbol: '003490.KS', name: '대한항공', sector: '항공' },
  { id: 'cjcheiljedang', code: '097950', yahooSymbol: '097950.KS', name: 'CJ제일제당', sector: '식품' },
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const pad2 = (n) => String(n).padStart(2, '0');

// 월 목록 2016-01 ~ 2025-12 (120개)
const EXPECTED_MONTHS = [];
for (const y of YEARS) for (let m = 1; m <= 12; m++) EXPECTED_MONTHS.push(`${y}-${pad2(m)}`);
if (EXPECTED_MONTHS.length !== PERIOD.totalMonths) throw new Error('expected month list must be 120');

// 공통 HTTP 요청: 429/5xx는 backoff로 재시도한다.
async function getWithRetry(url, { attempts = 4, label, headers = {} } = {}) {
  let lastErr;
  for (let attempt = 1; attempt <= attempts; attempt++) {
    try {
      const res = await fetch(url, { headers: { 'User-Agent': USER_AGENT, Accept: '*/*', ...headers } });
      if (res.ok) return await res.text();
      lastErr = new Error(`${label} HTTP ${res.status}`);
      if (res.status !== 429 && res.status < 500) break;
      await sleep(5_000 * attempt);
    } catch (err) {
      lastErr = err;
      await sleep(3_000 * attempt);
    }
  }
  throw lastErr;
}

// Naver siseJson: 첫 줄은 헤더, 이후 ["YYYYMMDD", 시가, 고가, 저가, 종가, 거래량, 외국인소진율] 행.
function parseNaver(text, label) {
  const rows = [];
  const re = /\["(\d{8})",\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    rows.push({
      month: `${m[1].slice(0, 4)}-${m[1].slice(4, 6)}`,
      open: Number(m[2]),
      high: Number(m[3]),
      low: Number(m[4]),
      close: Number(m[5]),
      volume: Number(m[6]),
    });
  }
  if (rows.length === 0) throw new Error(`${label}: no rows parsed from Naver response`);
  return rows;
}

async function fetchNaverMonthly(code) {
  const url =
    `https://fchart.stock.naver.com/siseJson.nhn?symbol=${code}&requestType=1` +
    `&startTime=20160101&endTime=20251231&timeframe=month`;
  return parseNaver(await getWithRetry(url, { label: `naver chart ${code}` }), `naver chart ${code}`);
}

// Naver 모바일 integration 의 배당수익률. "3.16%" 형식이며 "N/A" 면 배당 없음으로 0을 쓴다.
async function fetchNaverDividendYield(code) {
  const json = JSON.parse(
    await getWithRetry(`https://m.stock.naver.com/api/stock/${code}/integration`, { label: `naver integration ${code}` }),
  );
  const item = (json.totalInfos ?? []).find((t) => t.code === 'dividendYieldRatio');
  const raw = item?.value ?? 'N/A';
  const pct = Number.parseFloat(raw.replace('%', ''));
  return { rawYield: raw, asOf: item?.valueDesc ?? null, value: Number.isFinite(pct) ? pct / 100 : 0 };
}

// Naver 월봉을 2016-01..2025-12 전 구간 120개로 검증하고 호가 단위로 정규화한다.
function normalizeCandles(rows, label) {
  const byMonth = new Map();
  for (const r of rows) {
    if (byMonth.has(r.month)) throw new Error(`${label}: duplicate month ${r.month}`);
    byMonth.set(r.month, r);
  }
  const missing = EXPECTED_MONTHS.filter((m) => !byMonth.has(m));
  const extra = rows.map((r) => r.month).filter((m) => !EXPECTED_MONTHS.includes(m));
  if (missing.length || extra.length || rows.length !== PERIOD.totalMonths) {
    throw new Error(`${label}: month set mismatch (rows=${rows.length}, missing=${missing.join(',')}, extra=${extra.join(',')})`);
  }
  return EXPECTED_MONTHS.map((month, idx) => {
    const r = byMonth.get(month);
    const open = roundToTick(r.open);
    const close = roundToTick(r.close);
    // 원시 고가·저가가 호가 반올림 뒤에도 시가·종가를 감싸도록 보정한다.
    const high = Math.max(roundToTick(r.high), open, close);
    const low = Math.min(roundToTick(r.low), open, close);
    if (!(low <= Math.min(open, close) && high >= Math.max(open, close))) throw new Error(`${label} ${month}: OHLC invariant`);
    for (const v of [open, high, low, close]) {
      if (!isOnTick(v)) throw new Error(`${label} ${month}: ${v} is not on tick`);
    }
    if (!Number.isSafeInteger(r.volume) || r.volume <= 0) throw new Error(`${label} ${month}: bad volume ${r.volume}`);
    return { turn: idx + 1, date: month, open, high, low, close, volume: r.volume };
  });
}

async function main() {
  const stocks = [];
  const summaries = [];
  for (const s of STOCKS) {
    console.error(`[${s.code}] Naver monthly + dividend yield`);
    const candles = normalizeCandles(await fetchNaverMonthly(s.code), s.code);
    const div = await fetchNaverDividendYield(s.code);
    const annualDividendYield = Math.min(MAX_YIELD, Math.max(0, Math.round(div.value * 1000) / 1000));
    stocks.push({
      id: s.id,
      code: s.code,
      yahooSymbol: s.yahooSymbol,
      name: s.name,
      sector: s.sector,
      annualDividendYield,
      dividendMonths: [...DEFAULT_DIVIDEND_MONTHS],
      candles,
    });
    summaries.push({ id: s.id, close_2016_01: candles[0].close, close_2016_12: candles[11].close, close_2025_12: candles[119].close, yield: annualDividendYield, yieldRaw: div.rawYield, yieldAsOf: div.asOf });
    console.error(`  candles=${candles.length} yield=${annualDividendYield} (naver ${div.rawYield}, ${div.asOf ?? 'n/a'})`);
  }

  const payload = {
    generatedAt: new Date().toISOString(),
    source:
      'Naver Finance: fchart siseJson monthly split-adjusted OHLCV (KRW); m.stock.naver.com integration dividendYieldRatio (latest published). ' +
      'dividendMonths defaults to [12] because Naver publishes no ex-dividend month data.',
    priceBasis: 'split-adjusted-monthly-ohlcv',
    period: PERIOD,
    stocks,
  };
  await mkdir(dirname(OUT_PATH), { recursive: true });
  await writeFile(OUT_PATH, JSON.stringify(payload, null, 2) + '\n', 'utf8');
  console.error(`wrote ${OUT_PATH}`);
  console.log(JSON.stringify(summaries, null, 2));
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
