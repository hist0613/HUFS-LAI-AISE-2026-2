// 상단 진행 바: 턴·장 상태 표시, 다음 턴, 자동 진행과 속도, 다시 시작, 알림 배너 닫기.
import { fmt, show, showBanner, signedWon, turnText } from "./panels.mjs";
import { byId, percent, won } from "./utils.mjs";

export function createTurnControls({ adapter, getState, onReset }) {
  const autoPlayBtn = byId("btn-auto-play"), autoSpeedSelect = byId("auto-speed");
  let autoPlayTimer = null;

  function setAutoPlay(running) {
    window.clearInterval(autoPlayTimer);
    autoPlayTimer = running && getState().marketPhase !== "CLOSED"
      ? window.setInterval(nextTurn, Number(autoSpeedSelect.value) || 2000) : null;
    autoPlayBtn.setAttribute("aria-pressed", String(autoPlayTimer !== null));
    autoPlayBtn.textContent = autoPlayTimer !== null ? "일시정지" : "자동 진행";
  }

  function render() {
    const state = getState();
    const isDemo = state.mode === "demo", isClosed = state.marketPhase === "CLOSED";
    const modeBadge = byId("mode-badge");
    modeBadge.textContent = isDemo ? "UI 데모 모드" : "실시간 연동";
    modeBadge.dataset.mode = isDemo ? "demo" : "live";
    show("turn", `현재 ${fmt(state.turn)} / ${fmt(state.maxTurns)}턴`);
    const phaseEl = byId("market-phase");
    phaseEl.textContent = isClosed ? "장마감" : "정규장";
    phaseEl.dataset.phase = state.marketPhase;
    byId("btn-next-turn").disabled = isClosed;
    autoPlayBtn.disabled = autoSpeedSelect.disabled = isClosed;
  }

  function nextTurn() {
    const res = adapter.nextTurn();
    if (!res.ok) {
      setAutoPlay(false);
      showBanner(res.message || "더 이상 턴을 진행할 수 없습니다.", "warn");
      return;
    }
    const next = res.state;
    if (next.marketPhase === "CLOSED") {
      setAutoPlay(false);
      const acc = next.account;
      const tone = acc.totalPnl >= 0 ? "success" : "info";
      showBanner(`라운드 종료 (${fmt(next.turn)}/${fmt(next.maxTurns)}턴) · 최종 총자산 ${won(acc.equity)} (총 손익 ${signedWon(acc.totalPnl)}, ${percent.format(acc.returnRate)})`,
        tone);
      return;
    }
    const parts = [`${fmt(next.turn)}턴 진행`];
    if (res.filledOrders?.length) parts.push(`지정가 체결 ${fmt(res.filledOrders.length)}건`);
    if (res.dividends?.length) {
      const divTotal = res.dividends.reduce((sum, item) => sum + item.netAmount, 0);
      parts.push(`배당 입금 ${fmt(res.dividends.length)}건 (+${won(divTotal)})`);
    }
    const topEvent = res.events?.find((ev) => ev.category !== "dividend") ?? res.events?.[0];
    if (topEvent?.headline) parts.push(topEvent.headline);
    const tone = (res.filledOrders?.length || res.dividends?.length) ? "success" : "info";
    showBanner(parts.join(" · "), tone);
  }

  function reset() {
    const confirmed = window.confirm("보유 종목·미체결 주문·거래 내역을 초기화하고 초기 자금으로 다시 시작할까요?");
    if (!confirmed) return;
    setAutoPlay(false);
    onReset();
    const res = adapter.resetGame();
    if (res.ok) showBanner(`시뮬레이션을 초기화했습니다. 현재 ${turnText(res.state.turn)} · 초기 자금 ${won(res.state.account.initialCash)}`, "info");
    else showBanner(res.message || "초기화에 실패했습니다.", "error");
  }

  byId("btn-next-turn").addEventListener("click", nextTurn);
  autoPlayBtn.addEventListener("click", () => {
    setAutoPlay(autoPlayTimer === null);
  });
  autoSpeedSelect.addEventListener("change", () => {
    if (autoPlayTimer !== null) setAutoPlay(true);
  });
  byId("btn-reset").addEventListener("click", reset);
  byId("sim-banner-close").addEventListener("click", () => showBanner(""));

  setAutoPlay(false);
  return { render, stop: () => setAutoPlay(false) };
}
