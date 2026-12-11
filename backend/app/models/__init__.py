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
    Subject, Material, MaterialPage, MaterialChunk,
    ChatSession, ChatMessage,
    Exam, ExamStatus, Question, ExamAttempt,
    AdminAction, SystemLog, AIProviderStatus,
    UsageDaily, AuditLog,
)

from app.models.settings import AppSetting

__all__ = [
    "Base", "UUID", "JSONB",
    "User", "UserRole", "UserTier",
    "ReferralReward", "ReferralRewardStatus",
    "PromoCode", "PromoCodeUsage", "ReferralCampaign",
    "Service", "ServiceType", "UserServiceUsage", "Task", "TaskStatus",
    "Document", "DocumentType", "DocumentStatus", "Presentation",
    "Subject", "Material", "MaterialPage", "MaterialChunk",
    "UsageDaily", "AuditLog",
    "ChatSession", "ChatMessage",
    "Exam", "ExamStatus", "Question", "ExamAttempt",
    "AdminAction", "SystemLog", "AIProviderStatus", "AppSetting",
]
