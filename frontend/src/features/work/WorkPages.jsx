import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { ArrowRight, CalendarClock, ClipboardList, CheckCircle2, XCircle } from "lucide-react";
import { api,useQuery } from "../../shared/api";
import { BackLink, Empty, LessonMeta, PageHeading, QueryState, Status } from "../../shared/ui";
import { expiresLabel,formatDate } from "../../shared/dates";
import { useAuth } from "../auth/Auth";
import { DraftEditor } from "./DraftEditor";

const statuses={pending:["На рассмотрении","warning"],approved:["Согласовано","success"],rejected:["Отклонено","neutral"]};
const markLabels={unmarked:"Не отмечено",present:"Присутствовал",absent:"Отсутствовал"};
function safeReturn(from, fallback) { return from && (from.startsWith("/schedule?") || from.startsWith("/modules/") || from.startsWith("/lessons/")) ? from : fallback; }

export function AttendancePage(){
  const {id}=useParams();
  const [params]=useSearchParams();
  const query=useQuery("/lessons/"+encodeURIComponent(id));
  return <QueryState query={query}>{lesson=><div className="page journal-page">
    <BackLink to={safeReturn(params.get("from"),"/schedule?date="+lesson.date+"&lesson="+id)}>К занятию</BackLink>
    <PageHeading eyebrow="Школа Икс / Посещаемость" title={"Посещаемость · "+lesson.topic} description={lesson.module_name} actions={<Link className="button secondary" to={"/lessons/"+id+"/journal"}>Данные Edu</Link>}/>
    <section className="panel journal-context"><LessonMeta lesson={lesson} includeDate/><p className="small-muted">Отмечайте студентов в буфере. Переданные версии доступны ответственному.</p></section>
    <section className="panel journal-roster"><DraftEditor kind="attendance" target={id}/></section>
  </div>}</QueryState>;
}

function Slot({ title,data }){
  return <div className="slot-compare"><small>{title}</small><strong>{formatDate(data.date,{day:"numeric",month:"long",year:"numeric"})}</strong><span>{data.start_time}–{data.end_time}</span><span>Аудитория {data.room}</span></div>;
}

function MoveCard({ item,onChange,canDecide=false }){
  const [comment,setComment]=useState("");
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [text,variant]=statuses[item.status];
  async function action(path,body){
    setBusy(true);setError("");
    try{await api("/work/moves/"+item.id+"/"+path,{method:"POST",body});onChange();}
    catch(err){setError(err.message); if(err.status===409) onChange();}
    finally{setBusy(false);}
  }
  return <article className="panel move-card">
    <div className="section-heading"><div><h2>{item.original.topic}</h2><p className="small-muted">{item.original.module_name} · {item.original.group_name} · {item.author_name}</p></div><Status variant={variant}>{text}</Status></div>
    <div className="compare-grid"><Slot title="Исходное занятие" data={item.original}/><Slot title="Предложенный перенос" data={item.proposed}/></div>
    <div className="move-reason"><strong>Причина</strong><p>{item.reason}</p></div>
    {item.requires_review&&<div className="notice info"><div><strong>Исходное расписание изменилось. Требуется сверка.</strong>{item.current_source&&<Slot title="Текущее официальное занятие" data={item.current_source}/>}
      {canDecide&&item.current_source&&<button className="button secondary" disabled={busy} onClick={()=>action("reconcile",{source:item.current_source})}>Подтвердить сверку исходного занятия</button>}</div></div>}
    {item.status!=="pending"&&<div className="move-decision"><strong>Комментарий ответственного</strong><p>{item.comment}</p><small>{item.decided_by_name} · {expiresLabel(item.decided_at)} МСК</small></div>}
    {item.status==="approved"&&<p className="notice info">Согласовано в буфере. Официальное время пары изменится после обновления расписания из Edu.</p>}
    {canDecide&&item.status==="pending"&&!item.requires_review&&<div className="decision-form"><label>Комментарий ответственного<textarea value={comment} onChange={e=>setComment(e.target.value)} rows={2} maxLength={2000}/></label><div className="form-actions">
      <button className="button primary" disabled={busy||!comment.trim()} onClick={()=>action("decision",{status:"approved",comment})}><CheckCircle2 size={17}/>Согласовать</button>
      <button className="button secondary" disabled={busy||!comment.trim()} onClick={()=>action("decision",{status:"rejected",comment})}><XCircle size={17}/>Отклонить</button>
    </div></div>}{error&&<div role="alert" className="notice error">{error}</div>}
  </article>;
}

