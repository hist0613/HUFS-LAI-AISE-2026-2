// 상단 진행 바: 모드 전환(가상 시장 ↔ 실제 역사), 턴·장 상태 표시, 다음 턴·여러 달 건너뛰기,
// 자동 진행과 속도, 다시 시작, 알림 배너 닫기.
import { all, fmt, show, showBanner, signedWon, whenText } from "./panels.mjs";
import { byId, formatYearMonth, isHistoricalState, percent, won } from "./utils.mjs";

const MODE_LABELS = { virtual: "가상 시장", historical: "실제 역사 리플레이 (2016~2025)" };

export function createTurnControls({ adapter, getState, onReset }) {
  const autoPlayBtn = byId("btn-auto-play"), autoSpeedSelect = byId("auto-speed");
  const modeButtons = all("[data-sim-mode]"), jumpButtons = all("[data-jump-turns]");
  let autoPlayTimer = null;

  function setAutoPlay(running) {
    window.clearInterval(autoPlayTimer);
    autoPlayTimer = running && getState().marketPhase !== "CLOSED"
      ? window.setInterval(() => advance(), Number(autoSpeedSelect.value) || 2000) : null;
    autoPlayBtn.setAttribute("aria-pressed", String(autoPlayTimer !== null));
    autoPlayBtn.textContent = autoPlayTimer !== null ? "일시정지" : "자동 진행";
  }

  function render() {
    const state = getState();
    const isDemo = state.mode === "demo", isClosed = state.marketPhase === "CLOSED";
    const historical = isHistoricalState(state);
    const modeBadge = byId("mode-badge");
    modeBadge.textContent = isDemo ? "UI 데모 모드" : "실시간 연동";
    modeBadge.dataset.mode = isDemo ? "demo" : "live";
    byId("sim-mode-switch").hidden = typeof adapter.setSimulationMode !== "function";
    for (const button of modeButtons) {
      button.setAttribute("aria-pressed", String(button.dataset.simMode === (state.simulationMode ?? "virtual")));
    }
    show("turn", historical
      ? `${formatYearMonth(state.scenario?.currentDate) || whenText(state, state.turn)} (${fmt(state.turn)} / ${fmt(state.maxTurns)}개월)`
      : `현재 ${fmt(state.turn)} / ${fmt(state.maxTurns)}턴`);
    const phaseEl = byId("market-phase");
    phaseEl.textContent = isClosed ? "장마감" : "정규장";
    phaseEl.dataset.phase = state.marketPhase;
    const nextBtn = byId("btn-next-turn");
    nextBtn.textContent = historical ? "+1개월" : "다음 턴";
    nextBtn.disabled = isClosed;
    for (const button of jumpButtons) {
      button.hidden = !historical;
      button.disabled = isClosed;
    }
    autoPlayBtn.disabled = autoSpeedSelect.disabled = isClosed;
  }

  function roundEndBanner(next) {
    const acc = next.account;
    const when = isHistoricalState(next) ? formatYearMonth(next.scenario?.currentDate) : `${fmt(next.turn)}/${fmt(next.maxTurns)}턴`;
    showBanner(`라운드 종료 (${when}) · 최종 총자산 ${won(acc.equity)} (총 손익 ${signedWon(acc.totalPnl)}, ${percent.format(acc.returnRate)}) · 아래 투자 성적표를 확인하세요`,
      acc.totalPnl >= 0 ? "success" : "info");
  }

  // count가 없으면 한 턴(한 달), 있으면 여러 달을 한 번에 넘긴다 (남은 기간보다 길면 마지막 달까지).
  function advance(count) {
    const res = count ? adapter.nextTurn({ count, clampToEnd: true }) : adapter.nextTurn();
    if (!res.ok) {
      setAutoPlay(false);
      showBanner(res.message || "더 이상 턴을 진행할 수 없습니다.", "warn");
      return;
    }
    const next = res.state;
    if (next.marketPhase === "CLOSED") {
      setAutoPlay(false);
      roundEndBanner(next);
      return;
    }
    const historical = isHistoricalState(next);
    const when = whenText(next, next.turn, next.scenario?.currentDate);
    const parts = [count ? `${fmt(res.steps ?? count)}개월 진행 (${when})` : `${when} 진행`];
    if (res.filledOrders?.length) parts.push(`지정가 체결 ${fmt(res.filledOrders.length)}건`);
    if (res.dividends?.length) {
      const divTotal = res.dividends.reduce((sum, item) => sum + item.netAmount, 0);
      parts.push(`배당 입금 ${fmt(res.dividends.length)}건 (+${won(divTotal)})`);
    }
    const news = res.events?.filter((ev) => ev.category !== "dividend") ?? [];
    if (historical) {
      if (news.length) parts.push(`새 실제 뉴스 ${fmt(news.length)}건`);
      if (!count && news[0]?.headline) parts.push(news[0].headline);
    } else {
      const topEvent = news[0] ?? res.events?.[0];
      if (topEvent?.headline) parts.push(topEvent.headline);
    }
    const tone = (res.filledOrders?.length || res.dividends?.length) ? "success" : "info";
    showBanner(parts.join(" · "), tone);
  }

  function startedBanner(res, prefix) {
    const { state } = res;
    const label = MODE_LABELS[state.simulationMode] ?? MODE_LABELS.virtual;
    showBanner(`${label} ${prefix} · ${whenText(state, state.turn, state.scenario?.currentDate)} · 초기 자금 ${won(state.account.initialCash)}`, "info");
  }

  // 체결·주문 흔적이 있는 진행 중 게임이면 초기화 전에 확인한다.
  function hasProgress(state) {
    if (state.marketPhase === "CLOSED") return false;
    return state.openOrders.length > 0 || state.history.some((entry) => entry.type === "BUY" || entry.type === "SELL");
  }

  function restart({ confirm = true } = {}) {
    if (confirm && !window.confirm("보유 종목·미체결 주문·거래 내역을 초기화하고 초기 자금으로 다시 시작할까요?")) return;
    setAutoPlay(false);
    onReset();
    const res = adapter.resetGame();
    if (res.ok) {
      const { state: next } = res;
      showBanner(`시뮬레이션을 초기화했습니다. 현재 ${whenText(next, next.turn, next.scenario?.currentDate)} · 초기 자금 ${won(next.account.initialCash)}`, "info");
    } else showBanner(res.message || "초기화에 실패했습니다.", "error");
  }

  function switchMode(target) {
    const state = getState();
    if (typeof adapter.setSimulationMode !== "function" || target === (state.simulationMode ?? "virtual")) return;
    if (hasProgress(state) && !window.confirm(`진행 중인 게임(보유 종목·주문·거래 내역)이 초기화됩니다. ${MODE_LABELS[target]} 모드로 전환할까요?`)) return;
    setAutoPlay(false);
    onReset();
    const res = adapter.setSimulationMode(target);
    if (res.ok) startedBanner(res, "모드로 전환했습니다");
    else showBanner(res.message || "모드를 전환하지 못했습니다.", "error");
  }

  byId("btn-next-turn").addEventListener("click", () => advance());
  for (const button of jumpButtons) button.addEventListener("click", () => advance(Number(button.dataset.jumpTurns)));
  for (const button of modeButtons) button.addEventListener("click", () => switchMode(button.dataset.simMode));
  autoPlayBtn.addEventListener("click", () => {
    setAutoPlay(autoPlayTimer === null);
  });
  autoSpeedSelect.addEventListener("change", () => {
    if (autoPlayTimer !== null) setAutoPlay(true);
  });
  byId("btn-reset").addEventListener("click", () => restart());
  byId("sim-banner-close").addEventListener("click", () => showBanner(""));

  setAutoPlay(false);
  return { render, stop: () => setAutoPlay(false), restart, switchMode };
}
