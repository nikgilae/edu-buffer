import { useCallback, useEffect, useState } from "react";
import { Link, useParams, useBlocker } from "react-router-dom";
import { ArrowRight, Download, FileText, Plus, Save, Send } from "lucide-react";
import { api, useQuery } from "../../shared/api";
import { BackLink, Empty, PageHeading, QueryState, Status } from "../../shared/ui";
import { expiresLabel } from "../../shared/dates";
import { useAuth } from "../auth/Auth";

const root = "/materials";
const route = (id, section) => "/modules/" + encodeURIComponent(id) + "/materials/" + section;
const fields = [["goals", "Цели"], ["outcomes", "Результаты обучения"], ["process", "Порядок работы"], ["assessment", "Порядок оценивания"]];
const moduleAPI = id => root + "/modules/" + encodeURIComponent(id);
const downloadURL = id => "/api/materials/files/" + id;
const amount = value => value == null ? "—" : Number(value).toLocaleString("ru-RU", { maximumFractionDigits: 2 });
const sum = scores => scores.some(v => v == null || v === "") ? null : Math.round(scores.reduce((total, v) => total + Number(v), 0) * 100) / 100;

function Feedback({ error, message }) {
  return <>{error && <div role="alert" className="notice error">{error}</div>}{message && <div role="status" className="notice success-notice">{message}</div>}</>;
}

function useUnsaved(dirty) {
  const blocker = useBlocker(({ currentLocation, nextLocation }) =>
    dirty && nextLocation.pathname !== "/login" && currentLocation.pathname !== nextLocation.pathname);
  useEffect(() => {
    if (blocker.state === "blocked") {
      if (window.confirm("Есть несохранённые изменения. Покинуть страницу?")) blocker.proceed();
      else blocker.reset();
    }
  }, [blocker]);
  useEffect(() => {
    if (!dirty) return;
    const warning = event => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warning);
    return () => window.removeEventListener("beforeunload", warning);
  }, [dirty]);
}

