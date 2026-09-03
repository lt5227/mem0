import json
import logging
import re
import unicodedata
import uuid
from datetime import datetime
from typing import Literal

from auth import require_admin, verify_auth
from db import SessionLocal, get_db
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from memory_store import SCAN_LIMIT, list_memory_rows, set_memory_categories
from models import Category
from pydantic import BaseModel, Field, field_validator
from schemas import MessageResponse
from server_state import get_memory_instance
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

router = APIRouter(prefix="/categories", tags=["categories"])

HEX_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")
MAX_CLASSIFY_BATCH = 200


def _slugify(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip().lower()
    normalized = re.sub(r"\s+", "-", normalized)
    normalized = re.sub(r"[^\w\-]", "", normalized, flags=re.UNICODE)
    normalized = re.sub(r"-+", "-", normalized).strip("-")
    return normalized[:80]


class CategoryBase(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    color: str = "#7C3AED"
    auto_assign: bool = True

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if not _slugify(value):
            raise ValueError("Category name must contain at least one letter or number.")
        return value

    @field_validator("color")
    @classmethod
    def validate_color(cls, value: str) -> str:
        if not HEX_COLOR.fullmatch(value):
            raise ValueError("Color must be a six-digit hex value such as #7C3AED.")
        return value.upper()


class CategoryCreate(CategoryBase):
    pass


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)
    color: str | None = None
    auto_assign: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not _slugify(value):
            raise ValueError("Category name must contain at least one letter or number.")
        return value

    @field_validator("color")
    @classmethod
    def validate_color(cls, value: str | None) -> str | None:
        if value is not None and not HEX_COLOR.fullmatch(value):
            raise ValueError("Color must be a six-digit hex value such as #7C3AED.")
        return value.upper() if value else value


class CategoryItem(CategoryBase):
    id: uuid.UUID
    slug: str
    memory_count: int = 0
    created_at: datetime
    updated_at: datetime


class CategoryList(BaseModel):
    items: list[CategoryItem]
    total: int
    assigned_memories: int
    uncategorized_memories: int
    scanned_memories: int


class AssignCategoriesRequest(BaseModel):
    memory_ids: list[str] = Field(min_length=1, max_length=200)
    categories: list[str] = Field(default_factory=list, max_length=20)
    mode: Literal["replace", "add", "remove"] = "replace"


class ClassifyRequest(BaseModel):
    memory_ids: list[str] | None = Field(default=None, max_length=MAX_CLASSIFY_BATCH)


def _category_counts() -> tuple[dict[str, int], int, int]:
    counts: dict[str, int] = {}
    assigned = 0
    rows = list_memory_rows(SCAN_LIMIT)
    for row in rows:
        categories = list((getattr(row, "payload", None) or {}).get("categories") or [])
        if categories:
            assigned += 1
        for slug in set(categories):
            counts[str(slug)] = counts.get(str(slug), 0) + 1
    return counts, assigned, len(rows)


def _serialize_category(category: Category, counts: dict[str, int]) -> CategoryItem:
    return CategoryItem(
        id=category.id,
        name=category.name,
        slug=category.slug,
        description=category.description,
        color=category.color,
        auto_assign=category.auto_assign,
        memory_count=counts.get(category.slug, 0),
        created_at=category.created_at,
        updated_at=category.updated_at,
    )


def _parse_category_response(response: str, allowed: set[str]) -> list[str]:
    candidate = response.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```(?:json)?\s*|\s*```$", "", candidate, flags=re.IGNORECASE)
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", candidate, flags=re.DOTALL)
        if not match:
            return []
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            return []
    values = parsed.get("categories", []) if isinstance(parsed, dict) else []
    return sorted({str(value) for value in values if str(value) in allowed})


def classify_memories(memory_ids: list[str], categories: list[dict[str, str]]) -> None:
    if not memory_ids or not categories:
        return
    memory = get_memory_instance()
    allowed = {item["slug"] for item in categories}
    catalog = "\n".join(f'- {item["slug"]}: {item["name"]} — {item["description"]}' for item in categories)
    for memory_id in memory_ids[:MAX_CLASSIFY_BATCH]:
        try:
            row = memory.vector_store.get(vector_id=memory_id)
            if row is None:
                continue
            text = str((getattr(row, "payload", None) or {}).get("data", ""))
            prompt = (
                "Classify the memory into zero or more categories from the catalog. "
                "Use only category slugs from the catalog and return JSON exactly as "
                '{"categories": ["slug"]}. Choose at most three.\n\n'
                f"Catalog:\n{catalog}\n\nMemory:\n{text}"
            )
            response = memory.llm.generate_response(
                [{"role": "user", "content": prompt}], response_format={"type": "json_object"}
            )
            set_memory_categories(memory_id, _parse_category_response(response, allowed))
        except Exception:
            logging.exception("Failed to classify memory %s", memory_id)


def classify_new_memories(memory_ids: list[str]) -> None:
    session = SessionLocal()
    try:
        categories = session.scalars(select(Category).where(Category.auto_assign.is_(True))).all()
        classify_memories(
            memory_ids,
            [
                {"slug": category.slug, "name": category.name, "description": category.description}
                for category in categories
            ],
        )
    except Exception:
        logging.exception("Failed to load categories for automatic classification")
    finally:
        session.close()


@router.get("", response_model=CategoryList)
def list_categories(_auth=Depends(verify_auth), db: Session = Depends(get_db)):
    categories = db.scalars(select(Category).order_by(Category.name)).all()
    counts, assigned, scanned = _category_counts()
    return CategoryList(
        items=[_serialize_category(category, counts) for category in categories],
        total=len(categories),
        assigned_memories=assigned,
        uncategorized_memories=max(0, scanned - assigned),
        scanned_memories=scanned,
    )


@router.post("", response_model=CategoryItem, status_code=201)
def create_category(body: CategoryCreate, _auth=Depends(require_admin), db: Session = Depends(get_db)):
    category = Category(**body.model_dump(), slug=_slugify(body.name))
    db.add(category)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A category with this name already exists.")
    db.refresh(category)
    return _serialize_category(category, {})


@router.put("/{category_id}", response_model=CategoryItem)
def update_category(
    category_id: uuid.UUID,
    body: CategoryUpdate,
    _auth=Depends(require_admin),
    db: Session = Depends(get_db),
):
    category = db.get(Category, category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="Category not found.")
    old_slug = category.slug
    values = body.model_dump(exclude_unset=True)
    if "name" in values:
        values["slug"] = _slugify(values["name"])
    for key, value in values.items():
        setattr(category, key, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="A category with this name already exists.")
    db.refresh(category)
    if category.slug != old_slug:
        for row in list_memory_rows(SCAN_LIMIT):
            payload = getattr(row, "payload", None) or {}
            current = list(payload.get("categories") or [])
            if old_slug in current:
                set_memory_categories(
                    str(row.id),
                    [category.slug if slug == old_slug else slug for slug in current],
                )
    counts, _, _ = _category_counts()
    return _serialize_category(category, counts)


@router.delete("/{category_id}", response_model=MessageResponse)
def delete_category(category_id: uuid.UUID, _auth=Depends(require_admin), db: Session = Depends(get_db)):
    category = db.get(Category, category_id)
    if category is None:
        raise HTTPException(status_code=404, detail="Category not found.")
    for row in list_memory_rows(SCAN_LIMIT):
        payload = getattr(row, "payload", None) or {}
        current = list(payload.get("categories") or [])
        if category.slug in current:
            set_memory_categories(str(row.id), [slug for slug in current if slug != category.slug])
    db.delete(category)
    db.commit()
    return MessageResponse(message="Category deleted")


@router.post("/assign")
def assign_categories(body: AssignCategoriesRequest, _auth=Depends(require_admin), db: Session = Depends(get_db)):
    known = set(db.scalars(select(Category.slug)).all())
    unknown = sorted(set(body.categories) - known)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown categories: {', '.join(unknown)}")
    updated = 0
    memory = get_memory_instance()
    for memory_id in body.memory_ids:
        row = memory.vector_store.get(vector_id=memory_id)
        if row is None:
            continue
        current = set((getattr(row, "payload", None) or {}).get("categories") or [])
        if body.mode == "add":
            next_categories = current | set(body.categories)
        elif body.mode == "remove":
            next_categories = current - set(body.categories)
        else:
            next_categories = set(body.categories)
        updated += int(set_memory_categories(memory_id, sorted(next_categories)))
    return {"message": "Categories assigned", "updated": updated}


@router.post("/classify", status_code=202)
def classify_category_batch(
    body: ClassifyRequest,
    background_tasks: BackgroundTasks,
    _auth=Depends(require_admin),
    db: Session = Depends(get_db),
):
    categories = db.scalars(select(Category).where(Category.auto_assign.is_(True)).order_by(Category.name)).all()
    if not categories:
        raise HTTPException(status_code=400, detail="Create at least one auto-assign category first.")
    memory_ids = body.memory_ids or [str(row.id) for row in list_memory_rows(MAX_CLASSIFY_BATCH)]
    catalog = [
        {"slug": category.slug, "name": category.name, "description": category.description}
        for category in categories
    ]
    background_tasks.add_task(classify_memories, memory_ids, catalog)
    return {"message": "Classification queued", "queued": len(memory_ids)}
