# ZIYO+ Platform Architecture

## Overview
ZIYO+ is an AI-powered educational platform for Uzbek students with web and Telegram interfaces sharing a unified backend.

## Tech Stack
- **Backend**: Python + FastAPI
- **Frontend**: Next.js (App Router) with TypeScript
- **Telegram Bot**: python-telegram-bot
- **Database**: PostgreSQL (production) / SQLite (local dev)
- **ORM**: SQLAlchemy 2.0 + Alembic
- **Auth**: JWT tokens, bcrypt password hashing
- **File Processing**: python-docx, python-pptx, PyMuPDF
- **OCR**: Tesseract (local) with adapter pattern for alternatives
- **AI**: Adapter pattern for multiple providers (free tiers prioritized)
- **RAG**: Vector embeddings + pgvector (PostgreSQL) or FAISS (local)
- **Task Queue**: Redis + Celery (production) / in-memory (local dev)

## Project Structure
```
ziyo-plus/
├── backend/
│   ├── app/
│   │   ├── api/           # API routes
│   │   ├── core/          # Config, security, database
│   │   ├── models/        # SQLAlchemy models
│   │   ├── schemas/       # Pydantic schemas
│   │   ├── services/      # Business logic
│   │   ├── tasks/         # Celery tasks
│   │   ├── utils/         # Helpers
│   │   └── main.py        # FastAPI app entry
│   ├── tests/
│   ├── alembic/
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/
│   ├── src/
│   │   ├── app/           # Next.js App Router pages
│   │   ├── components/    # React components
│   │   ├── lib/           # Utilities, API client
│   │   ├── hooks/         # Custom hooks
│   │   └── types/         # TypeScript types
│   ├── package.json
│   └── Dockerfile
├── telegram-bot/
│   ├── bot/
│   │   ├── handlers/      # Command/message handlers
│   │   ├── keyboards/     # Inline/reply keyboards
│   │   ├── states/        # FSM states
│   │   └── main.py        # Bot entry
│   └── requirements.txt
├── shared/                # Shared types/constants
├── docker-compose.yml
├── .env.example
└── README.md
```

## Database Schema

### Users
- id (UUID, PK)
- email (unique)
- phone (unique, nullable)
- password_hash
- full_name
- role (user/admin)
- tier (free/premium)
- credits (integer)
- referral_code (unique)
- referred_by (FK to users.id, nullable)
- is_active, is_verified
- created_at, updated_at

### Referral System
- ReferralReward: id, referrer_id, referred_id, reward_type, amount, status, created_at
- ReferralCampaign: id, name, reward_config, start_date, end_date, is_active
- PromoCode: id, code, reward_config, max_uses, used_count, expires_at, is_active

### Services & Usage
- Service: id, name, slug, credit_cost, tier_required, is_active
- UserServiceUsage: id, user_id, service_id, credits_used, status, result_data, created_at
- Task: id, user_id, service_id, status (QUEUED/RUNNING/WAITING/FAILED/SUCCEEDED), input_data, output_data, error, retry_count, created_at, started_at, completed_at

### Content Generation
- Document: id, user_id, title, type (essay/presentation), status, file_path, page_count, source_material_ids, created_at
- Presentation: id, document_id, slides_count, template, created_at

### AI Tutor & RAG
- Subject: id, user_id, name, description, created_at
- Material: id, subject_id, title, file_path, file_type, page_count, vector_index_path, created_at
- MaterialChunk: id, material_id, content, page_number, chunk_index, embedding_vector
- ChatSession: id, user_id, subject_id, title, created_at
- ChatMessage: id, session_id, role (user/assistant), content, sources (JSON), created_at

### Exams & OCR
- Exam: id, user_id, title, source_file_path, total_questions, created_at
- Question: id, exam_id, question_text, options (JSON), correct_answer, explanation, page_number, question_number
- ExamAttempt: id, exam_id, user_id, score, answers (JSON), started_at, completed_at

