// 게임 상태(스냅샷)를 시세·호가·계좌·포트폴리오·뉴스·관심 종목 패널에 그리는 함수 모음.
import {
  byId, currentCandle, currentPrice, dateOfTurn, direction, el, formatMonthSpan, formatYearMonth, isHistoricalState,
  movement, number, percent, previousClose, priceLimits, signed, won,
} from "./utils.mjs";

export const fmt = number.format;
export const shares = qty => `${fmt(qty)}주`;
export const turnText = turn => `${fmt(turn)}턴`;
export const signedWon = value => `${signed.format(Math.round(value))}원`;
// 역사 리플레이면 "2016.12", 가상 시장이면 "8턴"
export function whenText(state, turn, date) {
  const label = formatYearMonth(date ?? (isHistoricalState(state) ? dateOfTurn(state.scenario, turn) : null));
  return label || turnText(turn);
}
export const all = selector => [...document.querySelectorAll(selector)];
export function show(id, text, tone) {
  const node = byId(id);
  node.textContent = text;
  if (tone !== undefined) node.className = tone;
}
function stockButton(id, className, ...label) {
  const button = el("button", className, ...label);
  button.type = "button";
  button.dataset.selectStock = id;
  return button;
}

export function showBanner(text, tone = "info") {
  const bannerEl = byId("sim-banner");
  bannerEl.hidden = !text;
  show("sim-banner-text", text);
  if (text) bannerEl.dataset.tone = tone;
  else delete bannerEl.dataset.tone;
}

export function renderQuote(stock, state) {
  const candle = currentCandle(stock);
  const close = currentPrice(stock), prev = previousClose(stock);
  const tone = direction(close - prev);
  show("quote-name", stock?.name ?? "종목 없음");
  show("quote-code", stock?.code ?? "");
  show("quote-sector", stock?.sector ?? "");
  show("price", stock ? won(close) : "—", tone);
  show("change", stock ? movement(close, prev) : "", tone);
  const historical = isHistoricalState(state);
  for (const node of all(".change-label")) node.textContent = historical ? "전월 대비" : "이전 턴 대비";
  const badge = byId("quote-dividend");
  if (historical) {
    badge.hidden = !(stock?.annualDividendYield > 0);
    if (!badge.hidden) {
      const months = Array.isArray(stock.dividendMonths) && stock.dividendMonths.length ? stock.dividendMonths : [12];
      badge.textContent = `연 배당 ${(stock.annualDividendYield * 100).toFixed(1)}% · ${months.join("·")}월 지급`;
    }
  } else {
    badge.hidden = !(stock?.dividendYield > 0 && stock.dividendEveryTurns > 0);
    if (!badge.hidden) badge.textContent = `배당 ${(stock.dividendYield * 100).toFixed(1)}% · ${fmt(stock.dividendEveryTurns)}턴마다`;
  }
  for (const key of ["open", "high", "low"]) {
    show(`stat-${key}`, candle ? fmt(candle[key]) : "—", candle ? direction(candle[key] - prev) : "");
  }
  show("stat-volume", candle ? fmt(candle.volume) : "—");
  show("stat-prev", prev > 0 ? fmt(prev) : "—");
  const limits = byId("stat-limits");
  if (state.config?.priceLimitRatio == null) {
    limits.textContent = "제한 없음";
    limits.title = "월봉 리플레이 모드에서는 일일 ±30% 가격 제한폭이 적용되지 않습니다.";
  } else if (prev > 0) {
    const { lower, upper } = priceLimits(prev, state.config.priceLimitRatio);
    limits.replaceChildren(el("span", "up", fmt(upper)), el("span", "limits-sep", " / "), el("span", "down", fmt(lower)));
    limits.title = `상한가 ${won(upper)} / 하한가 ${won(lower)}`;
  } else {
    limits.textContent = "—";
    limits.removeAttribute("title");
  }
}

