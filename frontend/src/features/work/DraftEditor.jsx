import { useEffect, useState } from "react";
import { useBlocker } from "react-router-dom";
import { AlertTriangle, CheckCircle2, FileSpreadsheet, RefreshCw, Save, Send } from "lucide-react";
import { api, useQuery } from "../../shared/api";
import { expiresLabel } from "../../shared/dates";
import { Empty, QueryState, Status } from "../../shared/ui";

const markLabels = { unmarked: "Не отмечено", present: "Присутствовал", absent: "Отсутствовал" };
const editable = (kind, row) => kind === "plan"
  ? { row_id: row.row_id, topic: row.topic, description: row.description }
  : { row_id: row.row_id, status: row.status };
const changes = (kind, rows) => rows.map(row => editable(kind, row));
const rowLabel = row => row.name || "Строка " + row.position;

function PlanRows({ rows, change, missing, busy }) {
  return <div className="plan-grid work-plan-grid">{rows.map(row => <article className={"plan-row work-plan-row" + (missing.includes(row.row_id) ? " invalid-row" : "")} key={row.row_id} data-work-row={row.row_id}>
    <span className="plan-number">{row.position}</span><div className="plan-edit-content">
      <div className="plan-meta"><span>{row.discipline}</span><span>{row.meeting_type} · {row.hours} ч.</span><span>{row.teacher_name}</span></div>
      <label>Тема<input id={"work-" + row.row_id} aria-label={"Тема " + row.position} value={row.topic} maxLength={500} disabled={busy} aria-invalid={missing.includes(row.row_id)} onChange={e => change(row.row_id, "topic", e.target.value)} /></label>
      {missing.includes(row.row_id) && <small className="field-error">Заполните тему перед передачей.</small>}
      <label>Описание<textarea aria-label={"Описание " + row.position} value={row.description} maxLength={4000} rows={2} disabled={busy} onChange={e => change(row.row_id, "description", e.target.value)} /></label>
    </div></article>)}</div>;
}

function AttendanceRows({ rows, change, missing, busy, added }) {
  return <div className="attendance-rows">{rows.map(row => <article className={"attendance-row" + (missing.includes(row.row_id) ? " invalid-row" : "")} key={row.row_id} data-work-row={row.row_id}>
    <div className="journal-student"><span className="account-avatar">{row.name?.[0]}</span><div><strong>{row.name}</strong><small>ID {row.row_id}</small>{added.includes(row.row_id) && <small className="new-roster-entry">Добавлен в состав</small>}</div></div>
    <div className="mark-controls" role="group" aria-label={"Отметка " + row.name}>
      {Object.entries(markLabels).map(([value,label], index) => <button id={index===0?"work-"+row.row_id:undefined} key={value} type="button" disabled={busy} aria-pressed={row.status===value} className={"mark-button " + value + (row.status===value?" chosen":"")} onClick={()=>change(row.row_id,"status",value)}>{label}</button>)}
    </div>{missing.includes(row.row_id) && <small className="field-error">Выберите отметку перед передачей.</small>}
  </article>)}</div>;
}

function Conflict({ info, rows, kind, onChoose }) {
  const theirs = info.current.rows;
  const differences = rows.filter(row => {
    const other = theirs.find(item => item.row_id===row.row_id);
    return !other || JSON.stringify(editable(kind, row)) !== JSON.stringify(editable(kind, other));
  });
  return <section className="notice conflict-box" role="alert"><AlertTriangle size={19}/><div className="conflict-content"><strong>{info.message}</strong>
    {differences.map(row => {
      const other = theirs.find(item=>item.row_id===row.row_id);
      return <div key={row.row_id} className="conflict-row"><strong>{rowLabel(row)}</strong><div><span>Ваш ввод</span><p>{kind==="plan" ? row.topic || "Пустая тема" : markLabels[row.status]}</p>{kind==="plan" && <p>{row.description}</p>}</div><div><span>Сохранено</span><p>{other ? kind==="plan" ? other.topic || "Пустая тема" : markLabels[other.status] : "Строка отсутствует"}</p>{kind==="plan" && other && <p>{other.description}</p>}</div></div>;
    })}
    <div className="form-actions"><button className="button secondary" onClick={()=>onChoose(false)}>Загрузить сохранённое</button><button className="button primary" onClick={()=>onChoose(true)}>Сверить и оставить мой ввод</button></div>
  </div></section>;
}

