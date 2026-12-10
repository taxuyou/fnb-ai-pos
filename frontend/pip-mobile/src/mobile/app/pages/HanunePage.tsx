import { useCallback, useEffect, useState } from "react";
import type {
  AlertItem,
  InventoryResponse,
  OrderDetail,
  SalesEventItem,
  SalesOverview,
  SalesSummary,
  ScreenKey,
} from "@/mobile/types";
import {
  formatApiError,
  getSalesOverview,
  getSalesSummary,
  listEvents,
} from "@/mobile/lib/api";
import PipAiCard from "../components/PipAiCard";
import TodoShortcut from "../components/TodoShortcut";
import DailySalesCard from "../components/DailySalesCard";
import AiActionCard from "../components/AiActionCard";
import EventScheduleCard from "../components/EventScheduleCard";

interface HanunePageProps {
  storeId: string;
  inventory: InventoryResponse | null;
  alerts: AlertItem[];
  recentOrders: OrderDetail[];
  onNavigate: (tab: ScreenKey) => void;
  onOpenDraft: (order: OrderDetail) => void;
  onBizDateLoaded?: (bizDate: string) => void;
}

export default function HanunePage({
  storeId,
  inventory,
  alerts,
  recentOrders,
  onNavigate,
  onOpenDraft,
  onBizDateLoaded,
}: HanunePageProps) {
  const [summary, setSummary] = useState<SalesSummary | null>(null);
  const [overview, setOverview] = useState<SalesOverview | null>(null);
  const [salesLoading, setSalesLoading] = useState(true);
  const [salesError, setSalesError] = useState<string | null>(null);

  const [events, setEvents] = useState<SalesEventItem[]>([]);
  const [eventsLoading, setEventsLoading] = useState(true);
  const [eventsError, setEventsError] = useState<string | null>(null);

  const loadSales = useCallback(async () => {
    if (!storeId) return;
    setSalesLoading(true);
    setSalesError(null);
    try {
      const [sumRes, ovRes] = await Promise.all([
        getSalesSummary(storeId),
        getSalesOverview(storeId, 7),
      ]);
      setSummary(sumRes);
      setOverview(ovRes);
      onBizDateLoaded?.(sumRes.biz_date);
    } catch (err) {
      setSalesError(formatApiError(err));
    } finally {
      setSalesLoading(false);
    }
  }, [storeId, onBizDateLoaded]);

  const loadEvents = useCallback(async () => {
    setEventsLoading(true);
    setEventsError(null);
    try {
      const list = await listEvents();
      setEvents(list);
    } catch (err) {
      setEventsError(formatApiError(err));
    } finally {
      setEventsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadSales();
  }, [loadSales]);

  useEffect(() => {
    loadEvents();
  }, [loadEvents]);

  const atRiskCount = (inventory?.items ?? []).filter((i) => i.at_risk).length;
  const openAlertCount = alerts.filter((a) => a.status === "OPEN").length;
  const openDraftCount = recentOrders.filter((o) => o.status !== "CONFIRMED").length;
  const todoCount = atRiskCount + openAlertCount + openDraftCount;

  return (
    <div
      data-screen="home"
      className="px-[15px] pt-[12px] pb-[24px] flex flex-col gap-[12px]"
    >
      <div id="section-pip-ai">
        <PipAiCard
          summary={summary}
          atRiskCount={atRiskCount}
          openAlertCount={openAlertCount}
          loading={salesLoading}
          onOpenChat={() => onNavigate("chat")}
        />
      </div>
      <div id="section-todo">
        <TodoShortcut count={todoCount} onNavigate={onNavigate} />
      </div>
      <div id="section-sales">
        <DailySalesCard
          summary={summary}
          overview={overview}
          loading={salesLoading}
          error={salesError}
          onRetry={loadSales}
        />
      </div>
      <div id="section-ai-action">
        <AiActionCard
          inventory={inventory}
          alerts={alerts}
          recentOrders={recentOrders}
          onNavigate={onNavigate}
          onOpenDraft={onOpenDraft}
        />
      </div>
      <div id="section-event">
        <EventScheduleCard
          events={events}
          bizDate={summary?.biz_date ?? null}
          loading={eventsLoading}
          error={eventsError}
          onRetry={loadEvents}
          onNavigate={onNavigate}
        />
      </div>
    </div>
  );
}
