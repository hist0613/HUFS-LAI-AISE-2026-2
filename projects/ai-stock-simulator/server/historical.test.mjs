import assert from "node:assert/strict";
import test from "node:test";
import { createApp } from "./app.mjs";
import { Market, GameError } from "./market.mjs";
import { NewsDesk } from "./ai-news.mjs";
import { isOnTick, roundToTick } from "./ticks.mjs";
import { loadHistoricalDataset, HISTORICAL_SIMULATION_MODE, VIRTUAL_SIMULATION_MODE } from "./historical-data.mjs";
import { sampleEvent } from "../events/sample.mjs";

const SEED = 2026;
const dataset = loadHistoricalDataset();
const historical = () => new Market({ seed: SEED, simulationMode: "historical" });
const stockOf = (game, id = "samsung") => game.stocks.find((stock) => stock.id === id);
const fullCandles = (id) => dataset.stocks.find((stock) => stock.id === id).candles;

async function withServer(fn, market = new Market({ seed: SEED })) {
  const server = createApp({ market }).listen(0);
  await new Promise((resolve) => server.once("listening", resolve));
  const send = async (method, path, body) => {
    const res = await fetch(`http://localhost:${server.address().port}${path}`, {
      method, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body),
    });
    return { status: res.status, body: await res.json() };
  };
  try {
    await fn(send, market);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

test("역사 데이터셋은 한 번만 읽어 얼려 두고 10종목 × 120개월을 담는다", () => {
  assert.equal(HISTORICAL_SIMULATION_MODE, "historical");
  assert.equal(VIRTUAL_SIMULATION_MODE, "virtual");
  assert.equal(loadHistoricalDataset(), dataset);
  assert.ok(Object.isFrozen(dataset) && Object.isFrozen(dataset.stocks[0].candles[0]) && Object.isFrozen(dataset.news[0]));
  assert.deepEqual(dataset.period, { start: "2016-01", initialEnd: "2016-12", end: "2025-12", initialHistoryMonths: 12, totalMonths: 120 });
  assert.equal(dataset.stocks.length, 10);
  for (const stock of dataset.stocks) assert.equal(stock.candles.length, 120);
});

test("시작 상태: 2016-12(12턴), 1,000만 원, 제한폭 없음, 2016년 뉴스만 미리 공개", () => {
  const game = historical().snapshot();
  assert.deepEqual([game.simulationMode, game.turn, game.maxTurns, game.marketPhase], ["historical", 12, 120, "OPEN"]);
  assert.deepEqual([game.initialCash, game.cash, game.availableCash, game.equity], [10_000_000, 10_000_000, 10_000_000, 10_000_000]);
  assert.equal(game.config.priceLimitRatio, null);
  assert.deepEqual(game.scenario, {
    id: "krx-2016-2025", title: dataset.title, startDate: "2016-01", initialEndDate: "2016-12", currentDate: "2016-12",
    endDate: "2025-12", timeframe: "month", initialTurn: 12, spoilerFreeNews: true,
  });
  assert.equal(game.stocks.length, 10);
  const samsung = stockOf(game);
  assert.deepEqual([samsung.code, samsung.name, samsung.annualDividendYield, samsung.dividendMonths], ["005930", "삼성전자", 0.032, [12]]);
  assert.deepEqual([samsung.dividendYield, samsung.dividendEveryTurns], [0.032, 12]);
  assert.deepEqual(samsung.candles, fullCandles("samsung").slice(0, 12));
  assert.deepEqual([samsung.candles[0].date, samsung.candles.at(-1).date], ["2016-01", "2016-12"]);
  assert.equal(samsung.price, fullCandles("samsung")[11].close);
  assert.equal(game.nextDividendTurn, 24); // 2017-12

  const expected = dataset.news.filter((item) => item.turn <= 12);
  assert.equal(game.news.length, expected.length);
  assert.ok(game.news.every((item, i) => i === 0 || item.turn < game.news[i - 1].turn
    || (item.turn === game.news[i - 1].turn && item.date <= game.news[i - 1].date)));
  for (const item of game.news) {
    assert.equal(item.source, "historical");
    assert.deepEqual([item.spoilerFree, item.changePercent, item.priceBefore, item.priceAfter], [true, null, null, null]);
    const raw = dataset.news.find((news) => news.id === item.id);
    for (const key of ["turn", "date", "month", "category", "publisher", "headline", "summary", "url"]) assert.equal(item[key], raw[key]);
  }
  assert.deepEqual(game.equityHistory, [{ turn: 12, date: "2016-12", equity: 10_000_000, cash: 10_000_000, holdingsValue: 0, returnRate: 0 }]);
  assert.deepEqual(historical().snapshot(), game); // 같은 시드면 같다
});

test("호가는 현재가부터 서로 다른 KRX 호가 5단계이고 ±30%로 자르지 않는다", () => {
  const market = historical();
  for (let i = 0; i < 30; i += 1) {
    for (const stock of market.snapshot().stocks) {
      const { asks, bids } = stock.quotes;
      assert.equal(bids[0][0], stock.price);
      const prices = [...asks].reverse().concat(bids).map(([price]) => price);
      prices.forEach((price, j) => assert.ok(isOnTick(price) && (j === 0 || price < prices[j - 1]), `${stock.id} ${price}`));
      for (const [, size] of [...asks, ...bids]) assert.ok(Number.isSafeInteger(size) && size > 0);
    }
    market.advanceTurn();
  }
});

test("모드 전환: 기본은 가상 시장이고 reset으로 오갈 수 있으며 잘못된 모드는 거부한다", () => {
  const market = new Market({ seed: SEED });
  const virtual = market.snapshot();
  assert.deepEqual([virtual.simulationMode, virtual.scenario, virtual.turn, virtual.maxTurns], ["virtual", null, 8, 30]);
  assert.equal(virtual.config.priceLimitRatio, 0.3);
  assert.equal(virtual.equityHistory.length, 1);
  assert.equal(virtual.scorecard.cagr, null);
  assert.equal(virtual.scorecard.benchmarkReturnRate, null);

  market.reset({ seed: SEED, simulationMode: "historical" });
  assert.deepEqual(market.snapshot(), historical().snapshot());
  market.reset({ seed: SEED }); // 모드를 주지 않으면 지금 모드를 유지한다
  assert.equal(market.snapshot().simulationMode, "historical");
  assert.throws(() => market.reset({ seed: SEED, simulationMode: "future" }), GameError);
  assert.throws(() => new Market({ seed: SEED, simulationMode: "future" }), GameError);
  assert.equal(market.snapshot().simulationMode, "historical"); // 실패하면 상태 그대로
  market.reset({ seed: SEED, simulationMode: "virtual" });
  assert.deepEqual(market.snapshot(), virtual);
});

test("지정가는 ±30% 제한 없이 받지만 호가 단위·양수는 지킨다", () => {
  const market = historical();
  const price = market.snapshot().stocks[0].price; // 36,050
  const high = roundToTick(price * 2);
  const buy = market.placeOrder({ stockId: "samsung", side: "buy", type: "limit", price: high, quantity: 10 });
  assert.equal(buy.order.status, "filled");
  assert.equal(buy.trade.price, stockOf(market.snapshot()).quotes.asks[0][0]); // 매도 1호가로 체결
  const low = roundToTick(price * 0.3);
  assert.equal(market.placeOrder({ stockId: "samsung", side: "buy", type: "limit", price: low, quantity: 1 }).order.status, "pending");
  assert.equal(market.placeOrder({ stockId: "samsung", side: "sell", type: "limit", price: roundToTick(price * 3), quantity: 5 }).order.status, "pending");
  const before = market.snapshot();
  for (const bad of [price + 1, 0, -50, 1.5]) {
    assert.throws(() => market.placeOrder({ stockId: "samsung", side: "buy", type: "limit", price: bad, quantity: 1 }), GameError, String(bad));
  }
  assert.deepEqual(market.snapshot(), before);
  assert.equal(before.equityHistory.at(-1).equity, before.equity); // 체결 뒤 이번 턴 평가금액을 고쳐 쓴다
});

test("다음 달 실제 월봉으로 대기 지정가가 주문 가격에 체결된다", () => {
  const market = historical();
  const next = fullCandles("samsung")[12]; // 2017-01
  const limit = roundToTick((next.low + market.snapshot().stocks[0].price) / 2);
  assert.ok(limit >= next.low);
  market.placeOrder({ stockId: "samsung", side: "buy", type: "limit", price: limit, quantity: 3 });
  market.advanceTurn();
  const game = market.snapshot();
  assert.deepEqual([stockOf(game).holding, stockOf(game).averagePrice, game.trades[0].price, game.orders], [3, limit, limit, []]);
});

test("턴을 넘기면 실제 월봉이 그대로 붙고, 그 달 뉴스는 가격을 바꾸지 않고 공개된다", () => {
  const market = historical();
  for (let turn = 13; turn <= 30; turn += 1) {
    const before = market.snapshot();
    market.advanceTurn();
    const game = market.snapshot();
    assert.equal(game.turn, turn);
    assert.equal(game.scenario.currentDate, fullCandles("samsung")[turn - 1].date);
    for (const stock of game.stocks) {
      assert.deepEqual(stock.candles.at(-1), fullCandles(stock.id)[turn - 1]);
      assert.equal(stock.price, fullCandles(stock.id)[turn - 1].close);
      assert.equal(stock.candles.length, turn);
    }
    const fresh = dataset.news.filter((item) => item.turn === turn).map((item) => item.id).sort();
    assert.deepEqual(game.news.slice(0, fresh.length).map((item) => item.id).sort(), fresh);
    assert.equal(game.news.length, before.news.length + fresh.length);
  }
});

test("12월에는 보유 종목의 연 배당금을 지급한다", () => {
  const market = historical();
  market.placeOrder({ stockId: "samsung", side: "buy", type: "market", quantity: 10 });
  market.placeOrder({ stockId: "hanwhasolutions", side: "buy", type: "market", quantity: 10 }); // 배당률 0
  for (let i = 0; i < 11; i += 1) market.advanceTurn(); // 2017-11
  assert.equal(market.snapshot().totalDividends, 0);
  market.advanceTurn(); // 2017-12
  const game = market.snapshot();
  const perShare = Math.round(fullCandles("samsung")[23].close * 0.032);
  assert.equal(game.scenario.currentDate, "2017-12");
  assert.deepEqual(game.dividends, [{ turn: 24, stockId: "samsung", quantity: 10, perShare, amount: perShare * 10 }]);
  assert.equal(game.totalDividends, perShare * 10);
  assert.equal(game.nextDividendTurn, 36);
  assert.equal(game.scorecard.dividendCount, 1);
  assert.equal(game.equityHistory.at(-1).equity, game.equity);
});

test("역사 리플레이에서는 임의 뉴스·AI 뉴스를 받지 않는다", async () => {
  const market = historical();
  const before = market.snapshot();
  assert.throws(() => market.applyNews(sampleEvent), { name: "GameError", message: "실제 역사 리플레이 모드에서는 임의 뉴스를 추가할 수 없습니다." });
  assert.throws(() => market.applyNews({ ...sampleEvent, stockId: "samsung" }), GameError);
  const desk = new NewsDesk({ market, writer: async () => ({}), chance: 1, random: () => 0, logger: {} });
  assert.equal(desk.afterTurn(), null);
  await assert.rejects(desk.publish(), { name: "GameError", message: "실제 역사 리플레이 모드에서는 임의 AI 뉴스를 발행하지 않습니다." });
  assert.deepEqual(market.snapshot(), before);

  await withServer(async (send) => {
    const state = (await send("GET", "/api/v1/state")).body;
    for (const [path, body] of [["/api/v1/events", sampleEvent], ["/api/v1/news/generate", {}]]) {
      const res = await send("POST", path, body);
      assert.deepEqual([res.status, res.body.ok, res.body.state], [400, false, state]);
    }
    assert.equal((await send("POST", "/api/events", sampleEvent)).status, 400);
  }, market);
});

test("계약 API: 모드 전환, 여러 달 건너뛰기, clampToEnd, 10년 끝까지 리플레이", () =>
  withServer(async (send) => {
    const virtual = (await send("GET", "/api/v1/state")).body;
    assert.deepEqual([virtual.simulationMode, virtual.scenario, virtual.mode], ["virtual", null, "live"]);

    const bad = await send("POST", "/api/v1/mode", { simulationMode: "nope" });
    assert.deepEqual([bad.status, bad.body.ok], [400, false]);
    const switched = await send("POST", "/api/v1/mode", { simulationMode: "historical", seed: SEED });
    assert.deepEqual([switched.body.ok, switched.body.simulationMode], [true, "historical"]);
    assert.ok(switched.body.message);
    const initial = switched.body.state;
    assert.deepEqual([initial.mode, initial.turn, initial.maxTurns, initial.config.priceLimitRatio], ["live", 12, 120, null]);
    assert.deepEqual(initial.stocks[0].dividendMonths, [12]);
    assert.equal(initial.stocks[0].annualDividendYield, 0.032);
    const event = initial.events.find((item) => item.source === "historical");
    assert.deepEqual([event.spoilerFree, event.changePercent, event.sentiment], [true, null, "neutral"]);
    for (const key of ["date", "month", "publisher", "url", "category"]) assert.ok(key in event, key);

    const bought = await send("POST", "/api/v1/orders", { stockId: "samsung", side: "buy", type: "market", quantity: 10 });
    assert.equal(bought.body.trade.date, "2016-12");
    const year = await send("POST", "/api/v1/turns", { count: 12 });
    assert.deepEqual([year.body.ok, year.body.steps, year.body.state.turn, year.body.state.scenario.currentDate], [true, 12, 24, "2017-12"]);
    const expectedNews = dataset.news.filter((item) => item.turn > 12 && item.turn <= 24).length;
    assert.equal(year.body.events.filter((item) => item.source === "historical").length, expectedNews);
    assert.deepEqual(year.body.dividends.map((entry) => [entry.turn, entry.date, entry.stockId, entry.quantity]), [[24, "2017-12", "samsung", 10]]);
    assert.ok(year.body.events.some((item) => item.category === "dividend"));
    assert.equal(year.body.state.equityHistory.length, 13);

    for (const body of [{ count: 0 }, { count: 121 }, { count: 1.5 }, { count: 97 }]) {
      const res = await send("POST", "/api/v1/turns", body);
      assert.deepEqual([res.status, res.body.ok, res.body.state.turn], [400, false, 24], JSON.stringify(body));
    }
    const rest = await send("POST", "/api/v1/turns", { count: 120, clampToEnd: true });
    const end = rest.body.state;
    assert.deepEqual([rest.body.steps, end.turn, end.marketPhase, end.scenario.currentDate], [96, 120, "CLOSED", "2025-12"]);
    assert.equal(end.events.filter((item) => item.source === "historical").length, dataset.news.length);
    assert.equal(end.history.filter((entry) => entry.type === "DIVIDEND").length, 9); // 2017~2025 12월
    assert.equal(end.equityHistory.length, 109);
    assert.equal(end.scorecard.elapsedMonths, 108);
    const after = await send("POST", "/api/v1/turns", { count: 1, clampToEnd: true });
    assert.deepEqual([after.status, after.body.ok], [400, false]);

    const reset = await send("POST", "/api/v1/reset", { seed: SEED });
    assert.deepEqual(reset.body.state, initial); // 모드를 유지한 채 다시 시작
    const back = await send("POST", "/api/v1/reset", { seed: SEED, mode: "virtual" });
    assert.deepEqual(back.body.state, virtual);
  }));

test("기존 /api: reset에서 모드를 고르고 한 번에 최대 120턴까지 넘긴다", () =>
  withServer(async (send) => {
    const reset = await send("POST", "/api/game/reset", { seed: SEED, simulationMode: "historical" });
    assert.deepEqual([reset.body.game.simulationMode, reset.body.game.turn], ["historical", 12]);
    assert.equal((await send("POST", "/api/game/reset", { seed: SEED, simulationMode: "x" })).status, 400);
    assert.deepEqual(await send("POST", "/api/turns", { count: 120 }), { status: 400, body: { error: "남은 턴은 108턴입니다." } });
    assert.equal((await send("POST", "/api/turns", { count: 121 })).status, 400);
    const done = await send("POST", "/api/turns", { count: 108 });
    assert.deepEqual([done.body.game.turn, done.body.game.marketPhase], [120, "CLOSED"]);
  }));

test("성적표: 수익률·CAGR·최대 낙폭·벤치마크·최고/최저 종목", () => {
  const market = historical();
  market.placeOrder({ stockId: "samsung", side: "buy", type: "market", quantity: 50 });
  market.placeOrder({ stockId: "ncsoft", side: "buy", type: "market", quantity: 10 });
  for (let i = 0; i < 24; i += 1) market.advanceTurn();
  market.placeOrder({ stockId: "ncsoft", side: "sell", type: "market", quantity: 4 });
  while (market.remainingTurns() > 0) market.advanceTurn();
  const game = market.snapshot();
  const card = game.scorecard;

  assert.deepEqual([card.initialCash, card.equity, card.totalPnl], [10_000_000, game.equity, game.equity - 10_000_000]);
  assert.equal(card.returnRate, (game.equity - 10_000_000) / 10_000_000);
  assert.deepEqual([card.elapsedTurns, card.elapsedMonths, card.tradeCount], [108, 108, 3]);
  assert.ok(Math.abs(card.cagr - ((game.equity / 10_000_000) ** (12 / 108) - 1)) < 1e-12);
  assert.equal(card.totalFees, game.totalFees);
  assert.equal(card.totalDividends, game.totalDividends);
  assert.equal(card.dividendCount, game.dividends.length);

  let peak = -Infinity, drawdown = 0;
  for (const point of game.equityHistory) {
    peak = Math.max(peak, point.equity);
    drawdown = Math.min(drawdown, (point.equity - peak) / peak);
  }
  assert.equal(card.maxDrawdown, drawdown);
  assert.ok(card.maxDrawdown < 0 && card.maxDrawdown > -1);
  assert.deepEqual(game.equityHistory.map((point) => point.turn), Array.from({ length: 109 }, (_, i) => 12 + i));
  assert.equal(game.equityHistory.at(-1).equity, game.equity);
  assert.equal(game.equityHistory.at(-1).date, "2025-12");

  const benchmark = dataset.stocks.reduce((sum, stock) => sum + stock.candles[119].close / stock.candles[11].close - 1, 0) / 10;
  assert.ok(Math.abs(card.benchmarkReturnRate - benchmark) < 1e-12);

  assert.deepEqual(card.stockBreakdown.map((item) => item.stockId).sort(), ["ncsoft", "samsung"]);
  for (const item of card.stockBreakdown) {
    assert.equal(item.totalContribution, item.realizedPnl + item.unrealizedPnl + item.dividends);
  }
  assert.ok(card.stockBreakdown[0].totalContribution >= card.stockBreakdown[1].totalContribution);
  assert.deepEqual([card.bestStock, card.worstStock], [card.stockBreakdown[0], card.stockBreakdown[1]]);
  assert.equal(card.bestStock.stockId, "samsung");
  const ncsoft = card.stockBreakdown.find((item) => item.stockId === "ncsoft");
  assert.equal(ncsoft.realizedPnl, game.trades.find((trade) => trade.side === "sell").realizedProfit);
  assert.equal(card.realizedPnl, ncsoft.realizedPnl);
});

test("거래가 없으면 성적표의 최고/최저 종목은 null이고 낙폭은 0이다", () => {
  const market = historical();
  market.advanceTurn();
  const card = market.snapshot().scorecard;
  assert.deepEqual([card.bestStock, card.worstStock, card.stockBreakdown, card.maxDrawdown, card.cagr], [null, null, [], 0, 0]);
});
