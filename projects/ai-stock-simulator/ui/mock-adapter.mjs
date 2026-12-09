import { currentCandle, currentPrice, previousClose, estimateOrder, isValidTick, priceLimits, tick, tickDown, tickUp, won } from "./utils.mjs";

const config = { initialCash: 1_000_000, commissionRate: 0.00015, sellTaxRate: 0.0018, priceLimitRatio: 0.30 };
// id, display code, issuer, sector, opening price, yield per payout, payout interval
const listings = [
  ["samsong", "S00001", "삼송전자", "반도체", 50_000, 0.004, 5],
  ["hanbit", "S00002", "한빛물류", "물류", 20_000, 0.006, 4],
  ["saebom", "S00003", "새봄바이오", "바이오", 73_000, 0.002, 9],
  ["ieum", "S00004", "이음네트웍스", "플랫폼", 35_500, 0.003, 8],
  ["mirae", "S00005", "미래모터스", "자동차", 112_000, 0.005, 6],
  ["nuri", "S00006", "누리금융", "금융", 16_300, 0.009, 4],
  ["haesol", "S00007", "해솔에너지", "에너지", 43_000, 0.007, 6],
  ["dalgil", "S00008", "달길게임즈", "게임", 27_800, 0.002, 8],
  ["garam", "S00009", "가람항공", "항공", 8_220, 0.003, 7],
  ["deul", "S00010", "들녘식품", "식품", 11_750, 0.006, 5],
];

function createBook(stock, random) {
  const { lower, upper } = priceLimits(previousClose(stock), config.priceLimitRatio);
  // 상·하한가에서도 양쪽에 서로 다른 호가 5개가 들어갈 공간을 확보한다.
  let minBid = lower, maxBid = upper;
  for (let i = 0; i < 4; i++) minBid = tickUp(minBid);
  for (let i = 0; i < 5; i++) maxBid = tickDown(maxBid);
  let bid = Math.max(minBid, Math.min(currentPrice(stock), maxBid)), ask = tickUp(bid);
  const asks = [], bids = [];
  const depth = () => 100 + Math.floor(random() * 3900);
  for (let level = 0; level < 5; level++) {
    asks.push([ask, depth()]);
    bids.push([bid, depth()]);
    bid = tickDown(bid);
    ask = tickUp(ask);
  }
  return { asks, bids };
}

function addCandle(stock, turn, impact, random) {
  const open = currentPrice(stock);
  const { lower, upper } = priceLimits(open, config.priceLimitRatio);
  const quote = (raw) => Math.min(upper, Math.max(lower, Math.round(raw / tick(raw)) * tick(raw)));
  const close = quote(open * (1 + impact / 100 + (random() - 0.5) * 0.035));
  const high = quote(Math.max(open, close) * (1.003 + random() * 0.017));
  const low = quote(Math.min(open, close) * (0.997 - random() * 0.017));
  const volume = Math.round((0.3 + random()) * 900_000 * (1 + Math.abs(impact) / 2));
  stock.candles.push({ turn, open, high, low, close, volume });
  stock.book = createBook(stock, random);
}

