"""One-time Edu login using the authorized local credential file."""
import getpass
import http.cookiejar
import json
import os
import shlex
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path


BASE = 'https://edu.donstu.ru'
LOCAL = Path(__file__).resolve().parents[1] / '.local'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(opener, path, headers, body=None):
    data = None if body is None else json.dumps(body).encode('utf-8')
    req = urllib.request.Request(BASE + path, data=data, headers=headers)
    with opener.open(req, timeout=20) as response:
        raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError('Ответ авторизации слишком большой')
        return json.loads(raw)


def main():
    LOCAL.mkdir(mode=0o700, exist_ok=True)
    credential_file = LOCAL / 'edu-login.json'
    if credential_file.exists():
        credentials = json.loads(credential_file.read_text(encoding='utf-8'))
    else:
        credentials = {'userName': input('Логин Edu: '), 'password': getpass.getpass('Пароль Edu: ')}
    if not all(isinstance(credentials.get(key), str) and credentials[key].strip() for key in ('userName', 'password')):
        print('Заполните логин и пароль в локальном файле.')
        return 1
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(), urllib.request.HTTPCookieProcessor(jar))
    fingerprint = uuid.uuid4().hex
    headers = {'Accept': 'application/json', 'Content-Type': 'application/json', 'fp': fingerprint}
    settings = request(opener, '/api/auth/settings', headers)
    if settings.get('state') != 1:
        print('Edu не подтвердил получение настроек входа.')
        return 1
    print('HTTPS и настройки входа: успешно.')
    payload = {'userName': credentials['userName'], 'password': credentials['password'],
               'isParent': False, 'fingerprint': fingerprint}
    response = request(opener, '/api/tokenauth', headers, payload)
    outer = response.get('data')
    inner = outer.get('data') if isinstance(outer, dict) else None
    if not isinstance(inner, dict):
        inner = outer if isinstance(outer, dict) else {}
    if inner.get('require2FA'):
        print('Edu требует второй фактор. Необходимо продолжить штатный вход.')
        return 2
    token = inner.get('accessToken')
    if response.get('state') != 1 or not isinstance(token, str) or not token.strip():
        print('Edu не подтвердил вход или потребовал дополнительную проверку.')
        return 1
    authorized = {**headers, 'Authorization': f'Bearer {token}'}
    cookies = '; '.join(f'{cookie.name}={cookie.value}' for cookie in jar if cookie.domain.lstrip('.') == 'edu.donstu.ru')
    if cookies:
        authorized['Cookie'] = cookies
    context = request(opener, '/api/tokenauth', authorized)
    if context.get('state') != 1 or not isinstance(context.get('data'), dict) or not isinstance(context['data'].get('user'), dict):
        print('Токен выдан, но контекст учётной записи не подтверждён.')
        return 1
    user = context['data']['user']
    if not isinstance(user.get('login'), str) or user['login'].casefold() != credentials['userName'].casefold():
        print('Профиль Edu не совпадает с предоставленным логином.')
        return 1
    values = {'EDU_ACCESS_TOKEN': token, 'EDU_EDUCATION_SPACE_ID': '1', 'EDU_FP': fingerprint}
    if cookies:
        values['EDU_COOKIE'] = cookies
    if isinstance(user.get('userID'), (int, str)):
        values['EDU_USER_ID'] = str(user['userID'])
    path = LOCAL / 'edu-session.env'
    temp = LOCAL / f'.edu-session-{uuid.uuid4().hex}.tmp'
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as file:
            for key, value in values.items():
                file.write(f'{key}={shlex.quote(value)}\n')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    print('Вход и контекст учётной записи подтверждены. Сессия сохранена локально.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except urllib.error.HTTPError as error:
        print(f'Edu вернул HTTP {error.code}.')
        sys.exit(1)
    except (urllib.error.URLError, OSError, ValueError, TypeError, AttributeError) as error:
        cause = getattr(error, 'reason', error)
        print(f'Не удалось выполнить запрос: {type(cause).__name__}.')
        sys.exit(1)
