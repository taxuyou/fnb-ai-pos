import { createContext, useContext } from "react";
import type { Dashboard } from "../lib/api";
import type { Draft, LogEntry, Page, Store } from "../types";
export interface ConsoleState {
  store: Store;
  data: Dashboard;
  page: Page;
  navigate: (page: Page) => void;
  reloadAlerts: () => void;
  draft: Draft | null;
  adopt: (draft: Draft | null, expectedId?: string) => void;
  openDraft: (id: string) => Promise<void>;
  notify: (message: string) => void;
  logs: LogEntry[];
  record: (entry: LogEntry) => void;
}
export const ConsoleContext = createContext<ConsoleState | null>(null);
export function useConsole() {
  const context = useContext(ConsoleContext);
  if (!context) throw new Error("점포를 선택해 주세요.");
  return context;
}
