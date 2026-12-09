import { createGame, applyEvent } from "../market/engine.mjs";
import { LISTINGS } from "./listings.mjs";
import { TRADING_COSTS, calculateTradingCost } from "./trading-costs.mjs";
import { createRandom } from "./random.mjs";
import { roundToTick, isOnTick, priceLimits, tickDown, tickUp } from "./ticks.mjs";
import { loadHistoricalDataset, HISTORICAL_SIMULATION_MODE, VIRTUAL_SIMULATION_MODE } from "./historical-data.mjs";

// ── 시뮬레이션 설정 (회의에서 정하면 이 값만 바꾼다) ──
const HISTORY_TURNS = 8; // 게임 시작 시 미리 만들어 두는 턴 수 (차트가 비지 않게)
const MAX_CANDLES = 200; // 종목별로 보관할 최대 턴 수
const MAX_LOG = 50; // 뉴스·체결 내역 보관 개수
const VOLATILITY = 0.012; // 턴마다 가격이 움직이는 정도 (표준편차 1.2%)
const MAX_DRIFT = 0.08; // 뉴스 없는 한 턴의 최대 변동 ±8%
const BOOK_DEPTH = 5; // 호가 단계 수
export const MAX_TURNS = 30; // 이 턴이 끝나면 장마감 (화면 데모와 같음)
export const PRICE_LIMIT_RATIO = 0.3; // 가격 제한폭: 이전 턴 종가 ±30% (화면 데모와 같음)
const HISTORICAL_MAX_LOG = 500; // 역사 리플레이는 10년치 체결·배당·뉴스를 모두 보여 준다
const SIMULATION_MODES = [VIRTUAL_SIMULATION_MODE, HISTORICAL_SIMULATION_MODE];

// 게임 규칙 위반(현금 부족 등). status는 HTTP 응답 코드로 쓴다.
export class GameError extends Error {
  constructor(message, status = 400) {
    super(message);
    this.name = "GameError";
    this.status = status;
  }
}

const baseVolume = (stockId) => LISTINGS.find((listing) => listing.id === stockId)?.volume ?? 300_000;
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const isPlainObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
const compareDesc = (a, b) => (a ?? "") < (b ?? "") ? 1 : (a ?? "") > (b ?? "") ? -1 : 0;
// 역사 뉴스 순서: 최신 턴 → 최신 날짜 → ID 역순
const newestFirst = (a, b) => b.turn - a.turn || compareDesc(a.date, b.date) || compareDesc(String(a.id), String(b.id));

// 한 사람이 하는 게임 하나의 전체 상태를 들고 있는 시장.
// 모든 변경 메서드는 검사를 먼저 끝낸 뒤 상태를 바꾼다. 실패하면 상태는 그대로다.
export class Market {
  // simulationMode: "virtual"(가상 종목, 기본값) 또는 "historical"(2016~2025 실제 월봉 리플레이)
  constructor({ seed, simulationMode = VIRTUAL_SIMULATION_MODE, dataset } = {}) {
    this.reset({ seed, simulationMode, dataset });
  }

