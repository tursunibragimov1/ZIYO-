"""Import all models so SQLAlchemy metadata is complete."""
from app.models.base import Base, UUID, JSONB
from app.models.user import (
    User, UserRole, UserTier,
    ReferralReward, ReferralRewardStatus,
    PromoCode, PromoCodeUsage, ReferralCampaign,
)
from app.models.service import (
    Service, ServiceType, UserServiceUsage, Task, TaskStatus,
)
from app.models.content import Document, DocumentType, DocumentStatus, Presentation
from app.models.learning import (
    Subject, Material, MaterialChunk,
    ChatSession, ChatMessage,
    Exam, ExamStatus, Question, ExamAttempt,
    AdminAction, SystemLog, AIProviderStatus,
)

from app.models.settings import AppSetting

__all__ = [
    "Base", "UUID", "JSONB",
    "User", "UserRole", "UserTier",
    "ReferralReward", "ReferralRewardStatus",
    "PromoCode", "PromoCodeUsage", "ReferralCampaign",
    "Service", "ServiceType", "UserServiceUsage", "Task", "TaskStatus",
    "Document", "DocumentType", "DocumentStatus", "Presentation",
    "Subject", "Material", "MaterialChunk",
    "ChatSession", "ChatMessage",
    "Exam", "ExamStatus", "Question", "ExamAttempt",
    "AdminAction", "SystemLog", "AIProviderStatus", "AppSetting",
]
