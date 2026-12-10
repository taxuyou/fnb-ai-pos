import { useState } from "react";
import { Outlet, useLocation } from "react-router";
import { Sidebar } from "../components/Sidebar";
import { Header } from "../components/Header";
import { AgentChatPanel } from "../components/AgentChatPanel";
import { StoreFilterProvider, useStoreFilter } from "../../lib/StoreFilterContext";
import { StoreFilterBar } from "../components/StoreFilterBar";

function getPageMeta(pathname: string, storeCount: number): { title: string; sub: string } {
  const countText = storeCount > 0 ? `${storeCount}개 점포` : "전체 점포";
  switch (pathname) {
    case "/store-ops":
      return {
        title: "점포 운영 현황",
        sub: `${countText} 운영 상태 · 매출 · 재고 · 알림 · 발주 상세`,
      };
    case "/sales":
      return {
        title: "매출 분석",
        sub: `${countText} 매출 순위 · 일별 추이 · 채널 비중 · 상위 상품`,
      };
    case "/inventory":
      return {
        title: "재고 관리",
        sub: `${countText} 현재고 · 안전재고 · 소진 위험 품목`,
      };
    case "/reports":
      return {
        title: "리포트",
        sub: `${countText} 점포 비교 요약 · 채널 현황 · PDF·이미지 내보내기`,
      };
    case "/orders":
      return {
        title: "발주 현황",
        sub: `${countText} 최근 발주 진행 · 위험 등급 · 확정 이력`,
      };
    case "/alerts":
      return {
        title: "알림 현황",
        sub: `${countText} 소진 위험 알림 조회 (본사 읽기 전용)`,
      };
    default:
      return {
        title: "HQ POS",
        sub: `본사 운영 대시보드 · ${countText} 통합 현황`,
      };
  }
}

const NAV_WIDTH_PERCENT = "16%";
const CHAT_WIDTH_PERCENT = "24%";
const MIN_NAV_WIDTH = 220;
const MAX_NAV_WIDTH = 270;
const COLLAPSED_NAV_WIDTH = 56;
const MIN_CHAT_WIDTH = 300;
const MAX_CHAT_WIDTH = 360;

function LayoutShell() {
  const { pathname } = useLocation();
  const { stores, toast, dismissToast } = useStoreFilter();
  const meta = getPageMeta(pathname, stores.length);

  const [chatOpen, setChatOpen] = useState(true);
  const [sidebarOpen, setSidebarOpen] = useState(true);

  return (
    <div
      style={{
        height: "100vh",
        display: "grid",
        gridTemplateColumns: `${
          sidebarOpen
            ? `clamp(${MIN_NAV_WIDTH}px, ${NAV_WIDTH_PERCENT}, ${MAX_NAV_WIDTH}px)`
            : `${COLLAPSED_NAV_WIDTH}px`
        } 1fr ${
          chatOpen ? `clamp(${MIN_CHAT_WIDTH}px, ${CHAT_WIDTH_PERCENT}, ${MAX_CHAT_WIDTH}px)` : "0px"
        }`,
        gridTemplateRows: "64px 1fr",
        gridTemplateAreas: `"sidebar header header" "sidebar main chatpanel"`,
        background: "#f5f7fb",
        fontFamily: `Inter, Pretendard, "Noto Sans KR", system-ui, sans-serif`,
        minWidth: 960,
        transition: "grid-template-columns 0.28s cubic-bezier(0.4,0,0.2,1)",
        overflow: "hidden",
      }}
    >
      <Sidebar open={sidebarOpen} onToggle={() => setSidebarOpen((v) => !v)} />
      <Header
        title={meta.title}
        sub={meta.sub}
        chatOpen={chatOpen}
        onToggleChat={() => setChatOpen((v) => !v)}
      />
      <main
        style={{
          gridArea: "main",
          overflow: "auto",
          padding: 20,
          minWidth: 0,
        }}
      >
        <StoreFilterBar />
        <div style={{ height: 12 }} />
        <Outlet />
      </main>

      <div
        style={{
          gridArea: "chatpanel",
          overflow: "hidden",
          height: "100%",
          opacity: chatOpen ? 1 : 0,
          transition: "opacity 0.2s ease",
          pointerEvents: chatOpen ? "auto" : "none",
        }}
      >
        <AgentChatPanel open={chatOpen} onClose={() => setChatOpen(false)} />
      </div>

      {toast && (
        <div
          data-toast=""
          role={toast.kind === "error" ? "alert" : "status"}
          style={{
            position: "fixed",
            bottom: 24,
            left: "50%",
            transform: "translateX(-50%)",
            zIndex: 1200,
            padding: "12px 18px",
            borderRadius: 14,
            background:
              toast.kind === "error"
                ? "#991b1b"
                : toast.kind === "success"
                  ? "#166534"
                  : "#111827",
            color: "#fff",
            fontSize: 13,
            fontWeight: 700,
            boxShadow: "0 12px 32px rgba(15,23,42,0.25)",
            display: "flex",
            alignItems: "center",
            gap: 12,
          }}
        >
          <span>{toast.text}</span>
          <button
            type="button"
            onClick={dismissToast}
            aria-label="닫기"
            style={{
              background: "transparent",
              border: 0,
              color: "rgba(255,255,255,0.75)",
              cursor: "pointer",
              fontSize: 15,
              lineHeight: 1,
            }}
          >
            ×
          </button>
        </div>
      )}
    </div>
  );
}

export function Layout() {
  return (
    <StoreFilterProvider>
      <LayoutShell />
    </StoreFilterProvider>
  );
}
