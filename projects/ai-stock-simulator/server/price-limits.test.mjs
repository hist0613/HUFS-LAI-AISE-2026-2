import assert from "node:assert/strict";
import test from "node:test";
import { Market } from "./market.mjs";
import { isOnTick, priceLimits } from "./ticks.mjs";
import { priceLimits as uiPriceLimits } from "../ui/utils.mjs";

const news = (changePercent) => ({ headline: "가격 제한폭 시험", stockId: "samsong", changePercent });
const samsong = (market) => market.snapshot().stocks[0];

test("상·하한가 계산은 화면(ui/utils.mjs)과 같다", () => {
  for (let base = 1; base < 700_000; base += 977) {
    assert.deepEqual(priceLimits(base, 0.3), uiPriceLimits(base, 0.3), String(base));
  }
  assert.deepEqual(priceLimits(50_000, 0.3), { lower: 35_000, upper: 65_000 });
});

test("뉴스와 턴 진행의 가격은 이전 종가 기준 ±30% 안에 머문다", () => {
  const market = new Market({ seed: 2026 });
  const { lower, upper } = priceLimits(samsong(market).previousClose, 0.3);
  market.applyNews(news(50));
  assert.equal(samsong(market).price, upper);
  assert.equal(samsong(market).candles.at(-1).high, upper);
  market.applyNews(news(-90));
  assert.equal(samsong(market).price, lower);
  market.random.normal = () => 10; // 최대 변동을 계속 준다
  for (let i = 0; i < 15; i += 1) market.advanceTurn();
  for (const stock of market.snapshot().stocks) {
    stock.candles.slice(1).forEach((candle, i) => {
      const { lower, upper } = priceLimits(stock.candles[i].close, 0.3);
      for (const key of ["open", "high", "low", "close"]) assert.ok(candle[key] >= lower && candle[key] <= upper, key);
    });
  }
});

test("가격 제한폭 밖의 지정가는 거절하고 경계 가격은 받는다", () => {
  const market = new Market({ seed: 2026 });
  const { lower, upper } = priceLimits(samsong(market).previousClose, 0.3);
  market.placeOrder({ stockId: "samsong", side: "buy", type: "market", quantity: 1 });
  const before = market.snapshot();
  for (const [side, price] of [["buy", lower - 50], ["sell", upper + 100]]) {
    assert.throws(() => market.placeOrder({ stockId: "samsong", side, type: "limit", price, quantity: 1 }), /가격 제한폭/);
  }
  assert.deepEqual(market.snapshot(), before);
  assert.equal(market.placeOrder({ stockId: "samsong", side: "buy", type: "limit", price: lower, quantity: 1 }).order.status, "pending");
  assert.equal(market.placeOrder({ stockId: "samsong", side: "sell", type: "limit", price: upper, quantity: 1 }).order.status, "pending");
});

test("호가는 [가격, 잔량] 5단계이고 상한가에서도 범위 안의 서로 다른 가격이다", () => {
  const market = new Market({ seed: 2026 });
  const check = ({ quotes, book, previousClose }) => {
    const { lower, upper } = priceLimits(previousClose, 0.3);
    const prices = [...quotes.asks].reverse().concat(quotes.bids).map(([price]) => price);
    assert.equal(prices.length, 10);
    prices.forEach((price, i) => assert.ok(isOnTick(price) && price >= lower && price <= upper && (!i || price < prices[i - 1])));
    assert.deepEqual(book.asks, quotes.asks.map(([, size]) => size)); // 기존 /api/game 모양 유지
  };
  check(samsong(market));
  assert.equal(samsong(market).quotes.bids[0][0], samsong(market).price);
  market.applyNews(news(50)); // 상한가
  check(samsong(market));
  assert.equal(samsong(market).quotes.asks[4][0], priceLimits(samsong(market).previousClose, 0.3).upper);
});
