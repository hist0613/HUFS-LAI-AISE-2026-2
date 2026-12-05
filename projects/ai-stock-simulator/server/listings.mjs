// 게임에 상장된 가상 종목. 이름·코드·업종·시작가는 ui/mock-adapter.mjs의 데모 종목과 같다.
// volume은 한 턴의 기준 거래량(주)으로, 차트 거래량과 호가 잔량을 만들 때 쓴다.
// 배당: dividendEveryTurns로 나누어떨어지는 턴이 끝날 때 주당 (종가 × dividendYield)원을 지급한다.
export const LISTINGS = Object.freeze([
  { id: "samsong", code: "S00001", name: "삼송전자", sector: "반도체", price: 50_000, volume: 1_500_000, dividendYield: 0.004, dividendEveryTurns: 5 },
  { id: "hanbit", code: "S00002", name: "한빛물류", sector: "물류", price: 20_000, volume: 500_000, dividendYield: 0.006, dividendEveryTurns: 4 },
  { id: "saebom", code: "S00003", name: "새봄바이오", sector: "바이오", price: 73_000, volume: 400_000, dividendYield: 0.002, dividendEveryTurns: 9 },
  { id: "ieum", code: "S00004", name: "이음네트웍스", sector: "플랫폼", price: 35_500, volume: 600_000, dividendYield: 0.003, dividendEveryTurns: 8 },
  { id: "mirae", code: "S00005", name: "미래모터스", sector: "자동차", price: 112_000, volume: 700_000, dividendYield: 0.005, dividendEveryTurns: 6 },
  { id: "nuri", code: "S00006", name: "누리금융", sector: "금융", price: 16_300, volume: 900_000, dividendYield: 0.009, dividendEveryTurns: 4 },
  { id: "haesol", code: "S00007", name: "해솔에너지", sector: "에너지", price: 43_000, volume: 500_000, dividendYield: 0.007, dividendEveryTurns: 6 },
  { id: "dalgil", code: "S00008", name: "달길게임즈", sector: "게임", price: 27_800, volume: 800_000, dividendYield: 0.002, dividendEveryTurns: 8 },
  { id: "garam", code: "S00009", name: "가람항공", sector: "항공", price: 8_220, volume: 1_200_000, dividendYield: 0.003, dividendEveryTurns: 7 },
  { id: "deul", code: "S00010", name: "들녘식품", sector: "식품", price: 11_750, volume: 600_000, dividendYield: 0.006, dividendEveryTurns: 5 },
].map(Object.freeze));
