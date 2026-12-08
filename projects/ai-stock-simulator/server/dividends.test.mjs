import assert from "node:assert/strict";
import test from "node:test";
import { Market } from "./market.mjs";
import { roundToTick } from "./ticks.mjs";

// 삼송전자: 배당률 0.4%, 5턴마다. 게임은 8턴에서 시작하므로 첫 지급은 10턴이다.
const buy = (market, quantity = 2, stockId = "samsong") =>
  market.placeOrder({ stockId, side: "buy", type: "market", quantity });
const advance = (market, count) => {
  for (let i = 0; i < count; i += 1) market.advanceTurn();
};
const samsong = (market) => market.snapshot().stocks.find((stock) => stock.id === "samsong");

test("주기 턴이 끝날 때 주당 (종가 × 배당률)을 지급하고 자산에는 현금으로 한 번 반영한다", () => {
  const market = new Market({ seed: 2026 });
  buy(market);
  assert.equal(market.snapshot().nextDividendTurn, 9); // 모든 종목 중 가장 빠른 새봄바이오(9턴마다)
  advance(market, 1);
  assert.equal(market.snapshot().totalDividends, 0); // 9턴은 삼송전자 지급 턴이 아니다
  const cash = market.cash;
  advance(market, 1);
  const game = market.snapshot();
  const perShare = Math.round(samsong(market).price * 0.004);
  assert.ok(perShare > 0);
  assert.deepEqual(game.dividends, [{ turn: 10, stockId: "samsong", quantity: 2, perShare, amount: perShare * 2 }]);
  assert.equal(game.cash, cash + perShare * 2);
  assert.equal(game.totalDividends, perShare * 2);
  assert.equal(game.equity, game.cash + samsong(market).price * 2);
  market.applyNews({ headline: "후속 뉴스", stockId: "samsong", changePercent: 0 });
  assert.equal(market.cash, game.cash); // 뉴스·조회로는 다시 지급하지 않는다
  advance(market, 5);
  assert.deepEqual(market.snapshot().dividends.map((item) => item.turn), [15, 10]);
});

test("종목마다 자기 주기에만 지급하고, 미보유·전량 매도 종목에는 지급하지 않는다", () => {
  const market = new Market({ seed: 2026 });
  buy(market, 1, "hanbit"); // 4턴마다
  buy(market, 1);
  market.placeOrder({ stockId: "samsong", side: "sell", type: "market", quantity: 1 });
  advance(market, 8); // 9~16턴
  const paid = market.snapshot().dividends.map(({ turn, stockId }) => `${turn}:${stockId}`);
  assert.deepEqual(paid, ["16:hanbit", "12:hanbit"]);
});

test("지급 턴이 끝날 때의 보유량 기준: 그 턴의 지정가 체결을 반영하고 매도 대기 주식도 포함한다", () => {
  // [지정가 주문, 10턴 가격 방향, 배당 수량(없으면 null)]
  for (const [side, offset, move, quantity] of [
    ["buy", -1_000, -10, 4], // 10턴에 2주 더 체결 → 4주
    ["sell", 1_000, 10, null], // 10턴에 2주 모두 매도 체결 → 배당 없음
    ["sell", 50_000, 0, 2], // 체결되지 않은 매도 대기 → 2주 그대로 지급
  ]) {
    const market = new Market({ seed: 2026 });
    buy(market);
    advance(market, 1); // 9턴
    market.placeOrder({ stockId: "samsong", side, type: "limit", price: roundToTick(samsong(market).price + offset), quantity: 2 });
    market.random.normal = () => move;
    advance(market, 1); // 10턴 (지급 턴)
    assert.equal(market.snapshot().dividends[0]?.quantity ?? null, quantity, `${side} ${offset}`);
  }
});

test("여러 종목의 배당 누적액은 내역 합과 같고 새 게임에서 초기화한다", () => {
  const market = new Market({ seed: 2026 });
  const initial = market.snapshot();
  for (const stock of initial.stocks) buy(market, 1, stock.id);
  advance(market, 20);
  const game = market.snapshot();
  assert.ok(game.dividends.length > 0 && game.dividends.length <= 50);
  assert.equal(game.totalDividends, game.dividends.reduce((sum, item) => sum + item.amount, 0));
  market.reset({ seed: 2026 });
  assert.deepEqual(market.snapshot(), initial);
});
