// PR #88 데모와 같은 게임용 비용. 실제 시장의 세율 안내가 아니다.
export const TRADING_COSTS = Object.freeze({ commissionRate: 0.00015, sellTaxRate: 0.0018 });

export function calculateTradingCost(side, price, quantity) {
  const amount = price * quantity;
  const fee = Math.round(amount * TRADING_COSTS.commissionRate);
  const tax = side === "sell" ? Math.round(amount * TRADING_COSTS.sellTaxRate) : 0;
  const netAmount = side === "buy" ? amount + fee : Math.max(0, amount - fee - tax);
  if (![amount, fee, tax, netAmount].every(Number.isSafeInteger)) {
    throw new RangeError("주문 금액이 안전한 정수 범위를 벗어났습니다.");
  }
  return { amount, fee, tax, netAmount };
}
