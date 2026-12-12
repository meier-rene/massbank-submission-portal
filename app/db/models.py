import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


def utc_now():
    return datetime.now(timezone.utc)


class SubmissionStatus(str, enum.Enum):
    uploaded = "uploaded"
    precheck_running = "precheck_running"
    precheck_failed = "precheck_failed"
    precheck_passed = "precheck_passed"
    records_created_running = "records_created_running"
    records_created_passed = "records_created_passed"
    records_created_failed = "records_created_failed"
    validation_pending = "validation_pending"
    validation_running = "validation_running"
    validation_failed = "validation_failed"
    validation_passed = "validation_passed"
    ready_for_github = "ready_for_github"
    github_pending = "github_pending"
    github_failed = "github_failed"
    github_passed = "github_passed"
    completed = "completed"


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)

    github_username: Mapped[str] = mapped_column(String(255), nullable=False)
    contributor: Mapped[str] = mapped_column(String(255), nullable=False)

    authors: Mapped[str | None] = mapped_column(Text)
    license: Mapped[str | None] = mapped_column(String(100))
    copyright: Mapped[str | None] = mapped_column(Text)
    publication: Mapped[str | None] = mapped_column(Text)
    project: Mapped[str | None] = mapped_column(Text)
    submission_notes: Mapped[str | None] = mapped_column(Text)
    contact_email: Mapped[str | None] = mapped_column(String(255))
    instrument_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    instrument_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ionization_method: Mapped[str | None] = mapped_column(String(255), nullable=True)
    fragmentation_mode: Mapped[str | None] = mapped_column(String(255), nullable=True)

    column_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    flow_gradient: Mapped[str | None] = mapped_column(Text, nullable=True)
    flow_rate: Mapped[str | None] = mapped_column(String(255), nullable=True)
    solvent_a: Mapped[str | None] = mapped_column(Text, nullable=True)
    solvent_b: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        default=SubmissionStatus.uploaded.value,
    )

    current_step: Mapped[str] = mapped_column(String(255), nullable=False, default="Uploaded")
    progress_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    validation_log: Mapped[str | None] = mapped_column(
    Text,
    nullable=True,
    )

    validation_summary: Mapped[list | None] = mapped_column(JSON, nullable=True)
    precheck_errors: Mapped[list | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)

    uploaded_files: Mapped[list["UploadedFile"]] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan",
    )

    generated_records: Mapped[list["GeneratedRecord"]] = relationship(
        back_populates="submission",
        cascade="all, delete-orphan",
    )


class UploadedFile(Base):
    __tablename__ = "uploaded_files"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)

    submission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
    )

    original_filename: Mapped[str] = mapped_column(String(500), nullable=False)
    stored_path: Mapped[str] = mapped_column(Text, nullable=False)
    file_type: Mapped[str] = mapped_column(String(50), nullable=False, default="csv")
    
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    submission: Mapped["Submission"] = relationship(back_populates="uploaded_files")


class GeneratedRecord(Base):
    __tablename__ = "generated_records"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)

    submission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("submissions.id", ondelete="CASCADE"),
        nullable=False,
    )

    accession: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    validation_status: Mapped[str | None] = mapped_column(String(100))
    validation_log: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    submission: Mapped["Submission"] = relationship(back_populates="generated_records")


class PubChemCache(Base):
    __tablename__ = "pubchem_cache"

    inchikey: Mapped[str] = mapped_column(String(100), primary_key=True)

    formula: Mapped[str | None] = mapped_column(String(255))
    exact_mass: Mapped[str | None] = mapped_column(String(255))
    synonyms: Mapped[list | None] = mapped_column(JSON)
    raw_response: Mapped[dict | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class ContributorCache(Base):
    __tablename__ = "contributor_cache"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    source: Mapped[str] = mapped_column(String(255), nullable=False)
    contributors: Mapped[list] = mapped_column(JSON, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class PortalSession(Base):
    """Server-side login session.

    The browser cookie only holds a random session ID. Here we keep a SHA-256
    hash of that ID (so a database copy can't be used to hijack sessions) and
    the user's GitHub token, encrypted with TOKEN_ENCRYPTION_KEY.
    """

    __tablename__ = "portal_sessions"

    id_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    github_username: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    encrypted_token: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