export function renderBook(stock, state) {
  const tbody = byId("book"), asks = stock?.book?.asks ?? [], bids = stock?.book?.bids ?? [];
  for (const [id, levels] of [["ask-total", asks], ["bid-total", bids]]) {
    show(id, fmt(levels.reduce((sum, [, size]) => sum + size, 0)));
  }
  if (!asks.length && !bids.length) {
    show("book-spread", "호가 없음");
    tbody.replaceChildren(el("tr", "", Object.assign(el("td", "book-empty", "표시할 호가 데이터가 없습니다."), { colSpan: 3 })));
    return;
  }
  show("book-spread", asks.length && bids.length ? "스프레드 " + won(Math.max(0, asks[0][0] - bids[0][0])) : "호가 대기");
  const current = currentPrice(stock), prev = previousClose(stock);
  const largest = Math.max(1, ...[...asks, ...bids].map(([, size]) => size));
  const pending = state.openOrders.filter(order => order.stockId === stock.id);
  const buildRow = ([value, size], side) => {
    const qtyCell = el("td", "qty side-qty", fmt(size));
    qtyCell.style.setProperty("--fill", `${Math.round((size / largest) * 100)}%`);
    const pctText = prev > 0 ? percent.format((value - prev) / prev) : "—";
    const levelBtn = el("button", "level " + direction(value - prev), fmt(value), el("small", "", pctText));
    levelBtn.type = "button";
    levelBtn.dataset.price = String(value);
    const orderCell = el("td", "order-cell");
    const orders = pending.filter(order => order.price === value);
    if (orders.length) {
      const qty = orders.reduce((sum, order) => sum + order.quantity, 0);
      const badge = el("span", "my-order-tag", "내 주문");
      badge.title = `내 미체결 주문 ${shares(qty)} (${orders.length}건)`;
      orderCell.append(badge);
    }
    const priceCell = el("td", "price", levelBtn);
    const cells = side === "ask" ? [qtyCell, priceCell, orderCell] : [orderCell, priceCell, qtyCell];
    return el("tr", side + (value === current ? " current" : ""), ...cells);
  };
  tbody.replaceChildren(
    ...[...asks].reverse().map((entry) => buildRow(entry, "ask")),
    ...bids.map((entry) => buildRow(entry, "bid")),
  );
}

export function renderAccount(acc) {
  const rate = acc.holdingsCost > 0 ? ` (${percent.format(acc.unrealizedPnl / acc.holdingsCost)})` : "";
  byId("acc-reserved-row").hidden = !(acc.reservedCash > 0);
  for (const [key, value] of Object.entries({
    equity: acc.equity, cash: acc.cash, "available-cash": acc.availableCash, "reserved-cash": acc.reservedCash, fees: acc.totalFees,
  })) show("acc-" + key, won(value));
  show("acc-total-pnl", `${signedWon(acc.totalPnl)} (${percent.format(acc.returnRate)})`, direction(acc.totalPnl));
  show("acc-realized-pnl", signedWon(acc.realizedPnl), direction(acc.realizedPnl));
  show("acc-unrealized-pnl", signedWon(acc.unrealizedPnl) + rate, direction(acc.unrealizedPnl));
  show("acc-dividends", won(acc.totalDividends), acc.totalDividends > 0 ? "positive-text" : "");
}

