import { useEffect, useRef, useState } from "react";
import { useConsole } from "../ConsoleContext";
import { api } from "../../lib/api";
import { modes, type Reply } from "../../types";
import ChatAction from "./ChatAction";
import { Problem } from "./Common";
import chatStar from "../../assets/chat-star.svg";
import submit from "../../assets/submit-icon.svg";

function Timeline({ reply }: { reply: Reply }) {
  const calls = reply.trace.tool_calls ?? [];
  if (!calls.length) return null;
  const agent = reply.trace.tool_agent;
  return (
    <details data-tool-timeline className="tool-timeline">
      <summary>
        도구 {calls.length}회 · {modes[reply.execution_mode]}
      </summary>
      {agent && (
        <div className="planner">
          <b>
            {agent.planner === "mock"
              ? "고정 패턴 플래너(모델 호출 없음)"
              : "모델 function calling"}
          </b>
          <p>
            계획 {agent.steps}/{agent.max_steps} · 도구 {calls.length}/
            {agent.max_tool_calls}
          </p>
          <code>{agent.stop_reason}</code>
        </div>
      )}
      {calls.map((c) => (
        <div
          key={c.order}
          data-tool-call
          data-status={c.status}
          className="tool-call"
        >
          <strong>
            #{c.order} <code>{c.tool}</code>
          </strong>
          <span className={"pill " + (c.status === "BLOCK" ? "amber" : "")}>
            {c.status}
          </span>
          <code className="tool-args" title={JSON.stringify(c.arguments)}>
            {JSON.stringify(c.arguments)}
          </code>
          <span>
            {c.status === "BLOCK"
              ? [c.reason, c.detail].filter(Boolean).join(" · ")
              : c.summary}
          </span>
          <small>{c.duration_ms}ms</small>
        </div>
      ))}
    </details>
  );
}

type Message =
  | { role: "user"; text: string }
  | { role: "assistant"; reply: Reply };
const questions = [
  "오늘 매출 어때",
  "주말 대비 추천해줘",
  "지금 곧 품절될 것 중에 어제 많이 팔린 거 추가 발주안 만들어줘",
];
export default function AiPanel({
  visible,
  close,
  onBriefing,
}: {
  visible: boolean;
  close: () => void;
  onBriefing: () => void;
}) {
  const { store, page, draft, record } = useConsole();
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<Error>();
  const [last, setLast] = useState("");
  const session = useRef<string>();
  const locked = useRef(false);
  const mounted = useRef(true);
  const scroll = useRef<HTMLDivElement>(null);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      document.body.dataset.chatPending = "false";
    };
  }, []);
  useEffect(() => {
    document.body.dataset.chatPending = String(pending);
  }, [pending]);
  useEffect(() => {
    if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [messages, pending, visible]);
  async function send(text: string, retry = false) {
    const message = text.trim();
    if (!message || locked.current) return;
    locked.current = true;
    setPending(true);
    setError(undefined);
    setLast(message);
    setInput("");
    if (!retry) setMessages((m) => [...m, { role: "user", text: message }]);
    try {
      const reply = await api.chat(
        store.id,
        message,
        session.current,
        page,
        draft?.status === "CONFIRMED" ? undefined : draft?.draft_order_id,
      );
      if (!mounted.current) return;
      session.current = reply.session_id;
      setMessages((m) => [...m, { role: "assistant", reply }]);
      const calls = reply.trace.tool_calls ?? [];
      record({
        store: store.name,
        question: message,
        mode: reply.execution_mode,
        pass: calls.filter((c) => c.status === "PASS").length,
        block: calls.filter((c) => c.status === "BLOCK").length,
        guard: reply.trace.llm?.guard?.verdict,
      });
    } catch (e) {
      if (mounted.current)
        setError(
          e instanceof Error ? e : new Error("채팅을 보내지 못했습니다."),
        );
    } finally {
      locked.current = false;
      if (mounted.current) setPending(false);
    }
  }
  function reset() {
    session.current = undefined;
    setMessages([]);
    setError(undefined);
    setInput("");
  }
  return (
    <aside className="pos-chat" hidden={!visible} aria-label="PIP AI 채팅">
      <div className="chat-head">
        <b>PIP AI</b>
        <div>
          <button disabled={pending} onClick={reset}>
            새 채팅
          </button>
          <button aria-label="채팅 닫기" onClick={close}>
            ×
          </button>
        </div>
      </div>
      <div className="chat-scroll chat-scrolled" ref={scroll}>
        <button className="brief-btn" onClick={onBriefing}>
          오늘의 AI 브리핑 ›
        </button>
        {!messages.length && (
          <div className="chat-intro">
            <h2>
              점포 운영을
              <br />
              무엇이든 물어보세요.
            </h2>
            <p>{store.name} · PIP AI</p>
            <div className="quick">
              {questions.map((q) => (
                <button key={q} onClick={() => send(q)}>
                  {q}
                </button>
              ))}
            </div>
            <img src={chatStar} alt="" />
          </div>
        )}
        {messages.map((m, i) =>
          m.role === "user" ? (
            <div className="user-message" key={i} data-chat-message="user">
              {m.text}
            </div>
          ) : (
            <article
              key={i}
              className="assistant-message"
              data-chat-message="assistant"
            >
              <span
                className="mode"
                data-execution-mode={m.reply.execution_mode}
              >
                {modes[m.reply.execution_mode]}
              </span>
              <p className="answer">{m.reply.answer}</p>
              <Timeline reply={m.reply} />
              {m.reply.actions?.map((a, j) => (
                <ChatAction key={j} action={a} />
              ))}
            </article>
          ),
        )}
        {pending && <p role="status">답변을 기다리고 있습니다.</p>}
        {error && <Problem error={error} retry={() => send(last, true)} />}
      </div>
      <form
        className="chat-form"
        onSubmit={(e) => {
          e.preventDefault();
          void send(input);
        }}
      >
        <input
          aria-label="PIP AI에게 질문"
          data-chat-input
          maxLength={500}
          placeholder="질문을 입력해 주세요"
          value={input}
          disabled={pending}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.nativeEvent.isComposing && e.key === "Enter")
              e.preventDefault();
          }}
        />
        <button
          data-chat-send
          disabled={!input.trim() || pending}
          aria-label="전송"
        >
          <img src={submit} alt="" />
        </button>
      </form>
    </aside>
  );
}
