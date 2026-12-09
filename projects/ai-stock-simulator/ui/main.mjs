// 거래 화면 진입점: 어댑터 스냅샷을 구독해 모든 패널을 다시 그리고, 종목 선택·탭·뉴스 필터·모드 전환을 연결한다.
import "./http-adapter.mjs";
import { createActiveAdapter } from "./adapter.mjs";
import { createChartController } from "./chart.mjs";
import { createTurnControls } from "./controls.mjs";
import { createEquityChartController } from "./equity-chart.mjs";
import { createOrderForm } from "./order.mjs";
import {
  all, renderAccount, renderBook, renderNews, renderPortfolio, renderQuote, renderScorecard, renderWatchlist, showBanner,
} from "./panels.mjs";
import { byId, isHistoricalState } from "./utils.mjs";

// 모드별 차트 기간 버튼: [라벨, 캔들 수(0 = 전체)]와 기본 기간
const RANGE_PRESETS = {
  virtual: { ranges: [["5턴", 5], ["10턴", 10], ["20턴", 20], ["전체", 0]], initial: 0 },
  historical: { ranges: [["1년", 12], ["3년", 36], ["5년", 60], ["전체", 0]], initial: 36 },
};

const adapter = createActiveAdapter();
let state = adapter.getState(), selectedStockId = state.stocks[0]?.id ?? null;
let activePortfolioTab = "holdings", newsFilter = "all", appliedMode = null;
const getState = () => state;
const tabButtons = all(".tabs [role='tab']");
const rangeButtons = all(".ranges button[data-size]");
const chart = createChartController({ canvas: byId("price-chart"), legendEl: byId("chart-legend"), rangeButtons });
const equityChart = createEquityChartController({ canvas: byId("equity-chart"), metaEl: byId("equity-meta") });
const order = createOrderForm({ adapter, getState, getSelectedStock });
const controls = createTurnControls({ adapter, getState, onReset: () => order.reset() });

function getSelectedStock() {
  if (!state?.stocks?.length) return null;
  const found = state.stocks.find((item) => item.id === selectedStockId);
  if (found) return found;
  selectedStockId = state.stocks[0].id;
  order.resetPrice();
  return state.stocks[0];
}

// 가상 시장 ↔ 실제 역사 리플레이가 바뀌면 종목·차트 기간·주문 폼을 새 모드에 맞춘다.
function applyModeUi() {
  const mode = isHistoricalState(state) ? "historical" : "virtual";
  if (mode === appliedMode) return;
  const first = appliedMode === null;
  appliedMode = mode;
  const preset = RANGE_PRESETS[mode];
  rangeButtons.forEach((button, index) => {
    const [label, size] = preset.ranges[index] ?? preset.ranges.at(-1);
    button.textContent = label;
    button.dataset.size = String(size);
  });
  byId("chart-title").textContent = mode === "historical" ? "월봉 차트" : "차트";
  chart.setRange(preset.initial);
  if (!first) {
    controls.stop();
    selectedStockId = state.stocks[0]?.id ?? null;
    order.reset();
    newsFilter = "all";
  }
}

function renderAll() {
  applyModeUi();
  const selected = getSelectedStock();
  controls.render();
  byId("btn-sample-news").disabled = state.marketPhase === "CLOSED" || !adapter.applyEvent;
  renderScorecard(state, { canSwitchMode: typeof adapter.setSimulationMode === "function" });
  renderQuote(selected, state);
  chart.update({ stock: selected, events: state.events });
  renderBook(selected, state);
  order.sync(selected);
  renderAccount(state.account);
  equityChart.update({ points: state.equityHistory ?? [], initialCash: state.account.initialCash });
  renderPortfolio(state, activePortfolioTab, selectedStockId);
  renderNews(state, selected, newsFilter);
  renderWatchlist(state, selectedStockId);
}

function selectStock(stockId) {
  if (stockId === selectedStockId || !state.stocks.some(stock => stock.id === stockId)) return;
  selectedStockId = stockId;
  order.resetPrice();
  order.clearFeedback();
  renderAll();
}

function onStateChange(nextState) {
  const wasClosed = state.marketPhase === "CLOSED";
  state = nextState;
  order.clearFeedback();
  if (state.marketPhase === "CLOSED") controls.stop();
  renderAll();
  // 라운드가 끝나는 순간 성적표가 보이도록 화면 위쪽으로 올린다.
  if (!wasClosed && state.marketPhase === "CLOSED") {
    byId("scorecard-panel").scrollIntoView?.({ behavior: "smooth", block: "start" });
  }
}

tabButtons.forEach((btn, index) => {
  btn.addEventListener("click", () => {
    activePortfolioTab = btn.dataset.tab;
    renderPortfolio(state, activePortfolioTab, selectedStockId);
  });
  btn.addEventListener("keydown", (event) => {
    const count = tabButtons.length;
    const next = { Home: 0, End: count - 1, ArrowLeft: (index + count - 1) % count, ArrowRight: (index + 1) % count }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    tabButtons[next].click();
    tabButtons[next].focus();
  });
});

document.addEventListener("click", event => {
  const cancel = event.target.closest("[data-cancel-order]");
  if (cancel) {
    const res = adapter.cancelOrder(cancel.dataset.cancelOrder);
    showBanner(res.message || (res.ok ? "주문을 취소했습니다." : "주문 취소에 실패했습니다."), res.ok ? "info" : "error");
  }
  const trigger = event.target.closest("[data-select-stock], [data-stock-id]");
  if (trigger) selectStock(trigger.dataset.selectStock ?? trigger.dataset.stockId);
});

all("[data-news-filter]").forEach((btn) => {
  btn.addEventListener("click", () => {
    newsFilter = btn.dataset.newsFilter;
    renderNews(state, getSelectedStock(), newsFilter);
  });
});

byId("btn-scorecard-retry").addEventListener("click", () => controls.restart({ confirm: false }));
byId("btn-scorecard-switch").addEventListener("click", (event) => controls.switchMode(event.currentTarget.dataset.targetMode));

const refreshWatchlist = () => renderWatchlist(state, selectedStockId);
byId("stock-search").addEventListener("input", refreshWatchlist);
byId("stock-sector").addEventListener("change", refreshWatchlist);
byId("stock-sort").addEventListener("change", refreshWatchlist);

const unsubscribe = adapter.subscribe(onStateChange);
byId("btn-sample-news").addEventListener("click", () => {
  const stock = getSelectedStock();
  if (!stock || !adapter.applyEvent || isHistoricalState(state)) return;
  const positive = state.events.filter(event => event.category === "company").length % 2 === 0;
  const result = adapter.applyEvent({ stockId: stock.id, changePercent: positive ? 2 : -2,
    headline: `[예제] ${stock.name} ${positive ? "신규 계약 체결 (+2%)" : "수요 둔화 (-2%)"}` });
  showBanner(result.message || "예제 뉴스를 반영했습니다.", result.ok ? "info" : "error");
});
renderAll();

window.addEventListener("pagehide", event => {
  controls.stop();
  if (event.persisted) return;
  unsubscribe();
  chart.destroy();
  equityChart.destroy();
});