  reset({ seed = Date.now(), simulationMode = this.simulationMode ?? VIRTUAL_SIMULATION_MODE, dataset } = {}) {
    if (!Number.isSafeInteger(seed) || seed < 0) {
      throw new GameError("seed는 0 이상의 정수여야 합니다.");
    }
    if (!SIMULATION_MODES.includes(simulationMode)) {
      throw new GameError("simulationMode는 virtual 또는 historical이어야 합니다.");
    }
    const historical = simulationMode === HISTORICAL_SIMULATION_MODE;
    const data = historical ? dataset ?? loadHistoricalDataset() : null;
    this.simulationMode = simulationMode;
    this.dataset = data;
    this.seed = seed;
    this.random = createRandom(seed);
    this.totalFees = 0;
    this.realizedPnl = 0; // 매도로 확정된 손익 누적 (비용 차감 전)
    this.orders = []; // 체결을 기다리는 지정가 주문
    this.trades = []; // 체결 내역 (최신이 앞)
    this.dividends = [];
    this.totalDividends = 0;
    this.tradeCount = 0; // 잘린 목록과 별개인 전체 체결 횟수
    this.dividendCount = 0;
    this.nextId = { order: 1, trade: 1, news: 1 };
    this.marketPhase = "OPEN"; // maxTurns에 도달하면 "CLOSED"
    if (historical) {
      this.initialTurn = data.period.initialHistoryMonths; // 2016-12
      this.turn = this.initialTurn;
      this.maxTurns = data.period.totalMonths; // 2025-12
      this.initialCash = data.initialCash;
      this.cash = this.initialCash;
      this.priceLimitRatio = null; // 월봉 실제 가격이라 하루 ±30% 제한폭을 쓰지 않는다
      this.logLimit = HISTORICAL_MAX_LOG;
      this.stocks = data.stocks.map((listing) => this.#createHistoricalStock(listing));
      // 시작 시점까지 공개된 뉴스만 미리 싣는다 (미래 뉴스는 해당 월이 되어야 보인다)
      this.news = data.news.filter((item) => item.turn <= this.initialTurn).map(toHistoricalNews).sort(newestFirst);
    } else {
      const base = createGame(); // 시작 현금은 엔진 기본값을 따른다
      this.initialTurn = HISTORY_TURNS;
      this.turn = HISTORY_TURNS;
      this.maxTurns = MAX_TURNS;
      this.initialCash = base.cash;
      this.cash = base.cash;
      this.priceLimitRatio = PRICE_LIMIT_RATIO;
      this.logLimit = MAX_LOG;
      this.stocks = LISTINGS.map((listing) => this.#createStock(listing));
      this.news = []; // 반영된 뉴스 (최신이 앞)
    }
    this.equityHistory = []; // 턴마다 하나씩 기록하는 평가금액 (오래된 것이 앞)
    this.#recordEquity();
  }

  get isHistorical() {
    return this.simulationMode === HISTORICAL_SIMULATION_MODE;
  }

  // ── 조회 ──

  price(stock) {
    return stock.candles.at(-1).close;
  }

  // 대기 중인 매수 주문에 묶인 돈을 뺀 주문 가능 현금
  availableCash() {
    return this.cash - this.orders
      .filter((order) => order.side === "buy")
      .reduce((sum, order) => sum + order.reservedAmount, 0);
  }

  // 대기 중인 매도 주문에 묶인 수량을 뺀 매도 가능 수량
  availableQuantity(stock) {
    return stock.holding - this.orders
      .filter((order) => order.side === "sell" && order.stockId === stock.id)
      .reduce((sum, order) => sum + order.quantity, 0);
  }

  // 턴 번호를 "YYYY-MM"으로 바꾼다. 가상 시장은 날짜가 없어 null이다.
  dateOfTurn(turn) {
    if (!this.isHistorical) return null;
    const [year, month] = this.dataset.period.start.split("-").map(Number);
    const index = year * 12 + (month - 1) + (turn - 1);
    return `${Math.floor(index / 12)}-${String(index % 12 + 1).padStart(2, "0")}`;
  }

  snapshot() {
    const stocks = this.stocks.map((stock) => ({
      id: stock.id,
      code: stock.code,
      name: stock.name,
      sector: stock.sector,
      dividendYield: stock.dividendYield,
      dividendEveryTurns: stock.dividendEveryTurns,
      ...(stock.annualDividendYield === undefined ? {} : { annualDividendYield: stock.annualDividendYield }),
      ...(stock.dividendMonths === undefined ? {} : { dividendMonths: stock.dividendMonths }),
      price: this.price(stock),
      previousClose: stock.candles.at(-2).close,
      holding: stock.holding,
      availableQuantity: this.availableQuantity(stock),
      averagePrice: stock.averagePrice,
      candles: stock.candles,
      book: { asks: stock.book.asks.map(([, size]) => size), bids: stock.book.bids.map(([, size]) => size) },
      quotes: stock.book, // [가격, 잔량] 쌍. 매수 1호가 = 현재가 (상·하한가 근처는 범위 안으로 당긴다)
    }));
    const equity = this.cash + stocks.reduce((sum, stock) => sum + stock.holding * stock.price, 0);
    return structuredClone({
      seed: this.seed,
      simulationMode: this.simulationMode,
      scenario: this.#scenario(),
      maxTurns: this.maxTurns,
      marketPhase: this.marketPhase,
      turn: this.turn,
      initialCash: this.initialCash,
      config: { ...TRADING_COSTS, priceLimitRatio: this.priceLimitRatio },
      totalFees: this.totalFees,
      realizedPnl: this.realizedPnl,
      cash: this.cash,
      availableCash: this.availableCash(),
      equity,
      profit: equity - this.initialCash,
      stocks,
      orders: this.orders,
      trades: this.trades,
      news: this.news,
      dividends: this.dividends,
      totalDividends: this.totalDividends,
      // 어느 종목이든 다음으로 배당을 주는 턴
      nextDividendTurn: this.#nextDividendTurn(),
      equityHistory: this.equityHistory,
      scorecard: this.#scorecard(equity),
    });
  }

  // ── 시장 진행 ──

  // 턴을 하나 넘긴다. 모든 종목에 새 캔들이 생기고 지정가 주문 체결을 확인한다.
  advanceTurn() {
    this.#assertOpen();
    if (this.isHistorical) return this.#advanceHistoricalTurn();
    this.turn += 1;
    for (const stock of this.stocks) {
      const previous = this.price(stock);
      const close = roundToTick(previous * (1 + this.#drift()));
      const candle = this.#makeCandle(stock.id, previous, close, this.turn);
      stock.candles.push(candle);
      if (stock.candles.length > MAX_CANDLES) stock.candles.shift();
      stock.book = this.#makeBook(stock);
      this.#matchOrders(stock, candle.low, candle.high);
    }
    this.#payDividends(this.turn);
    this.#finishTurn();
  }

  // 역사 리플레이: 다음 달 실제 월봉을 붙이고, 그 달에 공개된 실제 뉴스를 싣는다. 뉴스는 가격을 바꾸지 않는다.
  #advanceHistoricalTurn() {
    this.turn += 1;
    for (const stock of this.stocks) {
      const candle = { ...stock.fullCandles[this.turn - 1] };
      stock.candles.push(candle);
      stock.book = this.#makeBook(stock);
      this.#matchOrders(stock, candle.low, candle.high);
    }
    const fresh = this.dataset.news.filter((item) => item.turn === this.turn).map(toHistoricalNews).sort(newestFirst);
    this.news.unshift(...fresh);
    this.#payDividends(this.turn);
    this.#finishTurn();
  }

  #finishTurn() {
    this.#recordEquity();
    if (this.turn >= this.maxTurns) {
      this.marketPhase = "CLOSED";
      this.orders = []; // 체결되지 않은 지정가 주문은 장마감과 함께 만료된다
    }
  }

  // 남은 턴 수. 장마감이면 0이다.
  remainingTurns() {
    return this.marketPhase === "CLOSED" ? 0 : this.maxTurns - this.turn;
  }

  // 뉴스를 지금 턴에 바로 반영한다. 가격 계산과 검사는 market/engine.mjs를 그대로 쓴다.
  applyNews(event) {
    this.#assertOpen();
    if (this.isHistorical) throw new GameError("실제 역사 리플레이 모드에서는 임의 뉴스를 추가할 수 없습니다.");
    const updated = applyEvent(this.stocks.map((stock) => ({ id: stock.id, price: this.price(stock) })), event);
    const stock = this.stocks.find((item) => item.id === event.stockId);
    const before = this.price(stock);
    const { lower, upper } = this.#limits(stock);
    const after = clamp(roundToTick(updated.find((item) => item.id === stock.id).price), lower, upper);
    const candle = stock.candles.at(-1);
    candle.close = after;
    candle.high = Math.max(candle.high, after);
    candle.low = Math.min(candle.low, after);
    candle.volume += this.#volume(stock.id, Math.abs(after / before - 1));
    stock.book = this.#makeBook(stock);
    const news = {
      id: this.nextId.news++,
      turn: this.turn,
      headline: event.headline.trim(),
      summary: typeof event.summary === "string" ? event.summary.trim() : "",
      source: ["ai", "example"].includes(event.source) ? event.source : "manual", // 누가 만든 뉴스인지
      stockId: stock.id,
      changePercent: event.changePercent,
      priceBefore: before,
      priceAfter: after,
    };
    this.news.unshift(news);
    this.news.length = Math.min(this.news.length, MAX_LOG);
    this.#matchOrders(stock, after, after);
    this.#recordEquity();
    return news;
  }

  // ── 주문 ──

  // 입력: { stockId, side: "buy"|"sell", type: "market"|"limit", price, quantity }
  // 시장가, 또는 최우선 호가에 닿는 지정가는 즉시 최우선 호가로 체결한다.
  // 나머지 지정가는 대기 주문이 되고, 이후 가격이 닿으면 주문 가격으로 체결한다.
  placeOrder(input) {
    this.#assertOpen();
    if (!isPlainObject(input)) throw new GameError("주문은 객체여야 합니다.");
    const stock = this.stocks.find((item) => item.id === input.stockId);
    if (!stock) throw new GameError("등록된 종목 ID가 필요합니다.");
    if (input.side !== "buy" && input.side !== "sell") throw new GameError("side는 buy 또는 sell이어야 합니다.");
    if (input.type !== "market" && input.type !== "limit") throw new GameError("type은 market 또는 limit이어야 합니다.");
    if (!Number.isSafeInteger(input.quantity) || input.quantity < 1) throw new GameError("수량은 1 이상의 정수여야 합니다.");
    if (input.type === "limit" && !isOnTick(input.price)) throw new GameError("지정가는 호가 단위에 맞는 가격이어야 합니다.");
    if (input.type === "limit" && this.priceLimitRatio != null) {
      const { lower, upper } = this.#limits(stock);
      if (input.price < lower || input.price > upper) {
        throw new GameError(`지정가는 가격 제한폭 ${lower.toLocaleString("ko-KR")}~${upper.toLocaleString("ko-KR")}원 안이어야 합니다.`);
      }
    }

    const { side, type, quantity } = input;
    // 최우선 호가: 매수는 매도 1호가, 매도는 매수 1호가에 체결한다 (화면 데모와 같음).
    const best = side === "buy" ? stock.book.asks[0][0] : stock.book.bids[0][0];
    const immediate = type === "market" || (side === "buy" ? input.price >= best : input.price <= best);
    const fillPrice = immediate ? best : input.price;

    const costs = calculateTradingCost(side, fillPrice, quantity);
    if (side === "buy" && costs.netAmount > this.availableCash()) {
      throw new GameError("주문 가능 현금이 부족합니다.");
    }
    if (side === "sell" && quantity > this.availableQuantity(stock)) {
      throw new GameError("매도 가능 수량이 부족합니다.");
    }

    const order = {
      id: this.nextId.order++,
      turn: this.turn,
      stockId: stock.id,
      side,
      type,
      price: type === "limit" ? input.price : null,
      quantity,
      status: "pending",
      reservedAmount: !immediate && side === "buy" ? costs.netAmount : 0,
    };
    if (immediate) {
      const trade = this.#execute(stock, order, best);
      this.#recordEquity();
      return { order: { ...order, status: "filled" }, trade };
    }
    this.orders.push(order);
    return { order: { ...order }, trade: null };
  }

  cancelOrder(orderId) {
    const index = this.orders.findIndex((order) => order.id === orderId);
    if (index === -1) throw new GameError("대기 중인 주문을 찾을 수 없습니다.", 404);
    const [order] = this.orders.splice(index, 1);
    return { ...order, status: "cancelled" };
  }

  // ── 내부 계산 ──

  #assertOpen() {
    if (this.marketPhase === "CLOSED") throw new GameError("시뮬레이션 라운드가 종료되었습니다. 다시 시작하세요.");
  }

  // 지급 턴이 끝날 때의 보유량 기준 (그 턴의 지정가 체결 포함). 화면 데모와 같은 규칙이다.
  // 역사 리플레이는 그 달(달력 월)이 종목의 배당 월일 때 연 배당률을 나눠 지급한다.
  #paysDividend(stock, turn) {
    if (!this.isHistorical) return turn % stock.dividendEveryTurns === 0;
    if (!(stock.annualDividendYield > 0)) return false;
    const date = stock.fullCandles[turn - 1]?.date;
    return Boolean(date) && stock.dividendMonths.includes(Number(date.slice(5, 7)));
  }

