import { useState } from "react";
import type { ScreenKey } from "@/mobile/types";
import icoSearch from "@/mobile/assets/icons/ico-search.svg";
import icoRecentPipAi from "@/mobile/assets/icons/ico-recent-pip-ai.svg";
import icoAiOrder from "@/mobile/assets/icons/ico-ai-order.svg";
import icoAiChat from "@/mobile/assets/icons/ico-ai-chat.svg";
import icoStore from "@/mobile/assets/icons/ico-store.svg";
import icoAnalytics from "@/mobile/assets/icons/ico-analytics.svg";
import icoAlarm from "@/mobile/assets/icons/ico-alarm.svg";
import icoAiActionSm from "@/mobile/assets/icons/ico-ai-action-sm.svg";
import icoAccount from "@/mobile/assets/icons/ico-account.svg";
import icoOrders from "@/mobile/assets/icons/ico-orders.svg";

interface AllPageProps {
  openAlertCount: number;
  todoCount: number;
  onNavigate: (tab: ScreenKey, initialQuery?: string) => void;
}

interface MenuItemDef {
  id: string;
  icon: string;
  accentIcon?: boolean;
  title: string;
  subtitle: string;
  badge?: string;
  dataNav?: string;
  href?: string;
  onClick?: () => void;
}

export default function AllPage({
  openAlertCount,
  todoCount,
  onNavigate,
}: AllPageProps) {
  const [searchQuery, setSearchQuery] = useState("");

  const sections: Array<{ title: string; items: MenuItemDef[] }> = [
    {
      title: "운영 바로가기",
      items: [
        {
          id: "notifications",
          icon: icoAlarm,
          title: "알림",
          subtitle: "소진 위험 점검 · 미확인 알림 확인",
          badge: openAlertCount > 0 ? `${openAlertCount}건` : undefined,
          onClick: () => onNavigate("notifications"),
        },
        {
          id: "todos",
          icon: icoAiActionSm,
          title: "할 일 바로가기",
          subtitle: "소진 위험 · 열린 초안 · 미확인 알림",
          badge: todoCount > 0 ? `${todoCount}건` : undefined,
          dataNav: "todos",
          onClick: () => onNavigate("todos"),
        },
        {
          id: "orders",
          icon: icoAiOrder,
          accentIcon: true,
          title: "발주 관리",
          subtitle: "추천안 · 초안 · 위험 점검 · 확정",
          onClick: () => onNavigate("orders"),
        },
        {
          id: "chat",
          icon: icoAiChat,
          accentIcon: true,
          title: "PIP AI 채팅",
          subtitle: "매출·재고 질의 · 발주 제안·수정",
          onClick: () => onNavigate("chat"),
        },
        {
          id: "analysis",
          icon: icoAnalytics,
          title: "매출 분석",
          subtitle: "추이 · 채널 비중 · 상품 순위 · 폐기",
          onClick: () => onNavigate("analysis"),
        },
        {
          id: "store",
          icon: icoStore,
          title: "매장 · 재고",
          subtitle: "점포 정보 · 소진 위험 · 재고 현황",
          onClick: () => onNavigate("store"),
        },
      ],
    },
    {
      title: "다른 화면 이동",
      items: [
        {
          id: "pos-console",
          icon: icoOrders,
          title: "점주 콘솔 (/pos/)",
          subtitle: "데스크톱 점주 POS 화면으로 이동",
          href: "/pos/",
        },
        {
          id: "demo-console",
          icon: icoAccount,
          title: "트레이스·진단 콘솔 (/demo/)",
          subtitle: "API 트레이스 · 시나리오 진단 화면으로 이동",
          href: "/demo/",
        },
      ],
    },
  ];

  const normalizedQuery = searchQuery.trim().toLowerCase();
  const isSearching = normalizedQuery.length > 0;
  const filteredSections = isSearching
    ? sections
        .map((s) => ({
          ...s,
          items: s.items.filter((i) =>
            `${i.title} ${i.subtitle}`.toLowerCase().includes(normalizedQuery),
          ),
        }))
        .filter((s) => s.items.length > 0)
    : sections;

  const hasResults = filteredSections.length > 0;

  return (
    <div
      data-screen="more"
      className="flex flex-col gap-[22px] px-[20px] pt-[18px] pb-[32px] bg-white min-h-[calc(100vh-130px)]"
    >
      {/* 검색 */}
      <div className="flex items-center border border-[#d8d8d8] rounded-[20px] h-[38px] px-[12px] w-full gap-[6px]">
        <img src={icoSearch} alt="" className="w-[16px] h-[16px] shrink-0" />
        <input
          type="text"
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          placeholder="메뉴 이름 또는 질문을 입력하세요"
          className="flex-1 min-w-0 bg-transparent outline-none text-[#333] placeholder:text-[#888] text-[12px] leading-[20px]"
        />
      </div>

      {/* 검색 결과 없음 → PIP AI 질문 연결 */}
      {isSearching && !hasResults && (
        <div className="flex flex-col gap-[10px]">
          <span className="text-[#333] text-[13px] font-medium">
            「{searchQuery.trim()}」에 맞는 메뉴가 없습니다.
          </span>
          <button
            type="button"
            onClick={() => onNavigate("chat", searchQuery.trim())}
            className="flex items-center justify-between w-full bg-[#f5f9fc] border border-[#d3e7f2] rounded-[16px] p-[14px] text-left"
          >
            <div className="flex gap-[10px] items-center min-w-0">
              <div className="w-[38px] h-[38px] rounded-full shrink-0 flex items-center justify-center bg-[#38a9d7]">
                <img src={icoRecentPipAi} alt="" className="w-[22px] h-[22px] object-contain" />
              </div>
              <div className="min-w-0">
                <p className="text-[#222] text-[13px] font-bold">PIP AI에게 물어보기</p>
                <p className="text-[#38a9d7] text-[11px] font-medium truncate">
                  “{searchQuery.trim()}”
                </p>
              </div>
            </div>
            <span className="text-[#38a9d7] text-[16px] font-bold shrink-0 ml-[8px]">›</span>
          </button>
        </div>
      )}

      {/* 섹션 목록 */}
      {filteredSections.map((section) => (
        <div key={section.title} className="flex flex-col gap-[12px] w-full">
          <span className="text-[#333] text-[13px] font-bold leading-[20px]">
            {section.title}
          </span>
          <div className="flex flex-col gap-[12px] w-full">
            {section.items.map((item) => {
              const inner = (
                <>
                  <div className="flex gap-[10px] items-center min-w-0">
                    <div
                      className={`${
                        item.accentIcon ? "bg-[#38a9d7]" : "bg-[#f5f5f5]"
                      } rounded-full w-[38px] h-[38px] flex items-center justify-center overflow-hidden shrink-0`}
                    >
                      <img src={item.icon} alt="" className="w-[18px] h-[18px] object-contain" />
                    </div>
                    <div className="min-w-0">
                      <p className="text-[#222] text-[13px] font-bold leading-[18px] truncate">
                        {item.title}
                      </p>
                      <p className="text-[#777] text-[11px] leading-[16px] truncate">
                        {item.subtitle}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-[6px] shrink-0 ml-[8px]">
                    {item.badge && (
                      <span className="bg-[#eaf6ff] text-[#1f97d3] text-[10px] font-bold px-[8px] py-[2px] rounded-full">
                        {item.badge}
                      </span>
                    )}
                    <span className="text-[#999] text-[14px]">›</span>
                  </div>
                </>
              );

              if (item.href) {
                return (
                  <a
                    key={item.id}
                    href={item.href}
                    className="flex items-center justify-between w-full text-left py-[4px]"
                  >
                    {inner}
                  </a>
                );
              }

              return (
                <button
                  key={item.id}
                  type="button"
                  data-nav={item.dataNav}
                  onClick={item.onClick}
                  className="flex items-center justify-between w-full text-left py-[4px]"
                >
                  {inner}
                </button>
              );
            })}
          </div>
        </div>
      ))}
    </div>
  );
}
