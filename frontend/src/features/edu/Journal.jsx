import { useState } from "react";
import { RefreshCw, UsersRound, ClipboardList } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "../../shared/api";
import { BackLink, Empty, LessonMeta, PageHeading, QueryState, Status } from "../../shared/ui";
import { ReadState } from "./SourceState";

import { useAuth } from "../auth/Auth";

const variants = { present: "success", absent: "warning", online: "success", excused: "neutral", unmarked: "neutral", not_applicable: "neutral", unknown: "warning" };

function JournalContent({ result, onRefresh, from }) {
  const { lesson, data } = result;
  const { user } = useAuth();
  return <div className="page journal-page">
    <BackLink to={from || "/schedule?date=" + lesson.date + "&lesson=" + lesson.id}>К занятию</BackLink>
    <PageHeading eyebrow="Школа Икс / Журнал занятия" title={lesson.topic} description={lesson.module_name} actions={<div className="form-actions"><button className="button secondary" onClick={onRefresh}><RefreshCw size={17} />Обновить журнал</button>{user.role === "teacher" && <Link className="button primary" to={"/lessons/" + lesson.id + "/attendance?from=" + encodeURIComponent(from || "/lessons/" + lesson.id)}>Вести посещаемость</Link>}</div>} />
    <section className="panel journal-context">
      <LessonMeta lesson={lesson} includeDate />
      <ReadState state={result} context={lesson.source_context} />
      <div className="journal-keys"><span>Строка календаря: <strong>{result.rasp_row_id || "Сверка"}</strong></span>{data && <><span>Колонка посещаемости: <strong>{data.attendance_column?.date_id || "Нет колонки"}</strong></span><span>Группа Edu: <strong>{data.group.external_id}</strong></span></>}</div>
    </section>
    {!data ? <section className="panel"><Empty title={result.status === "review" ? "Требуется сверка журнала" : "Журнал пока недоступен"}>{result.error_message || "Повторите чтение позже."}</Empty></section> : <>
      <section className="panel journal-roster">
        <div className="section-heading"><div className="panel-heading"><UsersRound size={21} /><h2>Состав группы · {data.group.name || lesson.group_name}</h2></div><span className="small-muted">{data.students.length} студентов</span></div>
        <div className="journal-readonly"><ClipboardList size={17} />Режим чтения Edu. Локальные отметки ведутся в буфере.</div>
        {(!data.source_allows_edit || data.source_blocked) && <div className="notice info">Источник Edu ограничивает редактирование этой ведомости.</div>}
        <div className="journal-table" role="table" aria-label="Состав группы и отметки">
          <div className="journal-head journal-row" role="row"><span role="columnheader">Студент</span><span role="columnheader">Посещаемость</span>{data.mark_columns.length > 0 && <span role="columnheader">Баллы</span>}</div>
          {data.students.map(student => <div className="journal-row" role="row" key={student.student_id} data-student-id={student.student_id}>
            <div className="journal-student" role="cell"><span className="account-avatar">{student.name[0]}</span><div><strong>{student.name}</strong><small>ID {student.student_id}</small></div></div>
            <div role="cell" className="journal-attendance"><small>Посещаемость</small><Status variant={variants[student.status] || "warning"}>{student.label}</Status></div>
            {data.mark_columns.length > 0 && <div role="cell" className="journal-marks"><small>Баллы</small>{student.marks.map(mark => <span key={mark.date_id} data-mark-column={mark.date_id}>{data.mark_columns.length > 1 && <small>{data.mark_columns.find(c=>c.date_id===mark.date_id)?.label} </small>}{mark.mark ?? "—"}</span>)}</div>}
          </div>)}
        </div>
        {!data.students.length && <Empty title="Состав группы пуст" />}
      </section>
      <section className="panel journal-legend"><h2>Статусы из ответа Edu</h2><div className="chips">{data.status_dictionary.map(item => <Status key={item.value_id} variant={variants[item.status]}>{item.label}</Status>)}<Status>Не отмечено</Status></div>
        <p className="small-muted">«Не отмечено» означает отсутствие сохранённого значения, а прочерк в баллах — пустое поле. Нулевой балл отображается числом 0.</p></section>
    </>}
  </div>;
}

export function JournalPage() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const from = params.get("from");
  const safeFrom = from && (from === "/schedule" || from.startsWith("/schedule?") || from.startsWith("/modules/")) ? from : null;
  const [refreshing, setRefreshing] = useState(false);
  const query = useQuery("/lessons/" + encodeURIComponent(id) + "/journal" + (refreshing ? "?reload=true" : ""));
  return <QueryState query={query}>{data => <JournalContent result={data} from={safeFrom} onRefresh={() => { if (refreshing) query.reload(); else setRefreshing(true); }} />}</QueryState>;
}