function ExcelPreview({ endpoint, data, rows, onApply, busy, onError }) {
  const [file,setFile] = useState(null);
  const [preview,setPreview] = useState(null);
  const [loading,setLoading] = useState(false);
  async function inspect() {
    if (!file) return;
    setLoading(true); setPreview(null);
    try {
      const body=new FormData(); body.append("file",file);
      setPreview(await api(endpoint+"/preview",{method:"POST",body}));
    } catch(err) { onError(err.message); }
    finally {setLoading(false);}
  }
  function apply() {
    if (preview.revision!==data.revision || preview.source_token!==data.source_token) {
      onError("Черновик или источник изменился. Повторите предпросмотр.");
      setPreview(null); return;
    }
    const edits=new Map(preview.changes.map(row=>[row.row_id,row]));
    const merged=rows.map(row=>edits.has(row.row_id)?{...row,topic:edits.get(row.row_id).topic,description:edits.get(row.row_id).description}:row);
    onApply(merged,()=>{setPreview(null);setFile(null);});
  }
  return <section className="excel-panel"><div className="section-heading"><div className="panel-heading"><FileSpreadsheet size={19}/><h3>Импорт Excel</h3></div></div>
    <p className="small-muted">Загрузите XLSX по шаблону Edu. Предпросмотр сопоставляет существующие строки и обновляет только тему и описание.</p>
    <div className="excel-controls"><label>Файл тематического плана<input type="file" accept=".xlsx" onChange={e=>{setFile(e.target.files[0]||null);setPreview(null);}} /></label><button className="button secondary" disabled={!file||loading||busy} onClick={inspect}>{loading?"Проверяем…":"Предпросмотр"}</button></div>
    {preview && <div className="excel-preview">
      {preview.errors.length>0 && <div className="notice error" role="alert"><div><strong>Ошибки в файле ({preview.errors.length})</strong>{preview.errors.map((e,i)=><p key={i}>Строка {e.row}: {e.message}</p>)}</div></div>}
      {preview.changes.map(row=><div className="preview-change" key={row.row_id}><strong>Строка Excel {row.row} → план № {row.position}</strong><small>{row.match}</small><div><span>Было</span><p>{rows.find(r=>r.row_id===row.row_id)?.topic||"—"}</p><p>{rows.find(r=>r.row_id===row.row_id)?.description}</p></div><div><span>Станет</span><p>{row.topic}</p><p>{row.description}</p></div></div>)}
      <div className="form-actions"><button className="button primary" disabled={busy||preview.errors.length>0||!preview.changes.length} onClick={apply}>Применить в черновик</button><button className="button secondary" disabled={busy} onClick={()=>setPreview(null)}>Отменить предпросмотр</button></div>
    </div>}
  </section>;
}

