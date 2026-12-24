#!/usr/bin/env python3
"""Local operator controls for incident response and responsible account renewal."""
import argparse
import getpass
import os
import sys
from pathlib import Path

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.domain.security import hash_password


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("fixture", "edu"))
    parser.add_argument("action", choices=("revoke-sessions", "renew-responsible"))
    args = parser.parse_args()
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        parser.error("Укажите DATABASE_URL")
    password_hash = None
    if args.action == "renew-responsible":
        password = getpass.getpass("Новый пароль ответственного (от 16 символов): ")
        if not 16 <= len(password) <= 128 or password != getpass.getpass("Повторите пароль: "):
            parser.error("Пароль слишком короткий или не совпадает")
        password_hash = hash_password(password)
    try:
        with psycopg.connect(dsn, connect_timeout=5) as conn:
            stored, = conn.execute("SELECT mode FROM deployment_source").fetchone()
            if stored != args.mode:
                raise RuntimeError("Режим базы не совпадает")
            if args.action == "renew-responsible":
                login = "responsible.local" if args.mode == "edu" else "responsible.demo"
                account = conn.execute("""UPDATE accounts SET password_hash=%s,expires_at=now()+interval '30 days',revoked_at=NULL
                                           WHERE login=%s AND role='responsible' RETURNING id""", (password_hash, login)).fetchone()
                if account is None:
                    raise RuntimeError("Учётная запись ответственного отсутствует")
                conn.execute("DELETE FROM sessions WHERE account_id=%s", account)
                conn.execute("DELETE FROM login_attempt_limits")
                conn.execute("INSERT INTO access_audit(operator_name,account_id,action) VALUES (%s,%s,'renewed_by_operator')",
                             (getpass.getuser(), account[0]))
                print("Пароль обновлён, срок продлён на 30 дней, прежние сессии отозваны")
            else:
                conn.execute("""INSERT INTO access_audit(operator_name,account_id,action)
                                SELECT %s,account_id,'sessions_revoked_by_operator' FROM sessions GROUP BY account_id""",
                             (getpass.getuser(),))
                count = conn.execute("DELETE FROM sessions").rowcount
                print(f"Отозвано сессий: {count}")
    except (RuntimeError, psycopg.Error) as error:
        print(str(error) if isinstance(error, RuntimeError) else "Ошибка базы данных")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
