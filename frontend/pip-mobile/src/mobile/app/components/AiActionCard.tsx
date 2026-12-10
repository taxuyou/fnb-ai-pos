import type { AlertItem, InventoryResponse, OrderDetail, ScreenKey } from "@/mobile/types";
import { shortOrderId } from "@/mobile/lib/api";
import icoAction01 from "@/mobile/assets/ico-action01.svg";
import icoAction02 from "@/mobile/assets/ico-action02.svg";
import { ActionBadge } from "./Badge";
import { ProductImage } from "./ProductImage";

interface DerivedAction {
  id: string;
  title: string;
  subtitle: string;
  badgeType: "추천" | "긴급";
  productName?: string;
  iconSrc?: string;
  onClick: () => void;
}

interface AiActionCardProps {
  inventory: InventoryResponse | null;
  alerts: AlertItem[];
  recentOrders: OrderDetail[];
  onNavigate: (tab: ScreenKey) => void;
  onOpenDraft: (order: OrderDetail) => void;
}

export default function AiActionCard({
  inventory,
  alerts,
  recentOrders,
  onNavigate,
  onOpenDraft,
}: AiActionCardProps) {
  const actions: DerivedAction[] = [];

  const openDraft = recentOrders.find((o) => o.status !== "CONFIRMED");
  if (openDraft) {
    const statusLabel = openDraft.status === "RISK_CHECKED" ? "위험 점검 완료" : "초안 작성 중";
    actions.push({
      id: `draft-${openDraft.draft_order_id}`,
      title: `진행 중 발주 초안 (${shortOrderId(openDraft.draft_order_id)})`,
      subtitle: `${openDraft.total_quantity.toLocaleString("ko-KR")}개 · ${statusLabel} · 발주 탭에서 이어서 진행`,
      badgeType: "추천",
      iconSrc: icoAction01,
      onClick: () => {
        onOpenDraft(openDraft);
        onNavigate("orders");
      },
    });
  }

  const atRiskItems = (inventory?.items ?? []).filter((item) => item.at_risk);
  for (const item of atRiskItems.slice(0, 3)) {
    const coverText =
      item.hours_of_cover !== null ? `소진 예상 ${item.hours_of_cover}시간` : "커버 시간 계산 불가";
    actions.push({
      id: `risk-${item.product_id}`,
      title: `${item.product_name} 소진 위험`,
      subtitle: `현재고 ${item.on_hand_qty}개 · ${coverText} · 발주 검토`,
      badgeType: "긴급",
      productName: item.product_name,
      onClick: () => onNavigate("orders"),
    });
  }

  const openAlerts = alerts.filter((a) => a.status === "OPEN");
  if (openAlerts.length > 0) {
    actions.push({
      id: "open-alerts",
      title: `미확인 운영 알림 ${openAlerts.length}건`,
      subtitle: openAlerts[0].title,
      badgeType: "긴급",
      iconSrc: icoAction02,
      onClick: () => onNavigate("notifications"),
    });
  }

  return (
    <div className="bg-white border border-[#ebebeb] rounded-[20px] pb-[16px]">
      {/* 헤더 */}
      <div className="flex items-center justify-between px-[20px] pt-[15px] pb-[12px]">
        <div className="flex items-center gap-[6px]">
          <svg width="13" height="14" viewBox="0 0 13 14" fill="none">
            <path
              d="M11.4941 7.13458L7.90589 8.54803L6.60117 12.4353C6.57071 12.5242 6.51586 12.6009 6.44399 12.655C6.37212 12.7092 6.28668 12.7382 6.19914 12.7382C6.1116 12.7382 6.02616 12.7092 5.95429 12.655C5.88242 12.6009 5.82757 12.5242 5.79711 12.4353L4.49454 8.54803L0.906294 7.13458C0.824226 7.10158 0.753446 7.04216 0.703463 6.96431C0.653481 6.88645 0.62669 6.79389 0.62669 6.69905C0.62669 6.60422 0.653481 6.51165 0.703463 6.4338C0.753446 6.35594 0.824226 6.29652 0.906294 6.26352L4.49454 4.8524L5.79925 0.965136C5.82972 0.876228 5.88457 0.79955 5.95643 0.745403C6.0283 0.691255 6.11374 0.662231 6.20128 0.662231C6.28882 0.662231 6.37427 0.691255 6.44613 0.745403C6.518 0.79955 6.57285 0.876228 6.60331 0.965136L7.90803 4.8524L11.4963 6.26584C11.5776 6.29951 11.6475 6.35917 11.6967 6.4369C11.7459 6.51463 11.7722 6.60674 11.7719 6.70101C11.7717 6.79529 11.745 6.88725 11.6954 6.96469C11.6458 7.04213 11.5756 7.10139 11.4941 7.13458Z"
              fill="#555555"
            />
          </svg>
          <span className="text-[#555] text-[14px] font-bold leading-[20px]">
            실적 기반 추천 액션
          </span>
          <span className="bg-[#429ddd] text-white text-[10px] font-bold min-w-[18px] h-[18px] px-[4px] rounded-full flex items-center justify-center">
            {actions.length}
          </span>
        </div>
        <span className="text-[#787878] text-[10px]">실제 매장 현황</span>
      </div>

      {/* 액션 목록 */}
      <div className="px-[16px] flex flex-col gap-[8px]">
        {actions.length === 0 ? (
          <div className="bg-[#f6f7f9] rounded-[16px] py-[18px] px-[14px] text-center text-[12px] text-[#787878]">
            지금 바로 처리할 위험 항목이나 열린 초안이 없습니다.
          </div>
        ) : (
          actions.map((action) => (
            <button
              key={action.id}
              type="button"
              onClick={action.onClick}
              className="w-full text-left flex items-center gap-[10px] p-[11px] border-[#ebebeb] rounded-[20px] border hover:bg-[#fafcfd] transition-colors"
            >
              <div className="w-[36px] h-[36px] rounded-full bg-[#f0f4f7] flex items-center justify-center flex-shrink-0 overflow-hidden">
                {action.productName ? (
                  <ProductImage
                    name={action.productName}
                    className="w-full h-full object-cover"
                  />
                ) : (
                  <img
                    src={action.iconSrc}
                    alt=""
                    className="w-[24px] h-[24px] object-contain"
                  />
                )}
              </div>
              <div className="flex-1 min-w-0">
                <p className="text-black text-[12px] font-bold leading-[16px] truncate">
                  {action.title}
                </p>
                <p className="text-[#6f6f6f] text-[10px] leading-[15px] truncate mt-[2px]">
                  {action.subtitle}
                </p>
              </div>
              <div className="shrink-0">
                <ActionBadge type={action.badgeType} />
              </div>
            </button>
          ))
        )}
      </div>
    </div>
  );
}
