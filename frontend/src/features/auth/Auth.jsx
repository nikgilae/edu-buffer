import { createContext, useContext, useEffect, useRef, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { ArrowRight, Eye, EyeOff, GraduationCap, HelpCircle, LockKeyhole } from "lucide-react";
import { api } from "../../shared/api";

const AuthContext = createContext(null);
export const useAuth = () => useContext(AuthContext);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(undefined);
  const [message, setMessage] = useState("");
  const revision = useRef(0);
  async function refresh() {
    const current = ++revision.current;
    try {
      const account = await api("/auth/me", { handleAuth: false });
      if (current === revision.current) setUser(account);
    } catch (error) {
      if (current !== revision.current) return;
      setUser(null);
      if (error.status !== 401) setMessage("Не удалось связаться с сервером. Попробуйте войти снова.");
    }
  }
  useEffect(() => {
    refresh();
    const onRequired = (event) => {
      revision.current++;
      setUser(null);
      setMessage(event.detail || "Сессия завершена. Обратитесь к Даниилу.");
    };
    const focus = () => { if (document.visibilityState === "visible") refresh(); };
    window.addEventListener("edu-auth-required", onRequired);
    document.addEventListener("visibilitychange", focus);
    return () => {
      window.removeEventListener("edu-auth-required", onRequired);
      document.removeEventListener("visibilitychange", focus);
    };
  }, []);
  const login = async (form) => {
    revision.current++;
    const account = await api("/auth/login", { method: "POST", body: form, handleAuth: false });
    revision.current++;
    setMessage("");
    setUser(account);
    return account;
  };
  const logout = async () => {
    await api("/auth/logout", { method: "POST", handleAuth: false });
    revision.current++;
    setMessage("");
    setUser(null);
  };
  return <AuthContext.Provider value={{ user, login, logout, message }}>{children}</AuthContext.Provider>;
}

export function LoginPage() {
  const { user, login, message } = useAuth();
  const navigate = useNavigate();
  const [form, setForm] = useState({ login: "", password: "" });
  const [visible, setVisible] = useState(false);
  const [error, setError] = useState("");
  const [expired, setExpired] = useState(false);
  const [busy, setBusy] = useState(false);
  const [help, setHelp] = useState(false);
  if (user) return <Navigate replace to={user.role === "responsible" ? "/access" : "/"} />;
  async function submit(event) {
    event.preventDefault();
    setBusy(true); setError("");
    try {
      const account = await login(form);
      navigate(account.role === "responsible" ? "/access" : "/", { replace: true });
    } catch (err) { setError(err.message); setExpired(err.status === 403); }
    finally { setBusy(false); }
  }
  return <div className="login-layout">
    <header className="topbar login-top"><span className="brand-mark"><GraduationCap size={24} /></span><strong>Личный кабинет</strong><span className="topbar-context">Школа Икс · ДГТУ</span></header>
    <main className="login-main">
      <section className="login-card">
        <div className="login-icon"><LockKeyhole size={25} /></div>
        <div className="eyebrow">Школа Икс · Edu Buffer</div>
        <h1>Временный вход</h1>
        <p className="muted">Введите данные, которые выдал Даниил.</p>
        {expired ? <div className="expired-access"><div className="notice error" role="alert">{error}</div><button className="button secondary" onClick={() => { setExpired(false); setError(""); setForm({ login: "", password: "" }); }}>Войти с другими данными</button></div> : <form onSubmit={submit}>
          <label>Логин <input autoComplete="username" value={form.login} onChange={(e) => setForm({ ...form, login: e.target.value })} required placeholder="Ваш логин" /></label>
          <label>Пароль <div className="password-control"><input type={visible ? "text" : "password"} autoComplete="current-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required placeholder="Ваш пароль" /><button type="button" className="icon-button" aria-label={visible ? "Скрыть пароль" : "Показать пароль"} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={19} /> : <Eye size={19} />}</button></div></label>
          {(error || message) && <div role="alert" className="notice error">{error || message}</div>}
          <button className="button primary login-submit" disabled={busy}>{busy ? "Вход…" : "Войти в личный кабинет"}<ArrowRight size={18} /></button>
        </form>}
        <button type="button" className="text-button login-help" onClick={() => setHelp(!help)}><HelpCircle size={17} />Помощь со входом</button>
        {help && <p className="help-note">Обратитесь к Даниилу Балябину, который выдаёт и продлевает временный доступ.</p>}
      </section>
      <div className="login-demo">Edu Buffer · Временный кабинет</div>
    </main>
    <footer className="footer"><span>ДГТУ / Школа Икс</span><span>Временный доступ</span></footer>
  </div>;
}

export function RequireAuth({ children, responsible = false }) {
  const { user } = useAuth();
  const location = useLocation();
  if (user === undefined) return <div className="loading full">Проверяем доступ…</div>;
  if (!user) return <Navigate replace to="/login" state={{ from: location.pathname }} />;
  if (responsible && user.role !== "responsible") return <Navigate replace to="/" />;
  return children;
}
