import { useMemo, useState } from "react";
import type { SalesEventItem, ScreenKey } from "@/mobile/types";
import icoEvent from "@/mobile/assets/ico-event.svg";
import { ErrorCard } from "./OutOfScopeNotice";

const DAYS = ["일", "월", "화", "수", "목", "금", "토"];

function pad(n: number) {
  return String(n).padStart(2, "0");
}

function parseIsoDate(iso: string): Date {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

function toIsoDate(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function startOfWeek(d: Date): Date {
  const copy = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  copy.setDate(copy.getDate() - copy.getDay());
  return copy;
}

function formatRange(start: Date, end: Date): string {
  const sameYear = start.getFullYear() === end.getFullYear();
  const sameMonth = sameYear && start.getMonth() === end.getMonth();
  const startStr = `${start.getFullYear()}.${pad(start.getMonth() + 1)}.${pad(start.getDate())}`;
  const endStr = sameMonth
    ? pad(end.getDate())
    : `${pad(end.getMonth() + 1)}.${pad(end.getDate())}`;
  return `${startStr} ~ ${endStr}`;
}

function MiniCalendar({
  events,
  anchorIso,
}: {
  events: SalesEventItem[];
  anchorIso: string;
}) {
  const anchorDate = useMemo(() => parseIsoDate(anchorIso), [anchorIso]);
  const [offsetWeeks, setOffsetWeeks] = useState(0);

  const viewStart = useMemo(() => {
    const base = startOfWeek(anchorDate);
    base.setDate(base.getDate() - 7 + offsetWeeks * 14);
    return base;
  }, [anchorDate, offsetWeeks]);

  const days = useMemo(
    () =>
      Array.from({ length: 14 }, (_, i) => {
        const d = new Date(viewStart);
        d.setDate(viewStart.getDate() + i);
        return d;
      }),
    [viewStart],
  );

  const rangeLabel = formatRange(days[0], days[13]);

  function isEventDay(d: Date): boolean {
    const iso = toIsoDate(d);
    return events.some((e) => iso >= e.start_date && iso <= e.end_date);
  }

  function renderDay(day: Date, colIdx: number) {
    const hasEvent = isEventDay(day);
    const isRefDay = toIsoDate(day) === anchorIso;
    const isSun = colIdx === 0;
    const isSat = colIdx === 6;

    let textColor = "text-[#333]";
    if (isSun) textColor = "text-[#ff522c]";
    else if (isSat) textColor = "text-[#3cabdd]";

    return (
      <div key={colIdx} className="flex items-center justify-center h-[24px]">
        <span
          className={`text-[10.9px] w-[22px] h-[22px] flex items-center justify-center rounded-full
            ${hasEvent ? "bg-[#3cabdd] text-white font-bold" : ""}
            ${isRefDay && !hasEvent ? "border border-[#3cabdd] font-bold" : ""}
            ${!hasEvent ? textColor : ""}
          `}
        >
          {day.getDate()}
        </span>
      </div>
    );
  }

  return (
    <div className="bg-[#f6f7f9] rounded-[20px] px-[16px] py-[10px]">
      <div className="flex items-center justify-between mb-[8px]">
        <button
          type="button"
          onClick={() => setOffsetWeeks((v) => v - 1)}
          aria-label="이전 2주"
          className="p-[4px] cursor-pointer"
        >
          <svg width="8" height="12" viewBox="0 0 8 12" fill="none">
            <path
              d="M6 1L2 6L6 11"
              stroke="#555"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
        <span className="text-[#333] text-[12px] font-bold">{rangeLabel}</span>
        <button
          type="button"
          onClick={() => setOffsetWeeks((v) => v + 1)}
          aria-label="다음 2주"
          className="p-[4px] cursor-pointer"
        >
          <svg width="8" height="12" viewBox="0 0 8 12" fill="none">
            <path
              d="M2 1L6 6L2 11"
              stroke="#555"
              strokeWidth="1.5"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
      </div>

      <div className="grid grid-cols-7 mb-[4px]">
        {DAYS.map((d, i) => (
          <div
            key={d}
            className={`text-center text-[11px] font-bold ${
              i === 0 ? "text-[#ff522c]" : i === 6 ? "text-[#3cabdd]" : "text-black"
            }`}
          >
            {d}
          </div>
        ))}
      </div>

      <div className="grid grid-cols-7 mb-[2px]">
        {days.slice(0, 7).map((day, di) => renderDay(day, di))}
      </div>
      <div className="grid grid-cols-7">
        {days.slice(7, 14).map((day, di) => renderDay(day, di))}
      </div>
    </div>
  );
}

interface EventScheduleCardProps {
  events: SalesEventItem[];
  bizDate: string | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  onNavigate?: (tab: ScreenKey) => void;
}

export default function EventScheduleCard({
  events,
  bizDate,
  loading,
  error,
  onRetry,
  onNavigate,
}: EventScheduleCardProps) {
  if (loading && events.length === 0) {
    return <div className="bg-white rounded-[20px] h-[200px] animate-pulse" />;
  }

  if (error && events.length === 0) {
    return <ErrorCard message={`행사 일정을 불러오지 못했습니다: ${error}`} onRetry={onRetry} />;
  }

  const anchorIso =
    bizDate ?? events[events.length - 1]?.start_date ?? "2026-01-01";
  const sorted = [...events].sort((a, b) => b.start_date.localeCompare(a.start_date));

  return (
    <div className="bg-white border border-[#ebebeb] rounded-[20px] pb-[16px]">
      {/* 헤더 */}
      <div className="flex items-center justify-between px-[20px] pt-[15px] pb-[8px]">
        <div className="flex items-center gap-[7px]">
          <img src={icoEvent} alt="" />
          <span className="text-[#555] text-[14px] font-bold">행사 일정</span>
        </div>
        <span className="text-[12px]">
          <span className="text-[#333]">등록 일정 </span>
          <span className="text-[#ff522c] font-bold">{events.length}</span>
          <span className="text-[#333]">건</span>
        </span>
      </div>

      {/* 미니 캘린더 */}
      {bizDate && (
        <div className="px-[20px] mb-[10px]">
          <MiniCalendar events={events} anchorIso={anchorIso} />
        </div>
      )}

      {/* 행사 목록 */}
      <div className="px-[20px] flex flex-col gap-[8px] mb-[12px] max-h-[190px] overflow-y-auto">
        {sorted.length === 0 ? (
          <div className="bg-[#f6f7f9] rounded-[16px] py-[16px] text-center text-[12px] text-[#787878]">
            등록된 프로모션·명절 일정이 없습니다.
          </div>
        ) : (
          sorted.map((event, idx) => {
            const parts = event.start_date.split("-");
            const monthLabel = `${Number(parts[1] || 1)}월`;
            const dayLabel = parts[2] || "01";
            const kindLabel = event.kind === "promotion" ? "프로모션" : "명절";
            return (
              <div
                key={event.id}
                className={`flex items-center gap-[8px] p-[8px] rounded-[16px] ${
                  idx === 0 ? "bg-[#f0f1f3]" : "bg-[#fbfbfb] border border-[#ebedef]"
                }`}
              >
                <div className="w-[40px] h-[40px] bg-white border border-[#ebebeb] rounded-[12px] flex flex-col items-center justify-center flex-shrink-0">
                  <span className="text-[#2d9bcb] text-[10px] font-bold leading-[14px]">
                    {monthLabel}
                  </span>
                  <span className="text-black text-[14px] font-bold leading-[16px]">
                    {dayLabel}
                  </span>
                </div>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-[6px]">
                    <span className="text-[9px] font-bold px-[6px] py-[1px] rounded-full bg-[#eaf6ff] text-[#1f97d3] shrink-0">
                      {kindLabel}
                    </span>
                    <p className="text-black text-[12px] font-bold leading-[16px] truncate">
                      {event.name}
                    </p>
                  </div>
                  <p className="text-[#6f6f6f] text-[10px] leading-[14px] mt-[2px] truncate">
                    {event.start_date} ~ {event.end_date}
                  </p>
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* 매출 분석 버튼 */}
      <div className="px-[20px]">
        <button
          type="button"
          onClick={() => onNavigate?.("analysis")}
          className="w-full flex items-center justify-between px-[20px] py-[8px] rounded-[20px] text-white cursor-pointer"
          style={{
            background: "linear-gradient(89deg, #008EE0 1.2%, #38A6D3 105.18%)",
          }}
        >
          <span className="text-[12px] font-bold">매출 분석 보기</span>
          <svg width="6" height="11" viewBox="0 0 6 11" fill="none">
            <path
              d="M1 1L5 5.5L1 10"
              stroke="white"
              strokeWidth="1.5"
              strokeLinecap="round"
            />
          </svg>
        </button>
      </div>
    </div>
  );
}
