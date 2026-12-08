// 화면 어댑터 계약 1.0.0용 API (/api/v1). 기존 /api 주소는 그대로 둔다.
// 응답은 ui/mock-adapter.mjs가 돌려주는 결과(receipt)와 같은 모양이다.
import { Router } from "express";
import { GameError } from "./market.mjs";
import { toContractState } from "./contract.mjs";

export function createContractRouter(market) {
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
  router.post("/turns", (req, res) => {
    const pending = market.snapshot().orders;
    market.advanceTurn();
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
    res.json({
      ok: true,
      events: next.events.filter((event) => event.turn === next.turn),
      filledOrders,
      dividends: next.history.filter((entry) => entry.type === "DIVIDEND" && entry.turn === next.turn),
      state: next,
    });
  });

  // 100만 원으로 다시 시작. 본문 { "seed": 123 }을 주면 같은 시장을 재현한다.
  router.post("/reset", (req, res) => {
    market.reset({ seed: req.body?.seed ?? Date.now() });
    res.json({ ok: true, state: state() });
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
