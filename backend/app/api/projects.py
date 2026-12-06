import uuid

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from app.db import SessionLocal
from app.facts import FactsError, clean, validate_edit
from app.models import Job, Project
from app.pipeline.knowledge import render_knowledge_md

router = APIRouter(prefix="/projects", tags=["projects"])

MAX_MD_BYTES = 1024 * 1024
MD_EXTENSIONS = (".md", ".markdown", ".txt")
MAX_NAME = 200


def project_source(p: Project) -> str | None:
    """'form' = file made by the question form, 'uploaded' = user's own file, None = no file yet."""
    if p.facts is not None:
        return "form"
    if p.knowledge_md:
        return "uploaded"
    return None


def project_summary(p: Project) -> dict:
    return {
        "id": str(p.id),
        "name": p.name,
        "source": project_source(p),
        "has_file": bool(p.knowledge_md),
        "pronunciation": p.pronunciation,
        "created_at": p.created_at.isoformat(),
    }


async def last_cta(session, project_id: uuid.UUID, exclude_job: uuid.UUID | None = None) -> dict | None:
    q = (
        select(Job.answers)
        .where(Job.project_id == project_id, Job.answers.is_not(None))
        .order_by(Job.updated_at.desc())
        .limit(1)
    )
    if exclude_job:
        q = q.where(Job.id != exclude_job)
    answers = await session.scalar(q)
    if not answers:
        return None
    return {"cta": answers.get("cta"), "contact": answers.get("contact")}


async def _get_or_404(session, project_id: uuid.UUID) -> Project:
    p = await session.get(Project, project_id)
    if p is None:
        raise HTTPException(404, "Project not found.")
    return p


@router.get("")
async def list_projects() -> list[dict]:
    async with SessionLocal() as session:
        rows = (await session.scalars(
            select(Project).where(Project.hidden.is_(False)).order_by(Project.created_at.desc())
        )).all()  # API jobs' projects are hidden
    return [project_summary(p) for p in rows]


@router.post("", status_code=201)
async def create_project(name: str = Form(""), file: UploadFile | None = File(None)) -> dict:
    name = name.strip()
    if not name:
        raise HTTPException(422, {"message": "Please give the project a name.", "fields": {"name": "Please fill this in."}})
    if len(name) > MAX_NAME:
        raise HTTPException(422, {"message": "That name is too long.", "fields": {"name": f"Keep it under {MAX_NAME} characters."}})

    knowledge_md = None
    if file is not None and file.filename:
        if not file.filename.lower().endswith(MD_EXTENSIONS):
            raise HTTPException(422, {"message": "The project file must be a .md file.", "fields": {"file": "Upload a .md file."}})
        data = await file.read(MAX_MD_BYTES + 1)
        if len(data) > MAX_MD_BYTES:
            raise HTTPException(422, {"message": "The project file is larger than 1 MB.", "fields": {"file": "Max 1 MB."}})
        try:
            knowledge_md = data.decode("utf-8-sig").strip()
        except UnicodeDecodeError:
            raise HTTPException(422, {"message": "The project file isn't readable text (UTF-8).", "fields": {"file": "Save it as UTF-8 text."}})
        if not knowledge_md:
            raise HTTPException(422, {"message": "The project file is empty.", "fields": {"file": "This file is empty."}})

    async with SessionLocal() as session:
        p = Project(name=name, knowledge_md=knowledge_md)
        session.add(p)
        await session.commit()
        await session.refresh(p)
    return project_summary(p)


@router.get("/{project_id}")
async def get_project(project_id: uuid.UUID) -> dict:
    async with SessionLocal() as session:
        p = await _get_or_404(session, project_id)
        cta = await last_cta(session, project_id)
    return {**project_summary(p), "facts": p.facts, "last_cta": cta}


@router.put("/{project_id}/facts")
async def edit_facts(project_id: uuid.UUID, body: dict) -> dict:
    """'Edit project facts' — only for projects whose file came from the form."""
    async with SessionLocal() as session:
        p = await _get_or_404(session, project_id)
        if p.facts is None:
            raise HTTPException(
                409,
                "This project's file was uploaded, so it is kept as is."
                if p.knowledge_md
                else "This project has no saved answers yet.",
            )
        try:
            facts = validate_edit(body.get("facts") or {}, p.facts)
        except FactsError as e:
            raise HTTPException(422, {"message": str(e), "fields": e.fields})
        p.facts = facts
        p.knowledge_md = render_knowledge_md(facts)
        await session.commit()
        cta = await last_cta(session, project_id)
    return {**project_summary(p), "facts": p.facts, "last_cta": cta}


MAX_PRONUNCIATION = 200


@router.put("/{project_id}/pronunciation")
async def set_pronunciation(project_id: uuid.UUID, body: dict) -> dict:
    """Any project, including uploaded-file ones. The project file is not touched."""
    value = clean(body.get("pronunciation"))
    if value and len(value) > MAX_PRONUNCIATION:
        raise HTTPException(
            422,
            {"message": "That's too long.", "fields": {"pronunciation": f"Keep it under {MAX_PRONUNCIATION} characters."}},
        )
    async with SessionLocal() as session:
        p = await _get_or_404(session, project_id)
        p.pronunciation = value
        await session.commit()
    return project_summary(p)


@router.get("/{project_id}/video_generation.md", response_class=PlainTextResponse)
async def download_knowledge(project_id: uuid.UUID) -> PlainTextResponse:
    async with SessionLocal() as session:
        p = await _get_or_404(session, project_id)
    if not p.knowledge_md:
        raise HTTPException(404, "This project has no video_generation.md yet.")
    # Plain text so it opens readable in the browser tab.
    return PlainTextResponse(
        p.knowledge_md,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": 'inline; filename="video_generation.md"'},
    )
