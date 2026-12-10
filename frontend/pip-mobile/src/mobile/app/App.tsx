import { useCallback, useEffect, useMemo, useState } from "react";
import MobileHeader from "./components/MobileHeader";
import NoticeBar, { type NoticeBannerItem } from "./components/NoticeBar";
import BottomNav from "./components/BottomNav";
import HanunePage from "./pages/HanunePage";
import StorePage from "./pages/StorePage";
import OrderPage from "./pages/OrderPage";
import PipAiPage from "./pages/PipAiPage";
import AllPage from "./pages/AllPage";
import NotificationPage from "./pages/NotificationPage";
import PerformanceSimulatorPage from "./pages/PerformanceSimulatorPage";
import TodoShortcutsPage from "./pages/TodoShortcutsPage";
import { ErrorCard } from "./components/OutOfScopeNotice";
import { registerProductCategories } from "@/lib/productImages";
import type {
  AlertItem,
  ChatActionCardState,
  ChatMessageEntry,
  InventoryResponse,
  OrderDetail,
  ScreenKey,
  StoreSummary,
} from "@/mobile/types";
import {
  formatApiError,
  getInventory,
  listAlerts,
  listProducts,
  listRecentOrders,
  listStores,
} from "@/mobile/lib/api";

const VALID_TABS: ReadonlySet<ScreenKey> = new Set<ScreenKey>([
  "store",
  "orders",
  "home",
  "chat",
  "analysis",
  "more",
  "notifications",
  "todos",
]);

const SUBPAGE_TITLES: Partial<Record<ScreenKey, string>> = {
  notifications: "알림",
  todos: "할 일 바로가기",
};

function readInitialTab(): ScreenKey {
  const saved = localStorage.getItem("mobileActiveTab");
  if (saved && VALID_TABS.has(saved as ScreenKey)) {
    return saved as ScreenKey;
  }
  return "home";
}

