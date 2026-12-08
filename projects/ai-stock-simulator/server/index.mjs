import { createApp } from "./app.mjs";
import { Market } from "./market.mjs";
import { NewsDesk, createOllamaNewsWriter } from "./ai-news.mjs";

const port = Number(process.env.PORT) || 3000;
// 예: TURN_INTERVAL_MS=5000 이면 5초마다 자동으로 턴이 넘어간다. 없으면 POST /api/turns로 넘긴다.
const turnInterval = Number(process.env.TURN_INTERVAL_MS) || 0;
// 예: SEED=2026 이면 매번 같은 시장으로 시작한다 (시연용).
const seed = process.env.SEED === undefined ? undefined : Number(process.env.SEED);
// AI 뉴스(Ollama): AI_NEWS=off 면 끈다(버튼은 예제 뉴스). AI_NEWS_CHANCE는 턴마다 자동 발행 확률(기본 0.3).
// OLLAMA_URL(기본 http://localhost:11434), AI_NEWS_MODEL(기본 qwen3:8b)로 바꿀 수 있다.
const aiNews = process.env.AI_NEWS !== "off";
const chance = process.env.AI_NEWS_CHANCE === undefined ? 0.3 : Number(process.env.AI_NEWS_CHANCE);
const writerOptions = { baseUrl: process.env.OLLAMA_URL || undefined, model: process.env.AI_NEWS_MODEL || undefined };

const market = new Market({ seed });
const newsDesk = new NewsDesk({ market, writer: aiNews ? createOllamaNewsWriter(writerOptions) : null, chance });
createApp({ market, newsDesk }).listen(port, () => {
  console.log(`AI Stock Simulator 서버 실행 중: http://localhost:${port}`);
  console.log(aiNews ? `AI 뉴스 켜짐 (턴마다 ${chance * 100}% 확률)` : "AI 뉴스 꺼짐 (예제 뉴스만)");
  if (turnInterval > 0) console.log(`${turnInterval}ms마다 턴이 자동으로 넘어갑니다.`);
});
newsDesk.writer?.warmUp().catch(() => console.log("Ollama에 연결하지 못했습니다. 뉴스는 예제로 대신합니다."));

if (turnInterval > 0) {
  // 장마감(30턴) 뒤에는 다시 시작할 때까지 넘기지 않는다.
  setInterval(() => {
    if (market.remainingTurns() === 0) return;
    market.advanceTurn();
    newsDesk.afterTurn();
  }, turnInterval);
}
