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
    """Idempotent ALTER TABLE migrations for columns added after initial schema release."""
    migrations = {
        "soil_observations": [("source", "VARCHAR(20)")],
        "field_position_events": [
            ("gps_fix", "VARCHAR(20)"),
            ("horizontal_accuracy_m", "FLOAT"),
        ],
        "field_pest_observations": [
            ("crop_variety", "VARCHAR(100)"),
            ("photo_url", "VARCHAR(512)"),
            ("diagnosis_status", "VARCHAR(40)"),
            ("jurisdiction", "VARCHAR(200)"),
            ("label_requirements", "VARCHAR(500)"),
            ("treatment_restrictions", "VARCHAR(500)"),
            ("documented_dosage", "VARCHAR(255)"),
        ],
    }
    with engine.connect() as conn:
        is_sqlite = "sqlite" in settings.DATABASE_URL
        inspector = None if is_sqlite else inspect(engine)
        for table, columns in migrations.items():
            if is_sqlite:
                existing = [row[1] for row in conn.execute(text(f"PRAGMA table_info({table})"))]
            else:
                if not inspector.has_table(table):
                    continue
                existing = [c["name"] for c in inspector.get_columns(table)]
            if not existing:
                continue
            for col_name, col_type in columns:
                if col_name not in existing:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}"))
                    conn.commit()
                    logger.info(f"Migration applied: {table}.{col_name} column added.")
