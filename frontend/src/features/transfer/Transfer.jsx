import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowRight, CheckCircle2, RefreshCw } from "lucide-react";
import { api, useQuery } from "../../shared/api";
import { BackLink, Empty, PageHeading, QueryState, Status } from "../../shared/ui";
import { expiresLabel } from "../../shared/dates";

const root = "/transfer/accounts";
const statuses = {
  pending:["Готово к передаче","neutral"], manual_required:["Требуется ручной перенос","warning"],
  failed:["Ошибка · можно повторить","warning"], unknown:["Исход неизвестен","warning"],
  review:["Ручная сверка","warning"], conflict:["Конфликт","warning"],
  confirmed:["Подтверждено Edu","success"], simulated:["Подтверждено имитатором","success"], manual:["Ручное подтверждение","success"],
  obsolete:["Заменено новой версией","neutral"],
};
const modes = [
  ["success","Успех"],["error","Прикладная ошибка"],["timeout","Тайм-аут после записи"],
  ["timeout_unapplied","Тайм-аут без записи"],["timeout_unknown","Результат недоступен"],
  ["partial","Частичное принятие"],["conflict","Конфликт версий"],
];
const done = row => ["confirmed","simulated","manual"].includes(row.status);
const sendable = row => ["pending","failed"].includes(row.status);
const needsDecision = row => ["manual_required","conflict","review","failed"].includes(row.status);
const rowStatus = row => <Status variant={statuses[row.status][1]}>{statuses[row.status][0]}</Status>;

function Feedback({error,message}) {
  return <>{error && <div role="alert" id="transfer-error" tabIndex={-1} className="notice error">{error}</div>}{message && <div role="status" className="notice success-notice"><CheckCircle2 size={17}/>{message}</div>}</>;
}

function valueText(value) {
  if (value==null) return "Нет записи или сведений";
  if (typeof value !== "object") return String(value);
  if ("topic" in value) return [value.topic,value.description].filter(Boolean).join(" · ");
  if ("status" in value) return ({present:"Присутствовал",absent:"Отсутствовал",unmarked:"Не отмечено",online:"Онлайн",excused:"Уважительная причина"})[value.status] || value.status;
  if ("scores" in value) return value.scores.map(v=>v??"—").join(" + ")+" = "+(value.total??"—");
  if ("start" in value && "end" in value && "room" in value) return expiresLabel(value.start)+" – "+expiresLabel(value.end)+" · Ауд. "+value.room;
  if ("title" in value) return [value.title,value.filename,value.maximum!=null?"Максимум "+value.maximum:null,value.due?"Срок "+expiresLabel(value.due):null].filter(Boolean).join(" · ");
  if ("goals" in value) return ["Цели: "+value.goals,"Результаты: "+value.outcomes,"Работа: "+value.process,"Оценивание: "+value.assessment].join("\n");
  if ("external_change" in value) return value.external_change+" · "+valueText(value.value);
  return JSON.stringify(value);
}

function Comparison({source,expected,observed,showObserved=false}) {
  return <div className={"transfer-compare"+(showObserved?" three":"")}>
    <div><small>Источник при сверке</small><p>{valueText(source)}</p></div>
    <div><small>Локальная версия</small><p>{valueText(expected)}</p></div>
    {showObserved&&<div><small>Фактическое значение</small><p>{valueText(observed)}</p></div>}
  </div>;
}

function TargetKeys({target}) {
  return <details><summary>Технические ключи назначения</summary><div className="transfer-keys">{Object.entries(target).filter(([k])=>k!=="context").map(([k,v])=><span key={k}>{k}: <strong>{Array.isArray(v)?v.join(", "):v??"требуется сверка"}</strong></span>)}</div></details>;
}

export function TransferIndex() {
  const query=useQuery(root);
  return <div className="page"><PageHeading eyebrow="Школа Икс / Ответственный" title="Сверка и перенос" description="Проверка и передача результатов работы приглашённых преподавателей в Edu."/>
    <QueryState query={query}>{accounts=>accounts.length?<div className="material-stack">{accounts.map(a=><Link className="panel material-card received-row" to={"/transfer/"+a.id} key={a.id} data-transfer-account={a.login}><div><strong>{a.display_name}</strong><p>{a.login} · {a.modules.join(", ")}</p></div><Status variant={a.closed_at?"success":"neutral"}>{a.closed_at?"Переход завершён":a.started_at?"Сверка начата":"Ожидает сверки"}</Status><ArrowRight size={18}/></Link>)}</div>:<Empty title="Нет временных преподавателей"/>}</QueryState>
  </div>;
}

