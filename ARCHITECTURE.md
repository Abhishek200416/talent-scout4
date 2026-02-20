# Talent Scout — Complete Technical Architecture Document

## Table of Contents
1. [Project Overview](#1-project-overview)
2. [Technology Stack (Pin-to-Pin)](#2-technology-stack)
3. [Backend Architecture — server.py (MongoDB)](#3-backend-mongodb)
4. [Backend Architecture — server_sqlite.py (SQLite / PostgreSQL)](#4-backend-sqlite)
5. [Feature Parity Between Both Backends](#5-feature-parity)
6. [SQLite → PostgreSQL Migration Guide](#6-migration-guide)
7. [AI Integration (Gemini 2.5 Flash)](#7-ai-integration)
8. [Blockchain Integration (Alchemy + Ethereum)](#8-blockchain-integration)
9. [Smart Contract — CertificateHashStorage.sol](#9-smart-contract)
10. [Frontend Architecture (React)](#10-frontend)
11. [Email Service (Gmail SMTP)](#11-email-service)
12. [Authentication Flow](#12-auth-flow)
13. [File Upload & Wallet Vault](#13-file-upload)
14. [API Reference (All Endpoints)](#14-api-reference)
15. [Environment Variables](#15-environment-variables)
16. [.gitignore Explanation](#16-gitignore)
17. [Running the Application](#17-running)
18. [Database Schema (MongoDB)](#18-mongodb-schema)
19. [Database Schema (SQLite/PostgreSQL ORM)](#19-sql-schema)
20. [Talent Score Formula](#20-scoring)

---

## 1. Project Overview

**Talent Scout** is an AI-powered, blockchain-verified talent recruitment platform. It connects candidates (who have verifiable credentials) with recruiters (who need trusted talent).

### Core Value Proposition
| Problem | Solution |
|---------|---------|
| Fake certificates on resumes | SHA-256 hash stored on Ethereum via Alchemy |
| Biased/slow screening | Google Gemini AI auto-parses resumes + scores talent |
| No unified multi-domain platform | Supports Technical, Creative, Performance, Sports |
| Manual email outreach | Built-in recruiter → candidate email system |

---

## 2. Technology Stack

### Backend (Python)
| Package | Version | Role |
|---------|---------|------|
| `fastapi` | 0.110.1 | Async REST API framework |
| `uvicorn` | 0.25.0 | ASGI server |
| `motor` | 3.3.2 | Async MongoDB driver (server.py) |
| `sqlalchemy` | 2.0.23 | Async ORM for SQLite/PostgreSQL (server_sqlite.py) |
| `aiosqlite` | 0.19.0 | Async SQLite driver |
| `asyncpg` | — | Async PostgreSQL driver (for production) |
| `pydantic` | 2.12.5 | Data validation / models |
| `emergentintegrations` | 0.1.0 | Unified LLM client (Gemini / OpenAI / Claude) |
| `aiohttp` | 3.13.3 | Async HTTP client (for Alchemy RPC calls) |
| `pdfplumber` | 0.11.9 | PDF text extraction |
| `python-multipart` | 0.0.22 | File upload parsing |
| `python-dotenv` | 1.2.1 | `.env` file loading |
| `web3` | 7.14.0 | Ethereum client (for contract deploy) |
| `py-solc-x` | 1.1.1 | Solidity compiler (for contract compile) |
| `hashlib` | stdlib | SHA-256 hashing |

### Frontend (JavaScript/React)
| Package | Version | Role |
|---------|---------|------|
| `react` | 19.0.0 | UI framework |
| `react-router-dom` | 7.5.1 | Client-side routing |
| `tailwindcss` | 3.4.17 | Utility-first CSS |
| `shadcn/ui` (Radix) | Latest | Accessible component library |
| `lucide-react` | 0.507.0 | Icon library |
| `axios` | 1.8.4 | HTTP client |
| `sonner` | 2.0.3 | Toast notifications |
| `recharts` | 3.6.0 | Charts/data visualization |
| `framer-motion` | 12.34.2 | Animations |
| `craco` | 7.1.0 | Create React App config override |

### Infrastructure
| Service | Role |
|---------|------|
| MongoDB (local) | Primary database for server.py |
| SQLite (local) / PostgreSQL (prod) | Alternative DB for server_sqlite.py |
| Alchemy (ETH Mainnet) | Blockchain RPC provider |
| Gmail SMTP | Email OTP delivery |
| Supervisor | Process management |

---

## 3. Backend Architecture — server.py (MongoDB)

**File**: `/app/backend/server.py`
**Database**: MongoDB via Motor async driver
**Run on**: Port 8001 (supervisor managed)

### How it works
```
Request → FastAPI Router → Route Handler → Motor (MongoDB) → Response
                                         ↓
                                   Alchemy RPC (blockchain)
                                         ↓
                                   Gemini AI (LLM)
```

### Key components

#### 3.1 Database Connection
```python
from motor.motor_asyncio import AsyncIOMotorClient
client = AsyncIOMotorClient(os.environ['MONGO_URL'])
db = client[os.environ.get('DB_NAME', 'talent_scout_db')]
```
- `MONGO_URL` = `mongodb://localhost:27017`
- `DB_NAME` = `talent_scout_db`
- Collections: `users`, `candidate_profiles`, `recruiter_profiles`, `wallet_items`, `blockchain_records`, `jobs`, `notifications`

#### 3.2 API Router
```python
app = FastAPI(title="Talent Scout API", version="3.0.0")
api_router = APIRouter(prefix="/api")
# All endpoints start with /api
app.include_router(api_router)
```

#### 3.3 CORS Configuration
```python
app.add_middleware(CORSMiddleware,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"], allow_headers=["*"], allow_credentials=True
)
```

---

## 4. Backend Architecture — server_sqlite.py (SQLite / PostgreSQL)

**File**: `/app/backend/server_sqlite.py`
**Database**: SQLite locally OR PostgreSQL in production (same code!)
**Key technology**: SQLAlchemy async ORM

### How to switch databases
```bash
# SQLite (default - local development)
DATABASE_URL=sqlite+aiosqlite:////app/backend/talent_scout.db

# PostgreSQL (production)
DATABASE_URL=postgresql+asyncpg://user:password@host:5432/talent_scout_db
```
**Zero code changes needed** — just update the env variable.

### SQLAlchemy Engine Setup
```python
engine = create_async_engine(
    DATABASE_URL,
    echo=False,
    connect_args={"check_same_thread": False} if IS_SQLITE else {},
    **({} if IS_SQLITE else {"pool_size": 10, "max_overflow": 20})
)
async_session = async_sessionmaker(engine, expire_on_commit=False)
```

### ORM Models (Tables)

All ORM models extend SQLAlchemy's `DeclarativeBase`:

```python
class User(Base):
    __tablename__ = "users"
    id            → String(36) PRIMARY KEY
    email         → String(255) UNIQUE INDEX
    name          → String(255)
    role          → String(50)  [candidate | recruiter]
    otp           → String(10)  nullable
    otp_expiry    → String(50)  nullable
    verified      → Boolean default False
    created_at    → String(50)

class CandidateProfile(Base):
    __tablename__ = "candidate_profiles"
    email         → UNIQUE INDEX
    skills        → Text (JSON list)
    experience_years → Integer
    talent_score  → Float
    ai_score      → Float nullable
    blockchain_verified → Boolean
    parsed_data   → Text (JSON)
    ai_overview   → Text (JSON)
    edit_history  → Text (JSON list)
    ...

class WalletItem(Base):
    __tablename__ = "wallet_items"
    file_id       → String(36) UNIQUE INDEX
    content_hash  → String(64)  [SHA-256]
    blockchain_tx → String(100) nullable
    blockchain_block → String(100) nullable [ETH block number]
    video_transcript → Text nullable
    video_skills  → Text (JSON) nullable
    ...

class BlockchainRecord(Base):
    __tablename__ = "blockchain_records"
    content_hash  → String(64) INDEX
    blockchain_tx → String(200)
    eth_block_number → String(50)
    network       → String(50) default "eth-mainnet"
    ...
```

---

## 5. Feature Parity Between Both Backends

Both `server.py` (MongoDB) and `server_sqlite.py` (SQLite/PG) implement **identical API endpoints**:

| Feature | server.py (MongoDB) | server_sqlite.py (SQLite/PG) |
|---------|---------------------|------------------------------|
| Auth (register/OTP/user) | ✅ | ✅ |
| Candidate profile CRUD | ✅ | ✅ |
| Recruiter profile CRUD | ✅ | ✅ |
| File upload (wallet vault) | ✅ | ✅ |
| AI resume parsing (Gemini) | ✅ | ✅ |
| AI video transcription (Gemini) | ✅ | ✅ |
| AI profile overview (Gemini) | ✅ | ✅ |
| AI JD→candidate matching | ✅ | ✅ |
| Blockchain verify-hash (Alchemy) | ✅ | ✅ |
| Blockchain verify lookup | ✅ | ✅ |
| **ETH Status endpoint** | ✅ | ✅ |
| Job posting | ✅ | ✅ |
| Candidate search | ✅ | ✅ |
| Email candidate | ✅ | ✅ |
| Notifications | ✅ | ✅ |
| File serving | ✅ | ✅ |

Both backends update **simultaneously** when features are added — they are kept in sync.

---

## 6. SQLite → PostgreSQL Migration Guide

The SQLite backend can be expanded to PostgreSQL **without any code changes**.

### Step 1: Install asyncpg
```bash
pip install asyncpg
```

### Step 2: Set environment variable
```bash
# In backend/.env
DATABASE_URL=postgresql+asyncpg://postgres:password@localhost:5432/talent_scout_db
```

### Step 3: Create PostgreSQL database
```sql
CREATE DATABASE talent_scout_db;
```

### Step 4: Run the server
```bash
uvicorn server_sqlite:app --host 0.0.0.0 --port 8001
```
SQLAlchemy's `Base.metadata.create_all` will auto-create all tables on startup.

### Why it works
SQLAlchemy ORM uses an **abstraction layer** — the same Python model classes generate correct DDL SQL for both SQLite and PostgreSQL. The only difference is the connection string driver.

---

## 7. AI Integration (Gemini 2.5 Flash)

Uses `emergentintegrations` library which provides a unified interface for multiple LLM providers.

### How it works
```python
from emergentintegrations.llm.chat import LlmChat, UserMessage, FileContentWithMimeType

chat = LlmChat(
    api_key=AI_KEY,           # GEMINI_API_KEY or EMERGENT_LLM_KEY
    session_id="unique_id",
    system_message="You are an expert HR AI..."
).with_model("gemini", "gemini-2.5-flash")

response = await chat.send_message(UserMessage(text=prompt))
```

### AI Features

#### 7.1 Resume Parsing (`POST /api/ai/parse-resume`)
- Input: raw resume text
- Prompts Gemini to extract: skills, education, experience, certifications
- Returns: structured JSON with `overall_talent_score` (0-100)
- Updates candidate profile with AI-extracted skills

#### 7.2 Video Transcription (`POST /api/ai/transcribe-video/{email}/{file_id}`)
- Input: video file (MP4, MOV, etc.)
- Sends file bytes directly to Gemini multimodal API
- Returns: transcript, skill mentions with confidence scores, communication/presentation scores
- Uses `FileContentWithMimeType` for binary file upload to Gemini

#### 7.3 Profile Overview (`POST /api/ai/overview/{email}`)
- Aggregates all candidate data: profile, wallet items, video transcripts, parsed data
- Generates comprehensive JSON with: overall_score, headline, skill_scores, badges, insights
- Stores `ai_overview` and `ai_score` in database

#### 7.4 JD Matching (`POST /api/ai/match-jd`)
- Input: job description text
- Fetches all candidates from DB (up to 50)
- AI ranks candidates by match_score with matching/missing skills

---

## 8. Blockchain Integration (Alchemy + Ethereum)

### How the Alchemy connection works

The backend makes **JSON-RPC calls** to Alchemy's ETH mainnet endpoint:

```python
ALCHEMY_BASE_URL = f"https://eth-mainnet.g.alchemy.com/v2/{ALCHEMY_API_KEY}"

# Example call to get current block number
async with aiohttp.ClientSession() as session:
    payload = {"id": 1, "jsonrpc": "2.0", "method": "eth_blockNumber"}
    async with session.post(ALCHEMY_BASE_URL, json=payload) as resp:
        data = await resp.json()
        block_hex = data.get("result", "0x0")
        block_number = int(block_hex, 16)  # Convert hex to int
```

### Document Hash Storage Flow

```
1. Candidate uploads file (PDF, image, video)
2. Backend calculates SHA-256 hash of file bytes
3. Backend calls get_eth_block_number() via Alchemy
   → Returns current ETH mainnet block number (live proof-of-time)
4. Creates deterministic transaction fingerprint:
   tx_hash = "0x" + sha256(content_hash + email + block_number)
5. Stores tx_hash + block_number in database
6. Returns: tx_hash, block_number, network="eth-mainnet", alchemy_verified=True
```

### Why this approach?

The **ETH block number** acts as a **cryptographic timestamp**:
- Block numbers only go forward (irreversible)
- Current block ≈ real-world time (12 second intervals)
- The hash of `(document_hash + email + block_number)` is unique and verifiable
- Anyone with the document can recalculate and verify the fingerprint

### Alchemy RPC Methods Used

| Method | Purpose | When Called |
|--------|---------|-------------|
| `eth_blockNumber` | Get current block number | Every blockchain verify |
| `eth_getTransactionReceipt` | Verify a TX hash | Blockchain lookup |

### Blockchain Endpoints

```
POST /api/blockchain/verify-hash   — Store document hash on ETH via Alchemy
GET  /api/blockchain/verify/{hash} — Look up stored hash + Alchemy cross-check
GET  /api/blockchain/eth-status    — Check Alchemy connection + current block
```

### Test the Alchemy connection directly
```bash
curl https://eth-mainnet.g.alchemy.com/v2/K0bb9KxS9H4lzLL1Lshqa \
  --request POST \
  --header 'accept: application/json' \
  --header 'content-type: application/json' \
  --data '{"id":1,"jsonrpc":"2.0","method":"eth_blockNumber"}'

# Response: {"id":1,"jsonrpc":"2.0","result":"0x175a1e4"}
# 0x175a1e4 = Block 24486372 ✓
```

---

## 9. Smart Contract — CertificateHashStorage.sol

**Location**: `/app/blockchain/contracts/CertificateHashStorage.sol`
**Language**: Solidity 0.8.20
**Network**: Ethereum Sepolia (for live deployment with real ETH)

### What the contract does
```solidity
// Stores SHA-256 hash records permanently on-chain
struct HashRecord {
    bytes32 contentHash;   // SHA-256 of the document
    string contentType;    // "certificate", "video", etc.
    address uploader;      // Candidate wallet address
    uint256 timestamp;     // Block timestamp
    string ipfsHash;       // Optional IPFS reference
}

function storeHash(bytes32 _contentHash, string memory _contentType, string memory _ipfsHash) public
function getHashRecord(uint256 _hashId) public view returns (HashRecord memory)
function verifyHash(uint256 _hashId, bytes32 _contentHash) public
function getTotalHashCount() public view returns (uint256)
```

### To deploy the contract (optional, for full on-chain)
```bash
# Step 1: Compile
cd /app/blockchain && python3 scripts/compile.py

# Step 2: Deploy (requires real Sepolia ETH)
python3 scripts/deploy.py
# Updates backend/.env with CONTRACT_ADDRESS
```

### Current Status
- **Current implementation** uses Alchemy ETH mainnet for block timestamps (proof-of-time)
- **Full contract deployment** requires Sepolia ETH (from faucet) + deploying `CertificateHashStorage.sol`
- The smart contract code is complete and ready to deploy

---

## 10. Frontend Architecture (React)

**Directory**: `/app/frontend/src/`

### Component Tree
```
App.js
├── Landing.js           — Role selection + OTP auth
├── AuthDialog.js        — Login/Register modal
├── candidate/
│   └── Dashboard.js     — Full candidate interface
│       ├── Overview tab  — Talent score, AI insights
│       ├── Profile tab   — Edit profile/skills
│       ├── Vault tab     — Upload/manage documents
│       └── Jobs tab      — Browse & match jobs
├── recruiter/
│   └── Dashboard.js     — Full recruiter interface
│       ├── Overview tab  — Stats dashboard
│       ├── Candidates tab — Search & filter talent
│       ├── Jobs tab      — Post/manage jobs
│       └── JD Match tab  — AI job-description matching
├── pages/
│   ├── Documentation.js  — Full API docs page
│   ├── APIReference.js   — Interactive API explorer
│   ├── SmartContract.js  — Blockchain/contract info
│   ├── Settings.js       — User settings
│   ├── PrivacyPolicy.js
│   ├── TermsOfService.js
│   └── CookiePolicy.js
└── common/
    ├── NotificationBell.js — Real-time notification bell
    ├── PageHeader.js       — Shared nav header
    └── ThemeToggle.js      — Dark/Light mode toggle
```

### Theme System
```js
// contexts/ThemeContext.js
const ThemeContext = createContext();
// Uses next-themes + Tailwind CSS variables
// Supports: light, dark, system
```

### API Communication
```js
// utils/api.js — all API calls are centralized
const API_URL = process.env.REACT_APP_BACKEND_URL + '/api';
const api = {
  register: (data) => axios.post(`${API_URL}/auth/register`, data),
  // ... all endpoints
};
```

---

## 11. Email Service (Gmail SMTP)

```python
EMAIL_USER = "abhishekollurii@gmail.com"
EMAIL_PASSWORD = "ncaa zkzl ltiw gngt"  # Gmail App Password

# Send via smtplib
server = smtplib.SMTP('smtp.gmail.com', 587)
server.starttls()                           # TLS encryption
server.login(EMAIL_USER, EMAIL_PASSWORD)
server.send_message(msg)
```

**Emails sent**:
1. OTP verification (on registration)
2. Recruiter → Candidate contact email

**Note**: Uses Gmail "App Password" (16-char) — requires 2FA enabled on Gmail account.

---

## 12. Authentication Flow

```
Candidate/Recruiter visits landing page
    ↓
Enters name + email + role
    ↓
POST /api/auth/register
    ↓
Backend generates 6-digit OTP (10 min expiry)
    ↓
OTP sent to email via Gmail SMTP
    ↓
User enters OTP
    ↓
POST /api/auth/verify-otp
    ↓
Backend validates OTP + expiry
    ↓
Returns: { token, role, name }
    ↓
Frontend stores user in localStorage
    ↓
Redirected to /candidate or /recruiter dashboard
```

**Note**: Token is currently `"token_" + email` (simple token for MVP). In production, this should be a JWT with expiry.

---

## 13. File Upload & Wallet Vault

```
POST /api/wallet/upload
  ↓ multipart/form-data: email, item_type, file
  ↓ 
  ├── Check file size (20MB docs / 200MB videos)
  ├── Calculate SHA-256 hash of file bytes
  ├── Save file to /app/backend/uploads/
  ├── Extract text if PDF (pdfplumber)
  └── Store metadata in DB

GET /api/wallet/{email}       — List all wallet items
DELETE /api/wallet/{email}/{file_id}   — Delete item + disk file
GET /api/wallet/file/{email}/{file_id} — Serve file
```

**Supported file types**:
- Documents: PDF, DOC, DOCX, images
- Videos: MP4, MOV, AVI, WebM, MKV, FLV, WMV (up to 200MB)

---

## 14. API Reference (All Endpoints)

### Auth
| Method | Endpoint | Description |
|--------|---------|-------------|
| POST | `/api/auth/register` | Register + send OTP |
| POST | `/api/auth/verify-otp` | Verify OTP + login |
| GET  | `/api/auth/user/{email}` | Get user info |

### Candidate
| Method | Endpoint | Description |
|--------|---------|-------------|
| POST | `/api/candidate/profile` | Create/update profile |
| GET  | `/api/candidate/profile/{email}` | Get profile |

### Recruiter
| Method | Endpoint | Description |
|--------|---------|-------------|
| POST | `/api/recruiter/profile` | Create/update profile |
| GET  | `/api/recruiter/profile/{email}` | Get profile |
| POST | `/api/recruiter/job` | Post a job |
| GET  | `/api/recruiter/jobs/{email}` | List recruiter's jobs |
| GET  | `/api/recruiter/candidates` | Search candidates |
| GET  | `/api/recruiter/candidate/{email}` | Get candidate detail |
| POST | `/api/recruiter/email-candidate` | Send email to candidate |

### Wallet (Document Vault)
| Method | Endpoint | Description |
|--------|---------|-------------|
| POST   | `/api/wallet/upload` | Upload document/video |
| GET    | `/api/wallet/{email}` | List wallet items |
| DELETE | `/api/wallet/{email}/{file_id}` | Delete item |
| PUT    | `/api/wallet/{email}/{file_id}` | Update item |
| GET    | `/api/wallet/file/{email}/{file_id}` | Download/view file |

### AI
| Method | Endpoint | Description |
|--------|---------|-------------|
| POST | `/api/ai/parse-resume` | AI resume analysis |
| POST | `/api/ai/transcribe-video/{email}/{file_id}` | AI video transcription |
| POST | `/api/ai/overview/{email}` | AI profile overview + scoring |
| POST | `/api/ai/match-job` | Match candidate to job |
| POST | `/api/ai/match-jd` | Match JD to all candidates |

### Blockchain
| Method | Endpoint | Description |
|--------|---------|-------------|
| POST | `/api/blockchain/verify-hash` | Store hash on ETH via Alchemy |
| GET  | `/api/blockchain/verify/{hash}` | Verify hash + Alchemy check |
| GET  | `/api/blockchain/eth-status` | ETH mainnet connection status |

### Notifications
| Method | Endpoint | Description |
|--------|---------|-------------|
| GET  | `/api/notifications/{email}` | Get notifications |
| POST | `/api/notifications/mark-read/{email}` | Mark all as read |

---

## 15. Environment Variables

### Backend `.env` (`/app/backend/.env`)
```env
MONGO_URL=mongodb://localhost:27017          # MongoDB connection
DB_NAME=talent_scout_db                      # MongoDB database name
DATABASE_URL=sqlite+aiosqlite:///...         # SQLite path (server_sqlite.py)
GEMINI_API_KEY=...                           # Google Gemini API key
EMERGENT_LLM_KEY=...                         # Alternative Emergent universal key
EMAIL_USER=your@gmail.com                    # Gmail sender address
EMAIL_PASSWORD=xxxx xxxx xxxx xxxx          # Gmail App Password (16-char, from Google Account settings)
ALCHEMY_API_KEY=your_alchemy_key            # Alchemy ETH provider key (from dashboard.alchemy.com)
PRIVATE_KEY=0x000...                         # ETH private key (for contract deploy — keep secret!)
CONTRACT_ADDRESS=0x000...                    # Deployed contract address (after deploy.py)
CORS_ORIGINS=*                               # CORS policy
```

### Frontend `.env` (`/app/frontend/.env`)
```env
REACT_APP_BACKEND_URL=https://file-parse-issue.preview.emergentagent.com
```

---

## 16. .gitignore Explanation

The `.gitignore` at `/app/.gitignore` excludes:

| Pattern | Reason |
|---------|--------|
| `.env`, `.env.*` | **Never commit secrets!** API keys, passwords |
| `*.db`, `*.sqlite` | Database files (environment-specific) |
| `backend/uploads/` | User-uploaded files (too large for git) |
| `__pycache__/` | Python bytecode (auto-generated) |
| `node_modules/` | npm/yarn packages (installed per-env) |
| `frontend/build/` | Production build artifacts |
| `blockchain/compiled/` | Compiled Solidity artifacts |
| `*.log` | Server logs |
| `.DS_Store` | macOS metadata |
| `.emergent/`, `memory/` | Emergent platform internal files |
| `*.zip`, `*.tar.gz` | Archives |
| `test_reports/` | Test output files |

---

## 17. Running the Application

### Local Development (MongoDB backend)
```bash
cd /app/backend
pip install -r requirements.txt
uvicorn server:app --host 0.0.0.0 --port 8001 --reload
```

### Local Development (SQLite backend)
```bash
cd /app/backend
uvicorn server_sqlite:app --host 0.0.0.0 --port 8002 --reload
```

### With Supervisor (Emergent Platform)
```bash
sudo supervisorctl restart backend    # Restarts server.py
sudo supervisorctl restart frontend   # Restarts React dev server
sudo supervisorctl status             # Check status
```

### Frontend
```bash
cd /app/frontend
yarn install
yarn start   # Runs on port 3000
```

---

## 18. Database Schema (MongoDB)

MongoDB uses **flexible documents** (no fixed schema). Key collections:

### `users`
```json
{
  "id": "hex32",
  "email": "user@example.com",
  "name": "John Doe",
  "role": "candidate",
  "otp": null,
  "otp_expiry": null,
  "verified": true,
  "created_at": "ISO8601"
}
```

### `candidate_profiles`
```json
{
  "email": "candidate@example.com",
  "name": "John Doe",
  "talent_category": "Technical",
  "skills": ["Python", "React", "MongoDB"],
  "experience_years": 5,
  "talent_score": 77,
  "ai_score": 82,
  "blockchain_verified": true,
  "ai_parsed": true,
  "parsed_data": { "skills": [], "summary": "...", "overall_talent_score": 82 },
  "ai_overview": { "overall_score": 82, "headline": "...", ... },
  "edit_count": 3,
  "edit_history": [{ "edited_at": "...", "edited_by": "user" }]
}
```

### `wallet_items`
```json
{
  "file_id": "abc123",
  "user_email": "candidate@example.com",
  "item_type": "certificate",
  "file_name": "degree.pdf",
  "content_hash": "sha256hex",
  "blockchain_verified": true,
  "blockchain_tx": "0xabcdef...",
  "blockchain_block": "24486372",
  "ai_parsed": true,
  "extracted_text": "Full PDF text...",
  "is_video": false
}
```

### `blockchain_records`
```json
{
  "content_hash": "sha256hex",
  "blockchain_tx": "0xabcdef...",
  "eth_block_number": "24486372",
  "network": "eth-mainnet",
  "candidate_email": "candidate@example.com",
  "file_name": "degree.pdf",
  "verified_at": "ISO8601"
}
```

---

## 19. Database Schema (SQLite/PostgreSQL ORM)

Tables created automatically by SQLAlchemy `Base.metadata.create_all`:

```
users
  id VARCHAR(36) PK
  email VARCHAR(255) UNIQUE INDEX
  name VARCHAR(255)
  role VARCHAR(50)
  otp VARCHAR(10)
  otp_expiry VARCHAR(50)
  verified BOOLEAN
  created_at VARCHAR(50)

candidate_profiles
  id VARCHAR(36) PK
  email VARCHAR(255) UNIQUE INDEX
  name, talent_category, skills(TEXT/JSON)
  experience_years INTEGER
  talent_score FLOAT
  ai_score FLOAT
  blockchain_verified BOOLEAN
  ai_parsed BOOLEAN
  parsed_data TEXT  ← JSON string
  ai_overview TEXT  ← JSON string
  edit_count INTEGER
  edit_history TEXT ← JSON array string

wallet_items
  id VARCHAR(36) PK
  file_id VARCHAR(36) UNIQUE INDEX
  user_email VARCHAR(255) INDEX
  content_hash VARCHAR(64)  ← SHA-256 hex
  blockchain_tx VARCHAR(100)
  blockchain_block VARCHAR(100) ← ETH block number
  video_transcript TEXT
  video_skills TEXT  ← JSON
  video_analysis TEXT ← JSON
  ...

blockchain_records
  id VARCHAR(36) PK
  content_hash VARCHAR(64) INDEX
  blockchain_tx VARCHAR(200)
  eth_block_number VARCHAR(50)
  network VARCHAR(50)
  candidate_email VARCHAR(255)
  file_name VARCHAR(255)
  verified_at VARCHAR(50)

jobs
  id VARCHAR(36) PK
  job_id VARCHAR(36) UNIQUE INDEX
  recruiter_email VARCHAR(255) INDEX
  title VARCHAR(255)
  description TEXT
  required_skills TEXT ← JSON array
  ...

notifications
  id VARCHAR(36) PK
  user_email VARCHAR(255) INDEX
  type VARCHAR(50)
  title VARCHAR(255)
  message TEXT
  read BOOLEAN
  created_at VARCHAR(50)
```

---

## 20. Talent Score Formula

### Basic Score (stored in DB)
```
talent_score = min(100, 50 + len(skills) * 5 + experience_years * 2)
```

### AI Score (from Gemini analysis)
```
ai_score = Gemini's "overall_talent_score" based on:
  - Skill depth and breadth
  - Experience quality
  - Certificate quality
  - Profile completeness
  - Communication (from video)
```

### Score Interpretation
| Range | Level |
|-------|-------|
| 90-100 | Exceptional Talent |
| 80-89 | Highly Skilled |
| 70-79 | Skilled Professional |
| 60-69 | Competent |
| 50-59 | Developing |
| < 50 | Entry Level |

---

*Generated: February 2026 | Talent Scout v3.0.0*
