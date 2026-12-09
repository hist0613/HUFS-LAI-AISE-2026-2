import assert from "node:assert/strict";
import test from "node:test";
import { Market } from "../server/market.mjs";
import {
  candleLabel, computeChartMetrics, eventMarkerTone, normalizeCandles, parseYearMonth, summarizeChart,
} from "./chart.mjs";
import { compactWon, computeEquityChartMetrics, equityPointLabel, formatEquityMeta } from "./equity-chart.mjs";
import { createMockAdapter } from "./mock-adapter.mjs";
import { dateOfTurn, formatMonthSpan, formatYearMonth } from "./utils.mjs";

// 2016-01부터 n개월치 단순 월봉
const monthly = (n, start = 2016) => Array.from({ length: n }, (_, i) => {
  const year = start + Math.floor(i / 12), month = String(i % 12 + 1).padStart(2, "0");
  const close = 10_000 + i * 100;
  return { turn: i + 1, date: `${year}-${month}`, open: close - 50, high: close + 200, low: close - 200, close, volume: 1_000 + i };
});
const measure = (text) => String(text).length * 6;

test("월봉 캔들은 날짜를 유지하고, 날짜가 없으면 null이다", () => {
  const [dated] = normalizeCandles([{ turn: 1, date: "2016-01", close: 100 }]);
  const [plain] = normalizeCandles([{ turn: 3, close: 100 }]);
  assert.equal(dated.date, "2016-01");
  assert.equal(plain.date, null);
  assert.deepEqual(normalizeCandles([{ close: 1, date: 202601 }]).map(c => c.date), [null]);
  assert.deepEqual(parseYearMonth("2020-06"), { year: 2020, month: 6 });
  assert.equal(parseYearMonth(null), null);
});

test("날짜 라벨은 X축 YY.MM, 범례 YYYY년 M월, 날짜가 없으면 N턴", () => {
  const candle = { turn: 12, date: "2016-12" };
  assert.deepEqual([candleLabel(candle, "short"), candleLabel(candle, "dot"), candleLabel(candle)], ["16.12", "2016.12", "2016년 12월"]);
  assert.equal(candleLabel({ turn: 8, date: null }, "short"), "8턴");
  assert.equal(candleLabel({ turn: 8 }), "8턴");
});

test("월봉 차트의 X축 라벨은 YY.MM이고 달력 월 간격으로 고른다", () => {
  const candles = normalizeCandles(monthly(120));
  const metrics = computeChartMetrics({ candles, width: 720, height: 340, measure });
  assert.equal(metrics.drawable, true);
  const texts = metrics.xLabels.map(label => label.text);
  assert.ok(texts.length >= 3);
  assert.ok(texts.every(text => /^\d{2}\.\d{2}$/.test(text)), texts.join(","));
  assert.ok(texts.includes("25.12")); // 마지막 캔들은 항상 표시
  // 마지막을 뺀 라벨은 같은 달력 간격(예: 1월)에 놓인다
  const months = new Set(texts.slice(0, -1).map(text => text.slice(3)));
  assert.ok(months.size <= 2, [...months].join(","));
  const virtual = computeChartMetrics({ candles: normalizeCandles([{ turn: 7, close: 1 }, { turn: 8, close: 2 }]), width: 400, height: 300, measure });
  assert.deepEqual(virtual.xLabels.map(label => label.text), ["7턴", "8턴"]);
});

test("차트 요약은 월봉이면 기간을 YYYY년 M월로, 변동을 전월 대비로 말한다", () => {
  const candles = normalizeCandles(monthly(12));
  const summary = summarizeChart({ name: "삼성전자", candles, previousClose: candles.at(-2).close, eventCount: 3 });
  assert.match(summary, /^삼성전자 월봉 캔들 차트, 2016년 1월~2016년 12월 12개월\./);
  assert.match(summary, /전월 대비/);
  assert.match(summary, /관련 이벤트 3건/);
  const virtual = summarizeChart({ name: "삼송전자", candles: normalizeCandles([{ turn: 7, close: 100 }, { turn: 8, close: 110 }]), previousClose: 100 });
  assert.match(virtual, /7~8턴 2개 턴.*이전 턴 대비/);
});