function AssignmentContext({data}) {
  return <section className="panel material-form">
    <div className="section-heading"><h2>Назначение для передачи</h2><Status variant={data.scope_ready?"success":"warning"}>{data.scope_ready?"Назначение доступно":"Требуется сверка"}</Status></div>
    {data.options.modules.map(m=><div key={m.id} className="history-entry">
      <strong>{m.name}</strong>
      <p>{m.groups.map(g=>g.name).join(", ")} · Занятий: {m.lesson_count}</p>
    </div>)}
    <p className="small-muted">Преподаватель работает под временной учёткой Буфера. Ответственный проверяет переданные результаты по назначению и использует общую учётку Edu для переноса.</p>
  </section>;
}

function ModeSelector({value,onChange,label,disabled}) {
  return <label>{label}<select aria-label={label} value={value} onChange={e=>onChange(e.target.value)} disabled={disabled}>{modes.map(([k,text])=><option key={k} value={k}>{text}</option>)}</select></label>;
}

function Resolution({row,job,run,busy,allowRetry}) {
  const [decision,setDecision]=useState(["conflict","review"].includes(row.status)&&allowRetry?"retry_local":"manual_transfer");
  const [reason,setReason]=useState(""), [reference,setReference]=useState("");
  const [downloadedSha,setDownloadedSha]=useState("");
  const documentProof=job.kind==="document"&&decision!=="retry_local";
  const endpoint="/jobs/"+job.id+"/rows/"+row.id+"/resolve";
  return <form className="transfer-resolution material-stack" onSubmit={e=>{
    e.preventDefault();
    run(endpoint,"POST",{decision,reason,reference,...(documentProof?{downloaded_sha256:downloadedSha.trim()}: {})});
  }}>
    <label>Решение<select aria-label={"Решение "+row.row_key} value={decision} onChange={e=>setDecision(e.target.value)}>
      {["conflict","review"].includes(row.status)&&allowRetry&&<option value="retry_local">Выбрать локальное значение, затем повторить</option>}
      <option value="manual_transfer">Подтвердить ручной перенос / сверку</option>
      {row.status==="conflict"&&<option value="accept_source">Принять внешнее значение</option>}
    </select></label>
    <label>Основание решения<textarea required rows={2} maxLength={2000} value={reason} onChange={e=>setReason(e.target.value)}/></label>
    {decision!=="retry_local"&&<label>{documentProof?"Идентификатор документа в Edu":"Доказательство проверки в Edu"}<input required maxLength={500} value={reference} onChange={e=>setReference(e.target.value)} placeholder={documentProof?"ID размещённого документа":"Результат контрольной проверки"}/></label>}
    {job.kind==="syllabus"&&<p className="small-muted">Сверьте карточку силлабуса в Edu, темплан, КМ и материалы. Полная структурированная редакция сохраняется в Буфере.</p>}
    {job.kind==="move"&&<p className="small-muted">После публикации уполномоченным сотрудником Edu подтвердите результат. Буфер проверит новое время и аудиторию по расписанию.</p>}
    {documentProof&&<><label>SHA-256 скачанной копии<input required maxLength={64} value={downloadedSha} onChange={e=>setDownloadedSha(e.target.value)} placeholder="64 шестнадцатеричных символа"/></label>
      <p className="small-muted">Скачайте размещённый документ и укажите контрольную сумму копии. В штатном режиме Буфер также проверит файл непосредственно в Edu.</p></>}
    <button className="button primary" disabled={busy||!reason.trim()||decision!=="retry_local"&&!reference.trim()||documentProof&&!/^[a-f\d]{64}$/i.test(downloadedSha.trim())}>Зафиксировать решение</button>
  </form>;
}

