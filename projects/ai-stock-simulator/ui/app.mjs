import { createChartController } from "./chart.mjs";
import {
  byId, currentPrice as price, direction, el, movement, number, percent, previousClose, signed, tick, tickDown, tickUp, won,
} from "./utils.mjs";

const sample = {
  initialCash: 1_000_000,
  cash: 900_000,
  stocks: [
    {
      name: "삼송전자",
      holding: 2,
      averagePrice: 50_000,
      // 턴별 [시가, 고가, 저가, 종가, 거래량]
      turns: [
        [47_200, 47_900, 47_000, 47_500, 1_284_000],
        [47_600, 49_100, 47_400, 48_900, 2_105_000],
        [48_800, 49_000, 48_300, 48_500, 1_532_000],
        [48_600, 49_900, 48_400, 49_700, 1_876_000],
        [49_600, 49_800, 49_100, 49_300, 1_201_000],
        [49_400, 50_400, 49_200, 50_200, 1_654_000],
        [50_100, 50_500, 49_800, 50_000, 1_112_000],
        [50_100, 51_200, 49_900, 51_000, 2_348_000],
      ],
      // 현재가에서 가까운 호가부터의 잔량(주)
      book: { asks: [1_820, 2_640, 3_175, 2_210, 4_030], bids: [2_465, 3_310, 1_980, 2_870, 3_560] },
    },
    {
      name: "한빛물류",
      holding: 0,
      averagePrice: 0,
      turns: [
        [21_000, 21_350, 20_950, 21_200, 412_000],
        [21_250, 21_300, 20_800, 20_900, 538_000],
        [20_900, 21_200, 20_850, 21_100, 367_000],
        [21_050, 21_100, 20_300, 20_400, 845_000],
        [20_450, 20_700, 20_350, 20_600, 402_000],
        [20_550, 20_600, 20_150, 20_200, 611_000],
        [20_250, 20_300, 19_950, 20_000, 726_000],
        [20_050, 20_150, 19_900, 20_000, 389_000],
      ],
      book: { asks: [640, 925, 1_310, 780, 1_105], bids: [870, 1_215, 560, 1_490, 935] },
    },
  ],
};

for (const stock of sample.stocks) {
  stock.candles = stock.turns.map(([open, high, low, close, volume]) => ({ open, high, low, close, volume }));
}

const form = byId("order-form");
const quantity = byId("quantity");
const priceInput = byId("order-price");
const chart = createChartController({
  canvas: byId("price-chart"), legendEl: byId("chart-legend"), rangeButtons: [...document.querySelectorAll(".ranges button")],
});
let selected = sample.stocks[0];

const equity = sample.cash + sample.stocks.reduce((sum, stock) => sum + stock.holding * price(stock), 0);
byId("turn").textContent = `현재 ${selected.candles.length}턴`;
byId("equity").textContent = won(equity);
byId("cash").textContent = won(sample.cash);
byId("return").textContent = `${signed.format(equity - sample.initialCash)}원 (${percent.format(equity / sample.initialCash - 1)})`;
byId("return").className = direction(equity - sample.initialCash);

const stockButtons = sample.stocks.map((stock) => {
  const trend = direction(price(stock) - previousClose(stock));
  const button = el("button", "stock",
    el("span", "stock-name", stock.name, el("small", "", `보유 ${number.format(stock.holding)}주`)),
    el("span", "stock-quote",
      el("span", trend, number.format(price(stock))),
      el("small", trend, percent.format(price(stock) / previousClose(stock) - 1))));
  button.type = "button";
  button.addEventListener("click", () => {
    if (stock === selected) return;
    selected = stock;
    form.reset();
    renderSelection();
  });
  byId("stocks").append(button);
  return button;
});

function renderSelection() {
  stockButtons.forEach((button, index) => button.setAttribute("aria-pressed", sample.stocks[index] === selected));
  const current = selected.candles.at(-1);
  const previous = previousClose(selected);
  byId("quote-name").textContent = selected.name;
  byId("price").textContent = won(current.close);
  byId("change").textContent = movement(current.close, previous);
  byId("price").className = byId("change").className = direction(current.close - previous);
  for (const key of ["open", "high", "low"]) {
    byId(`stat-${key}`).textContent = number.format(current[key]);
    byId(`stat-${key}`).className = direction(current[key] - previous);
  }
  byId("stat-prev").textContent = number.format(previous);
  byId("stat-volume").textContent = number.format(current.volume);

  const held = selected.holding > 0;
  const profit = (current.close - selected.averagePrice) * selected.holding;
  byId("market-value").textContent = won(selected.holding * current.close);
  byId("profit").textContent = held ? `${signed.format(profit)}원 (${percent.format(current.close / selected.averagePrice - 1)})` : "—";
  byId("profit").className = held ? direction(profit) : "";
  byId("holding").textContent = `${number.format(selected.holding)}주`;
  byId("average-price").textContent = held ? won(selected.averagePrice) : "—";

  byId("order-stock").textContent = selected.name;
  byId("order-current").textContent = `현재가 ${won(current.close)}`;
  priceInput.value = current.close;
  renderBook();
  renderOrder();
  chart.update({ stock: selected });
}

