import os
import logging
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, declarative_base
from backend.app.config import settings

logger = logging.getLogger(__name__)

# Ensure data directory exists
data_dir = os.path.dirname(settings.DATABASE_URL.replace("sqlite:///", ""))
if data_dir and not os.path.exists(data_dir):
    os.makedirs(data_dir, exist_ok=True)

engine = create_engine(
    settings.DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in settings.DATABASE_URL else {}
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def run_idempotent_migrations() -> None:
    """Tiny SQLite ALTER TABLE migrations for columns added after the schema's
    first release. Idempotent: checks information_schema/pragma before altering.

    Currently: soil_observations.source (data-provenance column, Batch 3).
    Pre-existing rows keep NULL/SENSOR semantics (nullable column, app-level
    default SOURCE_SENSOR) — no backfill needed for correctness.
    """
    with engine.connect() as conn:
        if "sqlite" in settings.DATABASE_URL:
            cols = [
                row[1] for row in conn.execute(text("PRAGMA table_info(soil_observations)"))
            ]
            if cols and "source" not in cols:
                conn.execute(text(
                    "ALTER TABLE soil_observations ADD COLUMN source VARCHAR(20)"
                ))
                conn.commit()
                logger.info("Migration applied: soil_observations.source column added.")
        else:
            inspector = inspect(engine)
            if inspector.has_table("soil_observations"):
                cols = {c["name"] for c in inspector.get_columns("soil_observations")}
                if "source" not in cols:
                    conn.execute(text(
                        "ALTER TABLE soil_observations ADD COLUMN source VARCHAR(20)"
                    ))
                    conn.commit()
                    logger.info("Migration applied: soil_observations.source column added.")
