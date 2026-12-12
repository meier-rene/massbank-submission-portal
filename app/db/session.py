from dotenv import load_dotenv

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker, DeclarativeBase


load_dotenv()


from app.db.url import database_url

DATABASE_URL = database_url()


def create_database_engine(url: str):
    sqlite = make_url(url).get_backend_name() == "sqlite"
    connect_args = {"check_same_thread": False, "timeout": 30} if sqlite else {}
    database_engine = create_engine(url, echo=False, pool_pre_ping=True, connect_args=connect_args)

    if sqlite:
        @event.listens_for(database_engine, "connect")
        def enable_foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")

    return database_engine


engine = create_database_engine(DATABASE_URL)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()

    try:
        yield db

    finally:
        db.close()