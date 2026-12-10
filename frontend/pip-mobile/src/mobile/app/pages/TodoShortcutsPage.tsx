import { useMemo, useState } from "react";
import type { AlertItem, InventoryResponse, OrderDetail, ScreenKey } from "@/mobile/types";
import { shortOrderId } from "@/mobile/lib/api";

type TodoCategory = "긴급" | "발주" | "알림";
type FilterKey = "전체" | TodoCategory;

const FILTERS: FilterKey[] = ["전체", "긴급", "발주", "알림"];

const CATEGORY_BADGE: Record<TodoCategory, string> = {
  긴급: "bg-[#fff2ec] text-[#ff522c]",
  발주: "bg-[#fff8dc] text-[#b38500]",
  알림: "bg-[#eaf6ff] text-[#38a9d7]",
};

interface RealTodoItem {
  id: string;
  category: TodoCategory;
  title: string;
  description: string;
  actionLabel: string;
  onAction: () => void;
}

interface TodoShortcutsPageProps {
  inventory: InventoryResponse | null;
  alerts: AlertItem[];
  recentOrders: OrderDetail[];
  onNavigate: (tab: ScreenKey) => void;
  onOpenDraft: (order: OrderDetail) => void;
}

export default function TodoShortcutsPage({
  inventory,
  alerts,
  recentOrders,
  onNavigate,
  onOpenDraft,
}: TodoShortcutsPageProps) {
  const [filter, setFilter] = useState<FilterKey>("전체");
  const [expandedId, setExpandedId] = useState<string | null>(null);

  const items = useMemo<RealTodoItem[]>(() => {
    const list: RealTodoItem[] = [];

    for (const order of recentOrders) {
      if (order.status !== "CONFIRMED") {
        const statusText =
          order.status === "RISK_CHECKED" ? "위험 점검 완료 (확정 대기)" : "초안 (위험 점검 필요)";
        list.push({
          id: `draft-${order.draft_order_id}`,
          category: "발주",
          title: `발주 초안 진행 (${shortOrderId(order.draft_order_id)})`,
          description: `${order.option_label ?? "직접 입력"} · 총 ${order.total_quantity.toLocaleString("ko-KR")}개 · 현재 상태: ${statusText}`,
          actionLabel: "발주 탭에서 이어서 진행",
          onAction: () => {
            onOpenDraft(order);
            onNavigate("orders");
          },
        });
      }
    }

    for (const inv of inventory?.items ?? []) {
      if (inv.at_risk) {
        const cover = inv.hours_of_cover !== null ? `${inv.hours_of_cover}시간` : "산출 불가";
        list.push({
          id: `risk-${inv.product_id}`,
          category: "긴급",
          title: `${inv.product_name} 재고 소진 위험`,
          description: `현재고 ${inv.on_hand_qty}개 (안전재고 ${inv.safety_stock_qty}개) · 예상 커버 ${cover}. 발주 수량을 점검해 주세요.`,
          actionLabel: "발주 탭으로 이동",
          onAction: () => onNavigate("orders"),
        });
      }
    }

    for (const alert of alerts) {
      if (alert.status === "OPEN") {
        list.push({
          id: `alert-${alert.id}`,
          category: "알림",
          title: alert.title,
          description: alert.message,
          actionLabel: "알림 화면에서 확인",
          onAction: () => onNavigate("notifications"),
        });
      }
    }

    return list;
  }, [inventory, alerts, recentOrders, onNavigate, onOpenDraft]);

  const filtered = useMemo(
    () => (filter === "전체" ? items : items.filter((it) => it.category === filter)),
    [items, filter],
  );

  const activeExpanded = expandedId ?? filtered[0]?.id ?? null;

  return (
    <div
      data-screen="todos"
      className="px-[15px] pt-[12px] pb-[40px] flex flex-col gap-[14px]"
    >
      <div className="flex items-center gap-[8px] flex-wrap">
        {FILTERS.map((f) => {
          const active = f === filter;
          return (
            <button
              key={f}
              type="button"
              onClick={() => setFilter(f)}
              className={
                "rounded-full px-[14px] py-[6px] text-[12px] font-bold transition-colors " +
                (active
                  ? "bg-[#38a9d7] text-white"
                  : "bg-white text-[#555] border border-[#ebebeb]")
              }
            >
              {f}
            </button>
          );
        })}
      </div>

      {filtered.length === 0 ? (
        <div className="bg-white border border-[#ebebeb] rounded-[20px] py-[40px] px-[16px] text-center">
          <p className="text-[13px] text-[#888]">
            {filter === "전체"
              ? "현재 매장 데이터 기준으로 처리할 항목이 없습니다."
              : `'${filter}' 분류에 해당하는 항목이 없습니다.`}
          </p>
        </div>
      ) : (
        <div className="flex flex-col gap-[10px]">
          {filtered.map((it) => {
            const expanded = activeExpanded === it.id;
            return (
              <div
                key={it.id}
                className="bg-white border border-[#ebebeb] rounded-[20px] px-[16px] py-[14px]"
              >
                <button
                  type="button"
                  onClick={() => setExpandedId(expanded ? "" : it.id)}
                  className="w-full flex items-center justify-between gap-[10px] cursor-pointer text-left"
                >
                  <div className="flex items-center gap-[8px] min-w-0">
                    <span
                      className={
                        "rounded-full px-[10px] py-[3px] text-[11px] font-bold shrink-0 " +
                        CATEGORY_BADGE[it.category]
                      }
                    >
                      {it.category}
                    </span>
                    <span className="text-[13px] font-bold text-[#1a1a1a] truncate">
                      {it.title}
                    </span>
                  </div>
                  <svg
                    width="12"
                    height="7"
                    viewBox="0 0 12 7"
                    fill="none"
                    className={"shrink-0 transition-transform " + (expanded ? "rotate-180" : "")}
                  >
                    <path
                      d="M1 1L6 6L11 1"
                      stroke="#8a8a8a"
                      strokeWidth="1.5"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </button>

                {expanded && (
                  <div className="mt-[12px] flex flex-col gap-[10px]">
                    <p className="text-[12px] leading-[18px] text-[#555] break-words">
                      {it.description}
                    </p>
                    <button
                      type="button"
                      onClick={it.onAction}
                      className="w-full bg-[#38a9d7] text-white rounded-full py-[9px] text-[13px] font-bold cursor-pointer active:opacity-80"
                    >
                      {it.actionLabel}
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
