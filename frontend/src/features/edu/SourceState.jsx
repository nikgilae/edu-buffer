import { Database, RefreshCw, AlertTriangle } from "lucide-react";
import { useState } from "react";
import { api, useQuery } from "../../shared/api";
import { DEMO_DATE, expiresLabel, formatDate } from "../../shared/dates";
import { QueryState, Status } from "../../shared/ui";
import { useAuth } from "../auth/Auth";

export function sourceLabel(context) {
  if (context?.startsWith("fixture:")) return "Образец API Edu";
  if (context?.startsWith("edu:")) return "Edu";
  return "Локальные данные";
}

export function ReadState({ state, context, period = false, compact = false }) {
  const status = state?.status;
  const label = status === "ok" ? "Обновлено" : status === "review" ? "Требуется сверка"
    : status === "error" ? "Ошибка обновления" : "Ещё не загружено";
  return <div className={"read-state" + (compact ? " compact" : "")}>
    <span className="read-source"><Database size={15} />{sourceLabel(context || state?.source_context)}{period && state?.period ? " · " + formatDate(state.period, { month: "long", year: "numeric" }) : ""}</span>
    {status && <Status variant={status === "ok" ? "success" : status === "review" || status === "error" ? "warning" : "neutral"}>{label}</Status>}
    {state?.last_success_at && <span className="read-timestamp">Последнее успешное чтение · {expiresLabel(state.last_success_at)} МСК</span>}
    {state?.error_message && <span className="read-error"><AlertTriangle size={15} />{state.error_message}{state.last_success_at ? " Показаны сохранённые данные." : ""}</span>}
  </div>;
}

export function SourceAdmin({ onUpdated }) {
  const { user } = useAuth();
  const [month, setMonth] = useState((user.calendar_today || DEMO_DATE).slice(0, 7));
  const query = useQuery("/admin/edu/status?month=" + month + "-01");
  const [outcome, setOutcome] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function update() {
    setBusy(true); setError("");
    try {
      const result = await api("/admin/edu/refresh", { method: "POST", body: { month: month + "-01" } });
      setOutcome(result);
      query.reload();
      onUpdated?.();
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  return <section className="panel source-admin" aria-label="Источник данных Edu">
    <div className="section-heading"><div className="panel-heading"><Database size={21} /><h2>Источник данных Edu</h2></div>
      <div className="source-actions"><label>Период<input aria-label="Период обновления Edu" type="month" required value={month} onChange={e => { if (e.target.value) { setMonth(e.target.value); setOutcome(null); } }} /></label>
      <button className="button secondary" disabled={busy} onClick={update}><RefreshCw size={17} className={busy ? "spinning" : ""} />{busy ? "Обновление…" : "Обновить из источника"}</button></div></div>
    <QueryState query={query}>{data => {
      const result = outcome?.period === month + "-01" ? outcome : data;
      return <><ReadState state={result} context={result.source_context} />
        {result.source === "fixture" && <p className="small-muted">Используются вымышленные ответы API. Доступ к действующему Edu будет подключён после предоставления учётной записи.</p>}
        {result.issues?.length > 0 && <details className="source-issues"><summary>Требуется сверка · {result.issues.length}</summary>
          {result.issues.map((issue, index) => <div key={index}><AlertTriangle size={15} /><span>{issue.reason}{issue.module_external_id ? " Модуль " + issue.module_external_id + "." : ""}{issue.row_ids?.length ? " Строки " + issue.row_ids.join(", ") + "." : ""}</span></div>)}</details>}
      </>;
    }}</QueryState>
    {error && <div role="alert" className="notice error">{error}</div>}
  </section>;
}
