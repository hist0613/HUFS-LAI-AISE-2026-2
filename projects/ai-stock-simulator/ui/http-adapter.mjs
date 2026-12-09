// 서버(/api/v1)와 통신하는 어댑터. 계약 1.0.0은 동기식이라 동기 요청(XHR)을 쓴다.
// 이 파일을 main.mjs보다 먼저 불러오면 서버가 응답할 때만 자신을 등록한다.
// 서버 없이 정적 파일로 열면 등록하지 않으므로 기존처럼 데모 어댑터가 쓰인다.
const NETWORK_ERROR = { ok: false, code: "NETWORK", message: "서버에 연결할 수 없습니다." };

// 브라우저 기본 요청: 응답을 받을 때까지 기다렸다가 { status, body }를 돌려준다.
export function xhrRequest(method, url, body) {
  const xhr = new XMLHttpRequest();
  xhr.open(method, url, false);
  xhr.setRequestHeader("Content-Type", "application/json");
  xhr.send(body === undefined ? null : JSON.stringify(body));
  return { status: xhr.status, body: JSON.parse(xhr.responseText) };
}

export function createHttpAdapter({ baseUrl = "/api/v1", request = xhrRequest } = {}) {
  const listeners = new Set();
  const call = (method, path, body) => {
    try {
      return request(method, baseUrl + path, body).body;
    } catch {
      return null;
    }
  };
  let state = call("GET", "/state");
  if (!state?.stocks) throw new Error("서버 상태를 불러올 수 없습니다.");

  // 서버 결과를 계약 모양으로 맞추고, 성공했을 때만 구독자에게 새 상태를 알린다.
  function receive(result) {
    if (!result || typeof result !== "object") return { ...NETWORK_ERROR, state: structuredClone(state) };
    const receipt = { ...result, ok: result.ok === true, message: result.message ?? result.error ?? "" };
    if (receipt.state?.stocks) state = receipt.state;
    receipt.state = structuredClone(state);
    if (receipt.ok) listeners.forEach((listener) => listener(structuredClone(state)));
    return receipt;
  }

  return {
    getState: () => structuredClone(state),
    subscribe(listener) {
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
    submitOrder: (order) => receive(call("POST", "/orders", order)),
    cancelOrder: (orderId) => receive(call("DELETE", `/orders/${encodeURIComponent(orderId)}`)),
    // 인자가 없으면 본문 없이 한 턴, { count, clampToEnd }를 주면 여러 턴(역사 리플레이는 여러 달)을 넘긴다.
    nextTurn: (options) => receive(options === undefined ? call("POST", "/turns") : call("POST", "/turns", options)),
    applyEvent: (event) => receive(call("POST", "/events", event)),
    resetGame: (options) => receive(options === undefined ? call("POST", "/reset") : call("POST", "/reset", options)),
    // 가상 시장("virtual") ↔ 실제 역사 리플레이("historical") 전환. 새 게임으로 시작한다.
    setSimulationMode: (simulationMode, options = {}) => receive(call("POST", "/mode", { simulationMode, ...options })),
  };
}

// 브라우저에서 불러왔을 때만 자동 등록한다 (Node 테스트에서는 건너뛴다).
if (typeof XMLHttpRequest === "function" && !globalThis.__STOCK_SIM_ADAPTER__) {
  try {
    globalThis.__STOCK_SIM_ADAPTER__ = createHttpAdapter();
  } catch {
    // 서버가 없으면 데모 어댑터를 쓴다.
  }
}