function renderBook() {
  const current = price(selected);
  const previous = previousClose(selected);
  const asks = [];
  let level = current;
  for (const size of selected.book.asks) {
    level = tickUp(level);
    asks.push([level, size]);
  }
  const bids = [];
  level = current;
  selected.book.bids.forEach((size, index) => {
    if (index) level = tickDown(level);
    bids.push([level, size]);
  });
  const largest = Math.max(...selected.book.asks, ...selected.book.bids);
  const row = ([value, size], side) => {
    const amount = el("td", "qty", number.format(size));
    amount.style.setProperty("--fill", `${Math.round(size / largest * 100)}%`);
    const button = el("button", `level ${direction(value - previous)}`,
      number.format(value), el("small", "", percent.format(value / previous - 1)));
    button.type = "button";
    button.dataset.price = value;
    const cells = [amount, el("td", "price", button), el("td", "qty")];
    const tr = el("tr", side, ...(side === "ask" ? cells : cells.reverse()));
    if (value === current) tr.classList.add("current");
    return tr;
  };
  byId("book").replaceChildren(...asks.reverse().map((entry) => row(entry, "ask")), ...bids.map((entry) => row(entry, "bid")));
  byId("ask-total").textContent = number.format(selected.book.asks.reduce((sum, size) => sum + size, 0));
  byId("bid-total").textContent = number.format(selected.book.bids.reduce((sum, size) => sum + size, 0));
}

byId("book").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-price]");
  if (!button) return;
  form.elements.type.value = "limit";
  priceInput.value = button.dataset.price;
  renderOrder();
});

function orderState() {
  const selling = form.elements.side.value === "sell";
  const market = form.elements.type.value === "market";
  if (market) priceInput.value = price(selected);
  const orderPrice = priceInput.valueAsNumber;
  const priceOk = Number.isInteger(orderPrice) && orderPrice > 0 && orderPrice % tick(orderPrice) === 0;
  const unitPrice = priceOk ? orderPrice : price(selected);
  const limit = selling ? selected.holding : Math.floor(sample.cash / unitPrice);
  return { selling, market, priceOk, unitPrice, limit };
}

function renderOrder() {
  const { selling, market, priceOk, unitPrice, limit } = orderState();
  form.dataset.side = selling ? "sell" : "buy";
  priceInput.disabled = market;
  form.querySelectorAll('[data-step="price"]').forEach((button) => { button.disabled = market; });
  byId("tick-note").textContent = market ? "현재가 기준으로 계산합니다." : `호가 단위 ${won(tick(unitPrice))}`;
  priceInput.setCustomValidity(priceOk ? "" : "호가 단위에 맞지 않는 가격");
  quantity.max = limit;
  quantity.disabled = limit === 0;
  form.querySelectorAll('[data-step="quantity"], [data-ratio]').forEach((button) => { button.disabled = limit === 0; });
  const valid = priceOk && limit > 0 && quantity.validity.valid;
  byId("available-label").textContent = selling ? "매도 가능" : "매수 가능";
  byId("available").textContent = selling
    ? `${number.format(limit)}주`
    : `${number.format(limit)}주 · 현금 ${won(sample.cash)}`;
  byId("estimate").textContent = valid ? won(quantity.valueAsNumber * unitPrice) : "—";
  const button = byId("preview-order");
  button.disabled = !valid;
  button.textContent = selling ? "매도 확인" : "매수 확인";
  byId("order-status").textContent = !priceOk ? `가격을 ${won(tick(unitPrice))} 단위로 입력하세요.`
    : limit === 0 ? (selling ? "보유한 주식이 없습니다." : "주문 가능 현금이 부족합니다.")
    : !quantity.validity.valid ? `1~${number.format(limit)}주를 입력하세요.` : "";
}

form.addEventListener("input", renderOrder);
form.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-step], button[data-ratio]");
  if (!button || button.disabled) return;
  const { limit } = orderState();
  if (button.dataset.ratio) {
    quantity.value = Math.max(1, Math.floor(limit * Number(button.dataset.ratio)));
  } else if (button.dataset.step === "quantity") {
    const next = (Number.isInteger(quantity.valueAsNumber) ? quantity.valueAsNumber : 0) + Number(button.dataset.dir);
    quantity.value = Math.min(Math.max(next, 1), Math.max(limit, 1));
  } else {
    const current = priceInput.valueAsNumber > 0 ? priceInput.valueAsNumber : price(selected);
    priceInput.value = button.dataset.dir === "1" ? tickUp(current) : tickDown(current);
  }
  renderOrder();
});
form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (byId("preview-order").disabled || !form.checkValidity()) return;
  const { selling, market, unitPrice } = orderState();
  const how = market ? "시장가" : `지정가 ${won(unitPrice)}`;
  byId("order-status").textContent = `${selected.name} ${number.format(quantity.valueAsNumber)}주 ${how} ${selling ? "매도" : "매수"} 미리보기`;
});

renderSelection();
