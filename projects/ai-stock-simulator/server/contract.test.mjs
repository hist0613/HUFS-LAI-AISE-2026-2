import assert from "node:assert/strict";
import test from "node:test";
import { createApp } from "./app.mjs";
import { Market } from "./market.mjs";
import { isOnTick } from "./ticks.mjs";
import { createMockAdapter } from "../ui/mock-adapter.mjs";

// 서버에 아직 없는 규칙의 필드. 규칙을 추가하면 여기서 지운다.
const NOT_YET = [];
const assertSameKeys = (actual, expected, name) => assert.deepEqual(
  Object.keys(expected).filter((key) => !(key in actual) && !NOT_YET.includes(key)), [], `${name}에 없는 필드`);
const buy = { stockId: "samsong", side: "buy", type: "market", quantity: 2 };

async function withServer(fn) {
  const market = new Market({ seed: 2026 });
  const server = createApp({ market }).listen(0);
  await new Promise((resolve) => server.once("listening", resolve));
  const send = async (method, path, body) => {
    const res = await fetch(`http://localhost:${server.address().port}/api/v1${path}`, {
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

test("상태는 화면 계약(mock-adapter)과 같은 필드를 갖고 호가는 [가격, 잔량]이다", () =>
  withServer(async (send) => {
    await send("POST", "/orders", buy);
    await send("POST", "/orders", { ...buy, type: "limit", price: 40_000, quantity: 1 });
    for (let i = 0; i < 10; i += 1) await send("POST", "/turns"); // 10·15턴 배당
    const { body: state } = await send("GET", "/state");
    const mock = createMockAdapter().getState();
    const mockTrade = mock.history.find((entry) => entry.type === "BUY");
    for (const [actual, expected, name] of [
      [state, mock, "state"], [state.config, mock.config, "config"], [state.account, mock.account, "account"],
      [state.stocks[0], mock.stocks[0], "stock"], [state.stocks[0].candles[0], mock.stocks[0].candles[0], "candle"],
      [state.history.find((entry) => entry.type === "BUY"), mockTrade, "trade"],
      [state.history.find((entry) => entry.type === "DIVIDEND"), mockTrade, "dividend"],
      [state.events[0], mock.events[0], "event"],
    ]) assertSameKeys(actual, expected, name);
    assert.equal(state.mode, "live");
    assert.equal(state.openOrders[0].status, "OPEN");
    assert.equal(state.history[0].type, "DIVIDEND");
    assert.equal(state.account.equity, state.account.cash + state.account.holdingsValue);
    for (const { book, candles } of state.stocks) {
      assert.equal(book.bids[0][0], candles.at(-1).close);
      const prices = [...book.asks].reverse().concat(book.bids).map(([price]) => price);
      prices.forEach((price, i) => assert.ok(isOnTick(price) && (i === 0 || price < prices[i - 1])));
    }
  }));

test("주문은 FILLED·OPEN 결과를 주고, 취소는 문자열 주문 ID로 한다", () =>
  withServer(async (send) => {
    const filled = await send("POST", "/orders", buy);
    assert.equal(filled.status, 201);
    assert.deepEqual([filled.body.ok, filled.body.code, filled.body.order], [true, "FILLED", null]);
    assert.deepEqual([filled.body.trade.type, filled.body.trade.price, filled.body.trade.netAmount], ["BUY", 50_100, 100_215]);

    const open = await send("POST", "/orders", { ...buy, side: "sell", type: "limit", price: 60_000 });
    assert.equal(open.body.code, "OPEN");
    assert.equal(typeof open.body.order.id, "string");
    assert.equal(open.body.state.stocks[0].reservedHolding, 2);

    const cancelled = await send("DELETE", `/orders/${open.body.order.id}`);
    assert.equal(cancelled.body.ok, true);
    assert.deepEqual(cancelled.body.state.openOrders, []);
    assert.equal(cancelled.body.state.stocks[0].reservedHolding, 0);
  }));

test("규칙 위반은 ok: false로 거절하고 상태를 바꾸지 않는다", () =>
  withServer(async (send) => {
    const before = (await send("GET", "/state")).body;
    for (const order of [{ ...buy, quantity: 21 }, { ...buy, side: "sell" }, { ...buy, stockId: "unknown" }]) {
      const res = await send("POST", "/orders", order);
      assert.deepEqual([res.status, res.body.ok, res.body.state], [400, false, before]);
      assert.ok(res.body.message);
    }
    const missing = await send("DELETE", "/orders/999");
    assert.deepEqual([missing.status, missing.body.ok], [404, false]);
  }));

test("턴 결과에 체결된 지정가 주문·배당이 담기고, 다시 시작하면 처음 상태가 된다", () =>
  withServer(async (send, market) => {
    const initial = (await send("GET", "/state")).body;
    await send("POST", "/orders", buy);
    for (let i = 0; i < 11; i += 1) await send("POST", "/turns"); // 19턴
    const current = (await send("GET", "/state")).body.stocks[0].candles.at(-1).close;
    await send("POST", "/orders", { ...buy, type: "limit", price: current - 1_000, quantity: 1 });
    market.random.normal = () => -10; // 다음 턴 가격을 크게 내려 지정가에 닿게 한다
    const { body } = await send("POST", "/turns");
    assert.equal(body.state.turn, 20); // 삼송전자 배당 턴. 이번 턴에 체결된 1주까지 3주에 지급한다
    assert.deepEqual(body.filledOrders.map((order) => order.status), ["FILLED"]);
    const perShare = Math.round(body.state.stocks[0].candles.at(-1).close * 0.004);
    assert.deepEqual(body.dividends.map((entry) => [entry.quantity, entry.netAmount]), [[3, perShare * 3]]);
    assert.ok(body.events.some((event) => event.category === "dividend"));

    const reset = await send("POST", "/reset", { seed: 2026 });
    assert.deepEqual([reset.body.ok, reset.body.state], [true, initial]);
  }));

test("종목 10개의 ID·코드·이름·업종·시작가가 화면 데모와 같다", () =>
  withServer(async (send) => {
    const pick = (stocks) => stocks.map(({ id, code, name, sector }) => ({ id, code, name, sector }));
    const { body: state } = await send("GET", "/state");
    const mock = createMockAdapter().getState();
    assert.equal(state.stocks.length, 10);
    assert.deepEqual(pick(state.stocks), pick(mock.stocks));
    assert.deepEqual(state.stocks.map((stock) => stock.candles.at(-1).close), mock.stocks.map((stock) => stock.candles[0].open));
  }));

test("뉴스 계약은 가격과 구독 상태를 갱신하고 잘못된 뉴스와 장마감 요청은 거부한다", () =>
  withServer(async (send, market) => {
    const before = (await send("GET", "/state")).body;
    const event = { stockId: "samsong", headline: "[예제] 신규 계약", changePercent: 2 };
    const applied = await send("POST", "/events", event);
    assert.equal(applied.status, 201);
    assert.equal(applied.body.ok, true);
    assert.ok(applied.body.state.stocks[0].candles.at(-1).close > before.stocks[0].candles.at(-1).close);
    assert.equal(applied.body.state.events[0].headline, event.headline);
    const invalid = await send("POST", "/events", { ...event, stockId: "missing" });
    assert.equal(invalid.body.ok, false);
    assert.deepEqual(invalid.body.state, applied.body.state);
    while (market.remainingTurns() > 0) market.advanceTurn();
    const closed = (await send("GET", "/state")).body;
    const rejected = await send("POST", "/events", event);
    assert.equal(rejected.body.ok, false);
    assert.deepEqual(rejected.body.state, closed);
  }));
