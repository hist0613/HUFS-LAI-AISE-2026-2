import { createMockAdapter } from "./mock-adapter.mjs";
export const ADAPTER_CONTRACT_VERSION = "1.0.0";

// 메서드와 스냅샷 필드는 INTEGRATION_GUIDE.md의 어댑터 계약을 따른다.
export function createActiveAdapter(customAdapter) {
  if (customAdapter != null) return customAdapter;
  const injected = globalThis.__STOCK_SIM_ADAPTER__;
  const methods = ["getState", "subscribe", "submitOrder", "cancelOrder", "nextTurn", "resetGame"];
  return methods.every(key => typeof injected?.[key] === "function") ? injected : createMockAdapter();
}
