"""Schemas for the five services + subjects/RAG + exams."""
from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, Field


class EssayGenerateRequest(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    subject: Optional[str] = Field(default=None, max_length=255)
    work_type: str = Field(default="referat", pattern="^(referat|mustaqil_ish|kurs_ishi|hisobot)$")
    volume_pages: int = Field(default=10, ge=1, le=100)
    format: str = Field(default="docx", pattern="^(docx|pdf)$")
    language: str = Field(default="uz", pattern="^(uz|ru|en)$")


class PresentationGenerateRequest(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    subject: Optional[str] = Field(default=None, max_length=255)
    slides_count: int = Field(default=10, ge=3, le=40)
    format: str = Field(default="pptx", pattern="^(pptx|pdf)$")
    template: Optional[str] = Field(default="default", max_length=100)


class TutorAskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    subject: Optional[str] = Field(default=None, max_length=255)
    level: str = Field(default="student", pattern="^(school|student|advanced)$")
    session_id: Optional[UUID] = None


class SubjectCreate(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    description: Optional[str] = Field(default=None, max_length=2000)


class SubjectOut(BaseModel):
    id: UUID
    name: str
    description: Optional[str] = None
    materials_count: int = 0
    created_at: datetime
    model_config = {"from_attributes": True}


class MaterialOut(BaseModel):
    id: UUID
    subject_id: UUID
    title: str
    file_type: str
    page_count: Optional[int] = None
    char_count: int = 0
    created_at: datetime
    model_config = {"from_attributes": True}


class SubjectChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    session_id: Optional[UUID] = None


class SourceRef(BaseModel):
    material_id: UUID
    title: str
    page: Optional[int] = None
    snippet: str = ""


class ChatResponse(BaseModel):
    answer: str
    sources: list[SourceRef] = []
    session_id: UUID
    ai_mode: str  # "real" | "demo"
    provider: str
    found_in_materials: bool = True


class QuestionOut(BaseModel):
    id: UUID
    question_text: str
    options: list[str] = []
    correct_answer: Optional[str] = None
    explanation: Optional[str] = None
    page_number: Optional[int] = None
    question_number: int = 0
    is_verified: bool = False
    model_config = {"from_attributes": True}


class QuestionUpdate(BaseModel):
    question_text: Optional[str] = None
    options: Optional[list[str]] = None
    correct_answer: Optional[str] = None
    explanation: Optional[str] = None
    is_verified: Optional[bool] = None


class ExamOut(BaseModel):
    id: UUID
    title: str
    status: str
    total_questions: int
    created_at: datetime
    model_config = {"from_attributes": True}


class ExamSubmitRequest(BaseModel):
    answers: dict[str, str]  # question_id -> "A"


class ExamResult(BaseModel):
    attempt_id: UUID
    score_percent: float
    correct: int
    total: int
    details: list[dict] = []


class TaskOut(BaseModel):
    id: UUID
    status: str
    service_slug: Optional[str] = None
    error_message: Optional[str] = None
    output_data: Optional[dict] = None  # {document_id, ai_mode, ...} on success
    retry_count: int = 0
    created_at: datetime
    completed_at: Optional[datetime] = None
    model_config = {"from_attributes": True}


class DocumentOut(BaseModel):
    id: UUID
    title: str
    document_type: str
    status: str
    topic: str
    subject: Optional[str] = None
    work_type: Optional[str] = None
    volume_pages: Optional[int] = None
    file_format: Optional[str] = None
    page_count: Optional[int] = None
    word_count: Optional[int] = None
    ai_mode: Optional[str] = None
    created_at: datetime
    model_config = {"from_attributes": True}