const cell = (content, style = "num") => el("td", style, content);
const tags = { BUY: ["매수", "tag-buy"], SELL: ["매도", "tag-sell"], DIVIDEND: ["배당", "tag-dividend"] };
function sideTag(type) {
  const [label, style] = tags[type] ?? [type, ""];
  return el("span", "side-tag " + style, label);
}
function holdingRow(stock, state, selectedStockId) {
  const price = currentPrice(stock), value = price * stock.holding;
  const cost = stock.averagePrice * stock.holding, pnl = value - cost;
  const tone = direction(pnl);
  const button = stockButton(stock.id, "table-stock-btn", stock.name, el("span", "table-sub", `${stock.code} · ${stock.sector}`));
  const quantity = cell(shares(stock.holding));
  if (stock.reservedHolding > 0) quantity.append(el("span", "table-sub warn", "대기 " + shares(stock.reservedHolding)));
  const profit = cell(signedWon(pnl), "num " + tone);
  profit.append(el("span", "table-sub " + tone, percent.format(cost > 0 ? pnl / cost : 0)));
  const shareOf = total => ((total > 0 ? value / total : 0) * 100).toFixed(1) + "%";
  const weight = cell(shareOf(state.account.holdingsValue));
  weight.title = "총자산 대비 " + shareOf(state.account.equity);
  const row = el("tr", "clickable-row", cell(button, ""), quantity, cell(won(Math.round(stock.averagePrice))),
    cell(won(price)), cell(won(value)), profit, weight);
  row.classList.toggle("selected-row", stock.id === selectedStockId);
  row.dataset.selectStock = stock.id;
  return row;
}
function openOrderRow(order, state) {
  const buying = order.side === "buy";
  const cancel = el("button", "btn-cancel-order", "취소");
  cancel.type = "button";
  cancel.dataset.cancelOrder = order.id;
  return el("tr", "", cell(whenText(state, order.turn, order.date), ""), cell(stockButton(order.stockId, "table-stock-btn", order.stockName), ""),
    cell(sideTag(buying ? "BUY" : "SELL"), ""), cell(won(order.price)), cell(shares(order.quantity)),
    cell(buying ? won(order.reservedAmount) : shares(order.quantity)), cell(cancel, "action-col"));
}
function historyRow(entry, state) {
  const charges = entry.fee + entry.tax, selling = entry.type === "SELL";
  const net = (entry.type === "BUY" ? "-" : "+") + won(entry.netAmount);
  return el("tr", "", cell(whenText(state, entry.turn, entry.date), ""), cell(sideTag(entry.type), ""),
    cell(stockButton(entry.stockId, "table-stock-btn", entry.stockName), ""), cell(won(entry.price)), cell(shares(entry.quantity)),
    cell(charges > 0 ? won(charges) : "—"), cell(net, entry.type === "DIVIDEND" ? "num positive-text" : "num"),
    cell(selling ? signedWon(entry.realizedPnl) : "—", selling ? "num " + direction(entry.realizedPnl) : "num"));
}
export function renderPortfolio(state, activePortfolioTab, selectedStockId) {
  for (const node of all("[data-when-col]")) node.textContent = isHistoricalState(state) ? "월" : "턴";
  const positionValue = stock => stock.holding * currentPrice(stock);
  const held = state.stocks.filter(stock => stock.holding > 0).sort((a, b) => positionValue(b) - positionValue(a));
  for (const [tab, records, row] of [
    ["holdings", held, stock => holdingRow(stock, state, selectedStockId)],
    ["open-orders", state.openOrders, order => openOrderRow(order, state)], ["history", state.history, entry => historyRow(entry, state)],
  ]) {
    const active = activePortfolioTab === tab, button = byId("tab-" + tab);
    button.setAttribute("aria-selected", String(active));
    button.tabIndex = active ? 0 : -1;
    byId("panel-" + tab).hidden = !active;
    byId(tab + "-empty").hidden = records.length > 0;
    byId(tab + "-table").hidden = !records.length;
    const body = byId(tab + "-body"), focused = body.querySelector("button:focus");
    const rows = records.map(record => {
      const element = row(record);
      element.dataset.recordId = record.id;
      return element;
    });
    body.replaceChildren(...rows);
    if (focused && active) {
      const key = focused.closest("tr").dataset.recordId;
      const action = focused.hasAttribute("data-cancel-order") ? "data-cancel-order" : "data-select-stock";
      body.querySelector(`tr[data-record-id="${CSS.escape(key)}"] button[${action}]`)?.focus({ preventScroll: true });
    }
    show("count-" + tab, String(records.length));
  }
}

const NEWS_COPY = {
  virtual: ["예제 뉴스 · 시장 이벤트", "AI 생성은 연결하지 않았습니다. 선택 종목에 예제 호재·악재를 번갈아 반영합니다."],
  historical: ["과거 실제 뉴스 · 시장 이벤트", "실제 발생 시점의 과거 기사입니다. 호재·악재 표시 없이 직접 읽고 향후 주가를 판단해 매매하세요."],
};
const safeUrl = url => typeof url === "string" && /^https?:\/\//i.test(url) ? url : null;