test("스포일러 없는 역사 뉴스 마커는 호재·악재 색 대신 중립 색을 쓴다", () => {
  assert.equal(eventMarkerTone({ spoilerFree: true, sentiment: "positive", changePercent: 5 }), "flat");
  assert.equal(eventMarkerTone({ sentiment: "positive", changePercent: 2 }), "up");
  assert.equal(eventMarkerTone({ sentiment: "negative", changePercent: -2 }), "down");
});

test("날짜 도우미는 턴 번호를 시나리오 월로 바꾸고 기간을 년·개월로 쓴다", () => {
  const scenario = { startDate: "2016-01" };
  assert.deepEqual([dateOfTurn(scenario, 1), dateOfTurn(scenario, 12), dateOfTurn(scenario, 120)], ["2016-01", "2016-12", "2025-12"]);
  assert.equal(dateOfTurn(null, 3), null);
  assert.deepEqual([formatYearMonth("2016-09-02"), formatYearMonth("2016-12"), formatYearMonth(null)], ["2016.09", "2016.12", ""]);
  assert.deepEqual([formatMonthSpan(108), formatMonthSpan(18), formatMonthSpan(8)], ["9년", "1년 6개월", "8개월"]);
});

test("자산 추이 차트 지표: 원금 기준선, 색, 끝점, 라벨, 스크럽 위치", () => {
  const points = [
    { turn: 12, date: "2016-12", equity: 10_000_000, returnRate: 0 },
    { turn: 13, date: "2017-01", equity: 9_000_000, returnRate: -0.1 },
    { turn: 14, date: "2017-02", equity: 13_420_000, returnRate: 0.342 },
  ];
  const m = computeEquityChartMetrics({ points, initialCash: 10_000_000, width: 300, height: 136 });
  assert.equal(m.drawable, true);
  assert.equal(m.tone, "up");
  assert.ok(m.min < 9_000_000 && m.max > 13_420_000);
  assert.ok(m.baselineY > m.y(13_420_000) && m.baselineY < m.y(9_000_000)); // 원금선은 최고·최저 사이
  assert.deepEqual([m.x(0), m.x(2)], [m.left, m.right]);
  assert.deepEqual([m.indexAt(m.left), m.indexAt((m.left + m.right) / 2), m.indexAt(m.right), m.indexAt(-50)], [0, 1, 2, -1]);
  assert.deepEqual(m.labels, { start: "2016.12", end: "2017.02", high: "1,342만", low: "900만" });
  assert.deepEqual([m.highIndex, m.lowIndex], [2, 1]);
  assert.deepEqual(m.yLabels.map(label => label.text), ["원금", "1,342만", "900만"]);
  assert.ok(m.yLabels.every(label => label.y >= m.top && label.y <= m.bottom));
  // 원금과 최저가 거의 같으면 최저 라벨은 원금 라벨과 겹치지 않게 빠진다
  const flat = computeEquityChartMetrics({ points: [{ turn: 1, equity: 1_000_000 }, { turn: 2, equity: 1_500_000 }], initialCash: 1_000_000, width: 300, height: 136 });
  assert.deepEqual(flat.yLabels.map(label => label.kind), ["base", "high"]);

  const down = computeEquityChartMetrics({ points: points.slice(0, 2), initialCash: 10_000_000, width: 300, height: 136 });
  assert.equal(down.tone, "down");
  const single = computeEquityChartMetrics({ points: [{ turn: 8, date: null, equity: 1_000_000 }], initialCash: 1_000_000, width: 300, height: 136 });
  assert.deepEqual([single.drawable, single.x(0), single.labels.start, single.indexAt(10)], [true, (single.left + single.right) / 2, "8턴", 0]);
  assert.ok(single.max > single.min);
  assert.deepEqual(computeEquityChartMetrics({ points: [], initialCash: 1, width: 300, height: 136 }), { drawable: false, reason: "empty" });
  assert.equal(computeEquityChartMetrics({ points, initialCash: 1, width: 10, height: 136 }).reason, "size");
});

