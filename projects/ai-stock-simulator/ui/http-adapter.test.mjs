import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { createHttpAdapter } from "./http-adapter.mjs";

// 실제 서버를 다른 프로세스로 띄우고, 브라우저의 동기 XHR처럼 응답을 기다리는 요청으로 부른다.
const PORT = 39_000 + Math.floor(Math.random() * 1_000);
const serverEntry = fileURLToPath(new URL("../server/index.mjs", import.meta.url));
const syncRequest = (method, url, body) => JSON.parse(execFileSync(process.execPath, ["-e", `
  fetch(${JSON.stringify(`http://localhost:${PORT}${url}`)}, { method: ${JSON.stringify(method)},
    headers: { "Content-Type": "application/json" }, body: ${JSON.stringify(body === undefined ? null : JSON.stringify(body))} })
    .then(async (res) => process.stdout.write(JSON.stringify({ status: res.status, body: await res.json() })));
`], { encoding: "utf8" }));

test("서버 어댑터는 계약 메서드로 주문·취소·턴·재시작을 처리한다", async (t) => {
  const server = spawn(process.execPath, [serverEntry], { env: { ...process.env, PORT: String(PORT), SEED: "2026", AI_NEWS: "off" } }); // AI 끔: 실제 Ollama 호출과 턴마다 자동 뉴스 없이 결과가 같게
  t.after(() => server.kill());
  await once(server.stdout, "data");

  const adapter = createHttpAdapter({ request: syncRequest });
  const seen = [];
  const unsubscribe = adapter.subscribe((state) => seen.push(state.turn));
  assert.equal(adapter.getState().mode, "live");

  const filled = adapter.submitOrder({ stockId: "samsong", side: "buy", type: "market", quantity: 2 });
  assert.deepEqual([filled.ok, filled.code, filled.state.stocks[0].holding], [true, "FILLED", 2]);
  const open = adapter.submitOrder({ stockId: "samsong", side: "sell", type: "limit", price: 60_000, quantity: 1 });
  assert.equal(open.code, "OPEN");
  assert.equal(adapter.cancelOrder(open.order.id).ok, true);
  assert.deepEqual(adapter.getState().openOrders, []);

  const rejected = adapter.submitOrder({ stockId: "samsong", side: "sell", type: "market", quantity: 9 });
  assert.deepEqual([rejected.ok, rejected.message], [false, "매도 가능 수량이 부족합니다."]);
  assert.equal(rejected.state.stocks[0].holding, 2);

  assert.equal(adapter.nextTurn().state.turn, 9);
  assert.equal(adapter.resetGame().state.account.cash, 1_000_000);
  assert.deepEqual(seen, [8, 8, 8, 9, 8]); // 성공한 요청만 알린다 (거절은 제외)
  unsubscribe();
  adapter.nextTurn();
  assert.equal(seen.length, 5);
  const previousClose = adapter.getState().stocks[0].candles.at(-1).close;
  const news = adapter.applyEvent({ stockId: "samsong", headline: "예제 호재", changePercent: 2 });
  assert.equal(news.ok, true);
  assert.equal(adapter.getState().events[0].headline, "예제 호재");
  assert.ok(adapter.getState().stocks[0].candles.at(-1).close > previousClose);
  const ai = adapter.generateNews("samsong"); // AI가 꺼져 있으면 서버가 예제 뉴스로 대신한다
  assert.deepEqual([ai.ok, ai.code, ai.event.stockId], [true, "EXAMPLE", "samsong"]);
  assert.match(adapter.getState().events[0].headline, /^\[예제\] 삼송전자/);
});

test("서버가 없으면 만들지 않고, 요청이 끊기면 상태를 유지한 채 실패를 돌려준다", () => {
  assert.throws(() => createHttpAdapter({ request: () => { throw new Error("offline"); } }), /서버 상태/);
  let online = true;
  const adapter = createHttpAdapter({ request: () => {
    if (!online) throw new Error("offline");
    return { status: 200, body: { turn: 8, stocks: [{ id: "samsong" }] } };
  } });
  online = false;
  const result = adapter.nextTurn();
  assert.deepEqual([result.ok, result.code, result.state.turn], [false, "NETWORK", 8]);
});
