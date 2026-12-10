import type { CSSProperties } from "react";

interface ExportReportModalProps {
  bizDate: string | null;
  storeCount: number;
  onClose: () => void;
  onExportPdf: () => void;
  onExportImage: () => void;
}

export function ExportReportModal({
  bizDate,
  storeCount,
  onClose,
  onExportPdf,
  onExportImage,
}: ExportReportModalProps) {
  const overlayStyle: CSSProperties = {
    position: "fixed",
    inset: 0,
    zIndex: 1000,
    background: "rgba(15,23,42,0.45)",
    backdropFilter: "blur(6px)",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    padding: 20,
  };

  const modalStyle: CSSProperties = {
    width: "100%",
    maxWidth: 380,
    background: "#fff",
    borderRadius: 24,
    boxShadow: "0 24px 60px rgba(15,23,42,0.25)",
    overflow: "hidden",
  };

  const buttonStyle: CSSProperties = {
    display: "flex",
    alignItems: "center",
    gap: 14,
    width: "100%",
    padding: "16px 18px",
    borderRadius: 16,
    border: "1px solid #e7ebf3",
    background: "#fff",
    cursor: "pointer",
    textAlign: "left",
    marginTop: 10,
  };

  return (
    <div style={overlayStyle} onClick={onClose}>
      <div style={modalStyle} onClick={(e) => e.stopPropagation()}>
        <div style={{ padding: "22px 22px 12px", borderBottom: "1px solid #f1f5f9" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
            <h2 style={{ margin: 0, fontSize: 18, fontWeight: 800, color: "#111827" }}>
              리포트 내보내기
            </h2>
            <button
              type="button"
              onClick={onClose}
              aria-label="닫기"
              style={{
                background: "none",
                border: 0,
                fontSize: 22,
                cursor: "pointer",
                color: "#9ca3af",
              }}
            >
              ×
            </button>
          </div>
          <p style={{ margin: "6px 0 0", fontSize: 12, color: "#6b7280" }}>
            화면에 조회된 실제 점포 비교 요약을 파일로 저장합니다.
          </p>
        </div>

        <div style={{ padding: "12px 20px 20px" }}>
          <button type="button" style={buttonStyle} onClick={onExportPdf}>
            <div
              style={{
                width: 42,
                height: 42,
                borderRadius: 12,
                background: "#feecec",
                color: "#dc2626",
                display: "grid",
                placeItems: "center",
                fontSize: 13,
                fontWeight: 800,
              }}
            >
              PDF
            </div>
            <div>
              <p style={{ margin: 0, fontSize: 14, fontWeight: 800, color: "#111827" }}>
                PDF 문서로 저장
              </p>
              <p style={{ margin: "2px 0 0", fontSize: 12, color: "#6b7280" }}>
                전 점포 요약 표와 미확인 알림을 A4 PDF로 저장합니다.
              </p>
            </div>
          </button>

          <button type="button" style={buttonStyle} onClick={onExportImage}>
            <div
              style={{
                width: 42,
                height: 42,
                borderRadius: 12,
                background: "#eff6ff",
                color: "#2563eb",
                display: "grid",
                placeItems: "center",
                fontSize: 13,
                fontWeight: 800,
              }}
            >
              PNG
            </div>
            <div>
              <p style={{ margin: 0, fontSize: 14, fontWeight: 800, color: "#111827" }}>
                이미지(PNG)로 저장
              </p>
              <p style={{ margin: "2px 0 0", fontSize: 12, color: "#6b7280" }}>
                현재 조회된 본사 요약 리포트를 이미지 파일로 저장합니다.
              </p>
            </div>
          </button>
        </div>

        <div
          style={{
            padding: "14px 20px",
            background: "#f8fafc",
            borderTop: "1px solid #f1f5f9",
            textAlign: "center",
          }}
        >
          <p style={{ margin: 0, fontSize: 11, color: "#64748b", fontWeight: 600 }}>
            기준일 {bizDate ?? "—"} · 대상 점포 {storeCount}곳
          </p>
        </div>
      </div>
    </div>
  );
}
