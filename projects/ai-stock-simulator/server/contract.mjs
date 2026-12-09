// 서버 시장 상태를 화면 어댑터 계약 1.0.0 모양으로 바꾼다.
// 계약의 기준 구현은 ui/mock-adapter.mjs다. 서버 규칙은 그대로 두고 응답 모양만 맞춘다.

export const CONTRACT_VERSION = "1.0.0";

const sentiment = (change) => change > 0 ? "positive" : change < 0 ? "negative" : "neutral";
const isHistoricalNews = (item) => item.source === "historical" || Boolean(item.spoilerFree);
const dateDesc = (a, b) => (a.date && b.date ? (a.date < b.date ? 1 : a.date > b.date ? -1 : 0) : 0);

// 역사 리플레이의 턴 번호를 "YYYY-MM"으로 바꾼다. 가상 시장은 null이다.
function dateOfTurnFor(game) {
  const start = game.scenario?.startDate;
  if (!start) return () => null;
  const [year, month] = start.split("-").map(Number);
  return (turn) => {
    const index = year * 12 + (month - 1) + (turn - 1);
    return `${Math.floor(index / 12)}-${String(index % 12 + 1).padStart(2, "0")}`;
  };
}

function toStock(stock) {
  return {
    id: stock.id,
    code: stock.code,
    name: stock.name,
    sector: stock.sector,
    dividendYield: stock.dividendYield,
    dividendEveryTurns: stock.dividendEveryTurns,
    ...(stock.annualDividendYield === undefined ? {} : { annualDividendYield: stock.annualDividendYield }),
    ...(stock.dividendMonths === undefined ? {} : { dividendMonths: stock.dividendMonths }),
    holding: stock.holding,
    reservedHolding: stock.holding - stock.availableQuantity,
    averagePrice: stock.averagePrice,
    candles: stock.candles,
    book: stock.quotes,
  };
}

// 체결과 배당을 한 목록으로 합친다 (최신이 앞).
// 같은 턴에서는 배당이 턴 시작에 먼저 지급되므로 체결이 더 최신이다.
function toHistory(game, nameOf) {
  const dateOfTurn = dateOfTurnFor(game);
  const trades = game.trades.map((trade) => ({
    id: `trade-${trade.id}`, turn: trade.turn, date: dateOfTurn(trade.turn), type: trade.side.toUpperCase(),
    stockId: trade.stockId, stockName: nameOf(trade.stockId), price: trade.price, quantity: trade.quantity,
    gross: trade.amount, fee: trade.fee, tax: trade.tax, netAmount: trade.netAmount, realizedPnl: trade.realizedProfit,
  }));
  const dividends = game.dividends.map((item) => ({
    id: `dividend-${item.turn}-${item.stockId}`, turn: item.turn, date: dateOfTurn(item.turn), type: "DIVIDEND",
    stockId: item.stockId, stockName: nameOf(item.stockId), price: item.perShare, quantity: item.quantity,
    gross: item.amount, fee: 0, tax: 0, netAmount: item.amount, realizedPnl: 0,
  }));
  return [...trades, ...dividends].sort((a, b) => b.turn - a.turn || (a.type === "DIVIDEND") - (b.type === "DIVIDEND"));
}

// 뉴스와 배당 지급을 화면의 시장 이벤트 목록으로 만든다 (최신이 앞).
// 역사 뉴스는 실제 기사 정보(날짜·언론사·링크)를 싣고, 주가 영향은 미리 알려 주지 않는다 (spoilerFree).
function toEvents(game, stockOf) {
  const news = game.news.map((item) => {
    const base = {
      id: `news-${item.id}`, turn: item.turn, category: "company",
      stockId: item.stockId, stockName: stockOf(item.stockId)?.name ?? null, sector: stockOf(item.stockId)?.sector ?? null,
      headline: item.headline, summary: item.summary ?? "", source: item.source ?? "manual",
      changePercent: item.changePercent, sentiment: sentiment(item.changePercent),
    };
    if (!isHistoricalNews(item)) return base;
    return {
      ...base,
      category: item.category ?? "company",
      date: item.date ?? null,
      month: item.month ?? null,
      publisher: item.publisher ?? null,
      url: item.url ?? null,
      spoilerFree: Boolean(item.spoilerFree),
      changePercent: item.spoilerFree ? null : item.changePercent,
      sentiment: item.spoilerFree ? "neutral" : sentiment(item.changePercent),
    };
  });
  const dateOfTurn = dateOfTurnFor(game);
  const dividends = game.dividends.map((item) => ({
    id: `dividend-${item.turn}-${item.stockId}`, turn: item.turn, category: "dividend",
    stockId: item.stockId, stockName: stockOf(item.stockId)?.name ?? null, sector: stockOf(item.stockId)?.sector ?? null,
    headline: `${stockOf(item.stockId)?.name ?? item.stockId} 배당금 지급`,
    summary: `주당 ${item.perShare.toLocaleString("ko-KR")}원을 지급했습니다.`, changePercent: 0, sentiment: "neutral",
    ...(game.scenario ? { date: dateOfTurn(item.turn) } : {}),
  }));
  return [...dividends, ...news].sort((a, b) => b.turn - a.turn || dateDesc(a, b));
}

// market.snapshot() 결과를 화면 계약의 상태로 바꾼다.
export function toContractState(game) {
  const stockOf = (id) => game.stocks.find((stock) => stock.id === id);
  const nameOf = (id) => stockOf(id)?.name ?? id;
  const holdingsCost = game.stocks.reduce((sum, stock) => sum + stock.averagePrice * stock.holding, 0);
  const holdingsValue = game.stocks.reduce((sum, stock) => sum + stock.price * stock.holding, 0);
  return {
    mode: "live",
    simulationMode: game.simulationMode,
    scenario: game.scenario,
    contractVersion: CONTRACT_VERSION,
    turn: game.turn,
    maxTurns: game.maxTurns,
    marketPhase: game.marketPhase,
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
    equityHistory: game.equityHistory,
    scorecard: game.scorecard,
  };
}
