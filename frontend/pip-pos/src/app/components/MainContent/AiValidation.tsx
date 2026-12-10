import { useConsole } from "../../ConsoleContext";
import { useResource } from "../../../lib/useResource";
import { api } from "../../../lib/api";
import { modes } from "../../../types";
import { Card, Empty, Result } from "../Common";
export default function AiValidation() {
  const { logs } = useConsole();
  const meta = useResource("pipeline", api.meta);
  return (
    <div className="stack">
      <Card title="이 브라우저 세션의 채팅 실행 기록">
        {logs.length ? (
          [...logs].reverse().map((turn, i) => (
            <div className="list-row" key={logs.length - i}>
              <strong>{turn.question}</strong>
              <small>
                {turn.store} · {modes[turn.mode]} · 도구{" "}
                {turn.pass + turn.block}회 · PASS {turn.pass} / BLOCK{" "}
                {turn.block}
                {turn.guard && " · 가드 " + turn.guard}
              </small>
            </div>
          ))
        ) : (
          <Empty>채팅을 보내면 턴별 실행 기록이 표시됩니다.</Empty>
        )}
      </Card>
      <Result state={meta}>
        {(p) => (
          <>
            <Card title="판단 단계">
              <div className="stage-list">
                {p.stages
                  .flatMap((s) =>
                    s === p.tool_stage_after ? [s, "TOOL"] : [s],
                  )
                  .map((s) => (
                    <span className="pill" key={s}>
                      {s}
                    </span>
                  ))}
              </div>
              <div className="list-row">
                <strong>플래너 · {p.tool_agent.planner}</strong>
                <small>
                  최대 계획 {p.tool_agent.max_steps}회 · 도구 호출{" "}
                  {p.tool_agent.max_tool_calls}회 · 규칙 버전 {p.rules_version}
                </small>
              </div>
              <details>
                <summary>분류 가드와 허용 인자</summary>
                <p>허용 의도 · {p.llm_guard.allowed_intents.join(", ")}</p>
                <p>허용 인자 · {p.llm_guard.param_keys.join(", ")}</p>
              </details>
            </Card>
            <Card title={"등록 도구 " + p.tools.length + "개"}>
              <p className="info">쓰기 도구는 등록돼 있지 않습니다.</p>
              {p.tools.map((t) => (
                <div className="list-row" key={t.name}>
                  <strong>
                    <code>{t.name}</code>
                  </strong>
                  <span>{t.description}</span>
                  <small>
                    {t.kind === "propose" ? "제안" : "조회"} ·{" "}
                    {t.roles
                      .map((r) =>
                        r === "store_owner"
                          ? "점주"
                          : r === "hq_admin"
                            ? "본사"
                            : r,
                      )
                      .join(", ")}{" "}
                    · {t.read_only ? "읽기 전용" : "쓰기 가능"}
                  </small>
                </div>
              ))}
            </Card>
          </>
        )}
      </Result>
    </div>
  );
}