function JobRow({row,label,job,run,busy,canSend,canResolve,previous}) {
  const [mode,setMode]=useState("success");
  const [expanded,setExpanded]=useState(false);
  return <article className="transfer-row" data-transfer-row={row.row_key}>
    <div className="section-heading"><strong>{label}</strong>{rowStatus(row)}</div>
    <TargetKeys target={row.target}/>
    <Comparison source={row.baseline} expected={row.expected} observed={row.observed} showObserved={row.attempts>0||done(row)||row.status==="review"}/>
    <p className="small-muted">{row.message} · Попыток: {row.attempts} · {expiresLabel(row.updated_at)} МСК</p>
    {!previous&&job.method==="simulator"&&sendable(row)&&<div className="transfer-actions">
      <ModeSelector label={"Режим имитатора "+row.row_key} value={mode} onChange={setMode} disabled={busy||!canSend}/>
      <button className="button primary" disabled={busy||!canSend} onClick={()=>run("/jobs/"+job.id+"/send","POST",{mode,row_ids:[row.id]})}>{row.status==="failed"?"Повторить строку":"Передать строку"}</button>
    </div>}
    {!previous&&job.method==="edu"&&sendable(row)&&<button className="button primary" disabled={busy||!canSend} onClick={()=>run("/jobs/"+job.id+"/send","POST",{mode:"success",row_ids:[row.id]})}>Передать строку в Edu</button>}
    {row.status==="unknown"&&<button className="button secondary" disabled={busy} onClick={()=>run("/jobs/"+job.id+"/verify","POST")}><RefreshCw size={17}/>Проверить результат</button>}
    {(needsDecision(row)||job.method==="edu"&&row.status==="pending")&&canResolve&&(!previous||["review","conflict"].includes(row.status))&&<><button className="button secondary" onClick={()=>setExpanded(!expanded)} aria-expanded={expanded}>Решение по строке</button>{expanded&&<Resolution row={row} job={job} run={run} busy={busy} allowRetry={!previous&&canSend&&(job.method==="edu"||job.method==="simulator"&&row.status==="conflict")}/>}</>}
  </article>;
}

function Candidate({item,scopeReady,run,busy,closed,writeEnabled}) {
  const [expanded,setExpanded]=useState(false);
  const [mode,setMode]=useState("success");
  const job=item.job;
  const canSend=scopeReady&&(!job||job.method!=="edu"||writeEnabled)&&!closed&&!item.issues.length&&!item.stale&&!item.dependency_issues.length;
  const unresolved=job?.rows.filter(r=>!done(r)).length||0;
  return <article className="panel material-card transfer-item" data-transfer-kind={item.kind} data-transfer-key={item.key}>
    <div className="section-heading"><div><h2>{item.label}</h2><p className="small-muted">{item.module.name} · v{item.version} · {(job?.method||item.method)==="simulator"?"Имитатор":(job?.method||item.method)==="edu"?"Передача в Edu":"Ручной перенос"}</p></div>
      <Status variant={item.complete?"success":item.issues.length||item.stale||item.dependency_issues.length?"warning":"neutral"}>{item.complete?"Завершено":item.issues.length?"Требуется сопоставление":item.stale?"Повторная сверка":job?"Осталось строк: "+unresolved:"Ожидает сверки"}</Status>
    </div>
    {item.issues.length>0&&<div className="notice error"><div>{item.issues.map(issue=><p key={issue}>{issue}</p>)}</div></div>}
    {item.dependency_issues.length>0&&<div className="notice info">Сначала завершите передачу связанных версий. {item.dependency_issues.length} зависимостей.</div>}
    {item.verification_issue&&<div className="notice error">{item.verification_issue}</div>}
    {item.stale&&<div className="notice info">Сверенные данные изменились. Подтвердите повторную сверку перед отправкой.</div>}
    <div className="form-actions">
      <button className="button secondary" onClick={()=>setExpanded(!expanded)} aria-expanded={expanded}>{expanded?"Скрыть строки":"Сверить строки"} · {item.rows.length}</button>
      {(!job||item.stale)&&<button className="button primary" disabled={busy||closed||!scopeReady||item.issues.length>0||!expanded} onClick={()=>run("/jobs","POST",{key:item.key,token:item.token})}>{item.stale?"Подтвердить повторную сверку":"Подтвердить сверку"}</button>}
      {job?.method==="edu"&&job.rows.some(r=>r.status==="confirmed")&&<button className="button secondary" disabled={busy||closed} onClick={()=>run("/jobs/"+job.id+"/verify","POST")}>Проверить подтверждённые результаты Edu</button>}
      {job?.rows.some(r=>r.status==="unknown")&&<button className="button secondary" disabled={busy||closed} onClick={()=>run("/jobs/"+job.id+"/verify","POST")}>Проверить неизвестные результаты</button>}
    </div>
    {job&&job.method==="simulator"&&job.rows.some(sendable)&&<div className="transfer-actions">
      <ModeSelector label={"Режим имитатора "+item.label} value={mode} onChange={setMode} disabled={busy||!canSend}/>
      <button className="button primary" disabled={busy||!canSend} onClick={()=>run("/jobs/"+job.id+"/send","POST",{mode,row_ids:[]})}>Передать оставшиеся строки</button>
    </div>}
    {job&&job.method==="edu"&&job.rows.some(sendable)&&<button className="button primary" disabled={busy||!canSend} onClick={()=>run("/jobs/"+job.id+"/send","POST",{mode:"success",row_ids:[]})}>Передать оставшиеся строки в Edu</button>}
    {expanded&&<div className="material-stack">{job?job.rows.map(r=><JobRow key={r.id+":"+r.status} row={r} label={item.rows.find(s=>s.key===r.row_key)?.label||r.row_key} job={job} run={run} busy={busy||closed} canSend={canSend} canResolve={scopeReady&&!closed&&!item.issues.length&&!item.dependency_issues.length} />):item.rows.map(r=><article className="transfer-row" key={r.key}><strong>{r.label}</strong><TargetKeys target={r.target}/><Comparison source={r.source} expected={r.expected}/></article>)}</div>}
  </article>;
}

