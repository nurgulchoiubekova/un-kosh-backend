from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, inspect, text
from sqlalchemy.orm import Session

from app.audio_utils import is_ffmpeg_available, save_and_normalize_upload
from app.database import Base, IS_SQLITE, SessionLocal, engine, get_db
from app.models import ALLOWED_CATEGORIES, CATEGORY_POINTS, STATUS_LABELS, Prompt, Recording, User, utc_now
from app.schemas import (
    DepartmentLeaderboardEntry,
    HealthResponse,
    LeaderboardResponse,
    PlatformSummary,
    PromptBulkCreate,
    PromptBulkCreateResponse,
    PromptCreate,
    PromptDeleteResponse,
    PromptOut,
    RecordingOut,
    RecordingReviewUpdate,
    UserLeaderboardEntry,
)

UPLOAD_ROOT = Path(os.getenv("UPLOAD_DIR", "uploads")).resolve()
(UPLOAD_ROOT / "wav").mkdir(parents=True, exist_ok=True)

PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
RAW_CORS_ORIGINS = os.getenv("CORS_ORIGINS", "*").strip()
CORS_ORIGINS = ["*"] if RAW_CORS_ORIGINS == "*" else [o.strip() for o in RAW_CORS_ORIGINS.split(",") if o.strip()]

# 20 realistic Kyrgyz banking & daily phrases (10 STT short commands + 10 TTS full sentences)
INITIAL_PROMPTS: List[Dict[str, str]] = [
    # --- 10 STT Short Commands ---
    {
        "category": "STT",
        "domain": "banking",
        "text": "Менин балансым канча?",
        "hint": "Кыска үн буйругу — эсептеги калдыкты текшерүү",
    },
    {
        "category": "STT",
        "domain": "banking",
        "text": "Телефон номери боюнча беш жүз сом котор.",
        "hint": "Кыска үн буйругу — акча которуу",
    },
    {
        "category": "STT",
        "domain": "banking",
        "text": "Акыркы операциялардын тарыхын көрсөт.",
        "hint": "Кыска үн буйругу — төлөмдөр тарыхы",
    },
    {
        "category": "STT",
        "domain": "banking",
        "text": "Картамды убактылуу бөгөттөп койчу.",
        "hint": "Кыска үн буйругу — коопсуздук",
    },
    {
        "category": "STT",
        "domain": "banking",
        "text": "Электр энергиясына төлөм жүргүзүү.",
        "hint": "Кыска үн буйругу — коммуналдык төлөм",
    },
    {
        "category": "STT",
        "domain": "banking",
        "text": "Насыя боюнча кийинки төлөм качан?",
        "hint": "Кыска үн буйругу — кредит графиги",
    },
    {
        "category": "STT",
        "domain": "banking",
        "text": "Жакынкы банкомат кайсы жерде жайгашкан?",
        "hint": "Кыска үн буйругу — банкомат издөө",
    },
    {
        "category": "STT",
        "domain": "banking",
        "text": "Бүгүнкү доллар менен евронун курсу кандай?",
        "hint": "Кыска үн буйругу — валюта курсу",
    },
    {
        "category": "STT",
        "domain": "daily",
        "text": "Мобилдик балансты эки жүз сомго толукта.",
        "hint": "Күнүмдүк буйрук — уюлдук байланыш",
    },
    {
        "category": "STT",
        "domain": "daily",
        "text": "Бүгүн Бишкекте аба ырайы кандай болот?",
        "hint": "Күнүмдүк буйрук — аба ырайы",
    },
    # --- 10 TTS Full Sentences ---
    {
        "category": "TTS",
        "domain": "banking",
        "text": "Саламатсызбы! Сизди МБАНКтын үн жардамчысы тосуп алат, сизге кандай жардам бере алам?",
        "hint": "Жылуу жана так интонация менен окуңуз",
    },
    {
        "category": "TTS",
        "domain": "banking",
        "text": "Которуу ийгиликтүү аткарылды, каражат алуучунун эсебине бир нече секунданын ичинде түшөт.",
        "hint": "Ишенимдүү жана салмактуу темпте окуңуз",
    },
    {
        "category": "TTS",
        "domain": "banking",
        "text": "Коопсуздук максатында СМС аркылуу келген бир жолку тастыктоо кодун эч кимге айтпаңыз.",
        "hint": "Эскертүү иретинде даана окуңуз",
    },
    {
        "category": "TTS",
        "domain": "banking",
        "text": "Сиздин эсебиңизде жетиштүү каражат жок, сураныч, балансты толуктап кайра аракет кылыңыз.",
        "hint": "Сылык маалыматтык интонация",
    },
    {
        "category": "TTS",
        "domain": "banking",
        "text": "Урматтуу кардар, насыя боюнча айлык төлөмдү ушул жуманын жума күнүнө чейин төгүүнү унутпаңыз.",
        "hint": "Расмий жана сылык эскертүү",
    },
    {
        "category": "TTS",
        "domain": "banking",
        "text": "Коммуналдык кызматтар жана интернет үчүн төлөмдөрдү МБАНК тиркемесинен комиссиясыз төлөй аласыз.",
        "hint": "Табигый баяндоо интонациясы",
    },
    {
        "category": "TTS",
        "domain": "banking",
        "text": "Сиздин жаңы банктык картаңыз даяр болду, аны өзүңүз тандаган филиалдан паспортуңуз менен алып кетсеңиз болот.",
        "hint": "Үтүрлөрдөн кыска тыным жасап окуңуз",
    },
    {
        "category": "TTS",
        "domain": "banking",
        "text": "Эгер бул операцияны сиз аткарбаган болсоңуз, дароо биздин күнү-түнү иштеген байланыш борборубузга чалыңыз.",
        "hint": "Маанилүү коопсуздук билдирүүсү",
    },
    {
        "category": "TTS",
        "domain": "daily",
        "text": "Кыргыз тилиндеги үн технологияларын өнүктүрүүгө кошкон баалуу салымыңыз үчүн чоң рахмат!",
        "hint": "Ыраазычылык сезими менен жагымдуу окуңуз",
    },
    {
        "category": "TTS",
        "domain": "daily",
        "text": "Күнүңүз ийгиликтүү өтсүн! Кошумча суроолоруңуз болсо, каалаган убакта кайрылсаңыз болот.",
        "hint": "Жылуу коштошуу интонациясы",
    },
]


def ensure_prompt_schema() -> None:
    """Safely migrate existing prompts table (SQLite/PostgreSQL) and purge legacy INTERVIEW prompts."""
    inspector = inspect(engine)
    if not inspector.has_table("prompts"):
        return
    prompt_cols = {col["name"] for col in inspector.get_columns("prompts")}
    has_recordings = inspector.has_table("recordings")
    with engine.begin() as conn:
        if "difficulty" not in prompt_cols:
            conn.execute(text("ALTER TABLE prompts ADD COLUMN difficulty VARCHAR(16) NOT NULL DEFAULT 'medium'"))
        if "points" not in prompt_cols:
            conn.execute(text("ALTER TABLE prompts ADD COLUMN points INTEGER NOT NULL DEFAULT 10"))
            conn.execute(text("UPDATE prompts SET points = 20 WHERE UPPER(category) = 'TTS'"))
        if has_recordings:
            conn.execute(
                text(
                    "UPDATE recordings SET prompt_id = NULL "
                    "WHERE prompt_id IN (SELECT id FROM prompts WHERE UPPER(category) = 'INTERVIEW')"
                )
            )
        conn.execute(text("DELETE FROM prompts WHERE UPPER(category) = 'INTERVIEW'"))


def seed_initial_prompts(db: Session) -> None:
    """Auto-seed the 20 Kyrgyz STT & TTS prompts if the prompts table is empty."""
    existing_count = db.query(func.count(Prompt.id)).scalar() or 0
    if existing_count > 0:
        return

    for item in INITIAL_PROMPTS:
        cat = item["category"].upper()
        db.add(
            Prompt(
                category=cat,
                domain=item["domain"],
                text=item["text"],
                difficulty=item.get("difficulty", "easy" if cat == "STT" else "medium"),
                points=CATEGORY_POINTS.get(cat, 10),
                hint=item.get("hint"),
                is_active=True,
            )
        )
    db.commit()


