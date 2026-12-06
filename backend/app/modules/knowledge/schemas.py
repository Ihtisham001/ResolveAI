"""API shapes for knowledge base articles (P7-T1, API_DESIGN "Knowledge base & RAG")."""

import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.modules.knowledge.models import BODY_MAX, TITLE_MAX
from app.modules.tickets.schemas import CategoryRef, UserRef

ArticleStatus = Literal["draft", "published", "archived"]
IndexStatus = Literal["not_indexed", "queued", "indexed", "failed"]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=TITLE_MAX)]
Body = Annotated[str, StringConstraints(max_length=BODY_MAX)]


class ArticleSummary(BaseModel):
    id: uuid.UUID
    title: str
    status: ArticleStatus
    category: CategoryRef | None
    index_status: IndexStatus
    version: int
    published_at: datetime | None
    updated_at: datetime
    updated_by: UserRef | None


class Article(ArticleSummary):
    body_markdown: str
    author: UserRef | None
    archived_at: datetime | None
    created_at: datetime


class CreateArticle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title
    body_markdown: Body = ""
    category_id: uuid.UUID | None = None


class UpdateArticle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Title | None = None
    body_markdown: Body | None = None
    category_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("provide title, body_markdown and/or category_id")
        for name in ("title", "body_markdown"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class ArticleCounts(BaseModel):
    draft: int = Field(ge=0)
    published: int = Field(ge=0)
    archived: int = Field(ge=0)