export default function App() {
  const [stores, setStores] = useState<StoreSummary[]>([]);
  const [selectedStoreId, setSelectedStoreId] = useState<string>("");
  const [bootError, setBootError] = useState<string | null>(null);

  const [activeTab, setActiveTab] = useState<ScreenKey>(readInitialTab);
  const [previousTab, setPreviousTab] = useState<ScreenKey>("home");
  const [pipInitialQuery, setPipInitialQuery] = useState<string | undefined>(undefined);

  // Shared store workspace state
  const [bizDate, setBizDate] = useState<string | null>(null);
  const [inventory, setInventory] = useState<InventoryResponse | null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [recentOrders, setRecentOrders] = useState<OrderDetail[]>([]);
  const [activeDraft, setActiveDraft] = useState<OrderDetail | null>(null);

  // Lifted chat state so switching between chat and orders preserves session & history
  const [chatMessages, setChatMessages] = useState<ChatMessageEntry[]>([]);
  const [chatSessionId, setChatSessionId] = useState<string | null>(null);
  const [chatCardStates, setChatCardStates] = useState<Record<string, ChatActionCardState>>({});

  const [isNarrowViewport, setIsNarrowViewport] = useState<boolean>(() =>
    typeof window !== "undefined" ? window.matchMedia("(max-width: 500px)").matches : true,
  );

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 500px)");
    const listener = (e: MediaQueryListEvent) => setIsNarrowViewport(e.matches);
    setIsNarrowViewport(mq.matches);
    mq.addEventListener("change", listener);
    return () => mq.removeEventListener("change", listener);
  }, []);

  const loadStores = useCallback(async () => {
    setBootError(null);
    try {
      const list = await listStores();
      setStores(list);
      const savedStore = localStorage.getItem("mobileSelectedStoreId");
      const matched = list.find((s) => s.id === savedStore);
      const nextId = matched?.id ?? list[0]?.id ?? "";
      setSelectedStoreId(nextId);
      if (!nextId) {
        document.body.dataset.ready = "true";
      }
    } catch (err) {
      setBootError(formatApiError(err));
      document.body.dataset.ready = "true";
    }
  }, []);

  useEffect(() => {
    loadStores();
  }, [loadStores]);

  const loadStoreSharedData = useCallback(async (storeId: string) => {
    if (!storeId) return;
    try {
      const [productsRes, invRes, alertsRes, ordersRes] = await Promise.all([
        listProducts(storeId),
        getInventory(storeId),
        listAlerts(storeId),
        listRecentOrders(storeId),
      ]);
      registerProductCategories(productsRes);
      setInventory(invRes);
      setAlerts(alertsRes);
      setRecentOrders(ordersRes);
    } catch {
      // Page-level views display detailed errors on failure
    } finally {
      document.body.dataset.ready = "true";
    }
  }, []);

  useEffect(() => {
    if (!selectedStoreId) return;
    localStorage.setItem("mobileSelectedStoreId", selectedStoreId);
    setActiveDraft(null);
    setChatMessages([]);
    setChatSessionId(null);
    setChatCardStates({});
    loadStoreSharedData(selectedStoreId);
  }, [selectedStoreId, loadStoreSharedData]);

  const refreshRecentOrders = useCallback(async () => {
    if (!selectedStoreId) return;
    try {
      const list = await listRecentOrders(selectedStoreId);
      setRecentOrders(list);
    } catch {
      // ignore background refresh error
    }
  }, [selectedStoreId]);

  function handleTabChange(tab: ScreenKey, initialQuery?: string) {
    if (activeTab !== "notifications" && activeTab !== "todos" && tab !== activeTab) {
      setPreviousTab(activeTab);
    }
    localStorage.setItem("mobileActiveTab", tab);
    setActiveTab(tab);
    if (tab === "chat" && initialQuery) {
      setPipInitialQuery(initialQuery);
    }
    window.scrollTo(0, 0);
  }

  const selectedStore = stores.find((s) => s.id === selectedStoreId) ?? null;
  const openAlertCount = useMemo(
    () => alerts.filter((a) => a.status === "OPEN").length,
    [alerts],
  );
  const atRiskCount = useMemo(
    () => (inventory?.items ?? []).filter((i) => i.at_risk).length,
    [inventory],
  );
  const openDraftCount = useMemo(
    () => recentOrders.filter((o) => o.status !== "CONFIRMED").length,
    [recentOrders],
  );
  const todoCount = atRiskCount + openAlertCount + openDraftCount;

  const noticeItems = useMemo<NoticeBannerItem[]>(() => {
    const out: NoticeBannerItem[] = [];
    for (const alert of alerts) {
      if (alert.status === "OPEN") {
        out.push({
          id: `alert-${alert.id}`,
          text: `${alert.title} — ${alert.message}`,
          onClick: () => handleTabChange("notifications"),
        });
      }
    }
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [alerts]);

  function renderPage(tab: ScreenKey) {
    if (bootError) {
      return (
        <div data-screen={tab} className="px-[15px] pt-[16px]">
          <ErrorCard
            message={`점포 목록을 불러오지 못했습니다: ${bootError}`}
            onRetry={loadStores}
          />
        </div>
      );
    }

    if (!selectedStoreId) {
      return (
        <div data-screen={tab} className="px-[15px] pt-[16px] flex flex-col gap-[12px]">
          <div className="bg-white rounded-[20px] h-[120px] animate-pulse" />
          <div className="bg-white rounded-[20px] h-[220px] animate-pulse" />
        </div>
      );
    }

    switch (tab) {
      case "store":
        return (
          <StorePage
            storeId={selectedStoreId}
            bizDate={bizDate}
            onNavigate={handleTabChange}
            onSyncStoreData={(inv, alts) => {
              setInventory(inv);
              setAlerts(alts);
            }}
          />
        );
      case "orders":
        return (
          <OrderPage
            storeId={selectedStoreId}
            inventory={inventory}
            activeDraft={activeDraft}
            recentOrders={recentOrders}
            onDraftChange={setActiveDraft}
            onRecentOrdersChange={setRecentOrders}
          />
        );
      case "home":
        return (
          <HanunePage
            storeId={selectedStoreId}
            inventory={inventory}
            alerts={alerts}
            recentOrders={recentOrders}
            onNavigate={handleTabChange}
            onOpenDraft={(order) => setActiveDraft(order)}
            onBizDateLoaded={setBizDate}
          />
        );
      case "analysis":
        return <PerformanceSimulatorPage storeId={selectedStoreId} />;
      case "chat":
        return (
          <PipAiPage
            storeId={selectedStoreId}
            storeName={selectedStore?.name ?? selectedStoreId}
            activeDraft={activeDraft}
            messages={chatMessages}
            sessionId={chatSessionId}
            cardStates={chatCardStates}
            initialQuery={pipInitialQuery}
            onConsumeInitialQuery={() => setPipInitialQuery(undefined)}
            onMessagesChange={setChatMessages}
            onSessionIdChange={setChatSessionId}
            onCardStateChange={(key, next) =>
              setChatCardStates((prev) => ({ ...prev, [key]: next }))
            }
            onResetCardStates={() => setChatCardStates({})}
            onDraftChange={setActiveDraft}
            onNavigate={handleTabChange}
            onRefreshRecentOrders={refreshRecentOrders}
          />
        );
      case "more":
        return (
          <AllPage
            openAlertCount={openAlertCount}
            todoCount={todoCount}
            onNavigate={handleTabChange}
          />
        );
      case "notifications":
        return (
          <NotificationPage
            storeId={selectedStoreId}
            onAlertsUpdated={setAlerts}
          />
        );
      case "todos":
        return (
          <TodoShortcutsPage
            inventory={inventory}
            alerts={alerts}
            recentOrders={recentOrders}
            onNavigate={handleTabChange}
            onOpenDraft={(order) => setActiveDraft(order)}
          />
        );
    }
  }

  const subTitle = SUBPAGE_TITLES[activeTab];
  const headerProps = {
    stores,
    selectedStoreId,
    onSelectStore: setSelectedStoreId,
    notificationCount: openAlertCount,
    onBellClick: () => handleTabChange("notifications"),
    title: subTitle,
    onBack: subTitle ? () => handleTabChange(previousTab) : undefined,
  };

  if (isNarrowViewport) {
    return (
      <div className="bg-[#ebedef] min-h-screen w-full max-w-[390px] mx-auto relative pb-[74px] overflow-x-hidden">
        <MobileHeader {...headerProps} />
        {activeTab !== "chat" && activeTab !== "notifications" && (
          <NoticeBar items={noticeItems} />
        )}
        {renderPage(activeTab)}
        <BottomNav activeTab={activeTab} onTabChange={handleTabChange} />
      </div>
    );
  }

  return (
    <div
      className="min-h-screen w-screen flex items-center justify-center py-[16px]"
      style={{
        background: "radial-gradient(ellipse at 50% 30%, #cdd1d8 0%, #b8bdc6 60%, #a8adb8 100%)",
      }}
    >
      <div
        className="relative flex flex-col"
        style={{
          width: 418,
          borderRadius: 58,
          background: "linear-gradient(160deg, #2e3036 0%, #1c1f25 100%)",
          boxShadow:
            "0 40px 100px rgba(0,0,0,0.6), 0 8px 30px rgba(0,0,0,0.4), inset 0 1px 0 rgba(255,255,255,0.08)",
          border: "1.5px solid #3e4249",
          padding: "14px",
        }}
      >
        <div
          className="absolute left-[-4px] top-[130px] w-[4px] h-[36px] rounded-l-[3px]"
          style={{ background: "#2a2d33", border: "1px solid #444" }}
        />
        <div
          className="absolute left-[-4px] top-[184px] w-[4px] h-[68px] rounded-l-[3px]"
          style={{ background: "#2a2d33", border: "1px solid #444" }}
        />
        <div
          className="absolute left-[-4px] top-[268px] w-[4px] h-[68px] rounded-l-[3px]"
          style={{ background: "#2a2d33", border: "1px solid #444" }}
        />
        <div
          className="absolute right-[-4px] top-[184px] w-[4px] h-[96px] rounded-r-[3px]"
          style={{ background: "#2a2d33", border: "1px solid #444" }}
        />

        <div
          style={{
            width: 390,
            borderRadius: 46,
            overflow: "hidden",
            boxShadow: "inset 0 3px 10px rgba(0,0,0,0.8)",
          }}
        >
          <div className="bg-white flex justify-center pt-[12px] pb-[6px]">
            <div className="w-[110px] h-[32px] bg-black rounded-full" />
          </div>

          <div
            style={{
              width: 390,
              height: 820,
              display: "flex",
              flexDirection: "column",
              overflow: "hidden",
              transform: "translateZ(0)",
            }}
          >
            <MobileHeader {...headerProps} />
            {activeTab !== "chat" && activeTab !== "notifications" && (
              <NoticeBar items={noticeItems} />
            )}
            <div style={{ flex: 1, overflowY: "auto", overflowX: "hidden", background: "#ebedef" }}>
              {renderPage(activeTab)}
            </div>
            <BottomNav activeTab={activeTab} onTabChange={handleTabChange} embedded />
          </div>

          <div className="bg-white flex justify-center py-[8px]">
            <div
              className="w-[120px] h-[4px] rounded-full"
              style={{ background: "rgba(0,0,0,0.18)" }}
            />
          </div>
        </div>

        <div className="flex items-center justify-center mt-[10px]">
          <span
            style={{
              color: "#555860",
              fontSize: "9px",
              letterSpacing: "0.3em",
              fontWeight: 500,
            }}
          >
            샘플 베이커리 모바일
          </span>
        </div>
      </div>
    </div>
  );
}
