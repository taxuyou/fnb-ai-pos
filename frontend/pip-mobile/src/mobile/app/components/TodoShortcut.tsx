import todo from "../../assets/ico-todo.svg";
import type { ScreenKey } from "@/mobile/types";

interface TodoShortcutProps {
  count?: number;
  onNavigate?: (tab: ScreenKey) => void;
}

export default function TodoShortcut({ count = 0, onNavigate }: TodoShortcutProps) {
  return (
    <button
      type="button"
      data-nav="todos"
      onClick={() => onNavigate?.("todos")}
      className="w-full flex items-center justify-between px-[20px] py-[8px] rounded-[20px] text-white cursor-pointer"
      style={{ background: "linear-gradient(92deg, #3FAF60 -50.65%, #3AAEDD 121.87%), #FFF" }}
    >
      <div className="flex items-center gap-[8px]">
        <img src={todo} alt="" />
        <span className="text-[14px] font-bold leading-[21px]">할 일 바로가기</span>
        {count > 0 && (
          <span className="bg-white/25 text-white text-[11px] font-bold px-[8px] py-[1px] rounded-full">
            {count}건
          </span>
        )}
      </div>
      <svg width="6" height="11" viewBox="0 0 6 11" fill="none">
        <path
          d="M1 1L5 5.5L1 10"
          stroke="white"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </button>
  );
}