function Editor({ initial, kind, target }) {
  const endpoint="/work/drafts/"+kind+"/"+encodeURIComponent(target);
  const [data,setData]=useState(initial);
  const [rows,setRows]=useState(initial.rows);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [missing,setMissing]=useState([]);
  const [conflict,setConflict]=useState(null);
  const [ack,setAck]=useState(false);
  const dirty=JSON.stringify(changes(kind,rows))!==JSON.stringify(changes(kind,data.rows));
  const blocker = useBlocker(({ currentLocation, nextLocation }) =>
    dirty && nextLocation.pathname !== "/login" &&
    (currentLocation.pathname !== nextLocation.pathname || currentLocation.search !== nextLocation.search)
  );
  useEffect(() => {
    if (blocker.state !== "blocked") return;
    if (window.confirm("Есть несохранённые изменения. Покинуть страницу?")) blocker.proceed();
    else blocker.reset();
  }, [blocker]);
  useEffect(() => {
    if (!dirty) return;
    function beforeUnload(event) { event.preventDefault(); event.returnValue = ""; }
    window.addEventListener("beforeunload", beforeUnload);
    return () => window.removeEventListener("beforeunload", beforeUnload);
  }, [dirty]);
  const change=(id,field,value)=>{setRows(old=>old.map(row=>row.row_id===id?{...row,[field]:value}:row));setMissing(old=>old.filter(item=>item!==id));setNotice("");};
  function choose(keep, fresh=conflict.current) {
    const before=new Map(data.rows.map(row=>[row.row_id,row]));
    const local=new Map(rows.map(row=>[row.row_id,row]));
    const merged=fresh.rows.map(row=>{
      const own=local.get(row.row_id), old=before.get(row.row_id);
      return keep&&own&&old&&JSON.stringify(editable(kind,own))!==JSON.stringify(editable(kind,old))?{...row,...editable(kind,own)}:row;
    });
    setData(fresh);setRows(merged);setConflict(null);setError("");setMissing([]);setAck(false);setNotice("");
  }
  async function save(submit, proposed=rows, onSuccess) {
    setBusy(true);setError("");setNotice("");setMissing([]);setConflict(null);
    try {
      const refreshed=await api(endpoint+(submit?"/submit":""),{method:submit?"POST":"PUT",body:{revision:data.revision,source_token:data.source_token,rows:changes(kind,proposed),ack_review:ack}});
      setData(refreshed);setRows(refreshed.rows);setAck(false);
      setNotice(submit?"Передано ответственному · v"+refreshed.latest_version.version:"Черновик сохранён · ревизия "+refreshed.revision);
      onSuccess?.();
    } catch(err) {
      const info=err.detail;
      if (info?.current && ["source_changed","revision_conflict"].includes(info.code)) setConflict(info);
      else {setError(err.message);if(info?.code==="incomplete"){
        const ids=info.missing.map(item=>item.row_id);setMissing(ids);
        setBusy(false);
        requestAnimationFrame(()=>document.getElementById("work-"+ids[0])?.focus());
      } else if(info?.current) setData(info.current);}
    } finally {setBusy(false);}
  }
  async function refreshRoster() {
    setBusy(true);setError("");setNotice("");
    try { const fresh=await api(endpoint+"?reload_source=true");choose(true,fresh);setNotice("Состав обновлён. Проверьте изменения перед передачей."); }
    catch(err){setError(err.message);} finally{setBusy(false);}
  }
  return <div className="work-editor">
    <div className="work-state"><Status variant={dirty?"warning":"neutral"}>{dirty?"Есть несохранённые изменения":"Черновик · ревизия "+data.revision}</Status>{data.latest_version&&<Status variant="success">Передано ответственному · v{data.latest_version.version}</Status>}{data.latest_version && data.revision !== data.latest_version.revision && <Status variant="warning">Черновик новее переданной версии</Status>}<span className="small-muted">Подтверждение Edu: ожидает сверки</span></div>
    {data.source_message&&<div className="notice info">{data.source_message}</div>}
    {kind==="attendance"&&<div className="section-heading"><h2>Локальные отметки · {rows.filter(r=>r.status!=="unmarked").length} из {rows.length}</h2><button className="button secondary" onClick={refreshRoster} disabled={busy}><RefreshCw size={16}/>Обновить состав</button></div>}
    {data.needs_review&&<div className="notice info"><div><strong>Состав или контекст журнала изменился. Требуется сверка.</strong>{data.added.length>0&&<p>Добавлено студентов: {data.added.length}</p>}{data.removed.length>0&&<p>Выбыли: {data.removed.map(r=>r.name+" ("+markLabels[r.status]+")").join(", ")}</p>}<label className="checkbox-label"><input type="checkbox" checked={ack} disabled={busy} onChange={e=>setAck(e.target.checked)}/>Я сверил изменения состава</label></div></div>}
    {kind==="plan"&&data.source_changed&&<div className="notice info">Исходный план изменился. Проверьте сопоставленные строки перед сохранением.</div>}
    {!rows.length?<Empty title="Нет доступных строк"/>:kind==="plan"?<PlanRows rows={rows} change={change} missing={missing} busy={busy}/>:<AttendanceRows rows={rows} change={change} missing={missing} busy={busy} added={data.added}/>}
    {conflict&&<Conflict info={conflict} rows={rows} kind={kind} onChoose={keep=>choose(keep)}/>}
    {error&&<div className="notice error" role="alert">{error}{missing.length>0&&<span> — {rows.filter(r=>missing.includes(r.row_id)).map(rowLabel).join(", ")}</span>}</div>}
    {notice&&<div className="notice success-notice" role="status"><CheckCircle2 size={17}/>{notice}</div>}
    <div className="form-actions work-actions"><button className="button secondary" disabled={busy||!rows.length||!!conflict} onClick={()=>save(false)}><Save size={17}/>Сохранить черновик</button><button className="button primary" disabled={busy||!rows.length||!!conflict} onClick={()=>save(true)}><Send size={17}/>{dirty?"Сохранить и передать":"Передать ответственному"}</button>{data.latest_version&&<span className="small-muted">{expiresLabel(data.latest_version.sent_at)} МСК</span>}</div>
    {kind==="plan"&&<ExcelPreview endpoint={endpoint} data={data} rows={rows} busy={busy} onError={setError} onApply={(merged,done)=>save(false,merged,done)}/>}
  </div>;
}

export function DraftEditor({ kind,target }) {
  const query=useQuery("/work/drafts/"+kind+"/"+encodeURIComponent(target));
  return <QueryState query={query}>{data=><Editor key={kind+":"+target} initial={data} kind={kind} target={target}/>}</QueryState>;
}
