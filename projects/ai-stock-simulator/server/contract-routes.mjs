// 화면 어댑터 계약 1.0.0용 API (/api/v1). 기존 /api 주소는 그대로 둔다.
// 응답은 ui/mock-adapter.mjs가 돌려주는 결과(receipt)와 같은 모양이다.
import { Router } from "express";
import { GameError } from "./market.mjs";
import { toContractState } from "./contract.mjs";
import { HISTORICAL_SIMULATION_MODE, VIRTUAL_SIMULATION_MODE } from "./historical-data.mjs";

const MAX_TURN_STEP = 120; // 역사 리플레이 10년(120개월)을 한 번에 넘길 수 있다
const SIMULATION_MODES = [VIRTUAL_SIMULATION_MODE, HISTORICAL_SIMULATION_MODE];

export function createContractRouter(market, { newsDesk = null } = {}) {
  const router = Router();
  const state = () => toContractState(market.snapshot());

  // 화면 전체 상태
  router.get("/state", (req, res) => res.json(state()));

  router.post("/events", (req, res) => {
    market.applyNews(req.body);
    res.status(201).json({ ok: true, message: "뉴스를 시장 가격에 반영했습니다.", state: state() });
  });

  // 주문. 즉시 체결이면 code "FILLED"와 trade, 대기면 code "OPEN"과 order를 준다.
  router.post("/orders", (req, res) => {
    const { order, trade } = market.placeOrder(req.body);
    const next = state();
    res.status(201).json(trade
      ? { ok: true, code: "FILLED", message: "주문이 체결되었습니다.", order: null,
        trade: next.history.find((entry) => entry.id === `trade-${trade.id}`), state: next }
      : { ok: true, code: "OPEN", message: "지정가 주문을 접수했습니다.", trade: null,
        order: next.openOrders.find((item) => item.id === String(order.id)), state: next });
  });

  // 대기 주문 취소. 화면은 주문 ID를 문자열로 보낸다.
  router.delete("/orders/:id", (req, res) => {
    market.cancelOrder(Number(req.params.id));
    res.json({ ok: true, message: "주문을 취소했습니다.", state: state() });
  });

  // 한 턴 진행. 이번 턴에 체결된 대기 주문, 배당, 이벤트를 함께 준다.
  // 본문 { "count": 12 }로 여러 턴(역사 리플레이는 여러 달)을 한 번에 넘긴다.
  // { "clampToEnd": true }면 남은 턴보다 많이 요청해도 마지막 턴까지만 넘긴다.
  router.post("/turns", (req, res) => {
    const { count = 1, clampToEnd = false } = req.body ?? {};
    if (!Number.isSafeInteger(count) || count < 1 || count > MAX_TURN_STEP) {
      throw new GameError(`count는 1~${MAX_TURN_STEP} 사이의 정수여야 합니다.`);
    }
    const left = market.remainingTurns();
    if (market.marketPhase === "CLOSED" || left === 0) market.advanceTurn(); // 장마감 오류를 그대로 던진다
    if (!clampToEnd && count > left) throw new GameError(`남은 턴은 ${left}턴입니다.`);
    const steps = Math.min(count, left);
    const prevTurn = market.turn;
    const pending = market.snapshot().orders;
    for (let i = 0; i < steps; i += 1) market.advanceTurn();
    // 확률로 AI 뉴스 발행. 응답을 기다리지 않아 다음 상태 조회에서 보인다. 여러 턴 건너뛰기와 역사 리플레이에서는 쓰지 않는다.
    if (steps === 1 && market.simulationMode === VIRTUAL_SIMULATION_MODE) newsDesk?.afterTurn();
    const game = market.snapshot();
    const next = toContractState(game);
    const remaining = new Set(game.orders.map((order) => order.id));
    const filledIds = new Set(game.trades.map((trade) => trade.orderId));
    const filledOrders = pending
      .filter((order) => !remaining.has(order.id) && filledIds.has(order.id))
      .map((order) => ({
        ...order, id: String(order.id), status: "FILLED",
        stockName: next.stocks.find((stock) => stock.id === order.stockId)?.name ?? order.stockId,
      }));
    const advanced = (entry) => entry.turn > prevTurn && entry.turn <= next.turn;
    res.json({
      ok: true,
      steps,
      events: next.events.filter(advanced),
      filledOrders,
      dividends: next.history.filter((entry) => entry.type === "DIVIDEND" && advanced(entry)),
      state: next,
    });
  });

  // 다시 시작. 본문 { "seed": 123 }을 주면 같은 시장을 재현한다.
  // { "simulationMode": "historical" }(또는 "mode")로 모드를 바꿔 시작할 수 있다. 없으면 지금 모드를 유지한다.
  router.post("/reset", (req, res) => {
    const { seed, simulationMode, mode } = req.body ?? {};
    const requested = simulationMode ?? (SIMULATION_MODES.includes(mode) ? mode : undefined);
    market.reset({ seed: seed ?? Date.now(), simulationMode: requested });
    res.json({ ok: true, state: state() });
  });

  // 모드 전환: { "simulationMode": "virtual" | "historical", "seed"?: 123 }. 새 게임으로 시작한다.
  router.post("/mode", (req, res) => {
    const { simulationMode, seed } = req.body ?? {};
    if (!SIMULATION_MODES.includes(simulationMode)) {
      throw new GameError("simulationMode는 virtual 또는 historical이어야 합니다.");
    }
    market.reset({ seed: seed ?? Date.now(), simulationMode });
    res.json({
      ok: true,
      simulationMode,
      message: simulationMode === HISTORICAL_SIMULATION_MODE
        ? "실제 역사 리플레이(2016~2025)로 시작했습니다."
        : "가상 시장으로 시작했습니다.",
      state: state(),
    });
  });

  // AI 뉴스 한 건을 만들어 지금 턴에 반영한다. 본문 { "stockId": "samsong" }은 선택.
  // AI를 못 쓰면 예제 뉴스로 대신하고 code "EXAMPLE"로 알려 준다.
  router.post("/news/generate", async (req, res) => {
    if (market.simulationMode === HISTORICAL_SIMULATION_MODE) {
      throw new GameError("실제 역사 리플레이 모드에서는 임의 AI 뉴스를 발행하지 않습니다.");
    }
    if (!newsDesk) throw new GameError("뉴스 생성 기능이 꺼져 있습니다.", 503);
    const { news, source, reason } = await newsDesk.publish({ stockId: req.body?.stockId });
    const next = state();
    res.status(201).json({
      ok: true, code: source === "ai" ? "AI" : "EXAMPLE",
      message: source === "ai" ? "AI 뉴스를 반영했습니다." : "AI 뉴스를 만들지 못해 예제 뉴스를 반영했습니다.",
      reason: reason ?? null, event: next.events.find((event) => event.id === `news-${news.id}`), state: next,
    });
  });

  // 규칙 위반은 계약대로 ok: false 결과로 돌려준다. 상태는 바뀌지 않는다.
  router.use((err, req, res, next) => {
    const known = err instanceof GameError || err instanceof TypeError || err instanceof RangeError;
    if (!known) return next(err);
    res.status(err.status ?? 400).json({
      ok: false, code: "REJECTED", message: err.message, order: null, trade: null, state: state(),
    });
  });

  return router;
}