export function renderNews(state, selected, newsFilter) {
  for (const btn of all("[data-news-filter]")) btn.setAttribute("aria-pressed", String(btn.dataset.newsFilter === newsFilter));
  const historical = isHistoricalState(state);
  const [title, desc] = NEWS_COPY[historical ? "historical" : "virtual"];
  show("news-title", title);
  show("news-desc", desc);
  byId("btn-sample-news").hidden = historical;

  const heldIds = new Set(state.stocks.filter(stock => stock.holding > 0).map(stock => stock.id));
  const matches = {
    all: () => true,
    selected: event => selected && event.stockId === selected.id,
    holdings: event => heldIds.has(event.stockId),
    macro: event => !event.stockId || event.category === "macro",
  };
  const filtered = state.events.filter(matches[newsFilter] ?? matches.all);
  const newsList = byId("news-list"), newsEmpty = byId("news-empty");
  newsList.hidden = !filtered.length;
  newsEmpty.hidden = !!filtered.length;
  if (!filtered.length) newsEmpty.textContent = {
    all: "표시할 시장 이벤트가 없습니다.", holdings: "보유 중인 종목의 이벤트가 아직 없습니다.",
    selected: `${selected?.name ?? "선택한 종목"}의 관련 이벤트가 아직 없습니다.`,
    macro: "시장 전체·거시 이벤트가 아직 없습니다.",
  }[newsFilter] ?? "표시할 시장 이벤트가 없습니다.";
  const categoryLabels = { company: "기업", macro: "거시", dividend: "배당" };
  const sentiments = { positive: "호재", negative: "악재", neutral: "중립" };
  newsList.replaceChildren(...filtered.map((event) => {
    const catLabel = categoryLabels[event.category] ?? "시장";
    const sentiment = Object.hasOwn(sentiments, event.sentiment) ? event.sentiment : "neutral";
    const pct = Number.isFinite(event.changePercent) ? event.changePercent : 0;
    const pctText = `${pct > 0 ? "+" : ""}${pct.toFixed(1)}%`;

    const scope = event.stockId ? stockButton(event.stockId, "news-stock-btn", event.stockName ?? event.stockId)
      : el("span", "news-scope-tag", "시장 전체");
    const latest = event.turn === state.turn ? " is-latest" : "";
    if (event.spoilerFree) {
      // 실제 과거 기사: 날짜·분류·언론사만 보여 주고 호재/악재·등락률은 숨긴다.
      const date = el("time", "news-turn", event.date ?? whenText(state, event.turn));
      if (event.date) date.dateTime = event.date;
      const meta = el("div", "news-meta", date, el("span", "badge news-cat", catLabel),
        event.publisher ? el("span", "badge news-publisher", event.publisher) : "", scope);
      const url = safeUrl(event.url), headline = el("h3", "news-headline");
      if (url) {
        const link = el("a", "news-link", event.headline ?? "", el("span", "news-link-icon", " ↗"));
        Object.assign(link, { href: url, target: "_blank", rel: "noopener noreferrer" });
        link.lastChild.setAttribute("aria-hidden", "true");
        link.title = `${event.publisher ?? "원문"} 기사 새 창에서 열기`;
        headline.append(link);
      } else headline.textContent = event.headline ?? "";
      return el("article", "news-card is-historical" + latest, meta, headline,
        event.summary ? el("p", "news-summary", event.summary) : "");
    }
    const meta = el("div", "news-meta", el("span", "news-turn", whenText(state, event.turn, event.date)), el("span", "badge news-cat", catLabel),
      el("span", "badge news-sent-" + sentiment, sentiments[sentiment]), el("span", "news-impact " + direction(pct), pctText), scope);
    return el("article", "news-card" + latest, meta,
      el("h3", "news-headline", event.headline), event.summary ? el("p", "news-summary", event.summary) : "");
  }));
}

let sectorOptionsKey = "";
function syncSectorOptions(state) {
  const sectorSelect = byId("stock-sector");
  const sectors = [...new Set(state.stocks.map((s) => s.sector).filter(Boolean))]
    .sort((a, b) => a.localeCompare(b, "ko"));
  const nextKey = sectors.join("|");
  if (nextKey === sectorOptionsKey) return;
  sectorOptionsKey = nextKey;
  const selected = sectorSelect.value;
  sectorSelect.replaceChildren(new Option("전체 업종", "all"), ...sectors.map(sector => new Option(sector, sector)));
  sectorSelect.value = sectors.includes(selected) ? selected : "all";
}

