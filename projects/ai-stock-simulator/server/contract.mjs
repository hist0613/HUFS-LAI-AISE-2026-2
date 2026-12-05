// 서버 시장 상태를 화면 어댑터 계약 1.0.0 모양으로 바꾼다.
// 계약의 기준 구현은 ui/mock-adapter.mjs다. 서버 규칙은 그대로 두고 응답 모양만 맞춘다.
import { DIVIDEND_INTERVAL, DIVIDEND_PER_SHARE } from "./market.mjs";
import { tickSize } from "./ticks.mjs";

export const CONTRACT_VERSION = "1.0.0";

// 화면에 보여 줄 종목 코드와 업종 (mock-adapter와 같은 값)
const STOCK_INFO = {
  samsong: { code: "S00001", sector: "반도체" },
  hanbit: { code: "S00002", sector: "물류" },
};

const tickUp = (price) => price + tickSize(price);
const tickDown = (price) => Math.max(1, price - tickSize(price - 1));
const sentiment = (change) => change > 0 ? "positive" : change < 0 ? "negative" : "neutral";

// 서버 호가는 잔량만 있으므로 가격을 붙인다. 매수 1호가 = 현재가, 매도 1호가 = 한 호가 위.
function toBook(stock) {
  let ask = stock.price, bid = tickUp(stock.price);
  return {
    asks: stock.book.asks.map((size) => [(ask = tickUp(ask)), size]),
    bids: stock.book.bids.map((size) => [(bid = tickDown(bid)), size]),
  };
}

function toStock(stock) {
  const perShare = DIVIDEND_PER_SHARE[stock.id] ?? 0;
  return {
    id: stock.id,
    code: STOCK_INFO[stock.id]?.code ?? stock.id.toUpperCase(),
    name: stock.name,
    sector: STOCK_INFO[stock.id]?.sector ?? "",
    // 서버 배당은 주당 고정 금액이라, 화면 표시용으로 현재가 대비 비율로 바꾼다.
    dividendYield: perShare > 0 ? Math.round(perShare / stock.price * 10_000) / 10_000 : 0,
    dividendEveryTurns: perShare > 0 ? DIVIDEND_INTERVAL : 0,
    holding: stock.holding,
    reservedHolding: stock.holding - stock.availableQuantity,
    averagePrice: stock.averagePrice,
    candles: stock.candles,
    book: toBook(stock),
  };
}

// 체결과 배당을 한 목록으로 합친다 (최신이 앞).
// 같은 턴에서는 배당이 턴 시작에 먼저 지급되므로 체결이 더 최신이다.
function toHistory(game, nameOf) {
  const trades = game.trades.map((trade) => ({
    id: `trade-${trade.id}`, turn: trade.turn, type: trade.side.toUpperCase(),
    stockId: trade.stockId, stockName: nameOf(trade.stockId), price: trade.price, quantity: trade.quantity,
    gross: trade.amount, fee: trade.fee, tax: trade.tax, netAmount: trade.netAmount, realizedPnl: trade.realizedProfit,
  }));
  const dividends = game.dividends.map((item) => ({
    id: `dividend-${item.turn}-${item.stockId}`, turn: item.turn, type: "DIVIDEND",
    stockId: item.stockId, stockName: nameOf(item.stockId), price: item.perShare, quantity: item.quantity,
    gross: item.amount, fee: 0, tax: 0, netAmount: item.amount, realizedPnl: 0,
  }));
  return [...trades, ...dividends].sort((a, b) => b.turn - a.turn || (a.type === "DIVIDEND") - (b.type === "DIVIDEND"));
}

// 뉴스와 배당 지급을 화면의 시장 이벤트 목록으로 만든다 (최신이 앞).
function toEvents(game, stockOf) {
  const news = game.news.map((item) => ({
    id: `news-${item.id}`, turn: item.turn, category: "company",
    stockId: item.stockId, stockName: stockOf(item.stockId)?.name ?? null, sector: STOCK_INFO[item.stockId]?.sector ?? null,
    headline: item.headline, summary: "", changePercent: item.changePercent, sentiment: sentiment(item.changePercent),
  }));
  const dividends = game.dividends.map((item) => ({
    id: `dividend-${item.turn}-${item.stockId}`, turn: item.turn, category: "dividend",
    stockId: item.stockId, stockName: stockOf(item.stockId)?.name ?? null, sector: STOCK_INFO[item.stockId]?.sector ?? null,
    headline: `${stockOf(item.stockId)?.name ?? item.stockId} 배당금 지급`,
    summary: `주당 ${item.perShare.toLocaleString("ko-KR")}원을 지급했습니다.`, changePercent: 0, sentiment: "neutral",
  }));
  return [...dividends, ...news].sort((a, b) => b.turn - a.turn);
}

// market.snapshot() 결과를 화면 계약의 상태로 바꾼다.
export function toContractState(game) {
  const stockOf = (id) => game.stocks.find((stock) => stock.id === id);
  const nameOf = (id) => stockOf(id)?.name ?? id;
  const holdingsCost = game.stocks.reduce((sum, stock) => sum + stock.averagePrice * stock.holding, 0);
  const holdingsValue = game.stocks.reduce((sum, stock) => sum + stock.price * stock.holding, 0);
  return {
    mode: "live",
    contractVersion: CONTRACT_VERSION,
    turn: game.turn,
    maxTurns: null, // 서버는 아직 라운드 종료 규칙이 없다
    marketPhase: "OPEN",
    config: { initialCash: game.initialCash, ...game.config },
    stocks: game.stocks.map(toStock),
    account: {
      initialCash: game.initialCash,
      cash: game.cash,
      realizedPnl: game.realizedPnl,
      totalDividends: game.totalDividends,
      totalFees: game.totalFees,
      reservedCash: game.cash - game.availableCash,
      holdingsCost,
      holdingsValue,
      availableCash: game.availableCash,
      equity: game.equity,
      unrealizedPnl: holdingsValue - holdingsCost,
      totalPnl: game.profit,
      returnRate: game.profit / game.initialCash,
    },
    openOrders: game.orders.map((order) => ({
      id: String(order.id), turn: order.turn, stockId: order.stockId, stockName: nameOf(order.stockId),
      side: order.side, type: order.type, price: order.price, quantity: order.quantity,
      reservedAmount: order.reservedAmount, status: "OPEN",
    })),
    history: toHistory(game, nameOf),
    events: toEvents(game, stockOf),
  };
}
