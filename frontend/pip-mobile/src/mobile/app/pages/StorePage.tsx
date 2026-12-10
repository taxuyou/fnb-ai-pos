import { useCallback, useEffect, useState } from "react";
import type {
  AlertItem,
  InventoryItem,
  InventoryResponse,
  ScreenKey,
  StoreSummary,
} from "@/mobile/types";
import {
  formatApiError,
  formatDateTime,
  getInventory,
  getStore,
  listAlerts,
} from "@/mobile/lib/api";
import { ProductImage } from "../components/ProductImage";
import { ErrorCard } from "../components/OutOfScopeNotice";

const INVENTORY_BAR_GRADIENT = "linear-gradient(90deg, #ff522c 0%, #3aaedd 100%)";
const SAFE_BAR_GRADIENT = "linear-gradient(90deg, #3FAF60 0%, #3AAEDD 100%)";

interface StorePageProps {
  storeId: string;
  bizDate: string | null;
  onNavigate: (tab: ScreenKey) => void;
  onSyncStoreData?: (inv: InventoryResponse, alerts: AlertItem[]) => void;
}

export default function StorePage({
  storeId,
  bizDate,
  onNavigate,
  onSyncStoreData,
}: StorePageProps) {
  const [store, setStore] = useState<StoreSummary | null>(null);
  const [inventory, setInventory] = useState<InventoryResponse | null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showAllStock, setShowAllStock] = useState(true);
  const [slackPage, setSlackPage] = useState(1);

  const loadData = useCallback(async () => {
    if (!storeId) return;
    setLoading(true);
    setError(null);
    try {
      const [storeRes, invRes, alertsRes] = await Promise.all([
        getStore(storeId),
        getInventory(storeId),
        listAlerts(storeId),
      ]);
      setStore(storeRes);
      setInventory(invRes);
      setAlerts(alertsRes);
      setSlackPage(1);
      onSyncStoreData?.(invRes, alertsRes);
    } catch (err) {
      setError(formatApiError(err));
    } finally {
      setLoading(false);
    }
  }, [storeId, onSyncStoreData]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  if (loading && !store) {
    return (
      <div data-screen="store" className="px-[15px] pt-[12px] flex flex-col gap-[12px]">
        <div className="bg-white rounded-[20px] h-[150px] animate-pulse" />
        <div className="bg-white rounded-[20px] h-[300px] animate-pulse" />
        <div className="bg-white rounded-[20px] h-[180px] animate-pulse" />
      </div>
    );
  }

  if (error && !store) {
    return (
      <div data-screen="store" className="px-[15px] pt-[12px]">
        <ErrorCard message={`매장 정보를 불러오지 못했습니다: ${error}`} onRetry={loadData} />
      </div>
    );
  }

  const items: InventoryItem[] = inventory?.items ?? [];
  const leadTime = inventory?.lead_time_hours ?? 4;
  const urgentItems = items
    .filter((i) => i.at_risk)
    .sort((a, b) => (a.hours_of_cover ?? 999) - (b.hours_of_cover ?? 999));
  const safeItems = items.filter((i) => !i.at_risk);
  const openAlerts = alerts.filter((a) => a.status === "OPEN");

  const pageSize = 8;
  const totalPages = Math.max(1, Math.ceil(safeItems.length / pageSize));
  const safePage = Math.min(slackPage, totalPages);
  const visibleSafeItems = safeItems.slice((safePage - 1) * pageSize, safePage * pageSize);

  return (
    <div
      data-screen="store"
      className="px-[15px] pt-[12px] pb-[24px] flex flex-col gap-[12px]"
    >
      {/* 점포 정보 카드 */}
      <div
        id="section-store-info"
        className="bg-white border border-[#ebebeb] rounded-[20px] px-[20px] pt-[15px] pb-[16px]"
      >
        <div className="flex items-center justify-between mb-[12px]">
          <div className="min-w-0">
            <h2 className="text-[#222] text-[15px] font-bold leading-[20px] truncate">
              {store?.name ?? storeId}
            </h2>
            <p className="text-[#787878] text-[11px] leading-[16px] mt-[2px]">
              {store?.region ?? "-"} · 코드 {store?.id ?? storeId}
              {bizDate ? ` · 기준일 ${bizDate}` : ""}
            </p>
          </div>
          <button
            type="button"
            onClick={loadData}
            className="text-[11px] font-bold text-[#1f97d3] border border-[#d6eaf5] bg-[#f4fafe] rounded-[14px] px-[10px] py-[4px] shrink-0"
          >
            새로고침
          </button>
        </div>

        <div className="bg-[#f6f7f9] rounded-[16px] grid grid-cols-3 py-[10px]">
          <div className="flex flex-col items-center gap-[2px]">
            <span className="text-[#787878] text-[10px]">품절 위험</span>
            <span
              className={`text-[15px] font-bold ${
                urgentItems.length > 0 ? "text-[#ff522c]" : "text-[#2d8f4e]"
              }`}
            >
              {urgentItems.length}종
            </span>
          </div>
          <div className="flex flex-col items-center gap-[2px] border-l border-r border-[#e5e7ea]">
            <span className="text-[#787878] text-[10px]">관리 품목</span>
            <span className="text-[#222] text-[15px] font-bold">{items.length}종</span>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("notifications")}
            className="flex flex-col items-center gap-[2px]"
          >
            <span className="text-[#787878] text-[10px]">미확인 알림</span>
            <span
              className={`text-[15px] font-bold ${
                openAlerts.length > 0 ? "text-[#ff522c]" : "text-[#1f97d3]"
              }`}
            >
              {openAlerts.length}건
            </span>
          </button>
        </div>
      </div>

      {/* 재고 현황 및 소진 위험 카드 */}
      <div
        id="section-inventory"
        className="bg-white border border-[#ebebeb] rounded-[20px] pt-[15px] pb-[16px]"
      >
        <div className="flex items-center justify-between px-[20px] mb-[12px]">
          <div className="flex items-center gap-[7px]">
            <svg width="13" height="13" viewBox="0 0 13 13" fill="none">
              <path
                d="M6.02051 0C6.20462 3.28906e-05 6.3867 0.0466982 6.54785 0.135742L11.4717 2.83008C11.6439 2.92437 11.7885 3.06358 11.8887 3.23242C11.9887 3.40131 12.0419 3.5947 12.042 3.79102V9.14355C12.0114 9.43464 11.9628 9.57485 11.8877 9.70117C11.7875 9.86961 11.6436 10.0085 11.4717 10.1025L6.54688 12.7988C6.38504 12.8865 6.20418 12.9336 6.02051 12.9336C5.83678 12.9335 5.656 12.8866 5.49512 12.7979L0.569336 10.1025C0.397638 10.0085 0.254414 9.86939 0.154297 9.70117C0.0541625 9.53268 0.000519685 9.33955 0 9.14355V3.79004C0.000466027 3.59408 0.0542559 3.40189 0.154297 3.2334C0.254384 3.06498 0.397535 2.92617 0.569336 2.83203L5.49414 0.136719C5.65523 0.0477099 5.83647 6.98513e-05 6.02051 0Z"
                fill="#555555"
              />
            </svg>
            <span className="text-[#555] text-[14px] font-bold">재고 · 소진 위험</span>
          </div>
          <div className="flex items-center gap-[6px]">
            <span className="text-[#787878] text-[10px]">기준 {leadTime}시간</span>
            <div
              className="h-[20px] px-[8px] rounded-[10px] flex items-center justify-center"
              style={{
                background:
                  urgentItems.length > 0
                    ? "linear-gradient(96.82deg, #ff522c 10%, #ff8247 100%)"
                    : SAFE_BAR_GRADIENT,
              }}
            >
              <span className="text-white text-[11px] font-bold leading-none">
                위험 {urgentItems.length}건
              </span>
            </div>
          </div>
        </div>

        {/* 소진 위험 목록 */}
        <div className="px-[16px] flex flex-col gap-[10px] mb-[14px]">
          {urgentItems.length === 0 ? (
            <div className="bg-[#f6f7f9] rounded-[16px] py-[16px] px-[14px] text-center text-[12px] text-[#666]">
              리드타임({leadTime}시간) 미만으로 소진될 위험 품목이 없습니다.
            </div>
          ) : (
            urgentItems.map((item) => {
              const cover = item.hours_of_cover ?? 0;
              const pct = Math.max(8, Math.min(100, (cover / Math.max(leadTime, 1)) * 100));
              return (
                <div
                  key={item.product_id}
                  className="bg-[#fffaf8] border border-[#ffe0d6] rounded-[16px] p-[12px] flex flex-col gap-[8px]"
                >
                  <div className="flex items-center gap-[10px]">
                    <ProductImage
                      name={item.product_name}
                      className="w-[38px] h-[38px] rounded-[12px] object-cover bg-[#ebedef] shrink-0"
                    />
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-[6px]">
                        <span className="text-[#222] text-[13px] font-bold truncate">
                          {item.product_name}
                        </span>
                        <span className="text-[10px] text-[#787878] shrink-0">
                          {item.category}
                        </span>
                      </div>
                      <p className="text-[#636363] text-[11px] mt-[2px]">
                        현재고 <span className="font-bold text-[#ff522c]">{item.on_hand_qty}개</span> ·
                        안전재고 {item.safety_stock_qty}개 · 시간당 {item.hourly_pace}개
                      </p>
                    </div>
                    <span className="text-[#ff522c] text-[11px] font-bold bg-[#ffece6] px-[8px] py-[2px] rounded-full shrink-0">
                      {item.hours_of_cover !== null ? `${item.hours_of_cover}시간` : "위험"}
                    </span>
                  </div>
                  <div className="w-full h-[8px] rounded-full bg-[#f0e5e1] overflow-hidden">
                    <div
                      className="h-full rounded-full"
                      style={{ width: `${pct}%`, background: INVENTORY_BAR_GRADIENT }}
                    />
                  </div>
                </div>
              );
            })
          )}

          <button
            type="button"
            onClick={() => onNavigate("orders")}
            className="w-full py-[9px] rounded-[18px] text-white text-[12px] font-bold"
            style={{ background: "linear-gradient(89deg, #008EE0 1.2%, #38A6D3 105.18%)" }}
          >
            발주 탭에서 추천안 확인하기
          </button>
        </div>

        {/* 여유/정상 재고 목록 */}
        {showAllStock && safeItems.length > 0 && (
          <>
            <div className="flex items-center mb-[10px] px-[16px]">
              <p className="text-[#636363] text-[11px] mr-2">
                정상 재고 ({safeItems.length}종)
              </p>
              <div className="h-[1px] bg-[#ebedef] flex-1" />
            </div>
            <div className="mx-[15px] mb-[8px] bg-[#f6f7f9] rounded-[16px] p-[12px] flex flex-col gap-[8px]">
              {visibleSafeItems.map((item) => (
                <div
                  key={item.product_id}
                  className="flex items-center justify-between gap-[8px]"
                >
                  <div className="flex items-center gap-[8px] min-w-0">
                    <ProductImage
                      name={item.product_name}
                      className="w-[26px] h-[26px] rounded-[8px] object-cover bg-white shrink-0"
                    />
                    <div className="min-w-0">
                      <p className="text-[#222] text-[12px] font-medium truncate">
                        {item.product_name}
                      </p>
                      <p className="text-[#888] text-[10px]">
                        {item.category}
                        {item.hours_of_cover !== null ? ` · 커버 ${item.hours_of_cover}시간` : ""}
                      </p>
                    </div>
                  </div>
                  <span className="text-[12px] font-bold text-[#222] shrink-0">
                    {item.on_hand_qty}
                    <span className="text-[#666] font-normal text-[11px]"> 개</span>
                  </span>
                </div>
              ))}
            </div>
          </>
        )}

        {showAllStock && totalPages > 1 && (
          <div className="flex items-center justify-center gap-[20px] mb-[10px]">
            <button
              type="button"
              onClick={() => setSlackPage((p) => Math.max(1, p - 1))}
              disabled={safePage === 1}
              aria-label="이전 페이지"
              className="cursor-pointer disabled:opacity-30 px-[6px] py-[2px]"
            >
              ‹
            </button>
            <span className="text-[#555] text-[11px]">
              <span className="font-bold">{safePage}</span> / {totalPages}
            </span>
            <button
              type="button"
              onClick={() => setSlackPage((p) => Math.min(totalPages, p + 1))}
              disabled={safePage === totalPages}
              aria-label="다음 페이지"
              className="cursor-pointer disabled:opacity-30 px-[6px] py-[2px]"
            >
              ›
            </button>
          </div>
        )}

        <div className="px-[20px]">
          <button
            type="button"
            onClick={() => setShowAllStock((v) => !v)}
            className="w-full border border-dashed border-[#1f97d3] rounded-[20px] h-[32px] flex items-center justify-center gap-[8px] cursor-pointer"
          >
            <span className="text-[#1f97d3] text-[11px] font-bold leading-none">
              {showAllStock ? "정상 재고 접기" : `정상 재고 펼치기 (${safeItems.length}종)`}
            </span>
          </button>
        </div>
      </div>

      {/* 알림 요약 카드 */}
      <div
        id="section-alerts"
        className="bg-white border border-[#ebebeb] rounded-[20px] pt-[15px] pb-[16px]"
      >
        <div className="flex items-center justify-between px-[20px] mb-[12px]">
          <span className="text-[#555] text-[14px] font-bold">매장 알림 요약</span>
          <button
            type="button"
            onClick={() => onNavigate("notifications")}
            className="text-[11px] font-bold text-[#1f97d3]"
          >
            전체 보기 ›
          </button>
        </div>
        <div className="px-[16px] flex flex-col gap-[8px]">
          {alerts.length === 0 ? (
            <div className="bg-[#f6f7f9] rounded-[16px] py-[16px] text-center text-[12px] text-[#787878]">
              등록된 알림이 없습니다.
            </div>
          ) : (
            alerts.slice(0, 3).map((alert) => (
              <button
                key={alert.id}
                type="button"
                onClick={() => onNavigate("notifications")}
                className={`w-full text-left rounded-[14px] px-[14px] py-[11px] border ${
                  alert.status === "OPEN"
                    ? "bg-white border-[#ffd4cc]"
                    : "bg-[#f6f7f9] border-transparent"
                }`}
              >
                <div className="flex items-center justify-between gap-[8px]">
                  <span className="text-[12px] font-bold text-[#222] truncate">
                    {alert.title}
                  </span>
                  <span
                    className={`text-[10px] font-bold px-[7px] py-[1px] rounded-full shrink-0 ${
                      alert.status === "OPEN"
                        ? "bg-[#fff2ec] text-[#ff522c]"
                        : "bg-[#e9ecef] text-[#666]"
                    }`}
                  >
                    {alert.status === "OPEN" ? "미확인" : "확인됨"}
                  </span>
                </div>
                <p className="text-[11px] text-[#666] mt-[3px] line-clamp-2 break-words">
                  {alert.message}
                </p>
                <p className="text-[10px] text-[#999] mt-[4px]">
                  {formatDateTime(alert.created_at)}
                </p>
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
