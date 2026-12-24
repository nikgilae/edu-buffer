import { Database, RefreshCw, AlertTriangle } from "lucide-react";
import { useEffect, useState } from "react";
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
  const status = state?.progress && state.progress.period === state.period ? "running" : state?.status;
  const label = status === "ok" ? "Обновлено" : status === "review" ? "Требуется сверка"
    : status === "error" ? "Ошибка обновления" : status === "running" ? "Обновление" : "Ещё не загружено";
  return <div className={"read-state" + (compact ? " compact" : "")}>
    <span className="read-source"><Database size={15} />{sourceLabel(context || state?.source_context)}{period && state?.period ? " · " + formatDate(state.period, { month: "long", year: "numeric" }) : ""}</span>
    {status && <Status variant={status === "ok" ? "success" : status === "review" || status === "error" ? "warning" : "neutral"}>{label}</Status>}
    {status === "not_loaded" && (context || state?.source_context)?.startsWith("edu:") && <span className="read-timestamp">Попросите ответственного обновить этот месяц.</span>}
    {state?.last_success_at && <span className="read-timestamp">Последнее успешное чтение · {expiresLabel(state.last_success_at)} МСК</span>}
    {state?.error_message && <span className="read-error"><AlertTriangle size={15} />{state.error_message}{state.last_success_at ? " Показаны сохранённые данные." : ""}</span>}
  </div>;
}

function RefreshProgress({ progress }) {
  const labels = {
    settings: "Получение настроек и каталога",
    modules: "Загрузка карточек модулей",
    calendar: "Получение расписания",
    groups: "Уточнение связей групп и занятий",
    saving: "Сохранение проверенных данных",
  };
  const label = labels[progress?.phase] || "Подключение к Edu";
  return <div className="source-progress" role="status">
    <span>{label}{progress?.total > 0 && ` · ${progress.completed} из ${progress.total}`}</span>
    {progress?.total > 0 && <progress aria-label={label} value={progress.completed} max={progress.total} />}
  </div>;
}

export function SourceAdmin({ onUpdated }) {
  const { user } = useAuth();
  const [month, setMonth] = useState((user.calendar_today || DEMO_DATE).slice(0, 7));
  const query = useQuery("/admin/edu/status?month=" + month + "-01");
  const [outcome, setOutcome] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const result = outcome?.period === month + "-01" ? outcome : query.data;
  const refreshing = busy || Boolean(result?.progress);

  useEffect(() => {
    if (!refreshing) return;
    const controller = new AbortController();
    let timer;
    async function poll() {
      try {
        const status = await api("/admin/edu/status?month=" + month + "-01", { signal: controller.signal });
        if (controller.signal.aborted) return;
        setOutcome(status);
        setError("");
        if (!status.progress && !busy) {
          onUpdated?.();
          return;
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err.message);
      }
      timer = setTimeout(poll, 1200);
    }
    timer = setTimeout(poll, 400);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [refreshing, busy, month, onUpdated]);

  async function update() {
    setBusy(true); setError("");
    try {
      const result = await api("/admin/edu/refresh", { method: "POST", body: { month: month + "-01" } });
      setOutcome(result);
      onUpdated?.();
    } catch (err) { setError(err.message); setOutcome(null); query.reload(); }
    finally { setBusy(false); }
  }
  return <section className="panel source-admin" aria-label="Источник данных Edu">
    <div className="section-heading"><div className="panel-heading"><Database size={21} /><h2>Источник данных Edu</h2></div>
      <div className="source-actions"><label>Период<input aria-label="Период обновления Edu" type="month" required value={month} disabled={refreshing} onChange={e => { if (e.target.value) { setMonth(e.target.value); setOutcome(null); } }} /></label>
      <button className="button secondary" disabled={refreshing || query.loading} onClick={update}><RefreshCw size={17} className={refreshing ? "spinning" : ""} />{refreshing ? "Обновление…" : "Обновить из источника"}</button></div></div>
    <QueryState query={query}>{() => {
      return <><ReadState state={result} context={result.source_context} />
        {refreshing && <RefreshProgress progress={result.progress} />}
        {result.source === "fixture" && <p className="small-muted">Используются вымышленные ответы API. Доступ к действующему Edu будет подключён после предоставления учётной записи.</p>}
        {result.issues?.length > 0 && <details className="source-issues"><summary>Требуется сверка · {result.issues.length}</summary>
          {result.issues.map((issue, index) => <div key={index}><AlertTriangle size={15} /><span>{issue.reason}{issue.module_external_id ? " Модуль " + issue.module_external_id + "." : ""}{issue.row_ids?.length ? " Строки " + issue.row_ids.join(", ") + "." : ""}</span></div>)}</details>}
      </>;
    }}</QueryState>
    {error && <div role="alert" className="notice error">{error}</div>}
  </section>;
}