function DocumentForm({ data, item, onSaved, onCancel }) {
  const [title, setTitle] = useState(item?.payload.title || "");
  const [type, setType] = useState(item?.payload.type || "Учебный материал");
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useUnsaved(!!file || title !== (item?.payload.title || "") || type !== (item?.payload.type || "Учебный материал"));
  async function submit(event) {
    event.preventDefault(); setBusy(true); setError("");
    try {
      const body = new FormData();
      body.append("title", title); body.append("doc_type", type); body.append("file", file);
      if (item) { body.append("item_id", item.id); body.append("revision", item.revision); }
      await api(moduleAPI(data.module.id) + "/documents", { method: "POST", body });
      onSaved();
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  return <form className="panel material-form" onSubmit={submit}>
    <h2>{item ? "Заменить документ · v" + item.latest_version.version : "Добавить документ"}</h2>
    <Feedback error={error}/>
    <label>Название<input value={title} onChange={e => setTitle(e.target.value)} required maxLength={200} disabled={busy}/></label>
    <label>Тип документа<select value={type} onChange={e => setType(e.target.value)} disabled={busy}>{["Учебный материал", "Методические указания", "Силлабус", "Задание", "Другое"].map(t => <option key={t}>{t}</option>)}</select></label>
    <label>Файл PDF или DOCX<input type="file" accept=".pdf,.docx" required onChange={e => setFile(e.target.files[0] || null)} disabled={busy}/></label>
    <p className="small-muted">До 20 МиБ. Содержимое проверяется при загрузке.{item && " Предыдущая версия доступна в истории."}</p>
    <div className="form-actions"><button className="button primary" disabled={busy || !file}>{busy ? "Проверка файла…" : "Сохранить документ"}</button><button type="button" className="button secondary" onClick={onCancel} disabled={busy}>Отмена</button></div>
  </form>;
}

function DocumentCard({ item, onEdit, onRemoved }) {
  const [show, setShow] = useState(false), [error, setError] = useState("");
  const versions = useQuery(show ? root + "/documents/" + item.id + "/versions" : null);
  async function remove() {
    if (!window.confirm("Убрать документ из черновиков?")) return;
    try { await api(root + "/documents/" + item.id + "?revision=" + item.revision, { method: "DELETE" }); onRemoved(); }
    catch (err) { setError(err.message); }
  }
  return <article className="panel material-card">
    <div className="section-heading"><div><h2>{item.payload.title}</h2><p className="small-muted">{item.payload.type} · {item.payload.filename} · {Math.ceil(item.payload.size / 1024)} КиБ</p></div><Status variant="success">v{item.latest_version.version}</Status></div>
    <Feedback error={error}/>
    <div className="form-actions"><a className="button primary" href={downloadURL(item.latest_version.id)}><Download size={17}/>Скачать</a><button className="button secondary" onClick={() => onEdit(item)}>Заменить</button><button className="button secondary" onClick={() => setShow(!show)} aria-expanded={show}>История версий</button><button className="button secondary" onClick={remove}>Убрать черновик</button></div>
    {show && <QueryState query={versions}>{rows => <div className="material-stack">{rows.map(row => <a className="received-row" key={row.id} href={downloadURL(row.id)}><div><strong>Версия {row.version}</strong><small>{row.content.filename} · {expiresLabel(row.created_at)}</small></div><Download size={18}/></a>)}</div>}</QueryState>}
  </article>;
}

function Documents({ data, reload }) {
  const [editing, setEditing] = useState(null);
  return <div className="material-stack">
    {!editing && <div className="form-actions"><button className="button primary" onClick={() => setEditing({})}><Plus size={18}/>Добавить документ</button></div>}
    {editing && <DocumentForm key={editing.id || "new"} data={data} item={editing.id ? editing : null} onSaved={() => { setEditing(null); reload(); }} onCancel={() => setEditing(null)}/>}
    {data.documents.map(item => <DocumentCard key={item.id} item={item} onEdit={setEditing} onRemoved={reload}/>)}
    {!data.documents.length && !editing && <section className="panel"><Empty title="Документов пока нет">Добавьте материалы для модуля.</Empty></section>}
  </div>;
}

function Dependencies({ deps }) {
  return <div className="material-links">
    <h3>Связанные темы и мероприятия</h3>
    <p className="small-muted">Темплан: ревизия {deps.plan.revision}{deps.plan.version && " · передано v" + deps.plan.version.version}</p>
    {deps.plan.rows.map(row => <p key={row.row_id}>{row.position}. {row.topic || "Тема не заполнена"}</p>)}
    <p><strong>Документ</strong> {deps.document ? deps.document.version.content.title + " · v" + deps.document.version.version : "не выбран"}</p>
    {deps.document && <a className="text-link" href={downloadURL(deps.document.version.id)}><Download size={16}/>Версия документа</a>}
    <p><strong>Контрольные мероприятия</strong></p>
    {deps.events.length ? deps.events.map(item => <p key={item.id}>{item.version.content.title} · v{item.version.version} · {amount(item.version.content.maximum)} б.</p>) : <p className="small-muted">Пока нет опубликованных КМ.</p>}
  </div>;
}

function Syllabus({ data }) {
  const [state, setState] = useState(data.syllabus);
  const [form, setForm] = useState(data.syllabus.payload);
  const [error, setError] = useState(""), [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false), [review, setReview] = useState(false);
  useUnsaved(JSON.stringify(form) !== JSON.stringify(state.payload));
  async function save(submit) {
    setBusy(true); setError(""); setMessage("");
    try {
      const next = await api(moduleAPI(data.module.id) + "/syllabus", { method: "PUT", body: { ...form, revision: state.revision, dependency_token: state.token, submit } });
      setState(next); setForm(next.payload); setReview(false);
      setMessage(submit ? "Передано ответственному · v" + next.latest_version.version : "Черновик силлабуса сохранён");
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  return <section className="panel material-form">
    <div className="section-heading"><h2>Силлабус</h2>{state.latest_version && <Status variant="success">Передано · v{state.latest_version.version}</Status>}</div>
    <Feedback error={error} message={message}/>
    {state.needs_review && <div className="notice info"><div><strong>Связанные материалы изменились. Требуется сверка.</strong><label className="material-checkbox"><input type="checkbox" checked={review} onChange={e => setReview(e.target.checked)}/>Я сверил связанные версии</label></div></div>}
    {fields.map(([key,label]) => <label key={key}>{label}<textarea value={form[key]} rows={3} maxLength={10000} onChange={e => setForm(old => ({ ...old, [key]: e.target.value }))} disabled={busy}/></label>)}
    <label>Документ<select aria-label="Документ" value={form.document_id || ""} onChange={e => setForm(old => ({ ...old, document_id: e.target.value || null }))} disabled={busy}><option value="">Выберите документ</option>{data.documents.map(doc => <option key={doc.id} value={doc.id}>{doc.payload.title} · v{doc.latest_version.version}</option>)}</select></label>
    <Dependencies deps={state.dependencies}/>
    {form.document_id !== state.payload.document_id && <p className="notice info">Сохраните черновик, чтобы проверить выбранный документ и его версию.</p>}
    <div className="form-actions"><button className="button secondary" disabled={busy} onClick={() => save(false)}><Save size={17}/>Сохранить черновик</button><button className="button primary" disabled={busy || form.document_id !== state.payload.document_id || state.needs_review && !review} onClick={() => save(true)}><Send size={17}/>Передать силлабус</button></div>
    <p className="small-muted">Подтверждение Edu ожидает сверки.</p>
  </section>;
}

function moscowInput(value) {
  return value ? value.slice(0, 16) : "";
}
function EventForm({ data, item, onSaved, onCancel }) {
  const [form, setForm] = useState(item ? { ...item.payload, start: moscowInput(item.payload.start), due: moscowInput(item.payload.due), revision: item.revision } :
    { title:"", groups:[], start:"", due:"", maximum:"", criteria:[{ name:"", max:"" }], published:false, revision:0 });
  const [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const change = (key, value) => setForm(old => ({ ...old, [key]:value }));
  useUnsaved(JSON.stringify(form) !== JSON.stringify(item ? { ...item.payload, start: moscowInput(item.payload.start), due: moscowInput(item.payload.due), revision: item.revision } : { title:"", groups:[], start:"", due:"", maximum:"", criteria:[{ name:"", max:"" }], published:false, revision:0 }));
  async function save(published) {
    setError(""); setBusy(true);
    try {
      const body = { ...form, published, start: form.start + ":00+03:00", due: form.due + ":00+03:00" };
      await api(moduleAPI(data.module.id) + "/events" + (item ? "/" + item.id : ""), { method:item ? "PUT" : "POST", body });
      onSaved();
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  }
  return <section className="panel material-form">
    <h2>{item ? "Редактировать КМ" : "Новое контрольное мероприятие"}</h2><Feedback error={error}/>
    <label>Название КМ<input value={form.title} maxLength={200} onChange={e => change("title",e.target.value)} disabled={busy}/></label>
    <fieldset className="material-fieldset"><legend>Группы модуля</legend>{data.groups.map(g => <label className="material-checkbox" key={g.id}><input type="checkbox" checked={form.groups.includes(g.id)} onChange={e => change("groups",e.target.checked ? [...form.groups,g.id] : form.groups.filter(id => id!==g.id))} disabled={busy}/>{g.name}</label>)}</fieldset>
    <div className="form-grid"><label>Начало (МСК)<input type="datetime-local" value={form.start} onChange={e => change("start",e.target.value)} disabled={busy}/></label><label>Срок сдачи (МСК)<input type="datetime-local" value={form.due} onChange={e => change("due",e.target.value)} disabled={busy}/></label></div>
    <label>Максимальный балл<input type="number" min="0.01" step="0.01" value={form.maximum} onChange={e => change("maximum",e.target.value)} disabled={busy}/></label>
    <h3>Критерии оценивания</h3>
    {form.criteria.map((criterion,index) => <div className="criterion-row" key={index}><label>Критерий {index+1}<input value={criterion.name} onChange={e => change("criteria",form.criteria.map((c,i) => i===index ? {...c,name:e.target.value} : c))} disabled={busy}/></label><label>Вес {index+1}<input type="number" step="0.01" min="0.01" value={criterion.max} onChange={e => change("criteria",form.criteria.map((c,i) => i===index ? {...c,max:e.target.value} : c))} disabled={busy}/></label><button className="button secondary" disabled={busy || form.criteria.length===1} onClick={() => change("criteria",form.criteria.filter((_,i)=>i!==index))}>Убрать</button></div>)}
    <button className="button secondary" disabled={busy || form.criteria.length>=30} onClick={() => change("criteria",[...form.criteria,{name:"",max:""}])}><Plus size={17}/>Добавить критерий</button>
    <p className="small-muted">Сумма весов: {amount(form.criteria.reduce((a,c)=>a+Number(c.max),0))} / {amount(form.maximum || null)}</p>
    <div className="form-actions">{!form.published && <button className="button secondary" disabled={busy} onClick={()=>save(false)}>Сохранить черновик</button>}<button className="button primary" disabled={busy} onClick={()=>save(true)}>{form.published ? "Сохранить КМ" : "Опубликовать КМ"}</button><button className="button secondary" disabled={busy} onClick={onCancel}>Отмена</button></div>
  </section>;
}

function EventHistory({ item }) {
  const [open,setOpen]=useState(false);
  const query=useQuery(open ? root+"/events/"+item.id+"/versions" : null);
  return <div className="material-stack"><button className="button secondary" onClick={()=>setOpen(!open)} aria-expanded={open}>История КМ</button>
    {open && <QueryState query={query}>{rows=>rows.map(row=><div className="history-entry" key={row.id}><strong>v{row.version} · {row.content.title}</strong><p>Срок сдачи: {expiresLabel(row.content.due)} МСК</p><p>{row.content.criteria.map(c=>c.name+" "+amount(c.max)).join(" · ")}</p><small>{expiresLabel(row.created_at)} МСК</small></div>)}</QueryState>}
  </div>;
}

function Events({ data, reload, gradesOnly=false }) {
  const [editing,setEditing] = useState(null);
  const events = data.events.filter(item => !gradesOnly || item.payload.published);
  return <div className="material-stack">
    {!gradesOnly && !editing && <div className="form-actions"><button className="button primary" onClick={()=>setEditing({})}><Plus size={17}/>Создать КМ</button></div>}
    {editing && <EventForm key={editing.id || "new"} data={data} item={editing.id ? editing : null} onSaved={()=>{setEditing(null);reload();}} onCancel={()=>setEditing(null)}/>}
    {events.map(item => <article className="panel material-card" key={item.id}>
      <div className="section-heading"><h2>{item.payload.title}</h2><Status variant={item.payload.published?"success":"neutral"}>{item.payload.published?"Опубликовано":"Черновик"} · v{item.latest_version.version}</Status></div>
      <p>{amount(item.payload.maximum)} баллов · {item.payload.criteria.map(c=>c.name+" "+amount(c.max)).join(" · ")}</p>
      <p className="small-muted">Срок сдачи {expiresLabel(item.payload.due)} МСК {Date.now()>Date.parse(item.payload.due) && "· Просрочено"}</p>
      <div className="form-actions">{!gradesOnly && <button className="button secondary" onClick={()=>setEditing(item)}>Редактировать КМ</button>}{item.payload.groups.map(id => item.payload.published ? <Link className="button primary" key={id} to={"/grades/"+item.id+"/"+encodeURIComponent(id)}>Журнал · {data.groups.find(g=>g.id===id)?.name || id}</Link> : <Status key={id}>{data.groups.find(g=>g.id===id)?.name || id}</Status>)}</div>
      {!gradesOnly && <EventHistory item={item}/>}
    </article>)}
    {!events.length && !editing && <section className="panel"><Empty title="Контрольных мероприятий пока нет"/></section>}
  </div>;
}

const sections = [["documents","Документы"],["syllabus","Силлабус"],["events","Контрольные мероприятия"],["grades","Оценки"]];
export function MaterialsPage() {
  const { id, section } = useParams();
  const query = useQuery(moduleAPI(id));
  return <QueryState query={query}>{data => <div className="page">
    <BackLink to={"/modules/"+id}>К модулю</BackLink><PageHeading eyebrow="Школа Икс / Модуль" title={sections.find(([key])=>key===section)?.[1] || "Учебные материалы"} description={data.module.name}/>
    <nav className="material-tabs" aria-label="Учебные материалы">{sections.map(([key,label])=><Link className={"button "+(key===section?"primary":"secondary")} aria-current={key===section?"page":undefined} key={key} to={route(id,key)}>{label}</Link>)}</nav>
    {section==="syllabus"?<Syllabus key={id} data={data}/>:section==="events"||section==="grades"?<Events key={section} data={data} reload={query.reload} gradesOnly={section==="grades"}/>:<Documents data={data} reload={query.reload}/>}
  </div>}</QueryState>;
}

export function MaterialsIndex() {
  const query=useQuery("/modules");
  return <div className="page"><PageHeading eyebrow="Школа Икс" title="Документы и силлабус"/><QueryState query={query}>{modules=><div className="material-stack">{modules.map(m=><Link className="panel material-card received-row" key={m.id} to={route(m.id,"documents")}><FileText size={22}/><div><strong>{m.name}</strong><small>{m.semester}</small></div><ArrowRight size={18}/></Link>)}</div>}</QueryState></div>;
}

function History({ endpoint }) {
  const query = useQuery(endpoint);
  return <QueryState query={query}>{rows => rows.length ? <div className="material-stack">{rows.map(row=><div className="history-entry" key={row.id}><strong>{amount(sum(row.old_scores || [null]))} → {amount(sum(row.new_scores))}</strong><p>{row.reason || "Первичная оценка"}</p><small>{row.author} · {expiresLabel(row.created_at)} МСК</small></div>)}</div> : <p className="small-muted">История пуста.</p>}</QueryState>;
}

function GradeRow({ student, book, endpoint, canEdit, onSave, onDirty }) {
  const [scores,setScores]=useState(student.scores.map(v=>v??""));
  const [reason,setReason]=useState(""), [error,setError]=useState(""), [busy,setBusy]=useState(false), [history,setHistory]=useState(false);
  const dirty=JSON.stringify(scores.map(v=>v===""?null:Number(v)))!==JSON.stringify(student.scores.map(v=>v===null?null:Number(v)));
  useEffect(() => {
    onDirty(student.id, dirty);
    return () => onDirty(student.id, false);
  }, [dirty, student.id, onDirty]);
  async function save() {
    setBusy(true);setError("");
    try {
      const next=await api(endpoint,{method:"PUT",body:{revision:student.revision,event_revision:book.event.revision,scores:scores.map(v=>v===""?null:v),reason}});
      setReason("");onSave(next);
    } catch(err){setError(err.message);}finally{setBusy(false);}
  }
  return <article className="panel material-card grade-card" data-grade-student={student.id}>
    <div className="section-heading"><h2>{student.name}</h2><Status variant={student.total===null?"neutral":"success"}>Сохранено: {amount(student.total)} / {amount(book.event.payload.maximum)}</Status></div>
    <Feedback error={error}/>
    {!student.active && <p className="notice info">Студент отсутствует в текущем составе. Сохранённая оценка доступна для чтения.</p>}
    <div className="grade-fields">{book.event.payload.criteria.map((c,i)=><label key={i}>{c.name} (до {amount(c.max)})<input aria-label={c.name+" · "+student.name} type="number" min="0" max={c.max} step=".01" value={scores[i]} disabled={!canEdit||busy} onChange={e=>{setScores(old=>old.map((v,j)=>j===i?e.target.value:v));setError("");}}/></label>)}</div>
    <p><strong>Сумма: {amount(sum(scores))}</strong></p>
    {canEdit && student.revision>0 && dirty && <label>Причина исправления<textarea value={reason} onChange={e=>setReason(e.target.value)} rows={2} maxLength={2000}/></label>}
    <div className="form-actions">{canEdit && <button className="button primary" disabled={!dirty||busy} onClick={save}>Сохранить оценку</button>}<button className="button secondary" onClick={()=>setHistory(!history)} aria-expanded={history}>История оценок</button></div>
    {history && <History endpoint={endpoint+"/history"}/>}
  </article>;
}

function Gradebook({ initial, endpoint }) {
  const [book,setBook]=useState(initial);
  const [dirtyRows,setDirtyRows]=useState([]);
  const onDirty=useCallback((id,dirty)=>setDirtyRows(old=>dirty ? old.includes(id)?old:[...old,id] : old.filter(key=>key!==id)),[]);
  useUnsaved(dirtyRows.length>0);
  const { user }=useAuth();
  const previous = user.role==="teacher" ? route(book.event.module_id,"grades") : "/received-materials";
  return <div className="page"><BackLink to={previous}>К мероприятиям</BackLink><PageHeading eyebrow="Школа Икс / Ведомость" title={book.event.payload.title} description={"Группа "+book.group_name+" · максимум "+amount(book.event.payload.maximum)}/>
    {book.source_message && <p className="notice info">{book.source_message}</p>}
    {book.overdue && <p className="notice info">Срок сдачи прошёл. Исправление оценок доступно.</p>}
    <p className="small-muted">Пустое поле означает отсутствие оценки. Ноль — сохранённый результат.</p>
    <div className="material-stack">{book.students.map(student=><GradeRow key={student.id+":"+student.revision} student={student} book={book} endpoint={endpoint+"/students/"+encodeURIComponent(student.id)} canEdit={user.role==="teacher" && student.active} onDirty={onDirty} onSave={setBook}/>)}</div>
  </div>;
}
export function GradebookPage(){
  const { id, group }=useParams();
  const endpoint=root+"/events/"+id+"/groups/"+encodeURIComponent(group);
  const query=useQuery(endpoint);
  return <QueryState query={query}>{book=><Gradebook key={endpoint} initial={book} endpoint={endpoint}/>}</QueryState>;
}

export function ReceivedMaterialsPage(){
  const query=useQuery(root+"/received");
  return <div className="page"><BackLink to="/received">К переданным материалам</BackLink><PageHeading eyebrow="Школа Икс / Ответственный" title="Учебные материалы и оценки"/><QueryState query={query}>{items=><div className="material-stack">{items.map(item=><Link key={item.id} className="panel material-card received-row" to={"/received-materials/"+item.id}><div><strong>{item.kind==="syllabus"?"Силлабус":item.content.title}</strong><p>{item.module_name} · {item.author}</p></div><Status>v{item.version}</Status><ArrowRight size={18}/></Link>)}{!items.length && <Empty title="Материалы пока отсутствуют"/>}</div>}</QueryState></div>;
}

export function ReceivedMaterialPage(){
  const { id }=useParams();
  const query=useQuery(root+"/received/"+id);
  return <QueryState query={query}>{item=><div className="page"><BackLink to="/received-materials">К учебным материалам</BackLink><PageHeading eyebrow="Школа Икс / Ответственный" title={item.kind==="syllabus"?"Силлабус":item.content.title} description={item.module_name+" · "+item.author}/>
    <section className="panel material-form"><Status variant="success">Версия {item.version} · {expiresLabel(item.created_at)} МСК</Status>
      {item.kind==="syllabus"?<>{fields.map(([key,label])=><div key={key}><h3>{label}</h3><p className="material-text">{item.content[key]}</p></div>)}<Dependencies deps={item.content.dependencies}/></>:item.kind==="document"?<a className="button primary" href={downloadURL(item.id)}><Download size={17}/>Скачать документ</a>:<><p>Максимум {amount(item.content.maximum)} · срок {expiresLabel(item.content.due)} МСК</p>{item.content.criteria.map(c=><p key={c.name}>{c.name} · {amount(c.max)}</p>)}<div className="form-actions">{item.content.groups.map(group=><Link key={group} className="button secondary" to={"/grades/"+item.material_id+"/"+encodeURIComponent(group)}>Журнал · {item.groups.find(g=>g.id===group)?.name || group}</Link>)}</div></>}
      <p className="small-muted">Подтверждение Edu ожидает сверки.</p>
    </section>
  </div>}</QueryState>;
}
