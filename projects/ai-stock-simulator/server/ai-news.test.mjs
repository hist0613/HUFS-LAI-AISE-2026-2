import assert from "node:assert/strict";
import test from "node:test";
import { createApp } from "./app.mjs";
import { Market } from "./market.mjs";
import { NewsDesk, createOllamaNewsWriter, sanitizeNews, MAX_NEWS_CHANGE } from "./ai-news.mjs";

// 실제 Ollama를 부르지 않는다. 가짜 writer·fetch로 서버 쪽 규칙만 확인한다.
const quiet = { warn() {} };
const aiNews = { headline: " 삼송전자, 차세대 메모리 양산 ", summary: "수율 개선으로 이익이 늘 전망이다.", stockId: "samsong", changePercent: 3 };
const deskWith = (writer, options = {}) => new NewsDesk({ market: new Market({ seed: 2026 }), writer, logger: quiet, ...options });

test("AI 응답을 규칙에 맞게 다듬고, 고칠 수 없는 응답은 거부한다", () => {
  const ids = ["samsong"];
  assert.deepEqual(sanitizeNews(aiNews, ids), { ...aiNews, headline: "삼송전자, 차세대 메모리 양산" });
  assert.equal(sanitizeNews({ ...aiNews, changePercent: 50 }, ids).changePercent, MAX_NEWS_CHANGE);
  assert.equal(sanitizeNews({ ...aiNews, changePercent: -3.14159 }, ids).changePercent, -3.1);
  assert.throws(() => sanitizeNews({ ...aiNews, stockId: "apple" }, ids), TypeError);
  assert.throws(() => sanitizeNews({ ...aiNews, headline: "  " }, ids), TypeError);
  assert.throws(() => sanitizeNews({ ...aiNews, changePercent: "3" }, ids), TypeError);
});

test("AI 뉴스는 가격에 반영되고 요약과 출처(ai)가 남는다", async () => {
  let context;
  const desk = deskWith(async (input) => { context = input; return aiNews; });
  const before = desk.market.price(desk.market.stocks[0]);
  const { news, source } = await desk.publish();
  assert.equal(source, "ai");
  assert.deepEqual([context.turn, context.stocks.length], [8, 10]);
  assert.deepEqual([news.source, news.summary, news.changePercent], ["ai", aiNews.summary, 3]);
  assert.ok(desk.market.price(desk.market.stocks[0]) > before);
});

test("AI가 실패하거나 엉뚱한 종목을 쓰면 요청 종목의 예제 뉴스로 대신한다", async () => {
  for (const writer of [null, async () => { throw new Error("인증 실패"); }, async () => aiNews]) {
    const desk = deskWith(writer);
    const { news, source, reason } = await desk.publish({ stockId: "hanbit" });
    assert.equal(source, "example");
    assert.ok(reason);
    assert.equal(news.stockId, "hanbit");
    assert.match(news.headline, /^\[예제\] 한빛물류/);
    assert.ok(Math.abs(news.changePercent) >= 1 && Math.abs(news.changePercent) <= 4);
  }
});

test("없는 종목과 장마감 뒤 요청은 상태를 바꾸지 않고 거부한다", async () => {
  const desk = deskWith(async () => aiNews);
  await assert.rejects(desk.publish({ stockId: "missing" }), TypeError);
  while (desk.market.remainingTurns() > 0) desk.market.advanceTurn();
  await assert.rejects(desk.publish(), /라운드가 종료/);
  assert.equal(desk.market.news.length, 0);
});

test("턴 뒤 자동 발행은 확률을 따르고 동시에 하나만 진행한다", async () => {
  let calls = 0;
  const writer = async () => { calls += 1; return aiNews; };
  assert.equal(deskWith(writer, { chance: 0 }).afterTurn(), null);
  assert.equal(deskWith(null, { chance: 1 }).afterTurn(), null); // AI가 꺼져 있으면 자동 발행 없음
  const desk = deskWith(writer, { chance: 1 });
  const first = desk.afterTurn();
  assert.equal(desk.afterTurn(), null);
  await first;
  assert.deepEqual([calls, desk.market.news.length, desk.pending], [1, 1, null]);
});

test("Ollama writer는 JSON 형식을 지정해 요청하고, 연결 실패·오류·깨진 응답은 오류로 돌려준다", async () => {
  const requests = [];
  const fakeFetch = (reply) => async (url, init) => {
    requests.push({ url, body: JSON.parse(init.body) });
    if (reply instanceof Error) throw reply;
    return new Response(JSON.stringify(reply.body), { status: reply.status ?? 200 });
  };
  const input = { turn: 9, stocks: [{ id: "samsong", name: "삼송전자", sector: "반도체", price: 50_000 }], recentHeadlines: ["이전 뉴스"], stockId: "samsong", mood: "악재" };
  const write = (reply) => createOllamaNewsWriter({ baseUrl: "http://ollama.test", fetchImpl: fakeFetch(reply) })(input);
  assert.deepEqual(await write({ body: { message: { content: JSON.stringify(aiNews) } } }), aiNews);
  const [{ url, body }] = requests;
  assert.equal(url, "http://ollama.test/api/chat");
  assert.deepEqual([body.model, body.stream, body.think], ["qwen3:8b", false, false]);
  assert.deepEqual(body.format.properties.stockId.enum, ["samsong"]);
  assert.match(body.messages[1].content, /9턴[\s\S]*이전 뉴스[\s\S]*samsong 종목에 대한 악재 기사/);
  await assert.rejects(write(new TypeError("fetch failed")), /연결하지 못했습니다/);
  await assert.rejects(write({ status: 404, body: { error: "model not found" } }), /응답 오류 404/);
  await assert.rejects(write({ body: { message: { content: "기사입니다" } } }), /JSON으로 읽지 못했습니다/);
});

test("POST /api/v1/news/generate는 뉴스를 반영한 상태를 돌려주고, 기능이 꺼져 있으면 거부한다", async () => {
  for (const [newsDesk, check] of [
    [deskWith(async () => aiNews), async (res) => {
      assert.equal(res.status, 201);
      assert.equal(res.body.code, "AI");
      assert.equal(res.body.event.summary, aiNews.summary);
      assert.equal(res.body.state.events[0].source, "ai");
    }],
    [null, async (res) => {
      assert.equal(res.status, 503);
      assert.equal(res.body.ok, false);
    }],
  ]) {
    const server = createApp({ market: newsDesk?.market, newsDesk }).listen(0);
    await new Promise((resolve) => server.once("listening", resolve));
    try {
      const res = await fetch(`http://localhost:${server.address().port}/api/v1/news/generate`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
      });
      await check({ status: res.status, body: await res.json() });
    } finally {
      await new Promise((resolve) => server.close(resolve));
    }
  }
});
