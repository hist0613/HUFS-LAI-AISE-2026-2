import assert from "node:assert/strict";
import test from "node:test";
import { createApp } from "./app.mjs";
import { Market } from "./market.mjs";

const order = { stockId: "samsong", side: "buy", type: "market", quantity: 1 };

test("30턴이 끝나면 장마감하고 대기 주문은 만료된다", () => {
  const market = new Market({ seed: 2026 });
  market.placeOrder({ ...order, type: "limit", price: 40_000 });
  for (let i = 0; i < 21; i += 1) market.advanceTurn();
  assert.deepEqual([market.snapshot().turn, market.snapshot().marketPhase, market.remainingTurns()], [29, "OPEN", 1]);
  market.advanceTurn();
  const game = market.snapshot();
  assert.deepEqual([game.turn, game.maxTurns, game.marketPhase, game.orders], [30, 30, "CLOSED", []]);
  assert.equal(game.availableCash, game.cash);
  assert.equal(market.remainingTurns(), 0);
});

test("장마감 뒤에는 턴·주문·뉴스를 거절하고 다시 시작하면 열린다", () => {
  const market = new Market({ seed: 2026 });
  for (let i = 0; i < 22; i += 1) market.advanceTurn();
  const closed = market.snapshot();
  for (const action of [
    () => market.advanceTurn(),
    () => market.placeOrder(order),
    () => market.applyNews({ headline: "장마감 뉴스", stockId: "samsong", changePercent: 1 }),
  ]) assert.throws(action, /라운드가 종료/);
  assert.deepEqual(market.snapshot(), closed);
  market.reset({ seed: 2026 });
  assert.deepEqual([market.snapshot().turn, market.snapshot().marketPhase], [8, "OPEN"]);
});

test("API: 남은 턴보다 많이 넘기면 거절하고, 장마감은 계약 결과로 알린다", async () => {
  const server = createApp({ market: new Market({ seed: 2026 }) }).listen(0);
  await new Promise((resolve) => server.once("listening", resolve));
  const base = `http://localhost:${server.address().port}`;
  const post = async (path, body) => {
    const res = await fetch(base + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body ?? {}) });
    return { status: res.status, body: await res.json() };
  };
  try {
    assert.deepEqual(await post("/api/turns", { count: 23 }), { status: 400, body: { error: "남은 턴은 22턴입니다." } });
    assert.equal((await post("/api/turns", { count: 21 })).body.game.turn, 29);
    const last = await post("/api/v1/turns");
    assert.deepEqual([last.body.ok, last.body.state.turn, last.body.state.maxTurns, last.body.state.marketPhase], [true, 30, 30, "CLOSED"]);
    const after = await post("/api/v1/turns");
    assert.deepEqual([after.status, after.body.ok, after.body.state.turn], [400, false, 30]);
    assert.match(after.body.message, /라운드가 종료/);
    assert.equal((await post("/api/v1/reset", { seed: 2026 })).body.state.marketPhase, "OPEN");
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
});