function PreviousJob({job,run,busy,closed}) {
  const [open,setOpen]=useState(false);
  return <article className="panel material-card">
    <div className="section-heading"><h3>{job.snapshot.label} · v{job.version_number}</h3><Status variant={job.rows.every(done)?"success":"warning"}>{job.rows.every(done)?"Завершено":"Предыдущая версия"}</Status></div>
    <button className="button secondary" onClick={()=>setOpen(!open)} aria-expanded={open}>История строк</button>
    {open&&job.rows.map(r=><JobRow key={r.id+":"+r.status} row={r} label={job.snapshot.rows.find(s=>s.key===r.row_key)?.label||r.row_key} job={job} run={run} busy={busy||closed} canSend={false} canResolve={!closed} previous/>)}
  </article>;
}

const actionLabels={edu_attempt:"Отправка в Edu",edu_readback:"Контрольное чтение Edu",profile:"Штатный профиль (прежняя схема)",assignment:"Сверка локального назначения",prepared:"Сверка подтверждена",simulated:"Подтверждено имитатором",matched:"Значение уже совпадало",application_error:"Прикладная ошибка",timeout:"Тайм-аут",conflict:"Конфликт",verified:"Проверка результата",manual_resolution:"Ручное решение",resolve_local:"Выбрана локальная версия",closed:"Переход закрыт",superseded:"Версия заменена",reapproved:"Повторная сверка"};

function History({endpoint,revision}) {
  const [show,setShow]=useState(false);
  const query=useQuery(show?endpoint+"/history?refresh="+revision:null);
  return <section className="panel material-form"><button className="button secondary" aria-expanded={show} onClick={()=>setShow(!show)}>История сверки и передачи</button>
    {show&&<QueryState query={query}>{rows=>rows.length?rows.map(r=><div className="history-entry" key={r.id}>
      <strong>{actionLabels[r.action]||r.action}{r.label&&" · "+r.label+" · v"+r.version_number}</strong>
      {r.detail.message&&<p>{r.detail.message}</p>}
      {r.detail.reason&&<p>Основание: {r.detail.reason}</p>}
      {r.detail.document_evidence?<><p>Документ в Edu: {r.detail.document_evidence.external_document_id}</p><p>SHA-256 копии: {r.detail.document_evidence.downloaded_sha256}</p></>:r.detail.reference&&<p>Доказательство: {r.detail.reference}</p>}
      <small>{r.actor} · {expiresLabel(r.created_at)} МСК {r.row_key&&"· строка "+r.row_key}</small>
    </div>):<p className="small-muted">История пуста.</p>}</QueryState>}
  </section>;
}

