// 실제 역사 리플레이용 데이터 (2016~2025 KRX 대표주 10종목 월봉 + 검증된 뉴스).
// data/historical-krx-2016-2025.json을 한 번만 읽어 바꿀 수 없게 얼려 둔다.
import { readFileSync } from "node:fs";

export const VIRTUAL_SIMULATION_MODE = "virtual";
export const HISTORICAL_SIMULATION_MODE = "historical";

const deepFreeze = (value) => {
  if (value && typeof value === "object" && !Object.isFrozen(value)) {
    Object.freeze(value);
    for (const child of Object.values(value)) deepFreeze(child);
  }
  return value;
};

let cached = null;

export function loadHistoricalDataset() {
  if (!cached) {
    const text = readFileSync(new URL("../data/historical-krx-2016-2025.json", import.meta.url), "utf8");
    cached = deepFreeze(JSON.parse(text));
  }
  return cached;
}
