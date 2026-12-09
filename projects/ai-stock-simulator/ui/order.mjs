// 주문 입력 폼: 호가 단위·가격 제한폭 검증, 주문 가능 수량, 예상 정산 금액과 주문 제출을 맡는다.
import {
  byId, currentPrice, estimateOrder, isValidTick, maxBuyQuantity, previousClose, priceLimits, tick, tickDown, tickUp, won,
} from "./utils.mjs";
import { all, fmt, shares, show, showBanner } from "./panels.mjs";

export function createOrderForm({ adapter, getState, getSelectedStock }) {
  const form = byId("order-form"), priceInput = byId("order-price"), quantityInput = byId("quantity");
  let priceDirty = false, savedLimitPrice = null, orderFeedback = null;

  function setOrderStatus(text, tone = "") {
    const orderStatusEl = byId("order-status");
    orderStatusEl.textContent = text;
    if (tone && text) orderStatusEl.dataset.tone = tone;
    else delete orderStatusEl.dataset.tone;
  }

  function computeOrderModel(stock) {
    const state = getState();
    const isClosed = state.marketPhase === "CLOSED" || !stock;
    const selling = form.elements.side.value === "sell";
    const market = form.elements.type.value === "market";
    const close = currentPrice(stock), prev = previousClose(stock);
    // priceLimitRatio가 null이면(역사 월봉 리플레이) 가격 제한폭이 없다. 호가 단위와 양수 가격만 검사한다.
    const limitRatio = state.config.priceLimitRatio;
    const unlimited = limitRatio == null;
    const { lower, upper } = unlimited ? { lower: 1, upper: Infinity } : priceLimits(prev, limitRatio);

    const bestQuote = stock?.book?.[selling ? "bids" : "asks"]?.[0]?.[0];
    const orderPrice = market ? bestQuote ?? close : priceInput.valueAsNumber;
    const crossesBook = bestQuote > 0 && (selling ? orderPrice <= bestQuote : orderPrice >= bestQuote);
    const effectivePrice = crossesBook ? bestQuote : orderPrice;
    const positive = Number.isFinite(orderPrice) && orderPrice > 0;
    let priceError = "";
    if (!stock) priceError = "선택된 종목이 없습니다.";
    else if (market) {
      if (!(Number.isSafeInteger(orderPrice) && orderPrice > 0)) priceError = "체결 가능한 호가가 없습니다.";
    } else if (!positive) priceError = "주문 가격을 입력하세요.";
    else if (!isValidTick(orderPrice)) priceError = `가격을 ${won(tick(orderPrice))} 단위로 입력하세요.`;
    else if (!unlimited && (orderPrice < lower || orderPrice > upper)) {
      priceError = `가격 제한폭(±${Math.round(limitRatio * 100)}%) 범위 ${won(lower)} ~ ${won(upper)} 내에서 입력하세요.`;
    }
    const tickUnit = won(tick(positive ? orderPrice : close || 1));
    const tickNote = !stock ? "종목을 선택하세요." : market ? "최우선 호가 기준 즉시 체결"
      : unlimited ? `호가 단위 ${tickUnit} · 월봉 자유 지정가` : `호가 단위 ${tickUnit} · 상·하한 ${fmt(lower)}~${fmt(upper)}원`;
    const limit = !stock ? 0 : selling ? Math.max(0, stock.holding - stock.reservedHolding)
      : maxBuyQuantity({ ...state.config, availableCash: state.account.availableCash, unitPrice: priceError ? close : effectivePrice });
    return { isClosed, selling, market, close, lower, upper, priceOk: !priceError, priceError, tickNote, orderPrice, effectivePrice, limit };
  }

  function render(clampQty = false) {
    const state = getState();
    const stock = getSelectedStock();
    const { isClosed, selling, market, close, priceOk, priceError, tickNote, effectivePrice, limit } = computeOrderModel(stock);
    form.dataset.side = selling ? "sell" : "buy";
    for (const input of all('input[name="side"], input[name="type"]')) input.disabled = isClosed;
    show("order-stock", stock ? stock.name : "—");
    show("order-current", stock ? `현재가 ${won(close)}` : "");
    if (market) priceInput.value = effectivePrice > 0 ? String(effectivePrice) : "";
    priceInput.disabled = isClosed || market;
    for (const button of all('[data-step="price"]')) button.disabled = isClosed || market;
    show("tick-note", tickNote);
    priceInput.setCustomValidity(priceOk || isClosed ? "" : priceError);
    const wasDisabled = quantityInput.disabled;
    const unavailable = isClosed || limit === 0;
    quantityInput.disabled = unavailable;
    quantityInput.placeholder = unavailable ? "0" : "1";
    quantityInput.max = unavailable ? "0" : String(limit);
    if (unavailable) quantityInput.value = "";
    else if (clampQty || (wasDisabled && !quantityInput.value)) {
      const qty = quantityInput.valueAsNumber;
      quantityInput.value = Number.isSafeInteger(qty) ? Math.min(limit, Math.max(1, qty)) : 1;
    }
    const parsedQty = quantityInput.valueAsNumber;
    const qtyValid = Number.isSafeInteger(parsedQty) && parsedQty >= 1 && parsedQty <= limit;
    for (const button of all('[data-step="quantity"]')) {
      const boundary = button.dataset.dir === "-1" ? parsedQty <= 1 : parsedQty >= limit;
      button.disabled = unavailable || (Number.isSafeInteger(parsedQty) && boundary);
    }
    for (const button of all("[data-ratio]")) {
      button.disabled = unavailable || Math.floor(limit * Number(button.dataset.ratio)) < 1;
    }
    show("available-label", selling ? "매도 가능" : "매수 가능");
    if (selling) {
      const reservedText = stock?.reservedHolding > 0 ? ` (대기 ${fmt(stock.reservedHolding)}주)` : "";
      show("available", `${fmt(limit)}주${reservedText}`);
    } else {
      show("available", `${fmt(limit)}주 · 가용 ${won(state.account.availableCash)}`);
    }
    const valid = !isClosed && priceOk && limit > 0 && qtyValid;
    byId("order-tax-row").hidden = !selling;
    const estimate = valid && estimateOrder({ ...state.config, side: selling ? "sell" : "buy", price: effectivePrice, quantity: parsedQty });
    for (const [id, key] of [["order-fee", "fee"], ["order-tax", "tax"], ["estimate", "net"]]) {
      show(id, estimate ? won(estimate[key]) : "—");
    }
    byId("submit-order").disabled = !valid;
    byId("submit-order").textContent = isClosed ? "장마감 (주문 불가)" : selling ? "매도 주문" : "매수 주문";
    if (isClosed) return setOrderStatus("라운드가 종료되어 주문할 수 없습니다.", "info");
    if (orderFeedback) return setOrderStatus(orderFeedback.text, orderFeedback.tone);
    if (!priceOk) return setOrderStatus(priceError, "error");
    if (!limit) {
      const noShares = stock?.reservedHolding > 0 ? "보유 수량이 모두 미체결 주문에 묶여 있습니다." : "보유한 주식이 없습니다.";
      return setOrderStatus(selling ? noShares : "주문 가능 현금이 부족합니다.", "info");
    }
    setOrderStatus(qtyValid ? "" : `1~${fmt(limit)}주를 입력하세요.`, qtyValid ? "" : "error");
  }

  byId("book").addEventListener("click", (event) => {
    if (getState().marketPhase === "CLOSED") return;
    const button = event.target.closest("button[data-price]");
    if (!button) return;
    form.elements.type.value = "limit";
    priceInput.value = button.dataset.price;
    priceDirty = true;
    savedLimitPrice = null;
    orderFeedback = null;
    render();
  });

  form.addEventListener("change", (event) => {
    const { name, value } = event.target;
    if (name !== "side" && name !== "type") return;
    if (name === "type" && value === "market") savedLimitPrice = priceDirty ? priceInput.value : null;
    if (name === "type" && value === "limit") {
      const selected = getSelectedStock();
      if (savedLimitPrice !== null) priceInput.value = savedLimitPrice;
      else if (!priceDirty && selected) priceInput.value = currentPrice(selected);
      savedLimitPrice = null;
    }
    orderFeedback = null;
    render(true);
  });
  form.addEventListener("input", ({ target }) => {
    if (target !== priceInput && target !== quantityInput) return;
    if (target === priceInput) priceDirty = true;
    orderFeedback = null;
    render();
  });
  form.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-step], button[data-ratio]");
    if (!button || button.disabled) return;
    const stock = getSelectedStock();
    if (!stock || getState().marketPhase === "CLOSED") return;
    orderFeedback = null;
    const model = computeOrderModel(stock);
    if (button.dataset.ratio) {
      const qty = Math.floor(model.limit * Number(button.dataset.ratio));
      if (qty >= 1) quantityInput.value = qty;
    } else if (button.dataset.step === "quantity" && model.limit > 0) {
      const qty = quantityInput.valueAsNumber;
      const stepped = (Number.isSafeInteger(qty) ? qty : 0) + Number(button.dataset.dir);
      quantityInput.value = Math.min(model.limit, Math.max(1, stepped));
    } else if (button.dataset.step === "price" && !model.market) {
      const base = priceInput.valueAsNumber > 0 ? priceInput.valueAsNumber : currentPrice(stock);
      const stepped = button.dataset.dir === "1" ? tickUp(base) : tickDown(base);
      priceInput.value = Math.min(model.upper, Math.max(model.lower, stepped));
      priceDirty = true;
    }
    render();
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const stock = getSelectedStock();
    if (!stock || getState().marketPhase === "CLOSED") return;
    const model = computeOrderModel(stock);
    const quantity = quantityInput.valueAsNumber;
    if (!model.priceOk || !Number.isSafeInteger(quantity) || quantity < 1 || quantity > model.limit) {
      orderFeedback = null;
      return render();
    }
    const side = model.selling ? "sell" : "buy", label = model.selling ? "매도" : "매수";
    const request = { stockId: stock.id, side, type: model.market ? "market" : "limit", quantity };
    if (!model.market) request.price = model.orderPrice;
    const res = adapter.submitOrder(request);
    const fill = res.ok && res.code === "FILLED" && res.trade;
    const order = res.ok && res.code === "OPEN" && res.order;
    if (fill || order) {
      priceDirty = false;
      savedLimitPrice = null;
      const text = fill ? `${stock.name} ${shares(fill.quantity)} ${label} 체결 (${won(fill.price)} · 정산 ${won(fill.netAmount)})`
        : `${stock.name} ${shares(order.quantity)} 지정가(${won(order.price)}) ${label} 접수`;
      orderFeedback = { text, tone: fill ? "success" : "info" };
      showBanner(text, orderFeedback.tone);
    } else orderFeedback = { text: res.message || "주문을 처리할 수 없습니다.", tone: "error" };
    render(true);
  });

  return {
    render,
    sync(selected) {
      if (selected && !priceDirty && form.elements.type.value === "limit") priceInput.value = String(currentPrice(selected));
      render(true);
    },
    clearFeedback() {
      orderFeedback = null;
    },
    resetPrice() {
      priceDirty = false;
      savedLimitPrice = null;
    },
    reset() {
      priceDirty = false;
      savedLimitPrice = null;
      orderFeedback = null;
      form.elements.side.value = "buy";
      form.elements.type.value = "limit";
      quantityInput.value = "1";
    },
  };
}