### Admin & Audit
- AdminAction: id, admin_id, action, target_type, target_id, details, created_at
- SystemLog: id, level, message, context, created_at
- AIProviderStatus: id, provider_name, is_available, last_checked, error_message

## API Endpoints

### Auth
- POST /api/v1/auth/register
- POST /api/v1/auth/login
- POST /api/v1/auth/refresh
- POST /api/v1/auth/verify-email
- POST /api/v1/auth/forgot-password
- POST /api/v1/auth/reset-password
- GET /api/v1/auth/me

### User Profile
- GET /api/v1/users/me
- PATCH /api/v1/users/me
- DELETE /api/v1/users/me
- GET /api/v1/users/me/credits
- GET /api/v1/users/me/history
- GET /api/v1/users/me/referrals

### Services
- GET /api/v1/services
- POST /api/v1/services/essay/generate
- POST /api/v1/services/presentation/generate
- POST /api/v1/services/exam/process
- POST /api/v1/services/tutor/ask
- POST /api/v1/services/subjects
- GET /api/v1/services/subjects
- POST /api/v1/services/subjects/{id}/materials
- GET /api/v1/services/subjects/{id}/materials
- POST /api/v1/services/subjects/{id}/chat
- POST /api/v1/services/spell-check

### Referral
- GET /api/v1/referral/code
- GET /api/v1/referral/stats
- GET /api/v1/referral/history
- POST /api/v1/referral/apply-promo

### Admin
- GET /api/v1/admin/users
- PATCH /api/v1/admin/users/{id}
- GET /api/v1/admin/services
- PATCH /api/v1/admin/services/{id}
- GET /api/v1/admin/referral/rewards
- PATCH /api/v1/admin/referral/rewards
- GET /api/v1/admin/promo-codes
- POST /api/v1/admin/promo-codes
- GET /api/v1/admin/ai-providers
- GET /api/v1/admin/tasks
- GET /api/v1/admin/logs
- GET /api/v1/admin/audit

## AI Provider Adapter Pattern

```python
class AIProvider(ABC):
    @abstractmethod
    async def generate_text(self, prompt: str, **kwargs) -> str: ...
    @abstractmethod
    async def generate_structured(self, prompt: str, schema: dict, **kwargs) -> dict: ...
    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]: ...
    @abstractmethod
    def get_name(self) -> str: ...
    @abstractmethod
    def is_available(self) -> bool: ...
    @abstractmethod
    def get_remaining_quota(self) -> int: ...
```

Providers (priority order for free tiers):
1. **Ollama** (local, completely free) - Llama 3, Mistral, etc.
2. **Groq** (free tier: 14,400 req/day) - Llama 3, Mixtral
3. **Google Gemini** (free tier: 60 req/min) - Gemini 1.5 Flash
4. **Hugging Face Inference** (free tier) - Various models
5. **OpenRouter** (free models) - Various

## Task Processing Flow

1. User requests service → API creates Task (QUEUED)
2. Celery worker picks up task → Task status RUNNING
3. Check user credits & tier → if insufficient: FAILED
4. Call AI provider via adapter → if quota exceeded: WAITING (retry later)
5. Process result (generate DOCX/PPTX/PDF) → save file
6. Deduct credits, update Task → SUCCEEDED
7. Notify user (WebSocket/polling/Telegram)

## Security
- JWT access tokens (15 min) + refresh tokens (7 days)
- bcrypt for passwords (cost=12)
- Rate limiting: 100 req/min per IP, 1000 req/hour per user
- File upload: max 50MB, allowed types only
- Path traversal protection
- SQL injection prevention via ORM
- CORS configured for frontend domain only
- Admin actions require admin role + audit logging

## Environment Variables
See .env.example for all required variables.

## Deployment
- Docker Compose for local dev
- Production: Kubernetes or Docker Swarm
- PostgreSQL + Redis managed services
- Nginx reverse proxy + SSL
- Monitoring: Prometheus + Grafana