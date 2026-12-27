import os
from urllib.parse import quote, urlsplit, urlunsplit
from cryptography.fernet import Fernet


def _resolve_redis_url() -> str:
    raw = os.getenv('REDIS_URL', 'redis://localhost:6379/0')
    password = os.getenv('REDIS_PASSWORD', '')
    if not password:
        return raw
    parsed = urlsplit(raw)
    if '@' in parsed.netloc:
        return raw
    netloc = f':{quote(password, safe="")}@{parsed.netloc}'
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite:///./dev.db')
REDIS_URL = _resolve_redis_url()
APP_ORIGIN = os.getenv('APP_ORIGIN', 'http://localhost:3000').rstrip('/')
ALLOW_REGISTRATION = os.getenv('ALLOW_REGISTRATION', 'false').strip().lower() == 'true'
ENABLE_API_DOCS = os.getenv('ENABLE_API_DOCS', 'false').strip().lower() == 'true'
TRUSTED_PROXY_IPS = os.getenv('TRUSTED_PROXY_IPS', '127.0.0.1,172.16.0.0/12').strip()
AI_PRIVATE_ENDPOINTS = os.getenv('AI_PRIVATE_ENDPOINTS', 'auto').strip().lower()
if AI_PRIVATE_ENDPOINTS not in ('auto', 'allow', 'strict'):
    AI_PRIVATE_ENDPOINTS = 'auto'
AI_ALLOWED_HOSTS = frozenset(
    entry.strip().lower()
    for entry in os.getenv('AI_ALLOWED_HOSTS', '').split(',')
    if entry.strip()
)
COOKIE_SECURE = os.getenv('COOKIE_SECURE', 'true') == 'true'
EXTERNAL_AI_ENABLED = os.getenv('EXTERNAL_AI_ENABLED', 'false') == 'true'
OLLAMA_URL = os.getenv('OLLAMA_URL', 'http://ollama:11434/v1')
COMPATIBLE_URL = os.getenv('COMPATIBLE_URL', '')

def cipher():
    key = os.getenv('ENCRYPTION_KEY')
    if not key:
        raise RuntimeError('ENCRYPTION_KEY must be configured')
    return Fernet(key.encode())

# SMTP is explicit opt-in; credentials stay in the backend environment.
MAIL_ENABLED = os.getenv('MAIL_ENABLED','false').strip().lower() == 'true'
SMTP_HOST = os.getenv('SMTP_HOST','')
SMTP_PORT = int(os.getenv('SMTP_PORT','587'))
SMTP_SECURITY = os.getenv('SMTP_SECURITY','starttls')
SMTP_USERNAME = os.getenv('SMTP_USERNAME','')
SMTP_PASSWORD = os.getenv('SMTP_PASSWORD','')
SMTP_FROM = os.getenv('SMTP_FROM','')
