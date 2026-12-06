"""Database tables, as listed in BUILD_SPEC.md → Database tables.

All five tables exist from Phase 1 so the schema is settled early;
Phase 1 only reads and writes `jobs` and `job_events`.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class JobState:
    UPLOADED = "uploaded"
    AWAITING_INPUTS = "awaiting_inputs"
    GENERATING = "generating"
    REVIEW = "review"
    READY_TO_MERGE = "ready_to_merge"  # Phase 5: a voicing was chosen with Proceed
    QUEUED = "queued"  # Change 1: an API job waiting for a free slot
    CANCELLED = "cancelled"  # Change 1: an API job cancelled by its caller
    PREVIEW_READY = "preview_ready"  # API preview mode: script + audio ready, waiting for approve/regenerate
    MERGING = "merging"
    DONE = "done"
    FAILED = "failed"


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(Text)
    knowledge_md: Mapped[str | None] = mapped_column(Text)
    # Raw question-form answers. Set only for projects whose file was made by the form;
    # NULL with knowledge_md set means the file was uploaded.
    facts: Mapped[dict | None] = mapped_column(JSONB)
    # Uploaded files only: which of the 5 required facts the file has ({hash, found, missing}),
    # and answers the marketer added for the missing ones. The uploaded file itself never changes.
    file_check: Mapped[dict | None] = mapped_column(JSONB)
    supplement_facts: Mapped[dict | None] = mapped_column(JSONB)
    # How to pronounce the project name: a project setting, never written into the file.
    pronunciation: Mapped[str | None] = mapped_column(Text)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)  # Change 1: per-API-job project, not listed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("projects.id", ondelete="SET NULL")
    )
    video_path: Mapped[str] = mapped_column(Text)
    original_filename: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    duration_s: Mapped[float | None] = mapped_column(Float)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    has_audio: Mapped[bool | None] = mapped_column(Boolean)
    icp: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(Text)
    answers: Mapped[dict | None] = mapped_column(JSONB)
    scenes: Mapped[list | None] = mapped_column(JSONB)
    state: Mapped[str] = mapped_column(Text, default=JobState.UPLOADED)
    error: Mapped[str | None] = mapped_column(Text)
    # Phase 5: the exact voicing chosen with Proceed, and whether a red-flag warning was accepted.
    chosen_voicing_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("voicings.id", ondelete="SET NULL", use_alter=True))
    red_flags_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    # Phase 6 cleanup: set when the job's files were deleted (database records are kept).
    files_removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Change 1: jobs created through the API (view-only in the console).
    source: Mapped[str] = mapped_column(Text, default="console")  # console | api
    api_client: Mapped[str | None] = mapped_column(Text)  # caller name from API_KEYS
    client_reference: Mapped[str | None] = mapped_column(Text)
    request: Mapped[dict | None] = mapped_column(JSONB)  # the original JSON request
    callback_url: Mapped[str | None] = mapped_column(Text)
    voice_override: Mapped[str | None] = mapped_column(Text)
    keep_original_audio: Mapped[bool] = mapped_column(Boolean, default=True)
    instruction: Mapped[str | None] = mapped_column(Text)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    queue_position: Mapped[int | None] = mapped_column(Integer)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(Text)
    warnings: Mapped[list | None] = mapped_column(JSONB)
    # Change 2: "reel" (story-first, one voice take, music) or "synced" (line-by-line, Phases 3–6).
    style: Mapped[str] = mapped_column(Text, default="synced")
    # Change 2: "auto" | "none" | {"mood": "<mood id>"} (None = the style's default).
    music_request: Mapped[dict | str | None] = mapped_column(JSONB)
    # Mood question: "auto" or a mood id from prompts/moods.json.
    mood: Mapped[str] = mapped_column(Text, default="auto")
    # API Hinglish jobs: "spoken" (Devanagari mix, default) or "spoken_roman" (All Roman, only if asked).
    hinglish_form: Mapped[str | None] = mapped_column(Text)
    # API: "preview" stops at preview_ready until approve; null/"final" runs to the finished video.
    mode: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ScriptVersion(Base):
    __tablename__ = "script_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    instruction: Mapped[str | None] = mapped_column(Text)
    script: Mapped[dict | None] = mapped_column(JSONB)
    wav_path: Mapped[str | None] = mapped_column(Text)
    mp3_path: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class JobEvent(Base):
    __tablename__ = "job_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), index=True
    )
    stage: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)  # started | done | failed
    message: Mapped[str] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    percent: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AICall(Base):
    """Every OpenRouter call, with its cost (not in the spec's table list; added for cost logging)."""

    __tablename__ = "ai_calls"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int | None] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)  # file_check | scenes | script
    model: Mapped[str] = mapped_column(Text)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    generation_id: Mapped[str | None] = mapped_column(Text)
    ms: Mapped[int] = mapped_column(Integer, default=0)
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Voicing(Base):
    """One voiced audio track: script version × voice × spoken form ("spoken" or "spoken_roman").
    `segments` holds per-line timing results and the final (possibly rewritten) wording,
    so the script shown always matches this audio."""

    __tablename__ = "voicings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer)
    voice: Mapped[str] = mapped_column(Text)
    form: Mapped[str] = mapped_column(Text)  # spoken | spoken_roman
    status: Mapped[str] = mapped_column(Text, default="running")  # running | done | failed
    error: Mapped[str | None] = mapped_column(Text)
    segments: Mapped[list | None] = mapped_column(JSONB)
    wav_path: Mapped[str | None] = mapped_column(Text)
    mp3_path: Mapped[str | None] = mapped_column(Text)
    duration_s: Mapped[float | None] = mapped_column(Float)
    # Any line still too long after every fix was faded out at its slot end (Phase 5 warns before Proceed).
    has_red_flags: Mapped[bool] = mapped_column(Boolean, default=False)
    cost_usd: Mapped[float | None] = mapped_column(Float)
    # Phase 5 line regenerate: the voicing this one was made from, and what changed.
    based_on_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("voicings.id", ondelete="SET NULL"))
    note: Mapped[str | None] = mapped_column(Text)
    # Change 2: "reel" voicings are one take plus music; `music` holds the track, brief and file paths.
    style: Mapped[str] = mapped_column(Text, default="synced")
    music: Mapped[dict | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Output(Base):
    """One merged video (Phase 6). Merging again adds a row; earlier outputs stay available."""

    __tablename__ = "outputs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), index=True
    )
    voicing_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("voicings.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer)
    voice: Mapped[str] = mapped_column(Text)
    form: Mapped[str] = mapped_column(Text)
    keep_original_audio: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(Text, default="running")
    video_mode: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    file_base: Mapped[str] = mapped_column(Text)
    path: Mapped[str | None] = mapped_column(Text)
    duration_s: Mapped[float | None] = mapped_column(Float)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Upload(Base):
    """Change 1: a video uploaded with POST /v1/uploads, used once by a request (upload_id)."""

    __tablename__ = "uploads"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    api_client: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(Text)
    original_filename: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    used_by_job: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    api_client: Mapped[str] = mapped_column(Text, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    request_hash: Mapped[str] = mapped_column(Text)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    event: Mapped[str] = mapped_column(Text)
    version: Mapped[int | None] = mapped_column(Integer)
    attempt: Mapped[int] = mapped_column(Integer)
    url: Mapped[str] = mapped_column(Text)
    status_code: Mapped[int | None] = mapped_column(Integer)
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class VoiceRate(Base):
    __tablename__ = "voice_rates"

    language: Mapped[str] = mapped_column(Text, primary_key=True)
    voice: Mapped[str] = mapped_column(Text, primary_key=True)
    avg_words_per_s: Mapped[float] = mapped_column(Float)
    samples: Mapped[int] = mapped_column(Integer, default=0)
