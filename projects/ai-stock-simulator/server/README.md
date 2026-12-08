# 서버

거래 화면(`ui/`)이 쓰는 데이터를 모두 HTTP API로 제공하는 Express 서버다.
뉴스 가격 계산과 검증은 `market/engine.mjs`를 그대로 쓰고, 턴·차트·주문·호가는 `server/market.mjs`가 처리한다.
게임 상태는 메모리에만 보관하므로 서버를 다시 켜면 초기화된다.

## 실행

```sh
cd projects/ai-stock-simulator/server
npm install
npm start                       # http://localhost:3000
SEED=2026 npm start             # 매번 같은 시장으로 시작 (시연용)
TURN_INTERVAL_MS=5000 npm start # 5초마다 자동으로 턴 진행 (장마감에서 멈춤)
npm test
```

`ui/` 폴더가 있으면 같은 주소(`http://localhost:3000/`)에서 거래 화면도 열린다.

## 게임 규칙 (임시, 회의에서 조정)

| 항목 | 현재 규칙 | 바꿀 곳 |
| --- | --- | --- |
| 종목 | 화면 데모와 같은 가상 종목 10개 (코드·업종·시작가) | `listings.mjs` |
| 시간 | 턴 단위. 시작 시 8턴 기록을 만들어 둔다 | `HISTORY_TURNS` |
| 라운드 | 30턴이 끝나면 장마감(`CLOSED`). 미체결 주문은 만료되고, 다시 시작 전까지 턴·주문·뉴스를 거절 | `MAX_TURNS` |
| 턴 변동 | 평균 0, 표준편차 1.2%, 최대 ±8% | `VOLATILITY`, `MAX_DRIFT` |
| 가격 | 모든 가격을 한국거래소 호가 단위로 맞춘다 | `ticks.mjs` |
| 가격 제한폭 | 이전 턴 종가 ±30%. 캔들·뉴스 가격을 상·하한가 안으로 맞추고, 범위 밖 지정가는 거절 | `PRICE_LIMIT_RATIO`, `priceLimits` |
| 뉴스 | 엔진으로 계산한 뒤 호가 단위로 맞춰 현재 턴 종가에 바로 반영 | `applyNews` |
| 시장가 | 최우선 호가로 즉시 체결: 매수는 매도 1호가, 매도는 매수 1호가(=현재가) | `placeOrder` |
| 지정가 | 최우선 호가에 닿으면 그 호가로 즉시 체결. 아니면 대기하고 가격이 닿으면 주문 가격으로 체결 | `placeOrder`, `#matchOrders` |
| 대기 주문 | 매수는 현금, 매도는 수량을 묶어 둔다 | `availableCash`, `availableQuantity` |
| 거래량·호가 | 종목별 기준 거래량으로 잔량을 무작위 생성 (실제 주문장 아님). 매수 1호가 = 현재가, 상·하한가 근처에서는 5단계가 범위 안에 들어가게 당긴다 | `listings.mjs`, `#makeBook` |
| 배당 | 종목별 배당률·주기 (화면 데모와 같음). 예: 삼송전자 0.4%, 5턴마다 | `listings.mjs`, `#payDividends` |
| 수수료·세금 | 매매 수수료 0.015%, 매도세 0.18% (게임용) | `trading-costs.mjs` |

## API

| 요청 | 주소 | 본문 | 응답 |
| --- | --- | --- | --- |
| GET | `/api/health` | | `{ ok: true }` |
| GET | `/api/game` | | 게임 상태 |
| POST | `/api/game/reset` | `{ seed? }` | `{ game }` |
| POST | `/api/turns` | `{ count? }` (1~남은 턴, 기본 1) | `{ game }` |
| GET | `/api/news` | | 뉴스 목록 (최신이 앞) |
| POST | `/api/events` | `{ headline, stockId, changePercent }` | `201 { news, game }` |
| POST | `/api/orders` | `{ stockId, side, type, price?, quantity }` | `201 { order, trade, game }` |
| DELETE | `/api/orders/:id` | | `{ order, game }` |

- `side`: `"buy"` | `"sell"`, `type`: `"market"` | `"limit"`. `price`는 지정가일 때만 필요하다.
- 주문 결과의 `order.status`는 `"filled"`(즉시 체결) 또는 `"pending"`(대기)이다. 즉시 체결이면 `trade`에 체결 내역이 온다.
- 잘못된 요청은 `400`, 없는 주문·주소는 `404`, 응답 본문은 `{ "error": "..." }`이다. 실패한 요청은 상태를 바꾸지 않는다.

