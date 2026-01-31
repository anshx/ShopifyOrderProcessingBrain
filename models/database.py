import json
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, Integer, String, Text, create_engine
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from config import DATABASE_PATH

Base = declarative_base()


class IntelReportDB(Base):
    """SQLite model for storing intel reports."""
    __tablename__ = "intel_reports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    store_url = Column(String(255), nullable=False)
    collected_at = Column(DateTime, default=datetime.utcnow)
    report_json = Column(Text, nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "store_url": self.store_url,
            "collected_at": self.collected_at.isoformat() if self.collected_at else None,
            "report": json.loads(self.report_json) if self.report_json else None,
        }


class WorkflowDB(Base):
    """SQLite model for storing merchant workflows."""
    __tablename__ = "workflows"

    id = Column(Integer, primary_key=True, autoincrement=True)
    store_url = Column(String(255), nullable=False)
    order_type = Column(String(50), nullable=False)
    workflow_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "store_url": self.store_url,
            "order_type": self.order_type,
            "workflow": json.loads(self.workflow_json) if self.workflow_json else None,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class QuestionResponseDB(Base):
    """SQLite model for storing Q&A responses."""
    __tablename__ = "question_responses"

    id = Column(Integer, primary_key=True, autoincrement=True)
    store_url = Column(String(255), nullable=False)
    question_id = Column(String(100), nullable=False)
    selected_options = Column(Text, nullable=False)  # JSON array
    custom_text = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


_engine: Optional[object] = None
_SessionLocal: Optional[sessionmaker] = None


def init_db(database_path: Optional[str] = None) -> None:
    """Initialize the database and create tables."""
    global _engine, _SessionLocal

    path = database_path or DATABASE_PATH
    _engine = create_engine(f"sqlite:///{path}", echo=False)
    _SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=_engine)

    Base.metadata.create_all(bind=_engine)


def get_session() -> Session:
    """Get a database session."""
    global _SessionLocal

    if _SessionLocal is None:
        init_db()

    return _SessionLocal()


def save_intel_report(store_url: str, report_json: str) -> int:
    """Save an intel report to the database."""
    session = get_session()
    try:
        report = IntelReportDB(store_url=store_url, report_json=report_json)
        session.add(report)
        session.commit()
        return report.id
    finally:
        session.close()


def get_latest_intel_report(store_url: str) -> Optional[IntelReportDB]:
    """Get the latest intel report for a store."""
    session = get_session()
    try:
        return (
            session.query(IntelReportDB)
            .filter(IntelReportDB.store_url == store_url)
            .order_by(IntelReportDB.collected_at.desc())
            .first()
        )
    finally:
        session.close()


def save_workflow(store_url: str, order_type: str, workflow_json: str) -> int:
    """Save a workflow to the database."""
    session = get_session()
    try:
        # Update existing or create new
        existing = (
            session.query(WorkflowDB)
            .filter(WorkflowDB.store_url == store_url, WorkflowDB.order_type == order_type)
            .first()
        )

        if existing:
            existing.workflow_json = workflow_json
            existing.updated_at = datetime.utcnow()
            session.commit()
            return existing.id
        else:
            workflow = WorkflowDB(
                store_url=store_url, order_type=order_type, workflow_json=workflow_json
            )
            session.add(workflow)
            session.commit()
            return workflow.id
    finally:
        session.close()


def save_question_response(
    store_url: str, question_id: str, selected_options: list, custom_text: Optional[str] = None
) -> int:
    """Save a question response."""
    session = get_session()
    try:
        response = QuestionResponseDB(
            store_url=store_url,
            question_id=question_id,
            selected_options=json.dumps(selected_options),
            custom_text=custom_text,
        )
        session.add(response)
        session.commit()
        return response.id
    finally:
        session.close()