test("자산 추이 표시 문구는 날짜(또는 턴)·총자산·수익률을 보여 준다", () => {
  assert.equal(formatEquityMeta({ turn: 66, date: "2021-06", equity: 13_420_000, returnRate: 0.342 }, 10_000_000),
    "2021.06 · 총자산 13,420,000원 (+34.20%)");
  assert.equal(formatEquityMeta({ turn: 8, date: null, equity: 990_000 }, 1_000_000), "8턴 · 총자산 990,000원 (-1.00%)");
  assert.equal(equityPointLabel({ turn: 3 }), "3턴");
  assert.deepEqual([compactWon(134_200_000), compactWon(13_420_000), compactWon(9_800)], ["1.34억", "1,342만", "9,800"]);
});

test("데모 어댑터는 1턴부터 지금 턴까지 자산 추이와 서버와 같은 키의 성적표를 준다", () => {
  const adapter = createMockAdapter();
  const state = adapter.getState();
  assert.deepEqual([state.mode, state.simulationMode, state.scenario], ["demo", "virtual", null]);
  assert.deepEqual(state.equityHistory.map(point => point.turn), [1, 2, 3, 4, 5, 6, 7, 8]);
  for (const point of state.equityHistory) {
    assert.deepEqual(Object.keys(point), ["turn", "date", "equity", "cash", "holdingsValue", "returnRate"]);
    assert.equal(point.date, null);
    assert.equal(point.equity, point.cash + point.holdingsValue);
  }
  assert.equal(state.equityHistory.at(-1).equity, state.account.equity);

  const server = new Market({ seed: 2026 }).snapshot();
  const card = state.scorecard;
  assert.deepEqual(Object.keys(card).sort(), Object.keys(server.scorecard).sort());
  assert.deepEqual(Object.keys(state.equityHistory[0]), Object.keys(server.equityHistory[0]));
  assert.deepEqual([card.cagr, card.elapsedMonths, card.benchmarkReturnRate, card.tradeCount, card.dividendCount], [null, null, null, 1, 1]);
  assert.deepEqual([card.equity, card.totalPnl, card.returnRate], [state.account.equity, state.account.totalPnl, state.account.returnRate]);
  assert.equal(card.bestStock.stockId, "samsong");
  assert.equal(card.bestStock.totalContribution, card.bestStock.realizedPnl + card.bestStock.unrealizedPnl + card.bestStock.dividends);
  assert.ok(card.maxDrawdown <= 0 && card.maxDrawdown > -1);
});

test("데모 어댑터: 체결은 이번 턴 기록을 고쳐 쓰고, 여러 턴 건너뛰기로 라운드를 마친다", () => {
  const adapter = createMockAdapter();
  const bought = adapter.submitOrder({ stockId: "hanbit", side: "buy", type: "market", quantity: 3 });
  assert.equal(bought.ok, true);
  assert.equal(bought.state.equityHistory.length, 8);
  assert.equal(bought.state.equityHistory.at(-1).equity, bought.state.account.equity);
  assert.equal(bought.state.scorecard.tradeCount, 2);

  const strict = adapter.nextTurn({ count: 50 });
  assert.equal(strict.ok, false);
  assert.equal(strict.state.turn, 8);
  const jump = adapter.nextTurn({ count: 5, clampToEnd: true });
  assert.deepEqual([jump.ok, jump.steps, jump.state.turn], [true, 5, 13]);
  const end = adapter.nextTurn({ count: 100, clampToEnd: true });
  assert.deepEqual([end.steps, end.state.turn, end.state.marketPhase], [17, 30, "CLOSED"]);
  assert.deepEqual(end.state.equityHistory.map(point => point.turn), Array.from({ length: 30 }, (_, i) => i + 1));
  assert.equal(end.state.scorecard.elapsedTurns, 29);
  assert.equal(adapter.nextTurn().ok, false);

  const reset = adapter.resetGame();
  assert.deepEqual([reset.state.turn, reset.state.equityHistory.length, reset.state.scorecard.tradeCount], [1, 1, 0]);
  assert.deepEqual([reset.state.scorecard.bestStock, reset.state.scorecard.stockBreakdown], [null, []]);
});

test("데모 어댑터는 기존처럼 결정적이다", () => {
  assert.deepEqual(createMockAdapter().getState(), createMockAdapter().getState());
});
