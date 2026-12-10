import { useRef, useState } from "react";
import { jsPDF } from "jspdf";
import html2canvas from "html2canvas";
import { ExportReportModal } from "./ExportReportModal";
import { useStoreFilter } from "../../lib/StoreFilterContext";
import { formatKRW, formatNum, formatSignedPct } from "../../lib/format";

interface HeaderProps {
  title: string;
  sub: string;
  chatOpen?: boolean;
  onToggleChat?: () => void;
}

export function Header({ title, sub, chatOpen, onToggleChat }: HeaderProps) {
  const { summary, stores, openAlerts, latestBizDate, showToast } = useStoreFilter();
  const [isGenerating, setIsGenerating] = useState(false);
  const [isExportModalOpen, setIsExportModalOpen] = useState(false);
  const reportRef = useRef<HTMLDivElement>(null);

  const captureReportCanvas = async (): Promise<HTMLCanvasElement> => {
    if (!reportRef.current) {
      throw new Error("내보낼 리포트 영역을 찾을 수 없습니다.");
    }
    return html2canvas(reportRef.current, {
      scale: 2,
      useCORS: true,
      logging: false,
      backgroundColor: "#ffffff",
    });
  };

  const handleExportPdf = async () => {
    setIsExportModalOpen(false);
    setIsGenerating(true);
    try {
      const canvas = await captureReportCanvas();
      const imgData = canvas.toDataURL("image/png");
      const pdf = new jsPDF("p", "mm", "a4");
      const pdfWidth = pdf.internal.pageSize.getWidth();
      const pdfHeight = (canvas.height * pdfWidth) / canvas.width;
      pdf.addImage(imgData, "PNG", 0, 0, pdfWidth, pdfHeight);
      const dateTag = latestBizDate ?? "latest";
      pdf.save(`HQ_Summary_${dateTag}.pdf`);
      showToast("본사 요약 리포트 PDF를 저장했습니다.", "success");
    } catch (error) {
      showToast(
        error instanceof Error ? error.message : "PDF 생성 중 오류가 발생했습니다.",
        "error",
      );
    } finally {
      setIsGenerating(false);
    }
  };

  const handleExportImage = async () => {
    setIsExportModalOpen(false);
    setIsGenerating(true);
    try {
      const canvas = await captureReportCanvas();
      const link = document.createElement("a");
      const dateTag = latestBizDate ?? "latest";
      link.download = `HQ_Summary_${dateTag}.png`;
      link.href = canvas.toDataURL("image/png");
      link.click();
      showToast("본사 요약 리포트 이미지를 저장했습니다.", "success");
    } catch (error) {
      showToast(
        error instanceof Error ? error.message : "이미지 생성 중 오류가 발생했습니다.",
        "error",
      );
    } finally {
      setIsGenerating(false);
    }
  };

  const sortedStores = [...stores].sort((a, b) => b.sales_amount - a.sales_amount);

  return (
    <>
      <header
        style={{
          gridArea: "header",
          background: "rgba(255,255,255,0.92)",
          backdropFilter: "blur(16px)",
          borderBottom: "1px solid #e7ebf3",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "0 20px",
          position: "sticky",
          top: 0,
          zIndex: 10,
          height: 64,
          minWidth: 0,
          gap: 12,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 14, minWidth: 0 }}>
          <div
            style={{
              width: 40,
              height: 40,
              borderRadius: 14,
              background: "linear-gradient(135deg, #1e3a5f, #2563eb)",
              display: "grid",
              placeItems: "center",
              color: "#fff",
              fontWeight: 900,
              boxShadow: "0 10px 20px rgba(37,99,235,0.18)",
              fontSize: 14,
              flexShrink: 0,
              letterSpacing: "-0.5px",
            }}
          >
            HQ
          </div>
          <div style={{ minWidth: 0 }}>
            <h1
              style={{
                margin: 0,
                fontSize: 19,
                lineHeight: 1.15,
                color: "#111827",
                fontWeight: 800,
              }}
            >
              {title}
            </h1>
            {sub && (
              <p
                style={{
                  margin: "3px 0 0",
                  color: "#6b7280",
                  fontSize: 12,
                  whiteSpace: "nowrap",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                }}
              >
                {sub}
              </p>
            )}
          </div>
        </div>

        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 8,
            flexShrink: 0,
          }}
        >
          <span
            style={{
              height: 36,
              borderRadius: 999,
              padding: "0 13px",
              border: "1px solid #e7ebf3",
              background: "#f8fafc",
              color: "#111827",
              fontWeight: 700,
              fontSize: 12,
              display: "inline-flex",
              alignItems: "center",
            }}
          >
            기준일 {latestBizDate ?? "조회 중"}
          </span>

          <span
            style={{
              height: 36,
              borderRadius: 999,
              padding: "0 13px",
              border: "1px solid #e7ebf3",
              background: "#f8fafc",
              color: "#111827",
              fontWeight: 700,
              fontSize: 12,
              display: "inline-flex",
              alignItems: "center",
            }}
          >
            {stores.length > 0 ? `${stores.length}개 점포` : "점포 조회 중"}
          </span>

          <a
            href="/pos/"
            style={{
              height: 36,
              borderRadius: 999,
              padding: "0 13px",
              border: "1px solid #cbd5e1",
              background: "#fff",
              color: "#1e3a5f",
              fontWeight: 700,
              fontSize: 12,
              display: "inline-flex",
              alignItems: "center",
              textDecoration: "none",
            }}
          >
            점주 콘솔 ↗
          </a>

          <button
            type="button"
            data-chat-open=""
            onClick={onToggleChat}
            style={{
              height: 36,
              borderRadius: 999,
              padding: "0 14px",
              border: "1px solid #e7ebf3",
              background: chatOpen ? "rgba(255,110,0,0.08)" : "#f8fafc",
              color: chatOpen ? "#ff6e00" : "#111827",
              fontWeight: 700,
              cursor: "pointer",
              fontSize: 12,
            }}
          >
            {chatOpen ? "HQ AI 닫기" : "HQ AI 열기"}
          </button>

          <button
            type="button"
            onClick={() => setIsExportModalOpen(true)}
            disabled={isGenerating || !summary}
            style={{
              height: 36,
              borderRadius: 999,
              padding: "0 15px",
              border: 0,
              background:
                isGenerating || !summary
                  ? "#9ca3af"
                  : "linear-gradient(135deg, #ff6e00, #e91e8c)",
              color: "#fff",
              fontWeight: 700,
              cursor: isGenerating || !summary ? "not-allowed" : "pointer",
              fontSize: 12,
              boxShadow:
                isGenerating || !summary ? "none" : "0 8px 18px rgba(233,30,140,0.18)",
            }}
          >
            {isGenerating ? "생성 중..." : "리포트 내보내기"}
          </button>
        </div>
      </header>

      {isExportModalOpen && (
        <ExportReportModal
          bizDate={latestBizDate}
          storeCount={stores.length}
          onClose={() => setIsExportModalOpen(false)}
          onExportPdf={() => void handleExportPdf()}
          onExportImage={() => void handleExportImage()}
        />
      )}

      {/* Hidden Report Template populated with real HQ API values */}
      <div style={{ position: "fixed", left: -9999, top: 0, pointerEvents: "none" }}>
        <div
          ref={reportRef}
          style={{
            width: 794,
            padding: 40,
            background: "#fff",
            color: "#111827",
            fontFamily: `Inter, Pretendard, "Noto Sans KR", system-ui, sans-serif`,
          }}
        >
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "flex-start",
              borderBottom: "2px solid #ff6e00",
              paddingBottom: 14,
              marginBottom: 24,
            }}
          >
            <div>
              <h1 style={{ margin: 0, fontSize: 26, fontWeight: 800 }}>
                샘플 베이커리 본사 운영 요약 리포트
              </h1>
              <p style={{ margin: "6px 0 0", color: "#6b7280", fontSize: 13 }}>
                실제 조회 데이터 기준 전 점포 매출·발주·알림 현황
              </p>
            </div>
            <div style={{ textAlign: "right", fontSize: 13 }}>
              <div style={{ fontWeight: 700 }}>
                전체 {summary?.store_count ?? stores.length}개 점포
              </div>
              <div style={{ color: "#6b7280", marginTop: 2 }}>
                최근 영업일: {latestBizDate ?? "—"}
              </div>
            </div>
          </div>

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(4, 1fr)",
              gap: 12,
              marginBottom: 24,
            }}
          >
            {[
              { label: "전체 매출", value: summary ? formatKRW(summary.sales_amount) : "—" },
              {
                label: "총 주문 건수",
                value: summary ? `${formatNum(summary.customer_order_count)}건` : "—",
              },
              {
                label: "발주 진행 / 확정",
                value: summary
                  ? `${summary.orders_in_progress} / ${summary.orders_confirmed}건`
                  : "—",
              },
              {
                label: "미확인 알림",
                value: summary ? `${summary.open_alerts}건` : "—",
              },
            ].map((item) => (
              <div
                key={item.label}
                style={{
                  border: "1px solid #e2e8f0",
                  borderRadius: 10,
                  padding: 12,
                  background: "#f8fafc",
                }}
              >
                <div style={{ fontSize: 11, color: "#64748b", fontWeight: 700 }}>{item.label}</div>
                <div style={{ fontSize: 16, fontWeight: 800, marginTop: 4 }}>{item.value}</div>
              </div>
            ))}
          </div>

          <h2 style={{ fontSize: 16, fontWeight: 800, margin: "0 0 10px" }}>점포별 현황</h2>
          <table
            style={{
              width: "100%",
              borderCollapse: "collapse",
              fontSize: 12,
              marginBottom: 24,
            }}
          >
            <thead>
              <tr style={{ background: "#f1f5f9", textAlign: "left" }}>
                <th style={{ padding: "8px 10px", borderBottom: "1px solid #cbd5e1" }}>순위</th>
                <th style={{ padding: "8px 10px", borderBottom: "1px solid #cbd5e1" }}>점포</th>
                <th style={{ padding: "8px 10px", borderBottom: "1px solid #cbd5e1" }}>지역</th>
                <th style={{ padding: "8px 10px", borderBottom: "1px solid #cbd5e1", textAlign: "right" }}>
                  매출
                </th>
                <th style={{ padding: "8px 10px", borderBottom: "1px solid #cbd5e1", textAlign: "right" }}>
                  전주 대비
                </th>
                <th style={{ padding: "8px 10px", borderBottom: "1px solid #cbd5e1", textAlign: "right" }}>
                  발주(진행/확정)
                </th>
                <th style={{ padding: "8px 10px", borderBottom: "1px solid #cbd5e1", textAlign: "right" }}>
                  미확인 알림
                </th>
              </tr>
            </thead>
            <tbody>
              {sortedStores.map((s, idx) => (
                <tr key={s.store_id} style={{ borderBottom: "1px solid #e2e8f0" }}>
                  <td style={{ padding: "8px 10px" }}>{idx + 1}</td>
                  <td style={{ padding: "8px 10px", fontWeight: 700 }}>{s.store_name}</td>
                  <td style={{ padding: "8px 10px" }}>{s.region}</td>
                  <td style={{ padding: "8px 10px", textAlign: "right" }}>
                    {formatKRW(s.sales_amount)}
                  </td>
                  <td style={{ padding: "8px 10px", textAlign: "right" }}>
                    {formatSignedPct(s.sales_change_vs_last_week_pct)}
                  </td>
                  <td style={{ padding: "8px 10px", textAlign: "right" }}>
                    {s.orders_in_progress} / {s.orders_confirmed}
                  </td>
                  <td style={{ padding: "8px 10px", textAlign: "right" }}>{s.open_alerts}건</td>
                </tr>
              ))}
            </tbody>
          </table>

          <h2 style={{ fontSize: 16, fontWeight: 800, margin: "0 0 10px" }}>
            미확인 알림 ({openAlerts.length}건)
          </h2>
          {openAlerts.length === 0 ? (
            <p style={{ fontSize: 12, color: "#64748b", margin: 0 }}>
              현재 미확인 알림이 없습니다.
            </p>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              {openAlerts.slice(0, 10).map((al) => (
                <div
                  key={al.id}
                  style={{
                    fontSize: 12,
                    padding: "8px 10px",
                    border: "1px solid #e2e8f0",
                    borderRadius: 8,
                  }}
                >
                  <strong>
                    [{al.store_name}] {al.title}
                  </strong>{" "}
                  — {al.message}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </>
  );
}