function stockChangeRate(stock) {
  const prev = previousClose(stock);
  return prev > 0 ? (currentPrice(stock) - prev) / prev : 0;
}

export function renderWatchlist(state, selectedStockId) {
  syncSectorOptions(state);
  show("watchlist-note", isHistoricalState(state) ? "전월 대비" : "이전 턴 대비");
  const freshNewsIds = new Set(state.events.filter(event => event.turn === state.turn).map(event => event.stockId));
  const query = byId("stock-search").value.trim().toLowerCase();
  const sector = byId("stock-sector").value;
  const filtered = state.stocks.filter(stock => (sector === "all" || sector === stock.sector)
    && [stock.name, stock.code, stock.sector].some(text => text.toLowerCase().includes(query)));
  const sorts = {
    "change-desc": stockChangeRate, "change-asc": stock => -stockChangeRate(stock),
    "volume-desc": stock => currentCandle(stock)?.volume ?? 0,
    "holding-first": stock => stock.holding > 0 ? stock.holding * currentPrice(stock) : -1,
  };
  const score = sorts[byId("stock-sort").value];
  if (score) filtered.sort((a, b) => score(b) - score(a));
  const total = state.stocks.length;
  show("watchlist-count", filtered.length === total ? String(total) : `${filtered.length}/${total}`);
  const stocksEl = byId("stocks");
  const focusedStockId = stocksEl.querySelector(":focus")?.closest("[data-stock-id]")?.dataset.stockId;
  stocksEl.hidden = filtered.length === 0;
  byId("stocks-empty").hidden = filtered.length > 0;
  stocksEl.replaceChildren(...filtered.map(stock => {
    const close = currentPrice(stock), prev = previousClose(stock);
    const trend = direction(close - prev);
    const nameRow = el("span", "stock-name-row", el("span", "stock-name-text", stock.name));
    if (freshNewsIds.has(stock.id)) {
      const dot = el("span", "news-dot");
      dot.title = `${whenText(state, state.turn)} 새 이벤트`;
      dot.setAttribute("aria-label", "새 이벤트 있음");
      nameRow.append(dot);
    }
    if (stock.holding > 0) nameRow.append(el("span", "holding-badge", `보유 ${fmt(stock.holding)}주`));

    const info = el("span", "stock-info", nameRow, el("small", "stock-meta", `${stock.code} · ${stock.sector}`));
    const quote = el("span", "stock-quote", el("span", trend, fmt(close)), el("small", trend, prev > 0 ? percent.format(stockChangeRate(stock)) : "0.00%"));
    const button = el("button", "stock", info, quote);
    button.type = "button";
    button.dataset.stockId = stock.id;
    button.setAttribute("aria-pressed", String(stock.id === selectedStockId));
    return button;
  }));
  if (focusedStockId) {
    stocksEl.querySelector(`[data-stock-id="${CSS.escape(focusedStockId)}"]`)?.focus({ preventScroll: true });
  }
}

// ── 라운드 종료 투자 성적표 ──
const toneOf = value => value > 0 ? "up" : value < 0 ? "down" : "";
const pp = value => `${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value * 100).toFixed(2)}%p`;
function metric(label, value, { tone = "", sub = "", subTone = tone, lead = false } = {}) {
  return el("div", "scorecard-metric" + (lead ? " lead" : ""), el("dt", "", label),
    el("dd", "", el("strong", tone, value), sub ? el("span", "scorecard-sub " + subTone, sub) : ""));
}
function benchmarkRow(label, rate, scale, mine) {
  const width = Math.min(50, Math.abs(rate) / scale * 50);
  const bar = el("span", "bench-bar " + (toneOf(rate) || "flat"));
  bar.style.width = `${width}%`;
  bar.style[rate >= 0 ? "left" : "right"] = "50%";
  const track = el("span", "bench-track", el("span", "bench-zero"), bar);
  track.setAttribute("aria-hidden", "true");
  return el("div", "bench-row" + (mine ? " mine" : ""), el("span", "bench-label", label), track,
    el("strong", "bench-value " + toneOf(rate), percent.format(rate)));
}
function scorecardPeriod(state, card) {
  if (isHistoricalState(state) && state.scenario) {
    const from = formatYearMonth(state.scenario.initialEndDate ?? dateOfTurn(state.scenario, state.scenario.initialTurn));
    const to = formatYearMonth(state.scenario.currentDate);
    const months = card.elapsedMonths ?? card.elapsedTurns;
    const finished = state.scenario.currentDate === state.scenario.endDate || state.marketPhase === "CLOSED";
    return `${from} → ${to} · ${formatMonthSpan(months)} ${finished ? "완주" : "진행"}`;
  }
  return `${fmt(state.maxTurns ?? state.turn)}턴 완주`;
}
function contributionText(item) {
  return item ? `${item.name} ${signedWon(item.totalContribution)}` : "—";
}

