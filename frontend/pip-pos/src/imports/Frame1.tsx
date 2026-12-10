import { Suspense, useEffect, useRef, useState } from "react";
import { ConsoleContext } from "../app/ConsoleContext";
import MainContent from "../app/components/MainContent";
import Sidebar from "../app/components/Sidebar";
import DashboardHeader from "../app/components/DashboardHeader";
import AiPanel from "../app/components/AiPanel";
import AiBriefingModal from "../app/components/AiBriefingModal";
import { Empty, Problem, Result } from "../app/components/Common";
import { api } from "../lib/api";
import { useResource } from "../lib/useResource";
import {
  pages,
  type Draft,
  type LogEntry,
  type Page,
  type Store,
} from "../types";

function StoreConsole({
  stores,
  store,
  selectStore,
}: {
  stores: Store[];
  store: Store;
  selectStore: (id: string) => void;
}) {
  const dashboard = useResource(store.id, () => api.dashboard(store.id));
  const alerts = useResource(store.id, () => api.alerts(store.id));
  const orders = useResource(store.id, () => api.orders(store.id));
  const ready = Boolean(dashboard.data && alerts.data && orders.data);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [page, setPage] = useState<Page>(() => {
    const saved = localStorage.getItem("pip-pos.menu") as Page;
    return Object.hasOwn(pages, saved) ? saved : "overview";
  });
  const [sidebar, setSidebar] = useState(true);
  const [chat, setChat] = useState(true);
  const [briefing, setBriefing] = useState(false);
  const [toast, setToast] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const [logs, setLogs] = useState<LogEntry[]>(() => {
    try {
      return JSON.parse(sessionStorage.getItem("pip-pos.executions") ?? "[]");
    } catch {
      return [];
    }
  });
  const main = useRef<HTMLElement>(null);
  useEffect(() => {
    document.body.dataset.ready = String(ready);
    return () => {
      document.body.dataset.ready = "false";
    };
  }, [ready]);
  useEffect(() => {
    main.current?.scrollTo(0, 0);
  }, [page]);
  useEffect(() => () => clearTimeout(timer.current), []);
  const navigate = (next: Page) => {
    clearTimeout(timer.current);
    setToast("");
    setPage(next);
    localStorage.setItem("pip-pos.menu", next);
  };
  const notify = (message: string) => {
    clearTimeout(timer.current);
    setToast(message);
    timer.current = setTimeout(() => setToast(""), 4600);
  };
  const adopt = (next: Draft | null, expectedId?: string) => {
    setDraft((current) => {
      if (expectedId && current?.draft_order_id !== expectedId) return current;
      if (
        next &&
        current?.draft_order_id === next.draft_order_id &&
        current.version > next.version
      )
        return current;
      return next;
    });
    orders.reload();
  };
  const openDraft = async (id: string) => {
    const latest = await api.draft(id);
    if (latest.store_id !== store.id)
      throw new Error("선택한 점포의 초안이 아닙니다.");
    adopt(latest);
    navigate("orders");
  };
  const record = (entry: LogEntry) => {
    setLogs((previous) => {
      const updated = [...previous, entry];
      sessionStorage.setItem("pip-pos.executions", JSON.stringify(updated));
      return updated;
    });
  };
  const unavailable = [dashboard, alerts, orders].find(
    (source) => source.error,
  );
  if (!dashboard.data || !alerts.data || !orders.data)
    return (
      <div className="bootstrap">
        <label>
          점포 선택{" "}
          <select
            value={store.id}
            onChange={(e) => selectStore(e.target.value)}
          >
            {stores.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        {unavailable ? (
          <Problem error={unavailable.error} retry={unavailable.reload} />
        ) : (
          <Empty>점포 데이터를 불러오고 있습니다.</Empty>
        )}
      </div>
    );
  const data = { ...dashboard.data, alerts: alerts.data, orders: orders.data };
  return (
    <ConsoleContext.Provider
      value={{
        store,
        data,
        page,
        navigate,
        reloadAlerts: alerts.reload,
        draft,
        adopt,
        openDraft,
        notify,
        logs,
        record,
      }}
    >
      <div
        className="pos-frame"
        style={{
          gridTemplateColumns:
            (sidebar ? "188px " : "0px ") +
            "minmax(0, 1fr) " +
            (chat ? "217px" : "0px"),
        }}
      >
        <Sidebar visible={sidebar} toggle={() => setSidebar(false)} />
        <DashboardHeader
          {...{ stores, selectStore }}
          openSidebar={sidebar ? undefined : () => setSidebar(true)}
          openChat={chat ? undefined : () => setChat(true)}
        />
        <main className="pos-main scrolled" data-screen={page} ref={main}>
          {unavailable && (
            <Problem error={unavailable.error} retry={unavailable.reload} />
          )}
          <Suspense fallback={<Empty>화면을 불러오고 있습니다.</Empty>}>
            <MainContent onBriefing={() => setBriefing(true)} />
          </Suspense>
        </main>
        <AiPanel
          visible={chat}
          close={() => setChat(false)}
          onBriefing={() => setBriefing(true)}
        />
        {briefing && <AiBriefingModal close={() => setBriefing(false)} />}
        {toast && (
          <div className="pos-toast" role="status" data-toast>
            {toast}
          </div>
        )}
      </div>
    </ConsoleContext.Provider>
  );
}
export default function Frame() {
  const stores = useResource("stores", api.stores);
  const [selection, setSelection] = useState(() =>
    localStorage.getItem("pip-pos.store"),
  );
  const select = (id: string) => {
    localStorage.setItem("pip-pos.store", id);
    setSelection(id);
  };
  return (
    <div className="pos-glass">
      <Result state={stores}>
        {(list) => {
          const store = list.find((row) => row.id === selection) ?? list[0];
          return store ? (
            <StoreConsole
              key={store.id}
              stores={list}
              store={store}
              selectStore={select}
            />
          ) : (
            <Empty>조회할 점포가 없습니다.</Empty>
          );
        }}
      </Result>
    </div>
  );
}