INITIAL_DEMO_USERS: List[Dict[str, object]] = [
    {
        "user_name": "Айдана Токтогулова",
        "department": "IT бөлүмү",
        "region": "Бишкек",
        "points": 140,
        "recordings_count": 10,
        "approved_count": 10,
    },
    {
        "user_name": "Бакыт Асанов",
        "department": "Кардарларды тейлөө",
        "region": "Ош",
        "points": 110,
        "recordings_count": 8,
        "approved_count": 8,
    },
    {
        "user_name": "Мээрим Садыкова",
        "department": "Продукт бөлүмү",
        "region": "Ысык-Көл",
        "points": 80,
        "recordings_count": 6,
        "approved_count": 6,
    },
    {
        "user_name": "Эрлан Жумабаев",
        "department": "Риск-менеджмент",
        "region": "Нарын",
        "points": 60,
        "recordings_count": 5,
        "approved_count": 5,
    },
    {
        "user_name": "Каныкей Осмонова",
        "department": "Маркетинг",
        "region": "Жалал-Абад",
        "points": 40,
        "recordings_count": 3,
        "approved_count": 3,
    },
]


def seed_demo_users(db: Session) -> None:
    """Auto-seed 5 realistic MBANK demo employees if the users table has fewer than 5 users."""
    existing_users = db.query(func.count(User.id)).scalar() or 0
    if existing_users >= 5:
        return

    added = False
    for item in INITIAL_DEMO_USERS:
        name = str(item["user_name"])
        if find_user_by_name(db, name) is not None:
            continue
        db.add(
            User(
                user_name=name,
                department=str(item["department"]),
                region=str(item["region"]),
                points=int(item["points"]),
                recordings_count=int(item["recordings_count"]),
                approved_count=int(item["approved_count"]),
            )
        )
        added = True

    if added:
        db.commit()


@asynccontextmanager
async def lifespan(_: FastAPI):
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    (UPLOAD_ROOT / "wav").mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    ensure_prompt_schema()
    db = SessionLocal()
    try:
        seed_initial_prompts(db)
        seed_demo_users(db)
    finally:
        db.close()
    yield


app = FastAPI(
    title="ҮН КОШ — MBANK Kyrgyz Voice AI Platform",
    description="Crowdsourced Kyrgyz STT & TTS voice dataset collection and review backend for MBANK.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/uploads", StaticFiles(directory=str(UPLOAD_ROOT)), name="uploads")


def resolve_base_url(request: Request) -> str:
    """Resolve external base URL for audio playback links (supports reverse proxies)."""
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    forwarded_proto = request.headers.get("x-forwarded-proto")
    forwarded_host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    if forwarded_proto and forwarded_host:
        proto = forwarded_proto.split(",")[0].strip()
        host = forwarded_host.split(",")[0].strip()
        return f"{proto}://{host}"
    return str(request.base_url).rstrip("/")


def serialize_prompt(prompt: Prompt) -> PromptOut:
    cat = (prompt.category or "STT").upper()
    pts = int(prompt.points) if prompt.points is not None and prompt.points > 0 else CATEGORY_POINTS.get(cat, 10)
    return PromptOut(
        id=prompt.id,
        category=cat,
        text=prompt.text,
        difficulty=(prompt.difficulty or "medium").lower(),
        points=pts,
        points_reward=pts,
        domain=prompt.domain,
        hint=prompt.hint,
        is_active=prompt.is_active,
        created_at=prompt.created_at,
    )


def serialize_recording(rec: Recording, request: Request) -> RecordingOut:
    rel = rec.relative_path.lstrip("/")
    audio_path = f"/uploads/{rel}" if not rel.startswith("uploads/") else f"/{rel}"
    full_url = f"{resolve_base_url(request)}{audio_path}"
    return RecordingOut(
        id=rec.id,
        user_id=rec.user_id,
        prompt_id=rec.prompt_id,
        category=rec.category,
        prompt_text=rec.prompt_text,
        user_name=rec.user_name,
        department=rec.department,
        region=rec.region,
        filename=rec.filename,
        audio_url=full_url,
        audio_path=audio_path,
        sample_rate=rec.sample_rate,
        channels=rec.channels,
        bit_depth=rec.bit_depth,
        duration_sec=round(rec.duration_sec or 0.0, 3),
        file_size_bytes=rec.file_size_bytes,
        normalization_engine=rec.normalization_engine,
        status=rec.status,
        status_label=rec.status_label or STATUS_LABELS.get(rec.status, "Текшерилүүдө"),
        points_awarded=rec.points_awarded,
        reviewer_note=rec.reviewer_note,
        created_at=rec.created_at,
        reviewed_at=rec.reviewed_at,
    )


def find_user_by_name(db: Session, name: str) -> Optional[User]:
    """Unicode-safe case-insensitive user lookup (SQLite LOWER() only folds ASCII)."""
    clean = name.strip()
    exact = db.query(User).filter(User.user_name == clean).first()
    if exact:
        return exact
    if not IS_SQLITE:
        return db.query(User).filter(func.lower(User.user_name) == clean.lower()).first()
    folded = clean.casefold()
    for candidate in db.query(User).all():
        if candidate.user_name.casefold() == folded:
            return candidate
    return None


def sync_user_aggregates(db: Session, user: Optional[User]) -> None:
    """Recompute user points and counts directly from Recording rows to keep totals exact."""
    if not user:
        return
    total_recs = db.query(func.count(Recording.id)).filter(Recording.user_id == user.id).scalar() or 0
    approved_recs = (
        db.query(func.count(Recording.id))
        .filter(Recording.user_id == user.id, Recording.status == "approved")
        .scalar()
        or 0
    )
    total_pts = (
        db.query(func.coalesce(func.sum(Recording.points_awarded), 0))
        .filter(Recording.user_id == user.id)
        .scalar()
        or 0
    )
    user.recordings_count = int(total_recs)
    user.approved_count = int(approved_recs)
    user.points = int(total_pts)


@app.get("/", include_in_schema=False)
def root():
    return {
        "service": "ҮН КОШ — MBANK Kyrgyz Voice AI Platform",
        "health": "/api/v1/health",
        "docs": "/docs",
        "admin_dashboard": "/admin",
    }


