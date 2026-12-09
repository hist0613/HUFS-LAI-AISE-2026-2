// AI 뉴스: 내 컴퓨터의 Ollama(무료 공개 모델)가 가상 종목 뉴스와 변동률을 만들고 market.applyNews가 가격에 반영한다.
// Ollama가 꺼져 있거나 응답이 규칙에 안 맞으면 예제 뉴스로 대신해 시연이 멈추지 않게 한다.
import { GameError } from "./market.mjs";

export const OLLAMA_URL = "http://localhost:11434";
export const AI_NEWS_MODEL = "qwen3:8b";
export const MAX_NEWS_CHANGE = 8; // AI 뉴스 한 건의 변동률 한도 ±8% (가격 제한폭 ±30%와 별개)
const TIMEOUT_MS = 60_000; // 모델을 처음 불러올 때는 수십 초 걸릴 수 있다
const MAX_HEADLINE = 80;
const MAX_SUMMARY = 200;

const SYSTEM_PROMPT = `너는 수업용 가상 주식 투자 게임의 경제 뉴스 기자다.
게임 속 종목은 모두 가상 기업이다. 실제 기업·인물·사건을 언급하지 말고, 목록에 있는 종목 하나에 대한 기사만 쓴다.
반드시 아래 필드를 가진 JSON 하나로만 답한다.
- headline: 한국어 뉴스 제목 한 줄 (40자 안팎)
- summary: 무슨 일이 있었고 주가에 왜 영향을 주는지 한국어 1~2문장
- stockId: 기사 대상 종목의 id (목록의 id 그대로)
- changePercent: 이 뉴스로 예상되는 주가 변동률(%). -${MAX_NEWS_CHANGE}~${MAX_NEWS_CHANGE} 사이. 대부분의 뉴스는 ±1~4%, 아주 큰 사건만 ±5% 이상
요청한 호재·악재 방향에 맞게 쓰고(악재면 changePercent는 음수), 최근 뉴스와 같은 내용을 반복하지 않는다.`;

