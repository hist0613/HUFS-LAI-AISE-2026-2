import assert from "node:assert/strict";
import test from "node:test";
import { Market } from "./market.mjs";
import { calculateTradingCost } from "./trading-costs.mjs";

const order = (side, quantity, extra = {}) => ({ stockId: "samsong", side, quantity, type: "market", ...extra });

test("원 단위 비용 반올림과 최우선 호가 왕복 거래의 현금·손익", () => {
  assert.deepEqual(calculateTradingCost("buy", 50_000, 1), { amount: 50_000, fee: 7, tax: 0, netAmount: 50_007 });
  const market = new Market({ seed: 2026 });
  const buy = market.placeOrder(order("buy", 2)).trade;
  const sell = market.placeOrder(order("sell", 2)).trade;
  assert.equal(buy.netAmount, 100_215); // 매도 1호가 50,100에 매수
  assert.deepEqual([sell.amount, sell.fee, sell.tax, sell.netAmount], [100_000, 15, 180, 99_805]); // 매수 1호가 50,000
  const game = market.snapshot();
  assert.equal(game.cash, 999_590);
  assert.equal(game.totalFees, 210);
  assert.equal(game.profit, -410); // 비용 210원 + 호가 차이 200원
  assert.equal(sell.realizedProfit, -200); // 기존 필드는 비용 차감 전 매매 차익
  market.reset({ seed: 2026 });
  assert.equal(market.snapshot().totalFees, 0);
  assert.equal(market.snapshot().cash, 1_000_000);
});

test("원금만 살 수 있는 주문과 안전 범위 초과는 상태 변경 없이 거절", () => {
  const market = new Market({ seed: 2026 });
  const before = market.snapshot();
  assert.throws(() => market.placeOrder(order("buy", 20)), /현금/);
  assert.deepEqual(market.snapshot(), before);
  assert.throws(() => market.placeOrder(order("buy", Number.MAX_SAFE_INTEGER)), /안전한 정수/);
  assert.deepEqual(market.snapshot(), before);
});

test("복수 지정가 예약은 수수료를 포함하고 취소·체결 시 한 번만 차감", () => {
  const market = new Market({ seed: 2026 });
  const first = market.placeOrder(order("buy", 10, { type: "limit", price: 47_000 })).order;
  const second = market.placeOrder(order("buy", 10, { type: "limit", price: 40_000 })).order;
  assert.equal(first.reservedAmount, 470_071);
  assert.equal(market.snapshot().availableCash, 129_869);
  assert.equal(market.snapshot().totalFees, 0);
  const before = market.snapshot();
  assert.throws(() => market.placeOrder(order("buy", 3)), /현금/);
  assert.deepEqual(market.snapshot(), before);
  market.cancelOrder(second.id);
  assert.equal(market.snapshot().availableCash, 529_929);
  market.applyNews({ headline: "가격 하락", stockId: "samsong", changePercent: -10 });
  const game = market.snapshot();
  assert.equal(game.orders.length, 0);
  assert.equal(game.cash, 529_929);
  assert.equal(game.availableCash, game.cash);
  assert.equal(game.totalFees, 71);
  assert.equal(game.trades[0].netAmount, 470_071);
});

test("대기 매도는 체결 때 비용을 차감하고 누적 비용은 내역 50건 밖에도 유지", () => {
  const market = new Market({ seed: 2026 });
  market.placeOrder(order("buy", 2));
  market.placeOrder(order("sell", 2, { type: "limit", price: 55_000 }));
  assert.equal(market.snapshot().totalFees, 15);
  market.applyNews({ headline: "가격 상승", stockId: "samsong", changePercent: 10 });
  const sale = market.snapshot().trades[0];
  assert.equal(sale.tax, 198);
  let total = market.snapshot().totalFees;
  for (let i = 0; i < 30; i++) {
    for (const side of ["buy", "sell"]) {
      const { trade } = market.placeOrder(order(side, 1));
      total += trade.fee + trade.tax;
    }
  }
  assert.equal(market.snapshot().trades.length, 50);
  assert.equal(market.snapshot().totalFees, total);
});