@app.get("/api/v1/health", response_model=HealthResponse, tags=["System"])
def health_check(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return HealthResponse(
        status="ok",
        database="sqlite" if IS_SQLITE else "postgresql",
        ffmpeg_available=is_ffmpeg_available(),
    )


@app.get("/api/v1/prompts", response_model=List[PromptOut], tags=["Prompts"])
def list_prompts(
    category: Optional[str] = Query(
        default=None,
        description="Filter prompts by category: STT or TTS",
    ),
    db: Session = Depends(get_db),
):
    query = db.query(Prompt).filter(
        Prompt.is_active.is_(True),
        Prompt.category.in_(ALLOWED_CATEGORIES),
    )

    if category:
        normalized_cat = category.strip().upper()
        if normalized_cat not in ALLOWED_CATEGORIES:
            raise HTTPException(
                status_code=400,
                detail="Invalid category. Expected 'STT' or 'TTS'.",
            )
        query = query.filter(Prompt.category == normalized_cat)

    prompts = query.order_by(Prompt.id.asc()).all()
    return [serialize_prompt(p) for p in prompts]


@app.post(
    "/api/v1/prompts",
    response_model=PromptOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Prompts"],
)
def create_prompt(payload: PromptCreate, db: Session = Depends(get_db)):
    resolved_points = payload.points if payload.points is not None else CATEGORY_POINTS.get(payload.category, 10)
    prompt = Prompt(
        category=payload.category,
        text=payload.text,
        difficulty=payload.difficulty,
        points=resolved_points,
        domain=(payload.domain or "banking").strip() or "banking",
        hint=(payload.hint or "").strip() or None,
        is_active=True,
    )
    db.add(prompt)
    db.commit()
    db.refresh(prompt)
    return serialize_prompt(prompt)


@app.post(
    "/api/v1/prompts/bulk",
    response_model=PromptBulkCreateResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Prompts"],
)
def create_prompts_bulk(payload: PromptBulkCreate, db: Session = Depends(get_db)):
    raw_items: List[str] = []
    if isinstance(payload.texts, str):
        raw_items = payload.texts.splitlines()
    else:
        for entry in payload.texts:
            if entry:
                raw_items.extend(str(entry).splitlines())

    cleaned_lines = [line.strip() for line in raw_items if line and line.strip()]
    if not cleaned_lines:
        raise HTTPException(status_code=400, detail="No valid non-empty prompt lines were provided.")

    resolved_points = payload.points if payload.points is not None else CATEGORY_POINTS.get(payload.category, 10)
    clean_domain = (payload.domain or "banking").strip() or "banking"

    created_rows: List[Prompt] = []
    for line in cleaned_lines:
        row = Prompt(
            category=payload.category,
            text=line,
            difficulty=payload.difficulty,
            points=resolved_points,
            domain=clean_domain,
            is_active=True,
        )
        db.add(row)
        created_rows.append(row)

    db.commit()
    for row in created_rows:
        db.refresh(row)

    return PromptBulkCreateResponse(
        created_count=len(created_rows),
        category=payload.category,
        difficulty=payload.difficulty,
        points=resolved_points,
        prompts=[serialize_prompt(r) for r in created_rows],
    )


@app.delete("/api/v1/prompts/{prompt_id}", response_model=PromptDeleteResponse, tags=["Prompts"])
def delete_prompt(prompt_id: int, db: Session = Depends(get_db)):
    prompt = db.query(Prompt).filter(Prompt.id == prompt_id).first()
    if not prompt:
        raise HTTPException(status_code=404, detail=f"Prompt #{prompt_id} not found.")

    # Safely unlink existing recordings while preserving their saved prompt_text
    db.query(Recording).filter(Recording.prompt_id == prompt_id).update(
        {Recording.prompt_id: None},
        synchronize_session=False,
    )
    db.delete(prompt)
    db.commit()
    return PromptDeleteResponse(deleted=True, id=prompt_id, message=f"Prompt #{prompt_id} deleted.")


@app.post(
    "/api/v1/recordings",
    response_model=RecordingOut,
    status_code=status.HTTP_201_CREATED,
    tags=["Recordings"],
)
async def create_recording(
    request: Request,
    file: UploadFile = File(..., description="Audio recording (.wav, .m4a, or .webm)"),
    prompt_id: Optional[str] = Form(default=None, description="Optional Prompt ID"),
    category: Optional[str] = Form(default=None, description="STT or TTS"),
    prompt_text: Optional[str] = Form(default=None, description="Spoken Kyrgyz phrase text"),
    user_name: str = Form(default="Аноним", description="Contributor full name or nickname"),
    department: str = Form(default="Жалпы", description="MBANK department / team"),
    region: str = Form(default="Бишкек", description="Speaker region / dialect"),
    db: Session = Depends(get_db),
):
    parsed_prompt_id: Optional[int] = None
    if prompt_id is not None and str(prompt_id).strip() != "":
        try:
            parsed_prompt_id = int(str(prompt_id).strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="prompt_id must be an integer.") from exc

    linked_prompt: Optional[Prompt] = None
    if parsed_prompt_id is not None:
        linked_prompt = db.query(Prompt).filter(Prompt.id == parsed_prompt_id).first()

    resolved_category = (category or (linked_prompt.category if linked_prompt else "STT")).strip().upper()
    if resolved_category not in ALLOWED_CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail="category must be 'STT' or 'TTS'.",
        )

    resolved_text = (prompt_text or "").strip()
    if not resolved_text:
        resolved_text = linked_prompt.text if linked_prompt else "Эркин үн жаздыруу"

    clean_user_name = (user_name or "").strip() or "Аноним"
    clean_department = (department or "").strip() or "Жалпы"
    clean_region = (region or "").strip() or "Бишкек"

    # Normalize uploaded audio to strict 16000 Hz, 1-channel Mono, 16-bit PCM WAV
    audio_info = await save_and_normalize_upload(file, UPLOAD_ROOT)

    # Upsert contributor profile (Unicode-safe for Kyrgyz/Cyrillic names on both SQLite & PostgreSQL)
    user = find_user_by_name(db, clean_user_name)
    if not user:
        user = User(
            user_name=clean_user_name,
            department=clean_department,
            region=clean_region,
            points=0,
            recordings_count=0,
            approved_count=0,
        )
        db.add(user)
        db.flush()
    else:
        if clean_department and clean_department != "Жалпы":
            user.department = clean_department
        if clean_region:
            user.region = clean_region

    recording = Recording(
        user_id=user.id,
        prompt_id=linked_prompt.id if linked_prompt else parsed_prompt_id,
        category=resolved_category,
        prompt_text=resolved_text,
        user_name=user.user_name,
        department=clean_department,
        region=clean_region,
        filename=audio_info.filename,
        relative_path=audio_info.relative_path,
        original_filename=file.filename,
        sample_rate=audio_info.sample_rate,
        channels=audio_info.channels,
        bit_depth=audio_info.bit_depth,
        duration_sec=audio_info.duration_sec,
        file_size_bytes=audio_info.file_size_bytes,
        normalization_engine=audio_info.engine,
        status="pending",
        status_label=STATUS_LABELS["pending"],
        points_awarded=0,
    )
    db.add(recording)
    db.flush()
    sync_user_aggregates(db, user)
    db.commit()
    db.refresh(recording)

    return serialize_recording(recording, request)


