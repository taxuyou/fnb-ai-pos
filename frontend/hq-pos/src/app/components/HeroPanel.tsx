import { useNavigate } from "react-router";

export interface HeroKpiCard {
  label: string;
  value: string;
  valueFontSize: number;
  changeDir: "up" | "down" | "neutral";
  change: string;
  meta: string;
}

export interface HeroSummaryTile {
  name: string;
  role: string;
  color: string;
  metricText: string;
  action: string;
  bars: number[];
  to: string;
}

interface HeroPanelProps {
  statusLabel: string;
  statusTone?: "normal" | "warning" | "danger";
  briefingText: string;
  subNote?: string;
  kpiCards: HeroKpiCard[];
  tiles: HeroSummaryTile[];
}

const TONE_STYLE = {
  normal: { bg: "#f0fdf4", border: "#22c55e", color: "#15803d", dot: "#22c55e" },
  warning: { bg: "#fffbeb", border: "#f59e0b", color: "#b45309", dot: "#f59e0b" },
  danger: { bg: "#fef2f2", border: "#ef4444", color: "#b91c1c", dot: "#ef4444" },
};

export function HeroPanel({
  statusLabel,
  statusTone = "normal",
  briefingText,
  subNote,
  kpiCards,
  tiles,
}: HeroPanelProps) {
  const navigate = useNavigate();
  const tone = TONE_STYLE[statusTone];

  return (
    <div
      style={{
        padding: 16,
        background: "linear-gradient(135deg, #fff7f1 0%, #fff 40%, #fff4fb 100%)",
        borderRadius: 16,
        border: "1px solid #e7ebf3",
        boxShadow: "0 10px 30px rgba(15,23,42,0.06)",
      }}
    >
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          gap: 8,
          marginBottom: 12,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <span
            style={{
              background: tone.bg,
              border: `1.5px solid ${tone.border}`,
              height: 24,
              padding: "0 10px",
              borderRadius: 999,
              display: "inline-flex",
              alignItems: "center",
              gap: 6,
              fontSize: 11,
              fontWeight: 800,
              color: tone.color,
            }}
          >
            <span
              style={{
                width: 6,
                height: 6,
                borderRadius: "50%",
                background: tone.dot,
                display: "inline-block",
              }}
            />
            {statusLabel}
          </span>
        </div>

        <h2
          style={{
            margin: "4px 0 0",
            fontSize: 16,
            letterSpacing: "-0.03em",
            lineHeight: 1.35,
            color: "#111827",
            fontWeight: 800,
          }}
        >
          {briefingText}
        </h2>
        {subNote && (
          <p
            style={{
              margin: 0,
              fontSize: 12,
              fontWeight: 600,
              color: "#374151",
              lineHeight: 1.5,
              background: "rgba(255,110,0,0.06)",
              border: "1px solid rgba(255,110,0,0.15)",
              borderRadius: 8,
              padding: "6px 10px",
            }}
          >
            {subNote}
          </p>
        )}
      </div>

      {/* 3-column domain summary bar */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(3, 1fr)",
          gap: 8,
          marginBottom: 12,
        }}
      >
        {tiles.map((tile) => (
          <div
            key={tile.name}
            style={{
              padding: "10px 12px",
              borderRadius: 12,
              background: "rgba(255,255,255,.92)",
              border: "1px solid rgba(0,0,0,.06)",
              display: "flex",
              flexDirection: "column",
              gap: 8,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <div
                style={{
                  width: 28,
                  height: 28,
                  borderRadius: 9,
                  background: tile.color,
                  color: "#fff",
                  display: "grid",
                  placeItems: "center",
                  fontWeight: 800,
                  fontSize: 10,
                  flexShrink: 0,
                }}
              >
                {tile.name}
              </div>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                  <span style={{ fontSize: 11, fontWeight: 800, color: "#111827" }}>{tile.role}</span>
                  <span style={{ fontSize: 11, fontWeight: 800, color: tile.color }}>{tile.metricText}</span>
                </div>
              </div>
            </div>

            <div style={{ display: "flex", alignItems: "flex-end", gap: 3, height: 18 }}>
              {tile.bars.map((val, i) => (
                <div
                  key={i}
                  style={{
                    flex: 1,
                    height: `${Math.max(10, Math.min(100, val))}%`,
                    background: i === tile.bars.length - 1 ? tile.color : `${tile.color}45`,
                    borderRadius: 2,
                  }}
                />
              ))}
            </div>

            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
              <p
                style={{
                  margin: 0,
                  fontSize: 11,
                  color: "#6b7280",
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                  flex: 1,
                }}
              >
                {tile.action}
              </p>
              <button
                type="button"
                onClick={() => navigate(tile.to)}
                style={{
                  padding: "3px 9px",
                  borderRadius: 999,
                  border: `1px solid ${tile.color}30`,
                  background: `${tile.color}0a`,
                  color: tile.color,
                  fontSize: 10,
                  fontWeight: 800,
                  cursor: "pointer",
                  flexShrink: 0,
                }}
              >
                바로가기
              </button>
            </div>
          </div>
        ))}
      </div>

      {/* KPI Grid */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
          gap: 10,
        }}
      >
        {kpiCards.map((kpi) => (
          <div
            key={kpi.label}
            style={{
              background: "rgba(255,255,255,.92)",
              border: "1px solid #eee",
              borderRadius: 14,
              padding: "12px 14px",
              display: "flex",
              flexDirection: "column",
            }}
          >
            <div style={{ fontSize: 11, color: "#6b7280", fontWeight: 700, marginBottom: 6 }}>
              {kpi.label}
            </div>
            <div
              style={{
                flex: 1,
                display: "flex",
                alignItems: "center",
                fontSize: kpi.valueFontSize,
                fontWeight: 800,
                letterSpacing: "-0.03em",
                color: "#111827",
                minHeight: 32,
              }}
            >
              {kpi.value}
            </div>
            <div
              style={{
                marginTop: 6,
                display: "flex",
                alignItems: "center",
                gap: 6,
                fontSize: 11,
              }}
            >
              <strong
                style={{
                  color:
                    kpi.changeDir === "up"
                      ? "#16a34a"
                      : kpi.changeDir === "down"
                        ? "#dc2626"
                        : "#64748b",
                }}
              >
                {kpi.change}
              </strong>
              <span style={{ color: "#6b7280" }}>{kpi.meta}</span>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