// Ollama로 뉴스 한 건을 쓰는 함수를 만든다. fetchImpl은 테스트에서 가짜로 바꿔 넣는다.
export function createOllamaNewsWriter({ baseUrl = OLLAMA_URL, model = AI_NEWS_MODEL, fetchImpl = fetch } = {}) {
  const writeNews = async ({ turn, stocks, recentHeadlines, stockId, mood = "호재" }) => {
    const listing = stocks.map((stock) => `- ${stock.id}: ${stock.name} (${stock.sector}), 현재가 ${stock.price}원`).join("\n");
    const target = `${stockId ? `반드시 ${stockId} 종목에 대한` : "종목은 자유롭게 골라"} ${mood} 기사를 쓴다.`;
    const recent = recentHeadlines.length ? recentHeadlines.map((headline) => `- ${headline}`).join("\n") : "(없음)";
    const res = await fetchImpl(`${baseUrl}/api/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: AbortSignal.timeout(TIMEOUT_MS),
      body: JSON.stringify({
        model,
        stream: false,
        keep_alive: "30m", // 모델을 GPU에 30분 올려 둔다 (처음 올릴 때만 수십 초 걸린다)
        think: false, // 짧은 기사라 생각 과정 없이 바로 답하게 한다 (화면이 응답을 기다린다)
        format: { // 이 JSON 모양으로만 답하게 한다 (Ollama 구조화 출력)
          type: "object",
          properties: {
            headline: { type: "string" },
            summary: { type: "string" },
            stockId: { type: "string", enum: stocks.map((stock) => stock.id) },
            changePercent: { type: "number" },
          },
          required: ["headline", "summary", "stockId", "changePercent"],
        },
        options: { temperature: 0.8 }, // 매번 다른 기사가 나오게 약간 무작위로
        messages: [
          { role: "system", content: SYSTEM_PROMPT },
          { role: "user", content: `현재 ${turn}턴이다.\n\n종목 목록:\n${listing}\n\n최근 뉴스:\n${recent}\n\n${target}` },
        ],
      }),
    }).catch((error) => {
      throw new Error(`Ollama(${baseUrl})에 연결하지 못했습니다: ${error.name === "TimeoutError" ? "시간 초과" : error.message}`);
    });
    if (!res.ok) throw new Error(`Ollama 응답 오류 ${res.status}: ${(await res.text()).slice(0, 100)}`);
    const content = (await res.json())?.message?.content;
    try {
      return JSON.parse(content);
    } catch {
      throw new Error("AI 응답을 JSON으로 읽지 못했습니다.");
    }
  };
  // 서버를 켤 때 모델을 미리 올려 첫 뉴스가 오래 걸리지 않게 한다.
  writeNews.warmUp = () => fetchImpl(`${baseUrl}/api/generate`, { method: "POST", body: JSON.stringify({ model, keep_alive: "30m" }) });
  return writeNews;
}

// AI 응답을 게임 규칙에 맞게 다듬는다. 고칠 수 없는 응답이면 오류를 던진다.
export function sanitizeNews(raw, stockIds) {
  if (!raw || typeof raw !== "object") throw new TypeError("뉴스 형식이 올바르지 않습니다.");
  const headline = typeof raw.headline === "string" ? raw.headline.trim().slice(0, MAX_HEADLINE) : "";
  if (!headline) throw new TypeError("뉴스 제목이 비어 있습니다.");
  if (!stockIds.includes(raw.stockId)) throw new TypeError(`없는 종목입니다: ${raw.stockId}`);
  if (!Number.isFinite(raw.changePercent)) throw new TypeError("변동률이 숫자가 아닙니다.");
  const changePercent = Math.round(Math.max(-MAX_NEWS_CHANGE, Math.min(MAX_NEWS_CHANGE, raw.changePercent)) * 10) / 10;
  const summary = typeof raw.summary === "string" ? raw.summary.trim().slice(0, MAX_SUMMARY) : "";
  return { headline, summary, stockId: raw.stockId, changePercent };
}

const GOOD = ["신규 대형 계약 체결", "분기 실적 시장 기대 상회", "신제품 사전 주문 급증", "해외 시장 진출 발표"];
const BAD = ["주요 거래처 계약 해지", "분기 실적 시장 기대 하회", "생산 설비 일시 중단", "원가 상승 부담 확대"];

// AI를 못 쓸 때의 예제 뉴스. 화면에 [예제]로 표시해 AI 기사와 구분한다.
export function exampleNews({ stock, random = Math.random }) {
  const positive = random() < 0.5;
  const pick = (list) => list[Math.floor(random() * list.length) % list.length];
  const size = Math.round((1 + random() * 3) * 10) / 10; // 1.0~4.0%
  return {
    headline: `[예제] ${stock.name}, ${pick(positive ? GOOD : BAD)}`,
    summary: "AI 뉴스를 만들지 못해 예제 뉴스로 대신했습니다.",
    stockId: stock.id,
    changePercent: positive ? size : -size,
  };
}

// 뉴스 데스크: 버튼 요청(publish)과 턴 진행 뒤 확률 발행(afterTurn)을 맡는다.
export class NewsDesk {
  constructor({ market, writer = null, chance = 0, random = Math.random, logger = console }) {
    Object.assign(this, { market, writer, chance, random, logger });
    this.pending = null; // 진행 중인 자동 발행 (동시에 하나만)
  }

  // 뉴스 한 건을 만들어 지금 턴에 반영한다. 반환: { news, source: "ai" | "example", reason? }
  async publish({ stockId } = {}) {
    if (this.market.simulationMode === "historical") {
      throw new GameError("실제 역사 리플레이 모드에서는 임의 AI 뉴스를 발행하지 않습니다.");
    }
    const stocks = this.market.stocks.map((s) => ({ id: s.id, name: s.name, sector: s.sector, price: this.market.price(s) }));
    const stockIds = stocks.map((stock) => stock.id);
    if (stockId !== undefined && !stockIds.includes(stockId)) throw new TypeError("등록된 종목 ID가 필요합니다.");
    if (this.market.marketPhase === "CLOSED") throw new GameError("시뮬레이션 라운드가 종료되었습니다. 다시 시작하세요.");

    let event, source = "ai", reason;
    try {
      if (!this.writer) throw new Error("AI 뉴스가 꺼져 있습니다.");
      const recentHeadlines = this.market.news.slice(0, 5).map((item) => item.headline);
      const mood = this.random() < 0.5 ? "호재" : "악재"; // 모델이 호재로 쏠리지 않게 방향은 서버가 정한다
      event = sanitizeNews(await this.writer({ turn: this.market.turn, stocks, recentHeadlines, stockId, mood }), stockIds);
      if (stockId && event.stockId !== stockId) throw new TypeError("요청한 종목과 다른 기사입니다.");
    } catch (error) {
      reason = error.message;
      this.logger.warn?.(`AI 뉴스 대신 예제 뉴스를 씁니다: ${reason}`);
      const target = stocks.find((stock) => stock.id === stockId) ?? stocks[Math.floor(this.random() * stocks.length)];
      event = exampleNews({ stock: target, random: this.random });
      source = "example";
    }
    const news = this.market.applyNews({ ...event, source });
    return { news, source, reason };
  }

  // 턴이 넘어간 뒤 chance 확률로 AI 뉴스를 발행한다. 응답을 기다리지 않도록 Promise만 돌려준다.
  afterTurn() {
    if (this.market.simulationMode === "historical") return null;
    if (!this.writer || this.pending || this.market.marketPhase === "CLOSED") return null;
    if (this.random() >= this.chance) return null;
    this.pending = this.publish()
      .catch((error) => this.logger.warn?.(`자동 뉴스 발행 실패: ${error.message}`))
      .finally(() => { this.pending = null; });
    return this.pending;
  }
}