### 게임 상태 (`GET /api/game`)

```js
{
  seed, turn,                 // 현재 턴 번호 (화면 상단 "현재 n턴")
  maxTurns, marketPhase,      // 30, "OPEN" | "CLOSED"
  initialCash,                // 1,000,000 (수익률 기준)
  cash,                       // 보유 현금
  availableCash,              // 대기 매수 주문에 묶인 돈을 뺀 주문 가능 현금
  equity, profit,             // 총자산, 총 손익
  totalDividends,             // 게임 시작 이후 누적 배당금
  nextDividendTurn,           // 어느 종목이든 다음 배당 지급 턴 (처음은 9)
  dividends: [{ turn, stockId, quantity, perShare, amount }], // 최신 회차부터 최대 50건
  stocks: [{
    id, name, price, previousClose,
    holding, availableQuantity, averagePrice,
    candles: [{ turn, open, high, low, close, volume }],  // 오래된 턴부터, 최대 200개
    book: { asks: [5개], bids: [5개] },                    // 현재가에서 가까운 호가부터의 잔량
    quotes: { asks: [[가격, 잔량] 5개], bids: [[가격, 잔량] 5개] }, // 같은 잔량에 가격을 붙인 것
  }],
  orders: [{ id, turn, stockId, side, type, price, quantity, status }], // 대기 주문
  trades: [{ id, orderId, turn, stockId, side, price, quantity, amount, realizedProfit }], // 최신이 앞, 최대 50개
  news:   [{ id, turn, headline, stockId, changePercent, priceBefore, priceAfter }],       // 최신이 앞, 최대 50개
}
```

화면 예제 데이터(`ui/app.mjs`의 `sample`)와 대응: `stocks[].candles`, `holding`, `averagePrice`, `book`, `initialCash`, `cash`는 같은 이름이다.
화면에서 매수 가능 금액은 `cash` 대신 `availableCash`를 쓰면 대기 주문까지 반영된다.

## 화면 어댑터 계약 API (`/api/v1`)

거래 화면의 어댑터 계약 1.0.0(기준 구현 `ui/mock-adapter.mjs`)과 같은 모양으로 응답한다.
위 `/api` 주소는 그대로 유지한다. 변환은 `contract.mjs`, 주소는 `contract-routes.mjs`에 있다.

| 요청 | 주소 | 계약 메서드 | 응답 |
| --- | --- | --- | --- |
| GET | `/api/v1/state` | `getState` | 계약 상태 (`mode: "live"`) |
| POST | `/api/v1/orders` | `submitOrder` | `{ ok, code: "FILLED"\|"OPEN", message, order, trade, state }` |
| DELETE | `/api/v1/orders/:id` | `cancelOrder` | `{ ok, message, state }` |
| POST | `/api/v1/turns` | `nextTurn` | `{ ok, events, filledOrders, dividends, state }` |
| POST | `/api/v1/reset` | `resetGame` | `{ ok, state }` |
| POST | `/api/v1/news/generate` | (추가) | `{ ok, code: "AI"\|"EXAMPLE", message, reason, event, state }` |

- 규칙 위반은 `400`(없는 주문은 `404`)과 `{ ok: false, code: "REJECTED", message, state }`이며 상태는 바뀌지 않는다.
- `ui/http-adapter.mjs`가 이 API를 동기 요청으로 불러 계약 메서드를 제공한다. `index.html`에서
  `main.mjs`보다 먼저 `<script type="module" src="./http-adapter.mjs"></script>`로 불러오면,
  서버가 응답할 때만 등록되고 정적 서버로 열면 기존 데모 어댑터가 쓰인다.
- 게임 규칙(종목 10개, 배당, 가격 제한폭, 최우선 호가 체결, 30턴 장마감)은 화면 데모와 같다. 위 게임 규칙 표를 본다.

## AI 뉴스 (`ai-news.mjs`, Ollama)

