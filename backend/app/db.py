from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from .config import DATABASE_URL

class Base(DeclarativeBase):
    pass

_is_sqlite = DATABASE_URL.startswith('sqlite')
_engine_kwargs = (
    {'connect_args': {'check_same_thread': False}}
    if _is_sqlite
    else {'pool_size': 10, 'max_overflow': 20, 'pool_recycle': 1800}
)
engine = create_engine(DATABASE_URL, pool_pre_ping=True, **_engine_kwargs)
if DATABASE_URL.startswith('sqlite'):
    @event.listens_for(engine, 'connect')
    def sqlite_fk(conn, _):
        conn.execute('PRAGMA foreign_keys=ON')
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA synchronous=NORMAL')
        conn.execute('PRAGMA busy_timeout=5000')
SessionLocal = sessionmaker(engine, expire_on_commit=False)

# HTTP dependencies use scope='function': commit/rollback before response start.
def get_db():
    with SessionLocal() as db:
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