function CreateMove({ data,onDone }){
  const {lesson,source}=data;
  const [form,setForm]=useState({date:source.date,start_time:source.start_time,end_time:source.end_time,room:source.room,reason:""});
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const input=(key,value)=>setForm(old=>({...old,[key]:value}));
  async function submit(event){
    event.preventDefault();setBusy(true);setError("");
    try{await api("/work/lessons/"+lesson.id+"/move",{method:"POST",body:{...form,original:source}});onDone();}
    catch(err){setError(err.message);}finally{setBusy(false);}
  }
  return <section className="panel access-form-panel"><div className="section-heading"><h2>Предложить перенос</h2></div><Slot title="Официальное расписание" data={source}/>
    <form className="access-form" onSubmit={submit}><div className="form-grid">
      <label>Новая дата<input type="date" required value={form.date} onChange={e=>input("date",e.target.value)}/></label>
      <label>Аудитория<input required maxLength={100} value={form.room} onChange={e=>input("room",e.target.value)}/></label>
      <label>Начало<input type="time" required value={form.start_time} onChange={e=>input("start_time",e.target.value)}/></label>
      <label>Окончание<input type="time" required value={form.end_time} onChange={e=>input("end_time",e.target.value)}/></label>
    </div><label>Причина переноса<textarea value={form.reason} onChange={e=>input("reason",e.target.value)} rows={3} maxLength={2000} placeholder="Почему требуется перенос?"/></label>
    {error&&<div className="notice error" role="alert">{error}</div>}
    <div className="form-actions"><button className="button primary" disabled={busy}>{busy?"Отправляем…":"Отправить заявку"} <ArrowRight size={17}/></button></div></form>
  </section>;
}

function LessonMoveContent({data,reload,from}){
  const [newRequest,setNewRequest]=useState(false);
  const {user}=useAuth();
  const item=data.request;
  return <div className="page narrow">
    <BackLink to={from}>К занятию</BackLink>
    <PageHeading eyebrow="Школа Икс / Заявки" title="Перенос занятия" description={data.lesson.topic}/>
    {item&&<MoveCard item={item} onChange={reload} canDecide={user.role==="responsible"}/>}
    {user.role==="teacher"&&(!item||item.status!=="pending"&&newRequest)&&<CreateMove data={data} onDone={()=>{setNewRequest(false);reload();}}/>}
    {user.role==="teacher"&&item&&item.status!=="pending"&&!newRequest&&<button className="button secondary" onClick={()=>setNewRequest(true)}>Создать новую заявку</button>}
  </div>;
}

export function LessonMovePage(){
  const {id}=useParams();
  const [params]=useSearchParams();
  const query=useQuery("/work/lessons/"+encodeURIComponent(id)+"/move");
  return <QueryState query={query}>{data=><LessonMoveContent data={data} reload={query.reload} from={safeReturn(params.get("from"),"/schedule?date="+data.lesson.date+"&lesson="+id)}/>}</QueryState>;
}
export function RequestsPage(){
  const {user}=useAuth();
  const query=useQuery("/work/moves");
  return <div className="page"><PageHeading eyebrow="Школа Икс / Расписание" title="Заявки на перенос" actions={<Link className="button secondary" to="/schedule"><CalendarClock size={16}/>К расписанию</Link>}/><QueryState query={query}>{items=>items.length?items.map(item=><MoveCard key={item.id} item={item} canDecide={user.role==="responsible"} onChange={query.reload}/>):<section className="panel"><Empty title="Заявок пока нет">Откройте карточку занятия, чтобы предложить перенос.</Empty></section>}</QueryState></div>;
}

export function ReceivedPage(){
  const query=useQuery("/work/received");
  return <div className="page"><PageHeading eyebrow="Школа Икс / Ответственный" title="Переданные материалы" description="Последние переданные версии темпланов и ведомостей." actions={<Link className="button secondary" to="/received-materials">Учебные материалы и оценки</Link>}/><QueryState query={query}>{items=>items.length?<section className="panel account-list">{items.map(item=><Link className="received-row" key={item.id} to={"/received/"+item.id}>
    <span className="guide-icon"><ClipboardList size={20}/></span><div><strong>{item.kind==="plan"?"Тематический план":"Посещаемость · "+item.content.context.topic}</strong><p>{item.content.context.module_name} · {item.author}</p><small>{expiresLabel(item.sent_at)} МСК</small></div><Status variant="success">v{item.version}</Status><ArrowRight size={18}/>
  </Link>)}</section>:<section className="panel"><Empty title="Нет переданных материалов"/></section>}</QueryState></div>;
}
export function ReceivedVersionPage(){
  const {id}=useParams();
  const query=useQuery("/work/received/"+encodeURIComponent(id));
  return <QueryState query={query}>{item=><div className="page">
    <BackLink to="/received">К переданным материалам</BackLink>
    <PageHeading eyebrow="Школа Икс / Переданные материалы" title={item.kind==="plan"?"Тематический план":"Ведомость · "+item.content.context.topic} description={item.content.context.module_name}/>
    <section className="panel journal-context"><Status variant="success">Передано · v{item.version}</Status><p>{item.author} · {expiresLabel(item.sent_at)} МСК</p><p className="small-muted">Неизменяемая версия для сверки. Подтверждение Edu ещё не получено.</p>{item.kind==="attendance"&&<p>{item.content.context.group_name} · {formatDate(item.content.context.date)} · {item.content.context.start_time}–{item.content.context.end_time}</p>}</section>
    <section className="panel journal-roster">{item.content.rows.map(row=><div className="received-row" key={row.row_id} data-received-row={row.row_id}><div>{item.kind==="plan"?<><strong>{row.position}. {row.topic}</strong><p>{row.discipline} · {row.meeting_type} · {row.teacher_name} · {row.hours} ч.</p><p>{row.description}</p></>:<><strong>{row.name}</strong><small>ID {row.row_id}</small></>}</div>{item.kind==="attendance"&&<Status variant={row.status==="present"?"success":"warning"}>{markLabels[row.status]}</Status>}</div>)}</section>
  </div>}</QueryState>;
}