  #payDividends(turn) {
    const payments = [];
    for (const stock of this.stocks) {
      if (stock.holding === 0 || !this.#paysDividend(stock, turn)) continue;
      const rate = this.isHistorical ? stock.annualDividendYield / stock.dividendMonths.length : stock.dividendYield;
      const perShare = Math.round(this.price(stock) * rate);
      if (perShare === 0) continue;
      const amount = stock.holding * perShare;
      if (!Number.isSafeInteger(amount)) throw new GameError("배당금이 안전한 정수 범위를 벗어났습니다.");
      payments.push({ turn, stockId: stock.id, quantity: stock.holding, perShare, amount });
    }
    const total = payments.reduce((sum, payment) => sum + payment.amount, 0);
    if (!Number.isSafeInteger(this.cash + total) || !Number.isSafeInteger(this.totalDividends + total)) {
      throw new GameError("누적 배당금 또는 현금이 안전한 정수 범위를 벗어났습니다.");
    }
    this.cash += total;
    this.totalDividends += total;
    this.dividendCount += payments.length;
    for (const payment of payments) this.stocks.find((stock) => stock.id === payment.stockId).totalDividends += payment.amount;
    this.dividends.unshift(...payments);
    this.dividends.length = Math.min(this.dividends.length, this.logLimit);
  }