export function createMockAdapter() {
  let state, seed, sequence = 0;
  // 종목별 성적(실현 손익·배당·거래 여부). 화면 계약의 종목 필드를 늘리지 않도록 상태 밖에 둔다.
  let stockStats = new Map(), tradeCount = 0, dividendCount = 0;
  const closedMessage = "시뮬레이션 라운드가 종료되었습니다.";
  const listeners = new Set();
  const findStock = stockId => state.stocks.find(stock => stock.id === stockId);
  const id = (kind) => kind + "-" + ++sequence;
  const random = () => {
    seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
    return seed / 2 ** 32;
  };
  const getState = () => structuredClone(state);

  function event(category, stock, headline, summary, changePercent) {
    return { id: id("event"), turn: state.turn, category, stockId: stock?.id ?? null,
      stockName: stock?.name ?? null, sector: stock?.sector ?? null, headline, summary, changePercent,
      sentiment: changePercent > 0 ? "positive" : changePercent < 0 ? "negative" : "neutral" };
  }

  function start() {
    seed = 20261203;
    const stocks = listings.map(([id, code, name, sector, open, dividendYield, dividendEveryTurns]) => {
      const stock = { id, code, name, sector, dividendYield, dividendEveryTurns, holding: 0, reservedHolding: 0, averagePrice: 0,
        candles: [{ turn: 1, open, high: open, low: open, close: open, volume: 120_000 }] };
      stock.book = createBook(stock, random);
      return stock;
    });
    stockStats = new Map(stocks.map(stock => [stock.id, { realizedPnl: 0, dividends: 0, traded: false }]));
    state = { mode: "demo", simulationMode: "virtual", scenario: null, turn: 1, maxTurns: 30, marketPhase: "OPEN", config, stocks,
      account: { initialCash: config.initialCash, cash: config.initialCash, realizedPnl: 0, totalDividends: 0, totalFees: 0 },
      openOrders: [], history: [], events: [], equityHistory: [], scorecard: null };
    tradeCount = 0;
    dividendCount = 0;
    state.events.push(event("macro", null, "모의 시장 개장", "10개 종목의 첫 거래가 시작됐습니다.", 0));
    valueAccount();
  }

  // 지금 턴의 평가금액을 기록한다. 같은 턴에 다시 부르면 그 턴 기록을 고쳐 쓴다 (서버와 같은 규칙).
  function recordEquity() {
    const { equity, cash, holdingsValue, initialCash } = state.account;
    const point = { turn: state.turn, date: null, equity, cash, holdingsValue, returnRate: (equity - initialCash) / initialCash };
    const history = state.equityHistory;
    if (history.at(-1)?.turn === state.turn) history[history.length - 1] = point;
    else history.push(point);
  }

  // 투자 성적표. 서버(server/market.mjs)의 scorecard와 같은 키를 쓴다. 가상 시장이라 날짜 기반 값은 null이다.
  function scorecard() {
    const account = state.account;
    let peak = -Infinity, maxDrawdown = 0;
    for (const point of state.equityHistory) {
      peak = Math.max(peak, point.equity);
      if (peak > 0) maxDrawdown = Math.min(maxDrawdown, (point.equity - peak) / peak);
    }
    const stockBreakdown = state.stocks
      .filter(stock => stockStats.get(stock.id).traded || stock.holding > 0 || stockStats.get(stock.id).dividends > 0)
      .map(stock => {
        const { realizedPnl, dividends } = stockStats.get(stock.id);
        const unrealizedPnl = (currentPrice(stock) - stock.averagePrice) * stock.holding;
        return { stockId: stock.id, code: stock.code, name: stock.name, sector: stock.sector,
          realizedPnl, unrealizedPnl, dividends, totalContribution: realizedPnl + unrealizedPnl + dividends };
      })
      .sort((a, b) => b.totalContribution - a.totalContribution);
    return {
      initialCash: account.initialCash, equity: account.equity, totalPnl: account.totalPnl, returnRate: account.returnRate,
      realizedPnl: account.realizedPnl, unrealizedPnl: account.unrealizedPnl, totalDividends: account.totalDividends,
      totalFees: account.totalFees, maxDrawdown, cagr: null, elapsedTurns: state.turn - 1, elapsedMonths: null,
      tradeCount, dividendCount, benchmarkReturnRate: null,
      bestStock: stockBreakdown[0] ?? null, worstStock: stockBreakdown.at(-1) ?? null, stockBreakdown,
    };
  }

  function valueAccount() {
    const account = state.account;
    Object.assign(account, { reservedCash: 0, holdingsCost: 0, holdingsValue: 0 });
    for (const stock of state.stocks) {
      stock.reservedHolding = 0;
      account.holdingsCost += stock.holding * stock.averagePrice;
      account.holdingsValue += stock.holding * currentPrice(stock);
    }
    for (const order of state.openOrders) {
      if (order.side === "buy") account.reservedCash += order.reservedAmount;
      else findStock(order.stockId).reservedHolding += order.quantity;
    }
    account.availableCash = account.cash - account.reservedCash;
    account.equity = account.cash + account.holdingsValue;
    account.unrealizedPnl = account.holdingsValue - account.holdingsCost;
    account.totalPnl = account.equity - account.initialCash;
    account.returnRate = account.totalPnl / account.initialCash;
    recordEquity();
    state.scorecard = scorecard();
  }

  function result(details) {
    if (details.ok) valueAccount();
    const receipt = { ...structuredClone(details), state: getState() };
    if (details.ok) listeners.forEach(listener => listener(structuredClone(receipt.state)));
    return receipt;
  }

  function execute(stock, side, price, quantity) {
    const account = state.account, { gross, fee, tax, net } = estimateOrder({ ...config, side, price, quantity });
    const realizedPnl = side === "sell" ? gross - stock.averagePrice * quantity : 0;
    account.cash += side === "buy" ? -net : net;
    if (side === "buy") {
      stock.averagePrice = (stock.averagePrice * stock.holding + gross) / (stock.holding + quantity);
      stock.holding += quantity;
    } else {
      stock.holding -= quantity;
      if (!stock.holding) stock.averagePrice = 0;
      account.realizedPnl += realizedPnl;
      stockStats.get(stock.id).realizedPnl += realizedPnl;
    }
    stockStats.get(stock.id).traded = true;
    tradeCount += 1;
    account.totalFees += fee + tax;
    const trade = { id: id("trade"), turn: state.turn, type: side.toUpperCase(), stockId: stock.id,
      stockName: stock.name, price, quantity, gross, fee, tax, netAmount: net, realizedPnl };
    state.history.unshift(trade);
    return trade;
  }

  function submitOrder(request) {
    const { stockId, side, type, price, quantity } = request ?? {};
    const reject = (code, message) => result({ ok: false, code, message, order: null, trade: null });
    if (state.marketPhase === "CLOSED") return reject("CLOSED", closedMessage);
    const stock = findStock(stockId);
    if (!stock) return reject("INVALID_STOCK", "종목을 선택하세요.");
    if (side !== "buy" && side !== "sell") return reject("INVALID_SIDE", "매수 또는 매도를 선택하세요.");
    if (type !== "market" && type !== "limit") return reject("INVALID_TYPE", "시장가 또는 지정가를 선택하세요.");
    if (!Number.isSafeInteger(quantity) || quantity < 1) return reject("INVALID_QUANTITY", "주문 수량은 양의 정수여야 합니다.");
    const buy = side === "buy";
    const best = buy ? stock.book.asks[0][0] : stock.book.bids[0][0];
    if (type === "limit") {
      if (!Number.isFinite(price) || price <= 0) return reject("INVALID_PRICE", "양수 가격을 입력하세요.");
      if (!isValidTick(price)) return reject("INVALID_TICK", won(tick(price)) + " 호가 단위로 입력하세요.");
      const { lower, upper } = priceLimits(previousClose(stock), config.priceLimitRatio);
      if (price < lower || price > upper) return reject("PRICE_LIMIT", won(lower) + " ~ " + won(upper) + " 범위에서 입력하세요.");
    }
    const rests = type === "limit" && (buy ? price < best : price > best);
    const { net } = estimateOrder({ ...config, side, price: rests ? price : best, quantity });
    if (buy && net > state.account.availableCash) return reject("INSUFFICIENT_CASH", "주문 가능 금액이 부족합니다.");
    if (!buy && quantity > stock.holding - stock.reservedHolding) return reject("INSUFFICIENT_HOLDING", "매도 가능 수량이 부족합니다.");
    if (rests) {
      const order = { id: id("order"), turn: state.turn, stockId, stockName: stock.name, side, type,
        price, quantity, reservedAmount: buy ? net : 0, status: "OPEN" };
      state.openOrders.push(order);
      return result({ ok: true, code: "OPEN", message: "지정가 주문을 접수했습니다.", order, trade: null });
    }
    const trade = execute(stock, side, best, quantity);
    return result({ ok: true, code: "FILLED", message: "주문이 체결되었습니다.", order: null, trade });
  }

  function payDividend(stock) {
    const price = Math.round(currentPrice(stock) * stock.dividendYield), gross = price * stock.holding;
    state.account.cash += gross;
    state.account.totalDividends += gross;
    stockStats.get(stock.id).dividends += gross;
    dividendCount += 1;
    const entry = { id: id("payout"), turn: state.turn, type: "DIVIDEND", stockId: stock.id, stockName: stock.name,
      price, quantity: stock.holding, gross, fee: 0, tax: 0, netAmount: gross, realizedPnl: 0 };
    state.history.unshift(entry);
    return entry;
  }

  function advance() {
    const turn = ++state.turn, stocks = state.stocks;
    const subject = stocks[(turn * 3) % stocks.length];
    const gain = random() > 0.45;
    const news = [event("company", subject, subject.name + (gain ? ", 분기 매출 전망 상향" : ", 원가 부담 확대"),
      gain ? "주요 고객의 수요가 늘며 실적 기대가 높아졌습니다." : "운영비 상승으로 이익 전망이 낮아졌습니다.", gain ? 2.1 : -1.7)];
    let macro = 0;
    if (turn % 2 === 0) {
      macro = turn % 4 === 0 ? -0.8 : 0.7;
      news.push(event("macro", null, macro > 0 ? "기업 경기 전망 개선" : "금리 부담에 투자심리 위축",
        macro > 0 ? "경기 회복 기대가 시장 전반에 확산됐습니다." : "자금 조달 비용 상승이 시장에 부담을 주고 있습니다.", macro));
    }
    for (const stock of stocks) addCandle(stock, turn, macro + (stock === subject ? news[0].changePercent : 0), random);
    const filledOrders = [];
    state.openOrders = state.openOrders.filter(order => {
      const stock = findStock(order.stockId);
      const candle = currentCandle(stock);
      const fills = order.side === "buy" ? order.price >= candle.low : order.price <= candle.high;
      if (fills) {
        execute(stock, order.side, order.price, order.quantity);
        filledOrders.push({ ...order, status: "FILLED" });
      }
      return !fills;
    });
    const dividends = [];
    for (const stock of stocks) {
      if (!stock.holding || turn % stock.dividendEveryTurns !== 0) continue;
      const entry = payDividend(stock);
      dividends.push(entry);
      news.unshift(event("dividend", stock, stock.name + " 배당금 지급", "주당 " + won(entry.price) + "을 지급했습니다.", 0));
    }
    state.events.unshift(...news);
    if (turn === state.maxTurns) {
      state.marketPhase = "CLOSED";
      state.openOrders.length = 0; // Unmatched limits expire at the end of the round.
    }
    valueAccount(); // 이번 턴 평가금액을 기록한다
    return { ok: true, events: news, filledOrders, dividends };
  }

  // { count, clampToEnd }로 여러 턴을 한 번에 넘긴다 (서버 POST /turns와 같은 규칙).
  function advanceMany({ count = 1, clampToEnd = false } = {}) {
    if (state.turn >= state.maxTurns) return { ok: false, message: closedMessage };
    const left = state.maxTurns - state.turn;
    if (!Number.isSafeInteger(count) || count < 1) return { ok: false, code: "REJECTED", message: "count는 1 이상의 정수여야 합니다." };
    if (!clampToEnd && count > left) return { ok: false, code: "REJECTED", message: `남은 턴은 ${left}턴입니다.` };
    const steps = Math.min(count, left), merged = { ok: true, steps, events: [], filledOrders: [], dividends: [] };
    for (let i = 0; i < steps; i++) {
      const step = advance();
      merged.events.unshift(...step.events);
      merged.filledOrders.push(...step.filledOrders);
      merged.dividends.unshift(...step.dividends);
    }
    return merged;
  }

  start();
  // 8턴 예시 계좌도 첫 체결부터 같은 규칙으로 생성한다.
  execute(state.stocks[0], "buy", state.stocks[0].book.asks[0][0], 2);
  valueAccount();
  while (state.turn < 8) advance();
  valueAccount();

  return {
    getState, submitOrder,
    subscribe(listener) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    cancelOrder(orderId) {
      const index = state.openOrders.findIndex(order => order.id === orderId);
      if (index < 0) return result({ ok: false, message: "미체결 주문을 찾을 수 없습니다." });
      state.openOrders.splice(index, 1);
      return result({ ok: true, message: "주문을 취소했습니다." });
    },
    nextTurn: (options) => result(options === undefined
      ? state.turn >= state.maxTurns ? { ok: false, message: closedMessage } : advance()
      : advanceMany(options)),
    resetGame() { start(); return result({ ok: true }); },
  };
}