function TransferDashboard({initial,endpoint}) {
  const [data,setData]=useState(initial), [busy,setBusy]=useState(false), [error,setError]=useState(""), [message,setMessage]=useState("");
  const [reason,setReason]=useState(""),[revision,setRevision]=useState(0);
  async function run(path,method,body) {
    setBusy(true);setError("");setMessage("");
    try {
      if(path)await api(endpoint+path,{method,body});
      const fresh=await api(endpoint+(path?"":"?reload_source=true"));
      setData(fresh);setRevision(n=>n+1);setMessage(path?"Результат сохранён":"Сверка обновлена");return true;
    } catch(err){setError(err.message);requestAnimationFrame(()=>document.getElementById("transfer-error")?.focus());return false;}
    finally{setBusy(false);}
  }
  const closed=!!data.transition?.closed_at;
  return <div className="page">
    <BackLink to="/transfer">К преподавателям</BackLink><PageHeading eyebrow="Школа Икс / Сверка с Edu" title={data.account.display_name} description={data.account.login} actions={<button className="button secondary" onClick={()=>run(null)} disabled={busy}><RefreshCw size={17}/>Обновить сверку</button>}/>
    <div className="notice info"><div><strong>Перенос и сверка</strong><p>{data.options.modules.some(m=>m.context?.startsWith("fixture"))?"Имитация обмена работает с вымышленными записями. Ручные решения фиксируются отдельно.":data.write_enabled?"Сверьте результаты и отправьте подтверждённые версии в Edu. Результат подтверждается контрольным чтением.":"Сверьте переданные результаты с данными Edu. Ручной перенос подтверждается после фактической проверки в Edu."}</p></div></div>
    <Feedback error={error} message={message}/>
    <section className="panel material-form">
      <div className="section-heading"><h2>Сводка обязательных позиций</h2>{closed?<Status variant="success">Переход завершён</Status>:<Status variant={data.remaining.length?"warning":"success"}>Осталось: {data.remaining.length}</Status>}</div>
      <p>Завершено версий: <strong>{data.complete} из {data.total}</strong></p>
      {data.remaining.length>0&&<details open><summary>Оставшиеся действия</summary><div className="material-stack">{data.remaining.map((r,i)=><div className="transfer-remaining" key={i}><strong>{r.label}</strong><p>{r.message}</p></div>)}</div></details>}
      {!closed&&<div className="material-stack"><label>Основание завершения перехода<textarea value={reason} onChange={e=>setReason(e.target.value)} rows={2} maxLength={2000}/></label><button className="button primary" disabled={!data.can_close||busy||!reason.trim()} onClick={()=>run("/close","POST",{reason})}>Завершить переход и закрыть доступ</button></div>}
      {closed&&<p>Временный доступ закрыт · {expiresLabel(data.transition.closed_at)} МСК</p>}
    </section>
    <AssignmentContext data={data}/>
    <div className="material-stack">{data.items.map(item=><Candidate key={item.key} item={item} scopeReady={data.scope_ready} writeEnabled={data.write_enabled} run={run} busy={busy} closed={closed}/>)}</div>
    {!data.items.length&&<section className="panel"><Empty title="Переданных версий пока нет">Сохранённые черновики и другие обязательные действия отображаются в сводке.</Empty></section>}
    {data.previous_jobs.length>0&&<section className="material-stack"><h2>Предыдущие задания</h2>{data.previous_jobs.map(job=><PreviousJob key={job.id} job={job} run={run} busy={busy} closed={closed}/>)}</section>}
    <History endpoint={endpoint} revision={revision}/>
  </div>;
}

export function TransferPage() {
  const {id}=useParams();
  const endpoint=root+"/"+id;
  const query=useQuery(endpoint);
  return <QueryState query={query}>{data=><TransferDashboard key={id} initial={data} endpoint={endpoint}/>}</QueryState>;
}
