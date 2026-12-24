import { useEffect, useState } from "react";
import { BookOpen, CalendarDays, ChevronDown, ClipboardList, FileText, GraduationCap, HelpCircle, Home, LogOut, Menu, UserRoundCog, X, CalendarClock, ArrowLeftRight } from "lucide-react";
import { Link, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "../features/auth/Auth";

const teacherLinks = [
  { to: "/", icon: Home, text: "Главная" },
  { to: "/schedule", icon: CalendarDays, text: "Расписание" },
  { to: "/modules", icon: BookOpen, text: "Мои модули" },
  { to: "/documents", icon: FileText, text: "Документы" },
  { to: "/help?topic=attendance", icon: ClipboardList, text: "Журнал" },
  { to: "/requests", icon: CalendarClock, text: "Заявки" },
  { to: "/help", icon: HelpCircle, text: "Помощь" },
];
const responsibleLinks = [
  { to: "/access", icon: UserRoundCog, text: "Учётные записи" },
  { to: "/schedule", icon: CalendarDays, text: "Расписание" },
  { to: "/modules", icon: BookOpen, text: "Модули" },
  { to: "/requests", icon: CalendarClock, text: "Заявки" },
  { to: "/received", icon: ClipboardList, text: "Переданные материалы" },
  { to: "/transfer", icon: ArrowLeftRight, text: "Сверка и перенос" },
  { to: "/help", icon: HelpCircle, text: "Помощь" },
];

export function Layout() {
  const { user, logout } = useAuth();
  const location = useLocation();
  const [expanded, setExpanded] = useState(false);
  const [profile, setProfile] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { setProfile(false); if (window.innerWidth < 768) setExpanded(false); }, [location.pathname, location.search]);
  const links = user.role === "responsible" ? responsibleLinks : teacherLinks;
  const initials = user.display_name.split(" ").filter(Boolean).slice(0, 2).map((part) => part[0]).join("");
  return <div className={"app-shell" + (expanded ? " menu-expanded" : "")}>
    <header className="topbar">
      <button className="menu-button" aria-expanded={expanded} aria-controls="main-navigation" aria-label={expanded ? "Свернуть меню" : "Раскрыть меню"} onClick={() => setExpanded(!expanded)}>{expanded ? <X size={22} /> : <Menu size={22} />}</button>
      <span className="brand-mark"><GraduationCap size={24} /></span><strong className="header-title">Личный кабинет</strong>
      <span className="header-divider" /><span className="header-school">Школа Икс</span>
      <span className="demo-indicator"><span />{user.read_source === "edu" ? "Чтение Edu" : "Демо"}</span>
      <div className="profile-area">
        <button className="profile-button" onClick={() => setProfile(!profile)} aria-expanded={profile} aria-label="Меню профиля"><span className="avatar">{initials}</span><span className="profile-name">{user.display_name}</span><ChevronDown size={15} /></button>
        {profile && <div className="profile-popover"><strong>{user.display_name}</strong><span className="muted">{user.login}</span><span className="profile-role">{user.role === "responsible" ? "Ответственный" : "Приглашённый преподаватель"}</span><button className="button secondary" onClick={async () => { try { await logout(); } catch (err) { setError(err.message); } }}><LogOut size={17} />Выйти</button></div>}
      </div>
    </header>
    {expanded && <button className="nav-scrim" aria-label="Закрыть меню" onClick={() => setExpanded(false)} />}
    <aside id="main-navigation" className="sidebar"><nav aria-label="Основная навигация">
      {links.map(({ to, icon: Icon, text }) => {
        const [path, search] = to.split("?");
        const active = location.pathname === path && (search ? location.search === "?" + search : path !== "/help" || !location.search);
        return <Link key={to} to={to} title={text} aria-label={text} aria-current={active ? "page" : undefined} className={active ? "nav-link active" : "nav-link"}><Icon size={21} strokeWidth={1.8} /><span>{text}</span></Link>;
      })}
    </nav></aside>
    <div className="main-column"><main className="main-content">{error && <div className="notice error" role="alert">{error}</div>}<Outlet /></main><footer className="footer"><span>ДГТУ / Школа Икс</span><span>Edu Buffer · Временный доступ</span></footer></div>
  </div>;
}