export function renderScorecard(state, { canSwitchMode = false } = {}) {
  const panel = byId("scorecard-panel"), card = state.scorecard;
  const visible = state.marketPhase === "CLOSED" && Boolean(card);
  panel.hidden = !visible;
  if (!visible) return;
  const historical = isHistoricalState(state);
  show("scorecard-period", scorecardPeriod(state, card));
  const switchBtn = byId("btn-scorecard-switch");
  switchBtn.hidden = !canSwitchMode;
  switchBtn.textContent = historical ? "가상 시장으로" : "역사 리플레이로";
  switchBtn.dataset.targetMode = historical ? "virtual" : "historical";

  const hero = [
    metric("최종 총자산", won(Math.round(card.equity)), { sub: `원금 ${won(card.initialCash)}`, subTone: "", lead: true }),
    metric("총 손익 · 누적 수익률", signedWon(card.totalPnl), { tone: toneOf(card.totalPnl), sub: percent.format(card.returnRate) }),
  ];
  if (card.cagr != null) hero.push(metric("연환산 수익률 (CAGR)", percent.format(card.cagr), { tone: toneOf(card.cagr), sub: "1년 평균 복리 기준" }));
  hero.push(metric("최대낙폭 (MDD)", card.maxDrawdown < 0 ? percent.format(card.maxDrawdown) : "0.00%",
    { tone: card.maxDrawdown < 0 ? "down" : "", sub: "고점 대비 최대 하락", subTone: "" }));
  byId("scorecard-hero").replaceChildren(...hero);

  const bench = byId("scorecard-benchmark");
  bench.hidden = card.benchmarkReturnRate == null;
  if (!bench.hidden) {
    const mine = card.returnRate, base = card.benchmarkReturnRate, excess = mine - base;
    const scale = Math.max(Math.abs(mine), Math.abs(base), 0.01);
    const badge = el("span", "badge bench-excess " + (excess >= 0 ? "up" : "down"), `${excess >= 0 ? "초과 수익" : "벤치마크 대비"} ${pp(excess)}`);
    bench.replaceChildren(
      el("div", "bench-head", el("span", "bench-title", "벤치마크 비교"), badge),
      benchmarkRow("내 누적 수익률", mine, scale, true),
      benchmarkRow("10종목 동일비중 보유 (벤치마크)", base, scale, false),
    );
  }

  const stat = (label, value, tone = "") => el("div", "", el("dt", "", label), el("dd", tone, value));
  byId("scorecard-stats").replaceChildren(
    stat("실현 손익", signedWon(card.realizedPnl), toneOf(card.realizedPnl)),
    stat("평가 손익", signedWon(card.unrealizedPnl), toneOf(card.unrealizedPnl)),
    stat("누적 배당금", won(card.totalDividends), card.totalDividends > 0 ? "positive-text" : ""),
    stat("누적 수수료·세금", won(card.totalFees)),
    stat("총 체결 횟수", `${fmt(card.tradeCount)}회` + (card.dividendCount ? ` · 배당 ${fmt(card.dividendCount)}회` : "")),
    stat("최고 기여 종목", contributionText(card.bestStock), toneOf(card.bestStock?.totalContribution ?? 0)),
    stat("최저 기여 종목", contributionText(card.worstStock), toneOf(card.worstStock?.totalContribution ?? 0)),
  );
}
