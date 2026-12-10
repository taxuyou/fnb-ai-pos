import { useState, useEffect } from "react";

export interface NoticeBannerItem {
  id: string;
  text: string;
  onClick?: () => void;
}

interface NoticeBarProps {
  items: NoticeBannerItem[];
}

export default function NoticeBar({ items }: NoticeBarProps) {
  const [current, setCurrent] = useState(0);

  useEffect(() => {
    setCurrent(0);
  }, [items.length]);

  useEffect(() => {
    if (items.length <= 1) return;
    const timer = setInterval(() => {
      setCurrent((prev) => (prev + 1) % items.length);
    }, 3500);
    return () => clearInterval(timer);
  }, [items.length]);

  if (items.length === 0) return null;
  const active = items[current % items.length];

  return (
    <button
      type="button"
      onClick={active?.onClick}
      className="w-full bg-white border-b border-[#dfdfdf] flex items-center justify-between px-[20px] py-[7px] text-left shrink-0"
    >
      <div className="flex items-center gap-[7px] flex-1 min-w-0">
        <svg width="13" height="14" viewBox="0 0 13 14" fill="none" className="shrink-0">
          <path
            d="M6.5 0L8.5 4.5L13 5.2L9.75 8.3L10.5 13L6.5 10.8L2.5 13L3.25 8.3L0 5.2L4.5 4.5L6.5 0Z"
            fill="#ff8c00"
          />
        </svg>
        <span className="text-[#5b5b5b] text-[12px] leading-[20px] truncate">
          {active?.text}
        </span>
      </div>
      <svg width="6" height="10" viewBox="0 0 6 10" fill="none" className="shrink-0 ml-[8px]">
        <path
          d="M1 1L5 5L1 9"
          stroke="#999"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </button>
  );
}
