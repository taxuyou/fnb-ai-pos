export function OutOfScopeNotice({ reason }: { reason: string }) {
  return (
    <div
      data-out-of-scope=""
      className="bg-[#f6f7f9] border border-dashed border-[#cfd5dc] rounded-[16px] px-[16px] py-[14px]"
    >
      <p className="text-[#444] text-[12px] font-bold leading-[18px]">
        공개 데모 스키마 범위 밖(미연결)
      </p>
      <p className="text-[#777] text-[11px] leading-[16px] mt-[4px]">{reason}</p>
    </div>
  );
}

export function ErrorCard({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="bg-white border border-[#ffd4cc] rounded-[20px] px-[18px] py-[16px] flex flex-col gap-[10px]">
      <p className="text-[#c6381b] text-[12px] font-medium leading-[18px] break-words">
        {message}
      </p>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="self-start px-[14px] py-[6px] rounded-[16px] bg-[#38a9d7] text-white text-[12px] font-bold"
        >
          다시 시도
        </button>
      )}
    </div>
  );
}

export function ForbiddenNotice({
  code,
  message,
}: {
  code: string;
  message: string;
}) {
  return (
    <div
      data-forbidden-notice=""
      role="alert"
      className="bg-[#fff2ec] border border-[#ffd4cc] rounded-[14px] px-[14px] py-[10px] text-[#b42c12] text-[11px] leading-[16px]"
    >
      <p className="font-bold">접근 권한 없음 (HTTP 403 · {code})</p>
      <p className="mt-[2px] break-words">{message}</p>
    </div>
  );
}