  #execute(stock, order, price) {
    const { amount, fee, tax, netAmount } = calculateTradingCost(order.side, price, order.quantity);
    let realizedProfit = 0;
    if (order.side === "buy") {
      const cost = stock.averagePrice * stock.holding + amount;
      stock.holding += order.quantity;
      stock.averagePrice = Math.round(cost / stock.holding);
      this.cash -= netAmount;
    } else {
      realizedProfit = (price - stock.averagePrice) * order.quantity;
      this.realizedPnl += realizedProfit;
      stock.realizedPnl += realizedProfit;
      stock.holding -= order.quantity;
      if (stock.holding === 0) stock.averagePrice = 0;
      this.cash += netAmount;
    }
    this.totalFees += fee + tax;
    stock.traded = true;
    this.tradeCount += 1;
    const trade = {
      id: this.nextId.trade++,
      orderId: order.id,
      turn: this.turn,
      stockId: stock.id,
      side: order.side,
      price,
      quantity: order.quantity,
      amount,
      fee,
      tax,
      netAmount,
      realizedProfit,
    };
    this.trades.unshift(trade);
    this.trades.length = Math.min(this.trades.length, this.logLimit);
    return trade;
  }

  // 가격이 [low, high] 범위를 지나갔을 때 닿은 지정가 주문을 체결한다.
  #matchOrders(stock, low, high) {
    const filled = this.orders.filter((order) => order.stockId === stock.id
      && (order.side === "buy" ? low <= order.price : high >= order.price));
    for (const order of filled) {
      this.orders.splice(this.orders.indexOf(order), 1);
      this.#execute(stock, order, order.price);
    }
  }

  #drift() {
    return clamp(this.random.normal() * VOLATILITY, -MAX_DRIFT, MAX_DRIFT);
  }

  #volume(stockId, move) {
    const raw = baseVolume(stockId) * (1 + move * 20) * this.random.between(0.6, 1.4);
    return Math.max(1_000, Math.round(raw / 1_000) * 1_000);
  }

  // 이전 종가에서 이번 종가까지 움직인 한 턴의 시가·고가·저가·종가·거래량
  // 이번 턴 가격 제한폭. 기준가는 이전 턴 종가다.
  #limits(stock) {
    return priceLimits(stock.candles.at(-2).close, this.priceLimitRatio);
  }

  // 모든 가격은 이전 종가 기준 가격 제한폭 안으로 맞춘다.
  #makeCandle(stockId, previousClose, rawClose, turn) {
    const r = this.random;
    const { lower, upper } = priceLimits(previousClose, PRICE_LIMIT_RATIO);
    const fit = (price) => clamp(roundToTick(price), lower, upper);
    const close = fit(rawClose);
    const open = fit(previousClose * (1 + r.normal() * VOLATILITY * 0.25));
    const top = Math.max(open, close);
    const bottom = Math.min(open, close);
    const high = Math.max(top, fit(top * (1 + Math.abs(r.normal()) * VOLATILITY * 0.4)));
    const low = Math.min(bottom, fit(bottom * (1 - Math.abs(r.normal()) * VOLATILITY * 0.4)));
    const volume = this.#volume(stockId, Math.abs(close / previousClose - 1));
    return { turn, open, high, low, close, volume };
  }

  // 화면 호가창용 잔량(주). 현재가에서 가까운 호가부터 5단계.
  // 상·하한가 근처에서도 양쪽에 서로 다른 호가 5개가 범위 안에 들어가게 매수 1호가를 당긴다 (mock-adapter와 같음).
  // 가격 제한폭이 없으면(역사 리플레이) 현재가부터 아래로 호가 5개를 쌓는다. 1원 아래로 내려가지 않게만 올린다.
  #makeBook(stock) {
    const volume = stock.avgVolume ?? baseVolume(stock.id);
    const size = () => Math.max(1, Math.round(volume / 1_000 * this.random.between(0.8, 3)));
    const askSizes = Array.from({ length: BOOK_DEPTH }, size), bidSizes = Array.from({ length: BOOK_DEPTH }, size);
    if (this.priceLimitRatio == null) {
      let minBid = 1;
      for (let i = 1; i < BOOK_DEPTH; i += 1) minBid = tickUp(minBid);
      let bid = Math.max(this.price(stock), minBid), ask = tickUp(bid);
      return {
        asks: askSizes.map((amount, i) => [i ? (ask = tickUp(ask)) : ask, amount]),
        bids: bidSizes.map((amount, i) => [i ? (bid = tickDown(bid)) : bid, amount]),
      };
    }
    const { lower, upper } = this.#limits(stock);
    let minBid = lower, maxBid = upper;
    for (let i = 1; i < BOOK_DEPTH; i += 1) minBid = tickUp(minBid);
    for (let i = 0; i < BOOK_DEPTH; i += 1) maxBid = tickDown(maxBid);
    let bid = clamp(this.price(stock), minBid, maxBid), ask = tickUp(bid);
    return {
      asks: askSizes.map((amount, i) => [i ? (ask = tickUp(ask)) : ask, amount]),
      bids: bidSizes.map((amount, i) => [i ? (bid = tickDown(bid)) : bid, amount]),
    };
  }

  // 현재가에서 거꾸로 거슬러 올라가며 지난 턴 기록을 만든다. 마지막 종가 = 엔진 초기 가격.
  #createStock({ id, code, name, sector, price, dividendYield, dividendEveryTurns }) {
    const closes = [roundToTick(price)];
    for (let i = 1; i < HISTORY_TURNS; i += 1) {
      closes.unshift(roundToTick(closes[0] / (1 + this.#drift())));
    }
    let previous = roundToTick(closes[0] / (1 + this.#drift()));
    const candles = closes.map((close, index) => {
      const candle = this.#makeCandle(id, previous, close, index + 1);
      previous = close;
      return candle;
    });
    const stock = { id, code, name, sector, dividendYield, dividendEveryTurns, holding: 0, averagePrice: 0, candles, ...freshStats() };
    stock.book = this.#makeBook(stock);
    return stock;
  }

  // 실제 월봉 120개 중 시작 시점(initialTurn)까지만 차트에 보인다. 나머지는 턴이 넘어갈 때 하나씩 붙인다.
  #createHistoricalStock({ id, code, name, sector, annualDividendYield = 0, dividendMonths = [], candles: fullCandles }) {
    const months = Math.max(1, dividendMonths.length);
    const stock = {
      id, code, name, sector,
      annualDividendYield,
      dividendMonths: [...dividendMonths],
      dividendYield: annualDividendYield / months,
      dividendEveryTurns: Math.round(12 / months),
      holding: 0,
      averagePrice: 0,
      candles: fullCandles.slice(0, this.initialTurn).map((candle) => ({ ...candle })),
      fullCandles,
      avgVolume: fullCandles.reduce((sum, candle) => sum + candle.volume, 0) / Math.max(1, fullCandles.length),
      ...freshStats(),
    };
    stock.book = this.#makeBook(stock);
    return stock;
  }

  #nextDividendTurn() {
    if (!this.isHistorical) {
      return Math.min(...this.stocks.map(({ dividendEveryTurns: every }) => (Math.floor(this.turn / every) + 1) * every));
    }
    for (let turn = this.turn + 1; turn <= this.maxTurns; turn += 1) {
      if (this.stocks.some((stock) => this.#paysDividend(stock, turn))) return turn;
    }
    return null;
  }

  // 지금 턴의 평가금액을 기록한다. 같은 턴에 거래하면 그 턴 기록을 고쳐 쓴다.
  #recordEquity() {
    const holdingsValue = this.stocks.reduce((sum, stock) => sum + stock.holding * this.price(stock), 0);
    const equity = this.cash + holdingsValue;
    const point = {
      turn: this.turn,
      date: this.dateOfTurn(this.turn),
      equity,
      cash: this.cash,
      holdingsValue,
      returnRate: (equity - this.initialCash) / this.initialCash,
    };
    if (this.equityHistory.at(-1)?.turn === this.turn) this.equityHistory[this.equityHistory.length - 1] = point;
    else this.equityHistory.push(point);
  }

  #scenario() {
    if (!this.isHistorical) return null;
    const { id, title, period } = this.dataset;
    return {
      id, title,
      startDate: period.start,
      initialEndDate: period.initialEnd,
      currentDate: this.dateOfTurn(this.turn),
      endDate: period.end,
      timeframe: "month",
      initialTurn: this.initialTurn,
      spoilerFreeNews: true,
    };
  }

  // 투자 성적표: 수익률, 최대 낙폭, 연환산 수익률, 종목별 기여도, 동일 비중 벤치마크
  #scorecard(equity) {
    let peak = -Infinity, maxDrawdown = 0;
    for (const point of this.equityHistory) {
      peak = Math.max(peak, point.equity);
      if (peak > 0) maxDrawdown = Math.min(maxDrawdown, (point.equity - peak) / peak);
    }
    const elapsedTurns = this.turn - this.initialTurn;
    const elapsedMonths = this.isHistorical ? elapsedTurns : null;
    const cagr = this.isHistorical && elapsedMonths > 0 && equity > 0
      ? (equity / this.initialCash) ** (12 / elapsedMonths) - 1
      : null;
    const benchmarkReturnRate = this.isHistorical
      ? this.stocks.reduce((sum, stock) => sum + (this.price(stock) / stock.fullCandles[this.initialTurn - 1].close - 1), 0)
        / this.stocks.length
      : null;
    const stockBreakdown = this.stocks
      .filter((stock) => stock.traded || stock.holding > 0 || stock.totalDividends > 0)
      .map((stock) => {
        const unrealizedPnl = (this.price(stock) - stock.averagePrice) * stock.holding;
        return {
          stockId: stock.id, code: stock.code, name: stock.name, sector: stock.sector,
          realizedPnl: stock.realizedPnl, unrealizedPnl, dividends: stock.totalDividends,
          totalContribution: stock.realizedPnl + unrealizedPnl + stock.totalDividends,
        };
      })
      .sort((a, b) => b.totalContribution - a.totalContribution);
    const holdingsCost = this.stocks.reduce((sum, stock) => sum + stock.averagePrice * stock.holding, 0);
    return {
      initialCash: this.initialCash,
      equity,
      totalPnl: equity - this.initialCash,
      returnRate: (equity - this.initialCash) / this.initialCash,
      realizedPnl: this.realizedPnl,
      unrealizedPnl: equity - this.cash - holdingsCost,
      totalDividends: this.totalDividends,
      totalFees: this.totalFees,
      maxDrawdown,
      cagr,
      elapsedTurns,
      elapsedMonths,
      tradeCount: this.tradeCount,
      dividendCount: this.dividendCount,
      benchmarkReturnRate,
      bestStock: stockBreakdown[0] ?? null,
      worstStock: stockBreakdown.at(-1) ?? null,
      stockBreakdown,
    };
  }
}

const freshStats = () => ({ realizedPnl: 0, totalDividends: 0, traded: false });

// 데이터셋 뉴스를 시장 뉴스 모양으로 바꾼다. 실제 기사라 변동률·전후 가격은 미리 알려 주지 않는다 (스포일러 방지).
function toHistoricalNews(item) {
  return {
    id: item.id,
    turn: item.turn,
    date: item.date ?? null,
    month: item.month ?? null,
    category: item.category ?? "company",
    stockId: item.stockId ?? null,
    publisher: item.publisher ?? null,
    headline: item.headline,
    summary: item.summary ?? "",
    url: item.url ?? null,
    source: "historical",
    changePercent: null,
    spoilerFree: true,
    priceBefore: null,
    priceAfter: null,
  };
}