내 컴퓨터의 [Ollama](https://ollama.com) 공개 모델(기본 `qwen3:8b`, 무료)이 뉴스 제목·요약·변동률을 JSON으로 만들고 `market.applyNews`가 반영한다. 처음 한 번 `curl -fsSL https://ollama.com/install.sh | sh`, `ollama pull qwen3:8b`(약 5GB)를 실행해 두면 `npm start`만으로 쓴다.

- 발행: `POST /api/v1/news/generate`(`{ stockId }` 선택)와 턴마다 `AI_NEWS_CHANCE`(기본 0.3) 확률(응답을 기다리지 않아 다음 조회에서 보임).
- 호재·악재 방향은 서버가 반반 확률로 정해 모델에 알려 준다. 서버를 켤 때 모델을 GPU에 미리 올린다.
- 안전장치: 변동률은 ±8%로 자르고(그 뒤 가격 제한폭 ±30% 적용), 없는 종목·빈 제목·깨진 JSON이면 쓰지 않는다.
- Ollama가 꺼져 있거나 실패하면 `[예제]` 뉴스로 대신하고 `code: "EXAMPLE"`, `reason`으로 알려 준다.
- 설정: `AI_NEWS=off`(끄기), `AI_NEWS_MODEL`(다른 모델), `OLLAMA_URL`(기본 `http://localhost:11434`).
- 이벤트에는 `summary`와 `source`(`"ai"`, `"example"`, `"manual"`)가 붙는다. 테스트는 가짜 응답을 쓰므로 Ollama 없이 돈다.

## 배당 규칙

화면 데모(`ui/mock-adapter.mjs`)와 같은 규칙이다. 종목마다 `listings.mjs`에 배당률
(`dividendYield`)과 주기(`dividendEveryTurns`)가 있다. 턴 번호가 주기로 나누어떨어지는 턴이
끝날 때, 주당 `Math.round(종가 × 배당률)`원을 그때의 보유 수량만큼 지급한다.
게임은 8턴에서 시작하므로 삼송전자(5턴마다)의 첫 지급은 10턴이다.

지급 턴의 시세와 지정가 체결을 먼저 처리한 뒤 보유량을 센다. 그 턴에 체결된 매수는 포함하고
매도는 제외한다. 체결되지 않은 매도 대기 주식은 보유량에 포함한다.
배당락에 따른 가격 조정은 후속 논의 항목이다.

배당은 `advanceTurn()`에서만 처리하며 뉴스 반영·상태 조회로 재지급되지 않는다.
API의 `game` 응답에 내역·누적액·다음 지급 턴이 포함된다.
총자산은 현금에 포함된 배당을 한 번 계산한다. 누적 배당금을 추가 합산하지 않는다.
내역은 최근 50건까지 보관하며 누적액은 전체 회차를 유지한다.
새 게임은 배당 내역·누적액·지급 일정을 초기화한다.

## 거래 비용 (PR #88 데모와 계산식 일치)

매수·매도 수수료는 `Math.round(거래금액 * 0.00015)`, 매도세는
`Math.round(거래금액 * 0.0018)`로 계산한다. 실제 시장 세율 안내가 아닌 게임 규칙이다.
데모와 동일한 JavaScript 계산식을 사용하므로 부동소수점 경계의 반올림도 같다.
예를 들어 50,000원 1주 수수료는 7원, 2주 수수료는 15원이다.

- 매수 현금 차감: 원금 + 수수료. 매도 현금 증가: 원금 - 수수료 - 매도세.
- 대기 매수의 `reservedAmount`는 지정가 원금과 수수료 합계다. 접수 시 현금은
  차감하지 않고 주문 가능 금액만 줄이며, 취소 시 해제하고 체결 시 한 번만 차감한다.
- `game.config`에 `commissionRate`, `sellTaxRate`(가격 제한폭 추가 뒤 `priceLimitRatio`도), `game.totalFees`에 누적 수수료와
  매도세 합계를 제공한다. 최근 50건 밖의 비용도 누적하고 새 게임에서 0으로 초기화한다.
- 체결의 기존 `amount`는 원금이다. `fee`, `tax`, `netAmount`를 추가한다.
  `netAmount`는 매수 지출액 또는 매도 수령액이다.
- 기존 평균 단가와 `realizedProfit`은 비용 차감 전 기준을 유지한다.
  현금·총자산·`profit`에는 비용이 이미 반영되므로 `totalFees`를 다시 빼지 않는다.

종목 수, 가격 제한폭, 배당, 최우선 호가 체결도 이후 데모와 같은 규칙으로 맞췄다(위 게임 규칙 표).
UI는 서버의 `config`(비용·가격 제한폭 설정)를 사용해야 한다.
