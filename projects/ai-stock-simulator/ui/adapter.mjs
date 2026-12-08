import { createMockAdapter } from "./mock-adapter.mjs";
export const ADAPTER_CONTRACT_VERSION = "1.0.0";

// 메서드 6개와 스냅샷 필드는 계약 1.0.0을 따르며, mock-adapter.mjs가 기준 구현이다.
export function createActiveAdapter(customAdapter) {
  if (customAdapter != null) return customAdapter;
  const injected = globalThis.__STOCK_SIM_ADAPTER__;
  const methods = ["getState", "subscribe", "submitOrder", "cancelOrder", "nextTurn", "resetGame"];
  return methods.every(key => typeof injected?.[key] === "function") ? injected : createMockAdapter();
}