@app.get("/api/v1/recordings", response_model=List[RecordingOut], tags=["Recordings"])
def list_recordings(
    request: Request,
    status_filter: Optional[str] = Query(
        default=None,
        alias="status",
        description="Optional filter: pending, approved, or rejected",
    ),
    category: Optional[str] = Query(default=None, description="Optional filter: STT or TTS"),
    user_name: Optional[str] = Query(default=None, description="Optional filter by contributor name"),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    query = db.query(Recording).filter(Recording.category.in_(ALLOWED_CATEGORIES))

    if status_filter:
        norm_status = status_filter.strip().lower()
        if norm_status not in STATUS_LABELS:
            raise HTTPException(
                status_code=400,
                detail="Invalid status filter. Expected 'pending', 'approved', or 'rejected'.",
            )
        query = query.filter(Recording.status == norm_status)

    if category:
        norm_cat = category.strip().upper()
        if norm_cat not in ALLOWED_CATEGORIES:
            raise HTTPException(
                status_code=400,
                detail="Invalid category filter. Expected 'STT' or 'TTS'.",
            )
        query = query.filter(Recording.category == norm_cat)

    if user_name:
        clean_filter_name = user_name.strip()
        if IS_SQLITE:
            matched_user = find_user_by_name(db, clean_filter_name)
            if matched_user:
                query = query.filter(
                    (Recording.user_id == matched_user.id) | (Recording.user_name == matched_user.user_name)
                )
            else:
                query = query.filter(Recording.user_name == clean_filter_name)
        else:
            query = query.filter(func.lower(Recording.user_name) == clean_filter_name.lower())

    rows = query.order_by(Recording.created_at.desc(), Recording.id.desc()).offset(offset).limit(limit).all()
    return [serialize_recording(r, request) for r in rows]


@app.patch("/api/v1/recordings/{recording_id}/review", response_model=RecordingOut, tags=["Recordings"])
def review_recording(
    recording_id: int,
    payload: RecordingReviewUpdate,
    request: Request,
    db: Session = Depends(get_db),
):
    recording = db.query(Recording).filter(Recording.id == recording_id).first()
    if not recording:
        raise HTTPException(status_code=404, detail=f"Recording #{recording_id} not found.")

    new_status = payload.status.lower()
    recording.status = new_status
    recording.status_label = STATUS_LABELS[new_status]
    if payload.reviewer_note is not None:
        recording.reviewer_note = payload.reviewer_note.strip() or None
    recording.reviewed_at = utc_now()

    if new_status == "approved":
        linked_prompt = (
            db.query(Prompt).filter(Prompt.id == recording.prompt_id).first()
            if recording.prompt_id is not None
            else None
        )
        if linked_prompt and linked_prompt.points and linked_prompt.points > 0:
            recording.points_awarded = int(linked_prompt.points)
        else:
            recording.points_awarded = CATEGORY_POINTS.get((recording.category or "STT").upper(), 10)
    else:
        recording.points_awarded = 0

    db.flush()

    user = None
    if recording.user_id:
        user = db.query(User).filter(User.id == recording.user_id).first()
    if not user:
        user = find_user_by_name(db, recording.user_name)

    sync_user_aggregates(db, user)
    db.commit()
    db.refresh(recording)

    return serialize_recording(recording, request)


@app.get("/api/v1/leaderboard", response_model=LeaderboardResponse, tags=["Leaderboard"])
def get_leaderboard(db: Session = Depends(get_db)):
    recordings = db.query(Recording).filter(Recording.category.in_(ALLOWED_CATEGORIES)).all()
    all_users = db.query(User).all()
    users_by_id = {u.id: u for u in all_users}

    # Pre-seed user_stats from User rows so demo-seeded employees appear on the podium & leaderboard
    user_stats: Dict[str, Dict] = {}
    rec_counts_by_user: Dict[str, int] = {}
    rec_points_by_user: Dict[str, int] = {}
    rec_approved_by_user: Dict[str, int] = {}

    for u in all_users:
        u_key = u.user_name.strip().casefold()
        user_stats[u_key] = {
            "user_id": u.id,
            "user_name": u.user_name,
            "department": u.department or "Жалпы",
            "region": u.region or "Бишкек",
            "base_points": int(u.points or 0),
            "base_total": int(u.recordings_count or 0),
            "base_approved": int(u.approved_count or 0),
            "points": 0,
            "total_recordings": 0,
            "approved_recordings": 0,
            "pending_recordings": 0,
            "rejected_recordings": 0,
            "total_duration_sec": 0.0,
        }

    for rec in recordings:
        dur = float(rec.duration_sec or 0.0)
        pts = int(rec.points_awarded or 0)

        u_obj = users_by_id.get(rec.user_id) if rec.user_id else None
        u_key = (u_obj.user_name if u_obj else rec.user_name).strip().casefold()
        display_name = u_obj.user_name if u_obj else rec.user_name
        u_id = u_obj.id if u_obj else (rec.user_id or 0)
        u_dept = (u_obj.department if u_obj else rec.department) or "Жалпы"
        u_region = (u_obj.region if u_obj else rec.region) or "Бишкек"

        if u_key not in user_stats:
            user_stats[u_key] = {
                "user_id": u_id,
                "user_name": display_name,
                "department": u_dept,
                "region": u_region,
                "base_points": 0,
                "base_total": 0,
                "base_approved": 0,
                "points": 0,
                "total_recordings": 0,
                "approved_recordings": 0,
                "pending_recordings": 0,
                "rejected_recordings": 0,
                "total_duration_sec": 0.0,
            }
        us = user_stats[u_key]
        us["points"] += pts
        us["total_recordings"] += 1
        if rec.status == "approved":
            us["approved_recordings"] += 1
        elif rec.status == "rejected":
            us["rejected_recordings"] += 1
        else:
            us["pending_recordings"] += 1
        us["total_duration_sec"] += dur

        rec_counts_by_user[u_key] = rec_counts_by_user.get(u_key, 0) + 1
        rec_points_by_user[u_key] = rec_points_by_user.get(u_key, 0) + pts
        if rec.status == "approved":
            rec_approved_by_user[u_key] = rec_approved_by_user.get(u_key, 0) + 1

    # Merge baseline seeded stats with live recording aggregates and build department & platform totals
    dept_stats: Dict[str, Dict] = {}
    active_users: List[Dict] = []
    total_recordings_all = 0
    total_approved = 0
    total_pending = 0
    total_rejected = 0
    total_duration = 0.0
    total_points = 0

    for u_key, us in user_stats.items():
        extra_seeded_recs = max(0, us["base_total"] - rec_counts_by_user.get(u_key, 0))
        us["points"] = max(us["base_points"], rec_points_by_user.get(u_key, 0))
        us["total_recordings"] = max(us["base_total"], rec_counts_by_user.get(u_key, 0))
        us["approved_recordings"] = max(us["base_approved"], rec_approved_by_user.get(u_key, 0))
        if extra_seeded_recs > 0:
            us["total_duration_sec"] += round(extra_seeded_recs * 4.2, 2)

        if us["total_recordings"] == 0 and us["points"] == 0:
            continue

        active_users.append(us)
        total_recordings_all += us["total_recordings"]
        total_approved += us["approved_recordings"]
        total_pending += us["pending_recordings"]
        total_rejected += us["rejected_recordings"]
        total_duration += us["total_duration_sec"]
        total_points += us["points"]

        dept_name = (us["department"] or "Жалпы").strip()
        dept_key = dept_name.casefold()
        if dept_key not in dept_stats:
            dept_stats[dept_key] = {
                "department": dept_name,
                "contributors": set(),
                "points": 0,
                "total_recordings": 0,
                "approved_recordings": 0,
                "total_duration_sec": 0.0,
            }
        ds = dept_stats[dept_key]
        ds["contributors"].add(u_key)
        ds["points"] += us["points"]
        ds["total_recordings"] += us["total_recordings"]
        ds["approved_recordings"] += us["approved_recordings"]
        ds["total_duration_sec"] += us["total_duration_sec"]

    sorted_users = sorted(
        active_users,
        key=lambda x: (-x["points"], -x["approved_recordings"], -x["total_recordings"], x["user_name"]),
    )
    user_entries = [
        UserLeaderboardEntry(
            rank=idx + 1,
            user_id=item["user_id"],
            user_name=item["user_name"],
            department=item["department"],
            region=item["region"],
            points=item["points"],
            total_recordings=item["total_recordings"],
            approved_recordings=item["approved_recordings"],
            pending_recordings=item["pending_recordings"],
            total_duration_sec=round(item["total_duration_sec"], 2),
        )
        for idx, item in enumerate(sorted_users)
    ]

    sorted_depts = sorted(
        dept_stats.values(),
        key=lambda x: (-x["points"], -x["approved_recordings"], -x["total_recordings"], x["department"]),
    )
    dept_entries = [
        DepartmentLeaderboardEntry(
            rank=idx + 1,
            department=item["department"],
            contributors_count=len(item["contributors"]),
            points=item["points"],
            total_recordings=item["total_recordings"],
            approved_recordings=item["approved_recordings"],
            total_duration_sec=round(item["total_duration_sec"], 2),
        )
        for idx, item in enumerate(sorted_depts)
    ]

    summary = PlatformSummary(
        total_recordings=total_recordings_all,
        approved_recordings=total_approved,
        pending_recordings=total_pending,
        rejected_recordings=total_rejected,
        total_duration_sec=round(total_duration, 2),
        total_contributors=len(active_users),
        total_points_awarded=total_points,
    )

    return LeaderboardResponse(
        users=user_entries,
        departments=dept_entries,
        summary=summary,
    )


ADMIN_DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="ky">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>ҮН КОШ — MBANK Admin Dashboard</title>
  <style>
    :root {
      --mbank-green: #00A859;
      --mbank-green-dark: #008747;
      --mbank-green-soft: #ecfdf5;
      --slate-dark: #0f172a;
      --slate-mid: #1e293b;
      --bg: #f4f7f6;
      --card: #ffffff;
      --text: #0f172a;
      --muted: #64748b;
      --border: #e2e8f0;
      --danger: #dc2626;
      --danger-bg: #fef2f2;
      --pending-bg: #fffbeb;
      --pending-text: #b45309;
      --approved-bg: #ecfdf5;
      --approved-text: #047857;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }
    header {
      background: linear-gradient(135deg, var(--slate-dark) 0%, #0a2e1f 60%, #007a40 100%);
      color: #fff;
      padding: 20px 28px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      box-shadow: 0 2px 12px rgba(15, 23, 42, 0.16);
    }
    .brand { display: flex; align-items: center; gap: 14px; }
    .brand-badge {
      width: 44px; height: 44px; border-radius: 12px;
      background: var(--mbank-green);
      display: grid; place-items: center;
      font-weight: 800; font-size: 20px; color: #fff;
      box-shadow: 0 4px 12px rgba(0, 168, 89, 0.45);
    }
    .brand h1 { font-size: 20px; font-weight: 800; letter-spacing: 0.3px; }
    .brand p { font-size: 13px; color: rgba(255,255,255,0.8); }
    .header-actions { display: flex; align-items: center; gap: 10px; }

    /* Top Section Navigation Bar */
    .nav-shell {
      background: var(--card);
      border-bottom: 1px solid var(--border);
      position: sticky;
      top: 0;
      z-index: 20;
    }
    .nav-inner {
      max-width: 1280px;
      margin: 0 auto;
      padding: 0 20px;
      display: flex;
      gap: 8px;
      overflow-x: auto;
    }
    .nav-tab {
      background: transparent;
      border: none;
      border-bottom: 3px solid transparent;
      padding: 14px 18px;
      font-size: 14px;
      font-weight: 700;
      color: var(--muted);
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 8px;
      transition: all 0.15s ease;
      white-space: nowrap;
    }
    .nav-tab:hover { color: var(--text); }
    .nav-tab.active {
      color: var(--mbank-green);
      border-bottom-color: var(--mbank-green);
    }
    .nav-pill {
      font-size: 11px;
      font-weight: 800;
      padding: 2px 8px;
      border-radius: 999px;
      background: #f1f5f9;
      color: var(--slate-mid);
    }
    .nav-tab.active .nav-pill {
      background: var(--mbank-green-soft);
      color: var(--mbank-green-dark);
    }

    .btn {
      border: none; border-radius: 10px; padding: 9px 16px;
      font-size: 13px; font-weight: 700; cursor: pointer;
      transition: all 0.15s ease; display: inline-flex; align-items: center; justify-content: center; gap: 6px;
    }
    .btn-primary {
      background: var(--mbank-green); color: #fff;
      box-shadow: 0 2px 6px rgba(0, 168, 89, 0.22);
    }
    .btn-primary:hover { background: var(--mbank-green-dark); }
    .btn-dark {
      background: var(--slate-dark); color: #fff;
    }
    .btn-dark:hover { background: var(--slate-mid); }
    .btn-refresh {
      background: rgba(255,255,255,0.14); color: #fff; border: 1px solid rgba(255,255,255,0.24);
    }
    .btn-refresh:hover { background: rgba(255,255,255,0.24); }
    .btn-approve { background: var(--mbank-green); color: #fff; }
    .btn-approve:hover { background: var(--mbank-green-dark); }
    .btn-reject { background: var(--danger-bg); color: var(--danger); border: 1px solid #fecaca; }
    .btn-reject:hover { background: #fee2e2; }
    .btn-sm { padding: 6px 12px; font-size: 12px; border-radius: 8px; }
    .btn:disabled { opacity: 0.5; cursor: not-allowed; }

    .container { max-width: 1280px; margin: 24px auto; padding: 0 20px 56px; }
    .tab-view { display: none; }
    .tab-view.active { display: block; }

    .stats-grid {
      display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
      gap: 14px; margin-bottom: 22px;
    }
    .stat-card {
      background: var(--card); border: 1px solid var(--border); border-radius: 14px;
      padding: 16px 18px; box-shadow: 0 1px 3px rgba(15,23,42,0.03);
    }
    .stat-label { font-size: 12px; font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: 0.4px; }
    .stat-value { font-size: 26px; font-weight: 800; margin-top: 4px; color: var(--text); }
    .stat-sub { font-size: 12px; color: var(--muted); margin-top: 2px; }

    .layout {
      display: grid; grid-template-columns: 1fr 340px; gap: 20px; align-items: start;
    }
    @media (max-width: 960px) { .layout { grid-template-columns: 1fr; } }

    .toolbar {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 12px; margin-bottom: 14px;
    }
    .tabs { display: flex; flex-wrap: wrap; gap: 8px; }
    .tab {
      background: var(--card); border: 1px solid var(--border); color: var(--muted);
      padding: 7px 14px; border-radius: 999px; font-size: 13px; font-weight: 600; cursor: pointer;
    }
    .tab.active {
      background: var(--mbank-green); border-color: var(--mbank-green); color: #fff;
    }

    .rec-list { display: flex; flex-direction: column; gap: 14px; }
    .rec-card {
      background: var(--card); border: 1px solid var(--border); border-radius: 16px;
      padding: 18px 20px; box-shadow: 0 1px 3px rgba(15,23,42,0.03);
      transition: border-color 0.15s ease;
    }
    .rec-card:hover { border-color: #cbd5e1; }
    .rec-top {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 8px; margin-bottom: 10px;
    }
    .badges { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
    .badge {
      font-size: 11px; font-weight: 700; padding: 3px 9px; border-radius: 999px;
      display: inline-flex; align-items: center; gap: 4px;
    }
    .badge-stt { background: #eff6ff; color: #1d4ed8; }
    .badge-tts { background: #f5f3ff; color: #6d28d9; }
    .badge-spec { background: #f1f5f9; color: #334155; font-weight: 600; }
    .badge-easy { background: #ecfdf5; color: #047857; }
    .badge-medium { background: #fffbeb; color: #b45309; }
    .badge-hard { background: #fef2f2; color: #b91c1c; }
    .status-pending { background: var(--pending-bg); color: var(--pending-text); }
    .status-approved { background: var(--approved-bg); color: var(--approved-text); }
    .status-rejected { background: var(--danger-bg); color: var(--danger); }

    .prompt-text {
      font-size: 17px; font-weight: 700; color: var(--slate-dark); margin-bottom: 10px;
      padding: 10px 14px; background: #f8fafc; border-left: 4px solid var(--mbank-green);
      border-radius: 6px;
    }
    .meta-row {
      display: flex; flex-wrap: wrap; gap: 14px; font-size: 13px; color: var(--muted);
      margin-bottom: 12px;
    }
    .meta-row strong { color: #334155; }
    .player-actions {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
    }
    audio { height: 38px; flex: 1; min-width: 230px; max-width: 440px; }
    .action-btns { display: flex; gap: 8px; flex-wrap: wrap; }

    .panel {
      background: var(--card); border: 1px solid var(--border); border-radius: 16px;
      padding: 18px 20px; margin-bottom: 16px; box-shadow: 0 1px 3px rgba(15,23,42,0.03);
    }
    .panel h3 {
      font-size: 15px; font-weight: 800; margin-bottom: 12px; color: var(--slate-dark);
      display: flex; align-items: center; justify-content: space-between;
    }
    .lb-row {
      display: flex; align-items: center; justify-content: space-between;
      padding: 8px 0; border-bottom: 1px solid #f1f5f9; font-size: 13px;
    }
    .lb-row:last-child { border-bottom: none; }
    .lb-rank {
      width: 24px; height: 24px; border-radius: 50%; background: #f1f5f9;
      display: inline-grid; place-items: center; font-weight: 700; font-size: 12px; margin-right: 8px;
    }
    .lb-rank.top1 { background: #fef3c7; color: #b45309; }
    .lb-pts { font-weight: 800; color: var(--mbank-green-dark); }

    /* Prompts Manager Grid & Forms */
    .prompts-forms-grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 18px;
      margin-bottom: 20px;
    }
    @media (max-width: 900px) { .prompts-forms-grid { grid-template-columns: 1fr; } }

    .form-desc { font-size: 13px; color: var(--muted); margin-bottom: 14px; }
    .form-row {
      display: grid;
      grid-template-columns: 1fr 1fr 110px;
      gap: 10px;
      margin-bottom: 12px;
    }
    @media (max-width: 520px) { .form-row { grid-template-columns: 1fr; } }

    .field label {
      display: block; font-size: 12px; font-weight: 700; color: #334155; margin-bottom: 5px;
    }
    .input, .select, .textarea {
      width: 100%;
      padding: 9px 12px;
      border: 1px solid var(--border);
      border-radius: 10px;
      font-size: 14px;
      font-family: inherit;
      color: var(--text);
      background: #fff;
      transition: border-color 0.15s ease, box-shadow 0.15s ease;
    }
    .input:focus, .select:focus, .textarea:focus {
      outline: none;
      border-color: var(--mbank-green);
      box-shadow: 0 0 0 3px rgba(0, 168, 89, 0.14);
    }
    .textarea { resize: vertical; min-height: 118px; line-height: 1.45; }
    .form-footer {
      display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-top: 12px;
    }

    /* Search & Prompts Table */
    .search-box {
      position: relative; flex: 1; min-width: 220px; max-width: 380px;
    }
    .table-wrap {
      overflow-x: auto;
      border: 1px solid var(--border);
      border-radius: 14px;
      background: var(--card);
    }
    table.prompts-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 14px;
    }
    table.prompts-table th {
      text-align: left;
      padding: 12px 16px;
      background: #f8fafc;
      color: var(--muted);
      font-size: 12px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.4px;
      border-bottom: 1px solid var(--border);
    }
    table.prompts-table td {
      padding: 13px 16px;
      border-bottom: 1px solid #f1f5f9;
      vertical-align: middle;
    }
    table.prompts-table tr:last-child td { border-bottom: none; }
    table.prompts-table tr:hover td { background: #fafdfb; }
    .pts-chip {
      font-weight: 800;
      color: var(--mbank-green-dark);
      background: var(--mbank-green-soft);
      padding: 3px 9px;
      border-radius: 999px;
      font-size: 12px;
      white-space: nowrap;
    }

    .empty {
      text-align: center; padding: 44px 20px; background: var(--card);
      border: 1px dashed var(--border); border-radius: 16px; color: var(--muted);
    }
    #toast {
      position: fixed; bottom: 22px; right: 22px; background: var(--slate-dark); color: #fff;
      padding: 12px 18px; border-radius: 10px; font-size: 13px; font-weight: 600;
      box-shadow: 0 8px 24px rgba(15,23,42,0.22); opacity: 0; pointer-events: none;
      transition: opacity 0.2s ease; z-index: 50;
    }
    #toast.show { opacity: 1; }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <div class="brand-badge">ҮК</div>
      <div>
        <h1>ҮН КОШ — MBANK Kyrgyz Voice AI</h1>
        <p>Аудио жаздырууларды баалоо жана STT/TTS текст тапшырмаларын башкаруу панели</p>
      </div>
    </div>
    <div class="header-actions">
      <button class="btn btn-refresh" onclick="refreshAll()">↻ Жаңыртуу</button>
    </div>
  </header>

  <nav class="nav-shell">
    <div class="nav-inner">
      <button class="nav-tab active" id="nav-tab-review" onclick="switchMainTab('review')">
        🎙️ Үндөрдү текшерүү
        <span class="nav-pill" id="nav-pending-count">0</span>
      </button>
      <button class="nav-tab" id="nav-tab-prompts" onclick="switchMainTab('prompts')">
        📝 Тапшырмалар / Тексттер
        <span class="nav-pill" id="nav-prompts-count">0</span>
      </button>
    </div>
  </nav>

  <div class="container">
    <!-- TAB 1: AUDIO REVIEW -->
    <section id="view-review" class="tab-view active">
      <div class="stats-grid">
        <div class="stat-card">
          <div class="stat-label">Текшерилүүдө (Pending)</div>
          <div class="stat-value" id="stat-pending">0</div>
          <div class="stat-sub">Баалоону күтүп жаткандар</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Кабыл алынды (Approved)</div>
          <div class="stat-value" id="stat-approved" style="color: var(--mbank-green);">0</div>
          <div class="stat-sub">Датасетке кошулду</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Кайра жаздыруу (Rejected)</div>
          <div class="stat-value" id="stat-rejected" style="color: var(--danger);">0</div>
          <div class="stat-sub">Сапаты туура келбегендер</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">Жалпы узактыгы / Упай</div>
          <div class="stat-value" id="stat-duration">0.0 с</div>
          <div class="stat-sub" id="stat-points">0 упай ыйгарылды</div>
        </div>
      </div>

      <div class="layout">
        <main>
          <div class="toolbar">
            <div class="tabs" id="rec-filter-tabs">
              <button class="tab active" data-filter="pending" onclick="setFilter('pending', this)">Текшерилүүдө</button>
              <button class="tab" data-filter="all" onclick="setFilter('all', this)">Бардыгы</button>
              <button class="tab" data-filter="approved" onclick="setFilter('approved', this)">Кабыл алынды</button>
              <button class="tab" data-filter="rejected" onclick="setFilter('rejected', this)">Кайра жаздыруу</button>
            </div>
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
              <select id="rec-cat-filter" class="select" style="width:auto;padding:6px 12px;font-size:13px;font-weight:600;" onchange="renderRecordings()">
                <option value="ALL">Бардык категориялар</option>
                <option value="STT">STT (+10)</option>
                <option value="TTS">TTS (+20)</option>
              </select>
              <div style="font-size: 13px; color: var(--muted);" id="showing-count">Жүктөлүүдө...</div>
            </div>
          </div>
          <div id="recordings-container" class="rec-list"></div>
        </main>

        <aside>
          <div class="panel">
            <h3>🏆 Мыкты катышуучулар</h3>
            <div id="users-leaderboard"><div style="color:var(--muted);font-size:13px;">Жүктөлүүдө...</div></div>
          </div>
          <div class="panel">
            <h3>🏢 Бөлүмдөр рейтинги</h3>
            <div id="depts-leaderboard"><div style="color:var(--muted);font-size:13px;">Жүктөлүүдө...</div></div>
          </div>
        </aside>
      </div>
    </section>

    <!-- TAB 2: PROMPTS MANAGER -->
    <section id="view-prompts" class="tab-view">
      <div class="prompts-forms-grid">
        <!-- Single Prompt Form -->
        <div class="panel" style="margin-bottom:0;">
          <h3>➕ Жаңы сүйлөм кошуу</h3>
          <p class="form-desc">Колдонмого бирден кыргызча STT буйругун же TTS сүйлөмүн кошуңуз.</p>
          <form onsubmit="submitSinglePrompt(event)">
            <div class="form-row">
              <div class="field">
                <label for="single-category">Категория</label>
                <select id="single-category" class="select" onchange="syncDefaultPoints('single')">
                  <option value="STT">STT (Кыска буйрук)</option>
                  <option value="TTS">TTS (Толук сүйлөм)</option>
                </select>
              </div>
              <div class="field">
                <label for="single-difficulty">Татаалдыгы</label>
                <select id="single-difficulty" class="select">
                  <option value="easy">Оңой (easy)</option>
                  <option value="medium" selected>Орточо (medium)</option>
                  <option value="hard">Татаал (hard)</option>
                </select>
              </div>
              <div class="field">
                <label for="single-points">Упай</label>
                <input id="single-points" type="number" min="1" max="1000" value="10" class="input" required />
              </div>
            </div>
            <div class="field">
              <label for="single-text">Кыргызча текст</label>
              <textarea
                id="single-text"
                class="textarea"
                placeholder="Мисалы: Менин депозиттик эсебим боюнча пайыздык чен канча?"
                required></textarea>
            </div>
            <div class="form-footer">
              <span style="font-size:12px;color:var(--muted);">STT = 10 упай • TTS = 20 упай</span>
              <button type="submit" class="btn btn-primary" id="btn-add-single">＋ Кошуу</button>
            </div>
          </form>
        </div>

        <!-- Bulk Paste Form -->
        <div class="panel" style="margin-bottom:0;">
          <h3>📋 Массалык кошуу (Bulk Paste)</h3>
          <p class="form-desc">Ар бир сапка бирден сүйлөм жазып же көчүрүп (10–50 сүйлөм), бир басуу менен жүктөңүз.</p>
          <form onsubmit="submitBulkPrompts(event)">
            <div class="form-row">
              <div class="field">
                <label for="bulk-category">Категория</label>
                <select id="bulk-category" class="select" onchange="syncDefaultPoints('bulk')">
                  <option value="STT">STT (Кыска буйрук)</option>
                  <option value="TTS">TTS (Толук сүйлөм)</option>
                </select>
              </div>
              <div class="field">
                <label for="bulk-difficulty">Татаалдыгы</label>
                <select id="bulk-difficulty" class="select">
                  <option value="easy">Оңой (easy)</option>
                  <option value="medium" selected>Орточо (medium)</option>
                  <option value="hard">Татаал (hard)</option>
                </select>
              </div>
              <div class="field">
                <label for="bulk-points">Упай</label>
                <input id="bulk-points" type="number" min="1" max="1000" value="10" class="input" required />
              </div>
            </div>
            <div class="field">
              <label for="bulk-texts">Сүйлөмдөр тизмеси (ар бир сапта 1 сүйлөм)</label>
              <textarea
                id="bulk-texts"
                class="textarea"
                oninput="updateBulkLineCount()"
                placeholder="Картанын лимитин кантип көбөйтсөм болот?&#10;Жакынкы МБАНК филиалы саат канчага чейин иштейт?&#10;QR-код аркылуу төлөм жүргүзүү."
                required></textarea>
            </div>
            <div class="form-footer">
              <span style="font-size:12px;font-weight:600;color:var(--muted);" id="bulk-line-count">0 сүйлөм даяр</span>
              <button type="submit" class="btn btn-dark" id="btn-add-bulk">⬆ Баарын жүктөө</button>
            </div>
          </form>
        </div>
      </div>

      <!-- Active Prompts Searchable/Filterable Table -->
      <div class="panel">
        <div class="toolbar" style="margin-bottom:16px;">
          <div class="tabs" id="prompt-filter-tabs">
            <button class="tab active" onclick="setPromptCategoryFilter('ALL', this)">Бардыгы</button>
            <button class="tab" onclick="setPromptCategoryFilter('STT', this)">STT</button>
            <button class="tab" onclick="setPromptCategoryFilter('TTS', this)">TTS</button>
          </div>
          <div class="search-box">
            <input
              id="prompt-search"
              type="search"
              class="input"
              placeholder="🔍 Текст боюнча издөө..."
              oninput="renderPromptsTable()" />
          </div>
          <div style="font-size:13px;color:var(--muted);font-weight:600;" id="prompts-showing-count">0 тапшырма</div>
        </div>

        <div id="prompts-table-container"></div>
      </div>
    </section>
  </div>

  <div id="toast"></div>

  <script>
    let currentMainTab = 'review';
    let currentFilter = 'pending';
    let allRecordings = [];

    let allPrompts = [];
    let promptCategoryFilter = 'ALL';

    const DIFFICULTY_LABELS = {
      easy: 'Оңой',
      medium: 'Орточо',
      hard: 'Татаал'
    };

    function escapeHtml(str) {
      return String(str ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
    }

    function showToast(msg) {
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.add('show');
      clearTimeout(window.__toastTimer);
      window.__toastTimer = setTimeout(() => el.classList.remove('show'), 2800);
    }

    function switchMainTab(tabName) {
      currentMainTab = tabName;
      document.getElementById('nav-tab-review').classList.toggle('active', tabName === 'review');
      document.getElementById('nav-tab-prompts').classList.toggle('active', tabName === 'prompts');
      document.getElementById('view-review').classList.toggle('active', tabName === 'review');
      document.getElementById('view-prompts').classList.toggle('active', tabName === 'prompts');
    }

    const DEFAULT_CATEGORY_POINTS = {
      STT: 10,
      TTS: 20
    };

    function formatDuration(sec) {
      const n = Number(sec || 0);
      if (n >= 60) {
        const mins = Math.floor(n / 60);
        const rem = Math.round(n % 60);
        return `${mins} мүн ${rem} сек`;
      }
      return `${n.toFixed(2)} сек`;
    }

    function syncDefaultPoints(prefix) {
      const cat = document.getElementById(`${prefix}-category`).value;
      document.getElementById(`${prefix}-points`).value = DEFAULT_CATEGORY_POINTS[cat] || 10;
    }

    function updateBulkLineCount() {
      const raw = document.getElementById('bulk-texts').value || '';
      const lines = raw.split(/\\r?\\n/).map(s => s.trim()).filter(Boolean);
      document.getElementById('bulk-line-count').textContent = `${lines.length} сүйлөм даяр`;
    }

    function setFilter(filter, btn) {
      currentFilter = filter;
      document.querySelectorAll('#rec-filter-tabs .tab').forEach(t => t.classList.remove('active'));
      if (btn) btn.classList.add('active');
      renderRecordings();
    }

    function setPromptCategoryFilter(cat, btn) {
      promptCategoryFilter = cat;
      document.querySelectorAll('#prompt-filter-tabs .tab').forEach(t => t.classList.remove('active'));
      if (btn) btn.classList.add('active');
      renderPromptsTable();
    }

    async function fetchRecordings() {
      const res = await fetch('/api/v1/recordings?limit=500');
      allRecordings = await res.json();
      renderRecordings();
    }

    async function fetchPrompts() {
      const res = await fetch('/api/v1/prompts');
      allPrompts = await res.json();
      document.getElementById('nav-prompts-count').textContent = allPrompts.length;
      renderPromptsTable();
    }

    async function fetchLeaderboard() {
      const res = await fetch('/api/v1/leaderboard');
      const data = await res.json();
      const s = data.summary;

      document.getElementById('stat-pending').textContent = s.pending_recordings;
      document.getElementById('nav-pending-count').textContent = s.pending_recordings;
      document.getElementById('stat-approved').textContent = s.approved_recordings;
      document.getElementById('stat-rejected').textContent = s.rejected_recordings;
      document.getElementById('stat-duration').textContent = `${s.total_duration_sec.toFixed(1)} с`;
      document.getElementById('stat-points').textContent = `${s.total_points_awarded} упай • ${s.total_contributors} катышуучу`;

      const usersEl = document.getElementById('users-leaderboard');
      if (!data.users.length) {
        usersEl.innerHTML = '<div style="color:var(--muted);font-size:13px;">Азырынча маалымат жок</div>';
      } else {
        usersEl.innerHTML = data.users.slice(0, 8).map(u => `
          <div class="lb-row">
            <div>
              <span class="lb-rank ${u.rank === 1 ? 'top1' : ''}">${u.rank}</span>
              <strong>${escapeHtml(u.user_name)}</strong>
              <div style="font-size:11px;color:var(--muted);margin-left:32px;">${escapeHtml(u.department)} • ${u.approved_recordings}/${u.total_recordings} жаздыруу</div>
            </div>
            <div class="lb-pts">${u.points} упай</div>
          </div>
        `).join('');
      }

      const deptsEl = document.getElementById('depts-leaderboard');
      if (!data.departments.length) {
        deptsEl.innerHTML = '<div style="color:var(--muted);font-size:13px;">Азырынча маалымат жок</div>';
      } else {
        deptsEl.innerHTML = data.departments.slice(0, 6).map(d => `
          <div class="lb-row">
            <div>
              <span class="lb-rank ${d.rank === 1 ? 'top1' : ''}">${d.rank}</span>
              <strong>${escapeHtml(d.department)}</strong>
              <div style="font-size:11px;color:var(--muted);margin-left:32px;">${d.contributors_count} кызматкер • ${d.total_duration_sec.toFixed(1)} с</div>
            </div>
            <div class="lb-pts">${d.points} упай</div>
          </div>
        `).join('');
      }
    }

    function renderRecordings() {
      const container = document.getElementById('recordings-container');
      const catFilter = (document.getElementById('rec-cat-filter')?.value || 'ALL').toUpperCase();
      const items = allRecordings.filter(r => {
        if (currentFilter !== 'all' && r.status !== currentFilter) return false;
        if (catFilter !== 'ALL' && String(r.category || '').toUpperCase() !== catFilter) return false;
        return true;
      });

      document.getElementById('showing-count').textContent = `${items.length} жаздыруу көрсөтүлдү`;

      if (!items.length) {
        container.innerHTML = `
          <div class="empty">
            <div style="font-size:28px;margin-bottom:8px;">🎙️</div>
            <div style="font-weight:700;color:var(--text);margin-bottom:4px;">Бул бөлүмдө жаздыруулар жок</div>
            <div style="font-size:13px;">Жаңы үн жаздыруулар түшкөндө бул жерден дароо угуп баалай аласыз.</div>
          </div>`;
        return;
      }

      container.innerHTML = items.map(rec => {
        const cat = String(rec.category || 'STT').toUpperCase();
        const isSTT = cat === 'STT';
        const badgeClass = isSTT ? 'badge-stt' : 'badge-tts';
        const catLabel = `${escapeHtml(cat)} • +${DEFAULT_CATEGORY_POINTS[cat] || 10} упай`;
        const created = new Date(rec.created_at).toLocaleString('ky-KG');

        return `
          <div class="rec-card" id="rec-${rec.id}">
            <div class="rec-top">
              <div class="badges">
                <span class="badge ${badgeClass}">${catLabel}</span>
                <span class="badge status-${escapeHtml(rec.status)}">${escapeHtml(rec.status_label)}</span>
                <span class="badge badge-spec">${rec.sample_rate} Hz • ${rec.channels === 1 ? 'Mono' : rec.channels + 'ch'} • ${rec.bit_depth}-bit WAV</span>
              </div>
              <span style="font-size:12px;color:var(--muted);">#${rec.id} • ${escapeHtml(created)}</span>
            </div>
            <div class="prompt-text">«${escapeHtml(rec.prompt_text)}»</div>
            <div class="meta-row">
              <span>👤 <strong>${escapeHtml(rec.user_name)}</strong></span>
              <span>🏢 Бөлүм: <strong>${escapeHtml(rec.department)}</strong></span>
              <span>📍 Аймак: <strong>${escapeHtml(rec.region)}</strong></span>
              <span>⏱ Узактыгы: <strong>${formatDuration(rec.duration_sec)}</strong></span>
              ${rec.points_awarded > 0 ? `<span style="color:var(--mbank-green-dark);font-weight:700;">★ +${rec.points_awarded} упай</span>` : ''}
            </div>
            <div class="player-actions">
              <audio controls preload="none" src="${escapeHtml(rec.audio_path || rec.audio_url)}"></audio>
              <div class="action-btns">
                <button
                  class="btn btn-approve"
                  ${rec.status === 'approved' ? 'disabled' : ''}
                  onclick="reviewItem(${rec.id}, 'approved')">
                  ✓ Кабыл алуу
                </button>
                <button
                  class="btn btn-reject"
                  ${rec.status === 'rejected' ? 'disabled' : ''}
                  onclick="reviewItem(${rec.id}, 'rejected')">
                  ✕ Кайра жаздыруу
                </button>
              </div>
            </div>
          </div>
        `;
      }).join('');
    }

    function renderPromptsTable() {
      const container = document.getElementById('prompts-table-container');
      const query = (document.getElementById('prompt-search').value || '').trim().toLowerCase();

      const filtered = [...allPrompts]
        .sort((a, b) => b.id - a.id)
        .filter(p => {
          if (promptCategoryFilter !== 'ALL' && p.category !== promptCategoryFilter) return false;
          if (query && !String(p.text || '').toLowerCase().includes(query)) return false;
          return true;
        });

      document.getElementById('prompts-showing-count').textContent =
        `${filtered.length} / ${allPrompts.length} тапшырма`;

      if (!filtered.length) {
        container.innerHTML = `
          <div class="empty">
            <div style="font-size:26px;margin-bottom:8px;">📝</div>
            <div style="font-weight:700;color:var(--text);margin-bottom:4px;">Тапшырмалар табылган жок</div>
            <div style="font-size:13px;">Жогорудагы форма аркылуу жаңы кыргызча STT же TTS сүйлөмдөрүн кошуңуз.</div>
          </div>`;
        return;
      }

      const rowsHtml = filtered.map(p => {
        const cat = String(p.category || 'STT').toUpperCase();
        const isSTT = cat === 'STT';
        const badgeClass = isSTT ? 'badge-stt' : 'badge-tts';
        const diff = (p.difficulty || 'medium').toLowerCase();
        const diffLabel = DIFFICULTY_LABELS[diff] || diff;
        const pts = p.points ?? p.points_reward ?? (DEFAULT_CATEGORY_POINTS[cat] || 10);
        return `
          <tr id="prompt-row-${p.id}">
            <td style="color:var(--muted);font-weight:700;width:64px;">#${p.id}</td>
            <td style="width:90px;">
              <span class="badge ${badgeClass}">${escapeHtml(cat)}</span>
            </td>
            <td style="font-weight:600;color:var(--slate-dark);">${escapeHtml(p.text)}</td>
            <td style="width:110px;">
              <span class="badge badge-${escapeHtml(diff)}">${escapeHtml(diffLabel)}</span>
            </td>
            <td style="width:110px;">
              <span class="pts-chip">+${pts} упай</span>
            </td>
            <td style="width:110px;text-align:right;">
              <button class="btn btn-reject btn-sm" onclick="deletePromptItem(${p.id})">Өчүрүү</button>
            </td>
          </tr>
        `;
      }).join('');

      container.innerHTML = `
        <div class="table-wrap">
          <table class="prompts-table">
            <thead>
              <tr>
                <th>ID</th>
                <th>Түрү</th>
                <th>Кыргызча текст</th>
                <th>Татаалдыгы</th>
                <th>Упай</th>
                <th style="text-align:right;">Аракет</th>
              </tr>
            </thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>
      `;
    }

    async function submitSinglePrompt(e) {
      e.preventDefault();
      const textEl = document.getElementById('single-text');
      const text = textEl.value.trim();
      if (!text) {
        showToast('Сураныч, кыргызча текстти жазыңыз');
        return;
      }
      const category = document.getElementById('single-category').value;
      const difficulty = document.getElementById('single-difficulty').value;
      const points = parseInt(document.getElementById('single-points').value, 10) || (DEFAULT_CATEGORY_POINTS[category] || 10);

      const btn = document.getElementById('btn-add-single');
      btn.disabled = true;
      try {
        const res = await fetch('/api/v1/prompts', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text, category, difficulty, points })
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || 'Кошуу учурунда ката кетти');
        }
        textEl.value = '';
        showToast(`✓ Жаңы ${category} тапшырма кошулду (+${points} упай)`);
        await fetchPrompts();
      } catch (err) {
        showToast('Ката: ' + err.message);
      } finally {
        btn.disabled = false;
      }
    }

    async function submitBulkPrompts(e) {
      e.preventDefault();
      const textarea = document.getElementById('bulk-texts');
      const lines = (textarea.value || '').split(/\\r?\\n/).map(s => s.trim()).filter(Boolean);
      if (!lines.length) {
        showToast('Сураныч, кеминде бир сүйлөм жазыңыз');
        return;
      }
      const category = document.getElementById('bulk-category').value;
      const difficulty = document.getElementById('bulk-difficulty').value;
      const points = parseInt(document.getElementById('bulk-points').value, 10) || (DEFAULT_CATEGORY_POINTS[category] || 10);

      const btn = document.getElementById('btn-add-bulk');
      btn.disabled = true;
      try {
        const res = await fetch('/api/v1/prompts/bulk', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ texts: lines, category, difficulty, points })
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || 'Массалык жүктөөдө ката кетти');
        }
        const result = await res.json();
        textarea.value = '';
        updateBulkLineCount();
        showToast(`✓ ${result.created_count} жаңы ${category} тапшырма ийгиликтүү жүктөлдү!`);
        await fetchPrompts();
      } catch (err) {
        showToast('Ката: ' + err.message);
      } finally {
        btn.disabled = false;
      }
    }

    async function deletePromptItem(id) {
      try {
        const res = await fetch(`/api/v1/prompts/${id}`, { method: 'DELETE' });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || 'Өчүрүү учурунда ката кетти');
        }
        showToast(`🗑 Тапшырма #${id} өчүрүлдү`);
        await fetchPrompts();
      } catch (err) {
        showToast('Ката: ' + err.message);
      }
    }

    async function reviewItem(id, newStatus) {
      try {
        const res = await fetch(`/api/v1/recordings/${id}/review`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ status: newStatus })
        });
        if (!res.ok) throw new Error('Баалоо учурунда ката кетти');
        const updated = await res.json();
        showToast(
          newStatus === 'approved'
            ? `✓ Жаздыруу #${id} кабыл алынды (+${updated.points_awarded} упай)`
            : `✕ Жаздыруу #${id} кайра жаздырууга жөнөтүлдү`
        );
        await Promise.all([fetchRecordings(), fetchLeaderboard()]);
      } catch (err) {
        showToast('Ката: ' + err.message);
      }
    }

    async function refreshAll() {
      await Promise.all([fetchRecordings(), fetchLeaderboard(), fetchPrompts()]);
    }

    refreshAll();
  </script>
</body>
</html>
"""


@app.get("/admin", response_class=HTMLResponse, tags=["Admin"])
def admin_dashboard():
    """Lightweight single-page HTML reviewer dashboard for live demo evaluations."""
    return HTMLResponse(content=ADMIN_DASHBOARD_HTML)
