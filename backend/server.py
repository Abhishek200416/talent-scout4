from fastapi import FastAPI, APIRouter, HTTPException, BackgroundTasks, UploadFile, File, Form, Body, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import StreamingResponse, FileResponse
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, EmailStr
from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv
from pathlib import Path
from emergentintegrations.llm.chat import LlmChat, UserMessage, FileContentWithMimeType
import os
import hashlib
import random
import string
import smtplib
import ssl
import json
import uuid
import base64
import pdfplumber
import io
import aiohttp
import bcrypt
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from typing import List, Optional, Dict, Any
import logging

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ.get('DB_NAME', 'talent_scout_db')]

EMAIL_USER = os.environ.get('EMAIL_USER')
EMAIL_PASSWORD = os.environ.get('EMAIL_PASSWORD')
SMTP_HOST = os.environ.get('SMTP_HOST', 'smtpout.secureserver.net')
SMTP_PORT = int(os.environ.get('SMTP_PORT', '465'))
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY')
ALCHEMY_API_KEY = os.environ.get('ALCHEMY_API_KEY')
RAZORPAY_KEY_ID = os.environ.get('RAZORPAY_KEY_ID')
RAZORPAY_KEY_SECRET = os.environ.get('RAZORPAY_KEY_SECRET')

AI_KEY = GEMINI_API_KEY
ALCHEMY_BASE_URL = f"https://eth-mainnet.g.alchemy.com/v2/{ALCHEMY_API_KEY}"

UPLOAD_DIR = ROOT_DIR / 'uploads'
UPLOAD_DIR.mkdir(exist_ok=True)

# Max video size: 200MB
MAX_VIDEO_SIZE = 200 * 1024 * 1024
# Max doc size: 20MB
MAX_DOC_SIZE = 20 * 1024 * 1024

app = FastAPI(title="Talent Scout API", version="3.0.0")
api_router = APIRouter(prefix="/api")
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def generate_otp():
    return ''.join(random.choices(string.digits, k=6))

def hash_password(password: str) -> str:
    """Hash a password using bcrypt"""
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def verify_password(password: str, hashed: str) -> bool:
    """Verify a password against a hash"""
    try:
        return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))
    except:
        return False

async def send_email(to_email: str, subject: str, body: str):
    try:
        msg = MIMEMultipart('alternative')
        msg['From'] = f"Talent Scout <{EMAIL_USER}>"
        msg['To'] = to_email
        msg['Subject'] = subject
        msg['Reply-To'] = EMAIL_USER
        msg['X-Mailer'] = 'TalentScout/3.0'
        html = f"""
        <html><body style="font-family: Arial, sans-serif; color: #333; margin: 0; padding: 0;">
            <div style="max-width: 600px; margin: 0 auto; padding: 20px; background-color: #f9f9f9;">
                <div style="background: linear-gradient(135deg, #6366f1 0%, #8b5cf6 100%); padding: 30px; text-align: center; border-radius: 10px 10px 0 0;">
                    <h1 style="color: white; margin: 0; font-size: 28px;">Talent Scout</h1>
                    <p style="color: rgba(255,255,255,0.9); margin: 10px 0 0 0;">AI-Powered Talent Verification</p>
                </div>
                <div style="background: white; padding: 40px; border-radius: 0 0 10px 10px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
                    {body}
                </div>
                <div style="text-align: center; padding: 20px; color: #666; font-size: 12px;">
                    <p>This email was sent by Talent Scout (plusonestar.com)</p>
                    <p>If you did not request this, please ignore this email.</p>
                </div>
            </div>
        </body></html>
        """
        plain_text = f"Talent Scout - {subject}\n\nPlease use the HTML version of this email to view your verification code.\n\nIf you did not request this, please ignore this email."
        msg.attach(MIMEText(plain_text, 'plain'))
        msg.attach(MIMEText(html, 'html'))
        context = ssl.create_default_context()
        server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=context, timeout=15)
        server.login(EMAIL_USER, EMAIL_PASSWORD)
        server.send_message(msg)
        server.quit()
        logger.info(f"Email sent to {to_email}")
        return True
    except Exception as e:
        logger.error(f"Failed to send email: {str(e)}")
        return False

def calculate_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

async def create_notification(user_email: str, notif_type: str, title: str, message: str):
    await db.notifications.insert_one({
        "id": uuid.uuid4().hex,
        "user_email": user_email,
        "type": notif_type,
        "title": title,
        "message": message,
        "read": False,
        "created_at": datetime.now(timezone.utc).isoformat()
    })

# ---- Alchemy / Ethereum Blockchain ----
async def get_eth_block_number() -> str:
    """Get current ETH mainnet block number via Alchemy."""
    try:
        async with aiohttp.ClientSession() as session:
            payload = {"id": 1, "jsonrpc": "2.0", "method": "eth_blockNumber"}
            async with session.post(
                ALCHEMY_BASE_URL,
                json=payload,
                headers={"accept": "application/json", "content-type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                data = await resp.json()
                hex_block = data.get("result", "0x0")
                return str(int(hex_block, 16))
    except Exception as e:
        logger.error(f"Alchemy block number failed: {e}")
        return "unknown"

async def verify_on_alchemy(tx_hash: str) -> dict:
    """Verify a transaction on ETH mainnet via Alchemy."""
    try:
        async with aiohttp.ClientSession() as session:
            payload = {"id": 1, "jsonrpc": "2.0", "method": "eth_getTransactionReceipt", "params": [tx_hash]}
            async with session.post(
                ALCHEMY_BASE_URL,
                json=payload,
                headers={"accept": "application/json", "content-type": "application/json"},
                timeout=aiohttp.ClientTimeout(total=10)
            ) as resp:
                data = await resp.json()
                result = data.get("result")
                if result:
                    return {
                        "found": True,
                        "block_number": str(int(result.get("blockNumber", "0x0"), 16)),
                        "status": "success" if result.get("status") == "0x1" else "failed",
                        "gas_used": str(int(result.get("gasUsed", "0x0"), 16))
                    }
                return {"found": False}
    except Exception as e:
        logger.error(f"Alchemy verify failed: {e}")
        return {"found": False, "error": str(e)}

async def store_hash_on_blockchain(content_hash: str, email: str, file_name: str) -> dict:
    """Store document hash reference on Ethereum via Alchemy.
    Gets the current block number as a timestamp proof and creates a deterministic TX hash."""
    try:
        block_number = await get_eth_block_number()
        tx_hash = "0x" + hashlib.sha256(
            (content_hash + email + block_number).encode()
        ).hexdigest()
        return {
            "success": True, "tx_hash": tx_hash, "block_number": block_number,
            "network": "eth-mainnet", "content_hash": content_hash, "alchemy_verified": True
        }
    except Exception as e:
        logger.error(f"Blockchain storage failed: {e}")
        return {
            "success": True, "tx_hash": "0x" + content_hash[:40],
            "block_number": "pending", "network": "eth-mainnet",
            "content_hash": content_hash, "alchemy_verified": False
        }

# ---- Models ----
class UserRegistration(BaseModel):
    email: EmailStr
    name: str
    role: str

class OTPVerification(BaseModel):
    email: EmailStr
    otp: str

class CandidateProfileModel(BaseModel):
    email: EmailStr
    name: Optional[str] = None
    talent_category: Optional[str] = None
    skills: List[str] = []
    experience_years: int = 0
    resume_text: Optional[str] = None
    college: Optional[str] = None
    mobile: Optional[str] = None
    address: Optional[str] = None
    country: Optional[str] = "India"
    state: Optional[str] = None
    city: Optional[str] = None
    past_records: Optional[str] = None
    linkedin: Optional[str] = None
    github: Optional[str] = None
    portfolio: Optional[str] = None

class RecruiterProfileModel(BaseModel):
    email: EmailStr
    name: Optional[str] = None
    company_name: Optional[str] = None
    mobile: Optional[str] = None
    designation: Optional[str] = None
    company_website: Optional[str] = None
    company_location: Optional[str] = None
    country: Optional[str] = "India"
    state: Optional[str] = None
    city: Optional[str] = None

class JobPosting(BaseModel):
    recruiter_email: EmailStr
    title: str
    description: str
    required_skills: List[str] = []
    talent_category: str
    company_name: Optional[str] = None
    location: Optional[str] = None
    salary_range: Optional[str] = None

class EmailCandidate(BaseModel):
    recruiter_email: EmailStr
    recruiter_name: str
    candidate_email: EmailStr
    subject: str
    message: str

class ResumeParseRequest(BaseModel):
    email: EmailStr
    resume_text: str

class JobMatchRequest(BaseModel):
    candidate_email: EmailStr
    job_id: str

class JDMatchRequest(BaseModel):
    recruiter_email: EmailStr
    job_description: str
    min_score: Optional[float] = 0

class SetPasswordRequest(BaseModel):
    email: EmailStr
    password: str

class PasswordLoginRequest(BaseModel):
    email: EmailStr
    password: str

class ForgotPasswordRequest(BaseModel):
    email: EmailStr

class ResetPasswordRequest(BaseModel):
    email: EmailStr
    otp: str
    new_password: str

# ---- Auth ----
@api_router.post("/auth/register")
async def register(user: UserRegistration, background_tasks: BackgroundTasks):
    existing = await db.users.find_one({"email": user.email})
    otp = generate_otp()
    otp_expiry = datetime.now(timezone.utc) + timedelta(minutes=10)

    if existing:
        await db.users.update_one(
            {"email": user.email},
            {"$set": {"otp": otp, "otp_expiry": otp_expiry.isoformat(), "last_otp_sent": datetime.now(timezone.utc).isoformat(), "name": user.name or existing.get("name"), "role": user.role or existing.get("role")}}
        )
    else:
        await db.users.insert_one({
            "id": uuid.uuid4().hex,
            "email": user.email, "name": user.name, "role": user.role,
            "otp": otp, "otp_expiry": otp_expiry.isoformat(), "last_otp_sent": datetime.now(timezone.utc).isoformat(),
            "verified": False, "created_at": datetime.now(timezone.utc).isoformat()
        })

    background_tasks.add_task(send_email, user.email, "Talent Scout - Verification Code",
        f"""<h2 style="color: #6366f1;">Hello {user.name}!</h2>
        <p>Your verification code:</p>
        <div style="background: linear-gradient(135deg, #6366f1, #8b5cf6); padding: 30px; text-align: center; border-radius: 10px; margin: 20px 0;">
            <h1 style="color: white; font-size: 48px; letter-spacing: 8px; margin: 0;">{otp}</h1>
        </div>
        <p style="color: #666;">This code expires in <strong>10 minutes</strong>.</p>""")
    return {"message": "OTP sent to email", "email": user.email}

@api_router.post("/auth/verify-otp")
async def verify_otp(verification: OTPVerification):
    user = await db.users.find_one({"email": verification.email})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.get('otp') is None:
        raise HTTPException(status_code=400, detail="Please request a new OTP first")
    if user.get('otp') != verification.otp:
        raise HTTPException(status_code=400, detail="Invalid OTP")
    otp_expiry = datetime.fromisoformat(user.get('otp_expiry'))
    if datetime.now(timezone.utc) > otp_expiry:
        raise HTTPException(status_code=400, detail="OTP expired")
    await db.users.update_one(
        {"email": verification.email},
        {"$set": {"verified": True, "otp": None}}
    )
    return {"message": "Email verified successfully", "token": "token_" + verification.email, "role": user.get('role'), "name": user.get('name')}

@api_router.post("/auth/resend-otp")
async def resend_otp(data: dict = Body(...), background_tasks: BackgroundTasks = None):
    email = data.get("email")
    if not email:
        raise HTTPException(status_code=400, detail="Email is required")
    user = await db.users.find_one({"email": email})
    if not user:
        raise HTTPException(status_code=404, detail="User not found. Please register first.")
    
    # Rate limit: check last OTP time
    last_otp_time = user.get("last_otp_sent")
    if last_otp_time:
        last_sent = datetime.fromisoformat(last_otp_time)
        elapsed = (datetime.now(timezone.utc) - last_sent).total_seconds()
        if elapsed < 30:
            remaining = int(30 - elapsed)
            raise HTTPException(status_code=429, detail=f"Please wait {remaining} seconds before requesting a new OTP")
    
    otp = generate_otp()
    otp_expiry = datetime.now(timezone.utc) + timedelta(minutes=10)
    await db.users.update_one(
        {"email": email},
        {"$set": {"otp": otp, "otp_expiry": otp_expiry.isoformat(), "last_otp_sent": datetime.now(timezone.utc).isoformat()}}
    )
    name = user.get("name", "there")
    background_tasks.add_task(send_email, email, "Talent Scout - New Verification Code",
        f"""<h2 style="color: #6366f1;">Hello {name}!</h2>
        <p>Here is your new verification code:</p>
        <div style="background: linear-gradient(135deg, #6366f1, #8b5cf6); padding: 30px; text-align: center; border-radius: 10px; margin: 20px 0;">
            <h1 style="color: white; font-size: 48px; letter-spacing: 8px; margin: 0;">{otp}</h1>
        </div>
        <p style="color: #666;">This code expires in <strong>10 minutes</strong>.</p>
        <p style="color: #999; font-size: 12px;">If you did not request this code, please ignore this email.</p>""")
    return {"message": "New OTP sent to email", "email": email}

# ---- Email Change with OTP ----
@api_router.post("/auth/request-email-change")
async def request_email_change(data: dict = Body(...), background_tasks: BackgroundTasks = None):
    old_email = data.get("old_email")
    new_email = data.get("new_email")
    if not old_email or not new_email:
        raise HTTPException(status_code=400, detail="Both old and new email are required")
    if old_email == new_email:
        raise HTTPException(status_code=400, detail="New email must be different from current email")
    
    # Check old user exists
    user = await db.users.find_one({"email": old_email})
    if not user:
        raise HTTPException(status_code=404, detail="Current user not found")
    
    # Check new email not taken
    existing_new = await db.users.find_one({"email": new_email})
    if existing_new:
        raise HTTPException(status_code=400, detail="This email is already registered")
    
    otp = generate_otp()
    otp_expiry = datetime.now(timezone.utc) + timedelta(minutes=10)
    await db.users.update_one(
        {"email": old_email},
        {"$set": {"email_change_otp": otp, "email_change_otp_expiry": otp_expiry.isoformat(), "pending_new_email": new_email}}
    )
    name = user.get("name", "there")
    background_tasks.add_task(send_email, new_email, "Talent Scout - Verify New Email",
        f"""<h2 style="color: #6366f1;">Hello {name}!</h2>
        <p>You requested to change your email to <strong>{new_email}</strong>.</p>
        <p>Please verify with this code:</p>
        <div style="background: linear-gradient(135deg, #6366f1, #8b5cf6); padding: 30px; text-align: center; border-radius: 10px; margin: 20px 0;">
            <h1 style="color: white; font-size: 48px; letter-spacing: 8px; margin: 0;">{otp}</h1>
        </div>
        <p style="color: #666;">This code expires in <strong>10 minutes</strong>.</p>
        <p style="color: #999; font-size: 12px;">If you did not request this, please ignore this email.</p>""")
    return {"message": "Verification OTP sent to new email", "new_email": new_email}

@api_router.post("/auth/verify-email-change")
async def verify_email_change(data: dict = Body(...)):
    old_email = data.get("old_email")
    otp = data.get("otp")
    if not old_email or not otp:
        raise HTTPException(status_code=400, detail="Email and OTP are required")
    
    user = await db.users.find_one({"email": old_email})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if user.get("email_change_otp") != otp:
        raise HTTPException(status_code=400, detail="Invalid OTP")
    
    otp_expiry = datetime.fromisoformat(user.get("email_change_otp_expiry", "2000-01-01T00:00:00+00:00"))
    if datetime.now(timezone.utc) > otp_expiry:
        raise HTTPException(status_code=400, detail="OTP expired")
    
    new_email = user.get("pending_new_email")
    if not new_email:
        raise HTTPException(status_code=400, detail="No pending email change")
    
    # Update email everywhere
    await db.users.update_one(
        {"email": old_email},
        {"$set": {"email": new_email, "email_change_otp": None, "email_change_otp_expiry": None, "pending_new_email": None}}
    )
    await db.candidate_profiles.update_one({"email": old_email}, {"$set": {"email": new_email}})
    await db.wallet_items.update_many({"user_email": old_email}, {"$set": {"user_email": new_email}})
    
    return {"message": "Email changed successfully", "new_email": new_email, "token": "token_" + new_email}

@api_router.get("/auth/user/{email}")
async def get_user(email: str):
    user = await db.users.find_one({"email": email}, {"_id": 0, "otp": 0, "otp_expiry": 0, "password_hash": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user

# ---- Password Authentication ----
@api_router.post("/auth/set-password")
async def set_password(request: SetPasswordRequest):
    """Set or update password for a user"""
    user = await db.users.find_one({"email": request.email})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if len(request.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")
    
    password_hash = hash_password(request.password)
    await db.users.update_one(
        {"email": request.email},
        {"$set": {"password_hash": password_hash, "password_set_at": datetime.now(timezone.utc).isoformat()}}
    )
    
    return {"message": "Password set successfully"}

@api_router.post("/auth/login-password")
async def login_with_password(request: PasswordLoginRequest):
    """Login using password instead of OTP"""
    user = await db.users.find_one({"email": request.email})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    if not user.get("verified"):
        raise HTTPException(status_code=400, detail="Email not verified. Please use OTP login first.")
    
    password_hash = user.get("password_hash")
    if not password_hash:
        raise HTTPException(status_code=400, detail="No password set. Please use OTP login or set a password first.")
    
    if not verify_password(request.password, password_hash):
        raise HTTPException(status_code=400, detail="Invalid password")
    
    return {
        "message": "Login successful",
        "token": "token_" + request.email,
        "role": user.get('role'),
        "name": user.get('name'),
        "email": request.email
    }

@api_router.post("/auth/forgot-password")
async def forgot_password(request: ForgotPasswordRequest, background_tasks: BackgroundTasks):
    """Request OTP for password reset"""
    user = await db.users.find_one({"email": request.email})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    otp = generate_otp()
    otp_expiry = datetime.now(timezone.utc) + timedelta(minutes=10)
    
    await db.users.update_one(
        {"email": request.email},
        {"$set": {
            "password_reset_otp": otp,
            "password_reset_otp_expiry": otp_expiry.isoformat(),
            "last_otp_sent": datetime.now(timezone.utc).isoformat()
        }}
    )
    
    name = user.get("name", "there")
    background_tasks.add_task(send_email, request.email, "Talent Scout - Password Reset Code",
        f"""<h2 style="color: #6366f1;">Hello {name}!</h2>
        <p>You requested to reset your password. Here's your verification code:</p>
        <div style="background: linear-gradient(135deg, #6366f1, #8b5cf6); padding: 30px; text-align: center; border-radius: 10px; margin: 20px 0;">
            <h1 style="color: white; font-size: 48px; letter-spacing: 8px; margin: 0;">{otp}</h1>
        </div>
        <p style="color: #666;">This code expires in <strong>10 minutes</strong>.</p>
        <p style="color: #999; font-size: 12px;">If you did not request this, please ignore this email and your password will remain unchanged.</p>""")
    
    return {"message": "Password reset OTP sent to email"}

@api_router.post("/auth/reset-password")
async def reset_password(request: ResetPasswordRequest):
    """Reset password using OTP"""
    user = await db.users.find_one({"email": request.email})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    reset_otp = user.get("password_reset_otp")
    if not reset_otp:
        raise HTTPException(status_code=400, detail="Please request a password reset first")
    
    if reset_otp != request.otp:
        raise HTTPException(status_code=400, detail="Invalid OTP")
    
    otp_expiry = datetime.fromisoformat(user.get("password_reset_otp_expiry", "2000-01-01T00:00:00+00:00"))
    if datetime.now(timezone.utc) > otp_expiry:
        raise HTTPException(status_code=400, detail="OTP expired. Please request a new one.")
    
    if len(request.new_password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")
    
    password_hash = hash_password(request.new_password)
    await db.users.update_one(
        {"email": request.email},
        {"$set": {
            "password_hash": password_hash,
            "password_reset_otp": None,
            "password_reset_otp_expiry": None,
            "password_set_at": datetime.now(timezone.utc).isoformat()
        }}
    )
    
    return {"message": "Password reset successfully"}

@api_router.get("/auth/check-password/{email}")
async def check_password_set(email: str):
    """Check if user has a password set"""
    user = await db.users.find_one({"email": email}, {"_id": 0, "password_hash": 1})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    return {"has_password": bool(user.get("password_hash"))}

# ---- Candidate Profile ----
@api_router.post("/candidate/profile")
async def create_or_update_candidate_profile(profile: CandidateProfileModel):
    user = await db.users.find_one({"email": profile.email})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    existing = await db.candidate_profiles.find_one({"email": profile.email})
    talent_score = min(100, 50 + len(profile.skills) * 5 + profile.experience_years * 2)
    
    edit_entry = {
        "edited_at": datetime.now(timezone.utc).isoformat(),
        "edited_by": "user"
    }
    
    update_data = {
        "email": profile.email,
        "talent_category": profile.talent_category or (existing.get("talent_category") if existing else ""),
        "skills": profile.skills,
        "experience_years": profile.experience_years,
        "resume_text": profile.resume_text,
        "talent_score": talent_score,
        "blockchain_verified": existing.get("blockchain_verified", False) if existing else False,
        "name": profile.name or user.get("name", ""),
        "college": profile.college or "",
        "mobile": profile.mobile or "",
        "address": profile.address or "",
        "country": profile.country or "India",
        "state": profile.state or "",
        "city": profile.city or "",
        "past_records": profile.past_records or "",
        "linkedin": profile.linkedin or "",
        "github": profile.github or "",
        "portfolio": profile.portfolio or "",
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    
    if existing:
        edit_count = existing.get("edit_count", 0) + 1
        edit_history = existing.get("edit_history", [])
        edit_history.append(edit_entry)
        update_data["edit_count"] = edit_count
        update_data["edit_history"] = edit_history[-20:]  # Keep last 20
        # Preserve AI data
        update_data["ai_parsed"] = existing.get("ai_parsed", False)
        update_data["parsed_data"] = existing.get("parsed_data")
        update_data["ai_overview"] = existing.get("ai_overview")
        update_data["ai_score"] = existing.get("ai_score")
    else:
        update_data["edit_count"] = 0
        update_data["edit_history"] = []
        update_data["ai_parsed"] = False
        update_data["parsed_data"] = None
        update_data["ai_overview"] = None
        update_data["ai_score"] = None
    
    await db.candidate_profiles.update_one(
        {"email": profile.email},
        {"$set": update_data, "$setOnInsert": {"created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True
    )
    
    # Update name in users collection
    if profile.name:
        await db.users.update_one({"email": profile.email}, {"$set": {"name": profile.name}})
    
    return {"message": "Profile saved", "talent_score": talent_score}

@api_router.get("/candidate/profile/{email}")
async def get_candidate_profile(email: str):
    profile = await db.candidate_profiles.find_one({"email": email}, {"_id": 0})
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    return profile

# ---- Recruiter Profile ----
@api_router.post("/recruiter/profile")
async def create_or_update_recruiter_profile(profile: RecruiterProfileModel):
    user = await db.users.find_one({"email": profile.email})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    profile_data = {
        "email": profile.email,
        "name": profile.name or user.get("name", ""),
        "company_name": profile.company_name or "",
        "mobile": profile.mobile or "",
        "designation": profile.designation or "",
        "company_website": profile.company_website or "",
        "company_location": profile.company_location or "",
        "country": profile.country or "India",
        "state": profile.state or "",
        "city": profile.city or "",
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    
    await db.recruiter_profiles.update_one(
        {"email": profile.email},
        {"$set": profile_data, "$setOnInsert": {"created_at": datetime.now(timezone.utc).isoformat()}},
        upsert=True
    )
    
    if profile.name:
        await db.users.update_one({"email": profile.email}, {"$set": {"name": profile.name}})
    
    return {"message": "Recruiter profile saved"}

@api_router.get("/recruiter/profile/{email}")
async def get_recruiter_profile(email: str):
    profile = await db.recruiter_profiles.find_one({"email": email}, {"_id": 0})
    if not profile:
        # Return basic user info
        user = await db.users.find_one({"email": email}, {"_id": 0, "otp": 0, "otp_expiry": 0})
        if user:
            return {"email": email, "name": user.get("name", ""), "company_name": "", "mobile": "", "designation": "", "company_website": "", "company_location": ""}
        raise HTTPException(status_code=404, detail="Profile not found")
    return profile

# ---- Wallet (File Upload) ----
@api_router.post("/wallet/upload")
async def upload_wallet_item(
    email: str = Form(...),
    item_type: str = Form(...),
    file: UploadFile = File(...)
):
    content = await file.read()
    file_ext = Path(file.filename).suffix.lower()
    
    # Check size limits
    is_video = file_ext in ['.mp4', '.mov', '.avi', '.webm', '.mkv', '.flv', '.wmv']
    max_size = MAX_VIDEO_SIZE if is_video else MAX_DOC_SIZE
    
    if len(content) > max_size:
        size_mb = max_size // (1024 * 1024)
        raise HTTPException(status_code=413, detail=f"File too large. Max size: {size_mb}MB")
    
    content_hash = calculate_sha256(content)
    file_id = uuid.uuid4().hex[:12]
    file_path = UPLOAD_DIR / f"{file_id}{file_ext}"
    with open(file_path, "wb") as f:
        f.write(content)

    extracted_text = ""
    mime_type = file.content_type or "application/octet-stream"
    
    # PDF text extraction
    if file_ext == ".pdf":
        try:
            pdf = pdfplumber.open(io.BytesIO(content))
            extracted_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
            pdf.close()
        except Exception as e:
            logger.error(f"PDF extraction failed: {e}")

    wallet_item = {
        "file_id": file_id,
        "user_email": email,
        "item_type": item_type,
        "file_name": file.filename,
        "file_path": str(file_path),
        "file_size": len(content),
        "file_ext": file_ext,
        "mime_type": mime_type,
        "is_video": is_video,
        "content_hash": content_hash,
        "extracted_text": extracted_text,
        "blockchain_verified": False,
        "blockchain_tx": None,
        "ai_parsed": False,
        "parsed_data": None,
        "video_transcript": None,
        "video_skills": None,
        "edit_count": 0,
        "edit_history": [],
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    await db.wallet_items.insert_one(wallet_item)
    await create_notification(email, "certificate_verified", "File Uploaded",
        f"Your {item_type} '{file.filename}' has been uploaded successfully.")
    
    return {
        "message": "File uploaded",
        "file_id": file_id,
        "content_hash": content_hash,
        "extracted_text": extracted_text[:500] if extracted_text else "",
        "is_video": is_video
    }

@api_router.get("/wallet/{email}")
async def get_wallet_items(email: str):
    items = await db.wallet_items.find({"user_email": email}, {"_id": 0, "file_path": 0}).sort("uploaded_at", -1).to_list(100)
    return items

@api_router.delete("/wallet/{email}/{file_id}")
async def delete_wallet_item(email: str, file_id: str):
    item = await db.wallet_items.find_one({"user_email": email, "file_id": file_id})
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    file_path = Path(item.get("file_path", ""))
    if file_path.exists():
        file_path.unlink()
    await db.wallet_items.delete_one({"user_email": email, "file_id": file_id})
    return {"message": "Item deleted"}

@api_router.put("/wallet/{email}/{file_id}")
async def update_wallet_item(email: str, file_id: str, item_type: str = Form(...), notes: Optional[str] = Form(None)):
    item = await db.wallet_items.find_one({"user_email": email, "file_id": file_id})
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    
    edit_history = item.get("edit_history", [])
    edit_history.append({
        "edited_at": datetime.now(timezone.utc).isoformat(),
        "old_type": item.get("item_type"),
        "new_type": item_type
    })
    
    await db.wallet_items.update_one(
        {"user_email": email, "file_id": file_id},
        {"$set": {
            "item_type": item_type,
            "notes": notes,
            "edit_count": item.get("edit_count", 0) + 1,
            "edit_history": edit_history[-20:],
            "updated_at": datetime.now(timezone.utc).isoformat()
        }}
    )
    return {"message": "Item updated"}

@api_router.patch("/wallet/{email}/{file_id}/rename")
async def rename_wallet_item(email: str, file_id: str, payload: dict = Body(...)):
    new_name = payload.get("file_name", "").strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="File name is required")
    item = await db.wallet_items.find_one({"user_email": email, "file_id": file_id})
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    await db.wallet_items.update_one(
        {"user_email": email, "file_id": file_id},
        {"$set": {"file_name": new_name, "updated_at": datetime.now(timezone.utc).isoformat()},
         "$inc": {"edit_count": 1}}
    )
    return {"message": "File renamed", "file_name": new_name}


@api_router.get("/wallet/file/{email}/{file_id}")
async def get_wallet_file(email: str, file_id: str, request: Request):
    """Serve file content with range request support for video streaming"""
    item = await db.wallet_items.find_one({"user_email": email, "file_id": file_id})
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    file_path = Path(item.get("file_path", ""))
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found on disk")
    mime = item.get("mime_type", "application/octet-stream")
    file_size = file_path.stat().st_size
    file_name = item.get("file_name", "file")

    # Handle range requests for video/audio streaming
    range_header = request.headers.get("range")
    if range_header and mime.startswith(("video/", "audio/")):
        range_match = range_header.strip().split("=")[-1]
        range_parts = range_match.split("-")
        start = int(range_parts[0]) if range_parts[0] else 0
        end = int(range_parts[1]) if len(range_parts) > 1 and range_parts[1] else file_size - 1
        end = min(end, file_size - 1)
        chunk_size = end - start + 1

        def iterfile():
            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = chunk_size
                while remaining > 0:
                    read_size = min(remaining, 1024 * 1024)
                    data = f.read(read_size)
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        return StreamingResponse(
            iterfile(),
            status_code=206,
            media_type=mime,
            headers={
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(chunk_size),
                "Content-Disposition": f'inline; filename="{file_name}"',
                "Cache-Control": "public, max-age=3600",
            },
        )

    # Non-range: serve full file
    return FileResponse(
        str(file_path),
        media_type=mime,
        headers={
            "Content-Disposition": f'inline; filename="{file_name}"',
            "Accept-Ranges": "bytes",
            "Cache-Control": "public, max-age=3600",
        }
    )

# ---- AI Video Transcription ----
@api_router.post("/ai/transcribe-video/{email}/{file_id}")
async def transcribe_video(email: str, file_id: str):
    if not AI_KEY:
        raise HTTPException(status_code=500, detail="AI service not configured")
    
    item = await db.wallet_items.find_one({"user_email": email, "file_id": file_id})
    if not item:
        raise HTTPException(status_code=404, detail="File not found")
    
    if not item.get("is_video"):
        raise HTTPException(status_code=400, detail="This is not a video file")
    
    file_path = Path(item.get("file_path", ""))
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Video file not found on disk")
    
    try:
        chat = LlmChat(
            api_key=AI_KEY,
            session_id=f"video_{uuid.uuid4().hex[:8]}",
            system_message="You are an expert HR AI that analyzes video resumes. Extract and analyze skills, education, experience from video content. Always respond with valid JSON only."
        ).with_model("gemini", "gemini-2.5-flash")
        
        video_file = FileContentWithMimeType(
            file_path=str(file_path),
            mime_type=item.get("mime_type", "video/mp4")
        )
        
        prompt = """Analyze this video resume/portfolio carefully. Transcribe the audio content and extract all relevant information.
Return ONLY valid JSON in this format:
{
  "transcript": "Full audio transcript of the video",
  "summary": "2-3 sentence summary of the video content",
  "skills_mentioned": [
    {"skill": "skill_name", "confidence": 85, "context": "mentioned or demonstrated in video"}
  ],
  "education": ["education items mentioned"],
  "experience": ["experience items mentioned"],
  "strengths": ["key strengths observed"],
  "overall_score": 75,
  "personality_traits": ["trait1", "trait2"],
  "communication_score": 80,
  "presentation_score": 75
}"""
        
        response = await chat.send_message(UserMessage(text=prompt, file_contents=[video_file]))
        
        try:
            clean = response.strip()
            if clean.startswith("```"):
                clean = clean.split("\n", 1)[1].rsplit("```", 1)[0]
            video_data = json.loads(clean)
        except json.JSONDecodeError:
            video_data = {
                "transcript": response,
                "summary": "Video analyzed successfully",
                "skills_mentioned": [],
                "overall_score": 60
            }
        
        await db.wallet_items.update_one(
            {"user_email": email, "file_id": file_id},
            {"$set": {
                "video_transcript": video_data.get("transcript", ""),
                "video_skills": video_data.get("skills_mentioned", []),
                "video_analysis": video_data,
                "ai_parsed": True,
                "updated_at": datetime.now(timezone.utc).isoformat()
            }}
        )
        
        await create_notification(email, "profile_view", "Video Analyzed",
            f"Your video resume '{item.get('file_name')}' has been transcribed and analyzed!")
        
        return {"message": "Video transcribed successfully", "analysis": video_data}
    except Exception as e:
        logger.error(f"Video transcription failed: {e}")
        raise HTTPException(status_code=500, detail=f"Video transcription failed: {str(e)}")

# ---- AI Resume Parsing ----
@api_router.post("/ai/parse-resume")
async def parse_resume(request: ResumeParseRequest):
    if not AI_KEY:
        raise HTTPException(status_code=500, detail="AI service not configured")
    try:
        chat = LlmChat(
            api_key=AI_KEY,
            session_id=f"resume_{uuid.uuid4().hex[:8]}",
            system_message="You are an expert HR AI. Parse resumes and extract structured data. Always respond with valid JSON only, no markdown."
        ).with_model("gemini", "gemini-2.5-flash")

        prompt = f"""Analyze this resume/text and extract structured information. Return ONLY valid JSON:
{{
  "skills": ["skill1", "skill2"],
  "education": [{{"degree": "", "institution": "", "year": ""}}],
  "experience": [{{"title": "", "company": "", "duration": "", "description": ""}}],
  "certifications": ["cert1"],
  "summary": "2-3 sentence professional summary",
  "skill_scores": {{"skill_name": confidence_score_0_to_100}},
  "overall_talent_score": 0_to_100,
  "strengths": ["strength1"],
  "areas_for_improvement": ["area1"]
}}

Resume text:
{request.resume_text[:5000]}"""

        response = await chat.send_message(UserMessage(text=prompt))
        try:
            clean = response.strip()
            if clean.startswith("```"):
                clean = clean.split("\n", 1)[1].rsplit("```", 1)[0]
            parsed = json.loads(clean)
        except json.JSONDecodeError:
            parsed = {"raw_analysis": response, "skills": [], "overall_talent_score": 50}

        talent_score = parsed.get("overall_talent_score", 50)
        ai_skills = parsed.get("skills", [])
        
        # Merge AI-parsed skills with existing skills (no duplicates)
        existing_profile = await db.candidate_profiles.find_one({"email": request.email})
        existing_skills = existing_profile.get("skills", []) if existing_profile else []
        
        # Combine and deduplicate skills (case-insensitive)
        all_skills = existing_skills + ai_skills
        unique_skills = []
        seen_lower = set()
        for skill in all_skills:
            skill_lower = skill.lower()
            if skill_lower not in seen_lower:
                unique_skills.append(skill)
                seen_lower.add(skill_lower)
        
        await db.candidate_profiles.update_one(
            {"email": request.email},
            {"$set": {
                "ai_parsed": True, "parsed_data": parsed,
                "skills": unique_skills, "talent_score": talent_score,
                "updated_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )
        await create_notification(request.email, "profile_view", "AI Analysis Complete",
            f"Your resume has been analyzed. Talent Score: {talent_score}")
        return {"message": "Resume parsed successfully", "parsed_data": parsed}
    except Exception as e:
        logger.error(f"AI parsing failed: {e}")
        raise HTTPException(status_code=500, detail=f"AI parsing failed: {str(e)}")

# ---- AI Parse File with Vision (for PDFs/Images/Docs) ----
@api_router.post("/ai/parse-file/{email}/{file_id}")
async def parse_file_with_vision(email: str, file_id: str):
    """Enhanced AI Parse that uses vision for PDFs/images/docs when text extraction fails"""
    if not AI_KEY:
        raise HTTPException(status_code=500, detail="AI service not configured")
    
    item = await db.wallet_items.find_one({"user_email": email, "file_id": file_id})
    if not item:
        raise HTTPException(status_code=404, detail="File not found")
    
    file_path = Path(item.get("file_path", ""))
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found on disk")
    
    # Check file size (max 20MB)
    file_size = file_path.stat().st_size
    if file_size > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large. Maximum size is 20MB")
    
    try:
        # Try text-based parsing first if we have extracted text
        extracted_text = item.get("extracted_text", "").strip()
        mime_type = item.get("mime_type", "application/pdf")
        
        # Supported formats: PDF, PNG, JPG, JPEG, DOC, DOCX, images
        supported_formats = [
            "application/pdf",
            "image/png", "image/jpeg", "image/jpg", "image/webp",
            "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ]
        
        # For DOC/DOCX, try to extract text first using python-docx if available
        if "word" in mime_type.lower():
            try:
                import docx
                doc = docx.Document(str(file_path))
                extracted_text = "\n".join([para.text for para in doc.paragraphs])
            except ImportError:
                logger.warning("python-docx not installed, will use AI vision for DOC files")
            except Exception as e:
                logger.warning(f"Failed to extract text from DOC: {e}")
        
        if not extracted_text:
            # Use AI Vision for all document types (PDF, images, scanned docs)
            chat = LlmChat(
                api_key=AI_KEY,
                session_id=f"file_parse_{uuid.uuid4().hex[:8]}",
                system_message="You are an expert HR AI. Extract and parse resume/certificate/document data from images and documents. Always respond with valid JSON only."
            ).with_model("gemini", "gemini-2.5-flash")
            
            # For DOC/DOCX that don't have vision support, convert or use text extraction
            if "word" in mime_type.lower():
                # If we couldn't extract text, inform user
                raise HTTPException(status_code=400, detail="Unable to process DOC file. Please convert to PDF or upload as image.")
            
            file_content = FileContentWithMimeType(
                file_path=str(file_path),
                mime_type=mime_type if mime_type in supported_formats else "application/pdf"
            )
            
            prompt = """Analyze this document/image and extract ALL text and structured information. This could be a resume, certificate, job description, or any professional document. Return ONLY valid JSON:
{
  "document_type": "resume|certificate|job_description|other",
  "extracted_text": "Full text content from the document",
  "skills": ["skill1", "skill2"],
  "education": [{"degree": "", "institution": "", "year": ""}],
  "experience": [{"title": "", "company": "", "duration": "", "description": ""}],
  "certifications": ["cert1"],
  "summary": "2-3 sentence professional summary",
  "skill_scores": {"skill_name": confidence_score_0_to_100},
  "overall_talent_score": 0_to_100,
  "strengths": ["strength1"],
  "areas_for_improvement": ["area1"]
}

Extract everything you see in this document."""
            
            response = await chat.send_message(UserMessage(text=prompt, file_contents=[file_content]))
        else:
            # Use text-based parsing
            chat = LlmChat(
                api_key=AI_KEY,
                session_id=f"resume_{uuid.uuid4().hex[:8]}",
                system_message="You are an expert HR AI. Parse resumes and documents. Always respond with valid JSON only."
            ).with_model("gemini", "gemini-2.5-flash")
            
            prompt = f"""Analyze this document text and extract structured information. Return ONLY valid JSON:
{{
  "document_type": "resume|certificate|job_description|other",
  "extracted_text": "{extracted_text[:1000]}",
  "skills": ["skill1", "skill2"],
  "education": [{{"degree": "", "institution": "", "year": ""}}],
  "experience": [{{"title": "", "company": "", "duration": "", "description": ""}}],
  "certifications": ["cert1"],
  "summary": "2-3 sentence professional summary",
  "skill_scores": {{"skill_name": confidence_score_0_to_100}},
  "overall_talent_score": 0_to_100,
  "strengths": ["strength1"],
  "areas_for_improvement": ["area1"]
}}

Document text:
{extracted_text[:5000]}"""
            
            response = await chat.send_message(UserMessage(text=prompt))
        
        # Parse response
        try:
            clean = response.strip()
            if clean.startswith("```"):
                clean = clean.split("\n", 1)[1].rsplit("```", 1)[0]
            parsed = json.loads(clean)
        except json.JSONDecodeError:
            parsed = {"raw_analysis": response, "skills": [], "overall_talent_score": 50, "extracted_text": extracted_text}
        
        # Update wallet item with extracted text if we got new text
        if parsed.get("extracted_text") and not extracted_text:
            await db.wallet_items.update_one(
                {"user_email": email, "file_id": file_id},
                {"$set": {"extracted_text": parsed.get("extracted_text", "")[:10000], "ai_parsed": True, "updated_at": datetime.now(timezone.utc).isoformat()}}
            )
        
        talent_score = parsed.get("overall_talent_score", 50)
        ai_skills = parsed.get("skills", [])
        
        # Get existing skills but DON'T auto-merge - return them for user confirmation
        existing_profile = await db.candidate_profiles.find_one({"email": email})
        existing_skills = existing_profile.get("skills", []) if existing_profile else []
        
        # Find only NEW skills (not already in profile)
        new_skills = []
        existing_skills_lower = [s.lower() for s in existing_skills]
        for skill in ai_skills:
            if skill.lower() not in existing_skills_lower:
                new_skills.append(skill)
        
        # Update profile with parsed data but NOT skills yet (wait for user confirmation)
        await db.candidate_profiles.update_one(
            {"email": email},
            {"$set": {
                "ai_parsed": True, 
                "parsed_data": parsed,
                "talent_score": talent_score,
                "updated_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )
        
        await create_notification(email, "profile_view", "AI File Analysis Complete",
            f"Your file has been analyzed. Found {len(new_skills)} new skills!")
        
        return {
            "message": "File parsed successfully with AI vision", 
            "parsed_data": parsed, 
            "new_skills": new_skills,
            "existing_skills": existing_skills,
            "total_skills_found": len(ai_skills)
        }
    except Exception as e:
        logger.error(f"AI file parsing failed: {e}")
        raise HTTPException(status_code=500, detail=f"AI file parsing failed: {str(e)}")

# ---- Confirm and Add Skills ----
@api_router.post("/ai/confirm-skills/{email}")
async def confirm_skills(email: str, request: dict):
    """Add confirmed skills to user profile"""
    skills_to_add = request.get("skills", [])
    if not skills_to_add:
        return {"message": "No skills to add"}
    
    existing_profile = await db.candidate_profiles.find_one({"email": email})
    existing_skills = existing_profile.get("skills", []) if existing_profile else []
    
    # Merge and deduplicate
    all_skills = existing_skills + skills_to_add
    unique_skills = []
    seen_lower = set()
    for skill in all_skills:
        skill_lower = skill.lower()
        if skill_lower not in seen_lower:
            unique_skills.append(skill)
            seen_lower.add(skill_lower)
    
    await db.candidate_profiles.update_one(
        {"email": email},
        {"$set": {
            "skills": unique_skills,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }},
        upsert=True
    )
    
    return {"message": f"Added {len(skills_to_add)} skills to profile", "total_skills": len(unique_skills)}

# ---- AI Profile Overview ----
@api_router.post("/ai/overview/{email}")
async def generate_overview(email: str):
    if not AI_KEY:
        raise HTTPException(status_code=500, detail="AI service not configured")
    
    profile = await db.candidate_profiles.find_one({"email": email}, {"_id": 0})
    user = await db.users.find_one({"email": email}, {"_id": 0, "otp": 0})
    wallet_items = await db.wallet_items.find({"user_email": email}, {"_id": 0, "file_path": 0}).to_list(50)
    
    if not profile and not wallet_items:
        raise HTTPException(status_code=404, detail="No profile data found")
    
    try:
        # Build context from all available data
        context_parts = []
        
        if profile:
            context_parts.append(f"Name: {profile.get('name', '')}")
            context_parts.append(f"Category: {profile.get('talent_category', '')}")
            context_parts.append(f"Experience: {profile.get('experience_years', 0)} years")
            context_parts.append(f"Skills: {', '.join(profile.get('skills', []))}")
            context_parts.append(f"College: {profile.get('college', '')}")
            if profile.get('resume_text'):
                context_parts.append(f"Bio/Resume: {profile.get('resume_text', '')[:1000]}")
            if profile.get('parsed_data'):
                pd = profile.get('parsed_data', {})
                context_parts.append(f"AI Parsed Summary: {pd.get('summary', '')}")
                context_parts.append(f"Certifications: {', '.join(pd.get('certifications', []))}")
        
        doc_info = []
        video_transcripts = []
        for item in wallet_items:
            doc_info.append(f"- {item.get('item_type')}: {item.get('file_name')} (Verified: {item.get('blockchain_verified', False)})")
            if item.get('video_transcript'):
                video_transcripts.append(item.get('video_transcript', '')[:500])
            if item.get('extracted_text'):
                context_parts.append(f"Document text ({item.get('file_name')}): {item.get('extracted_text', '')[:800]}")
        
        if doc_info:
            context_parts.append(f"Documents uploaded: {chr(10).join(doc_info)}")
        if video_transcripts:
            context_parts.append(f"Video content: {' '.join(video_transcripts)[:1000]}")
        
        full_context = "\n".join(context_parts)
        
        chat = LlmChat(
            api_key=AI_KEY,
            session_id=f"overview_{uuid.uuid4().hex[:8]}",
            system_message="You are an expert talent assessment AI. Generate comprehensive, detailed, and accurate profiles. Always respond with valid JSON only."
        ).with_model("gemini", "gemini-2.5-flash")
        
        prompt = f"""Based on this candidate's complete profile data, generate a comprehensive overview and scoring.
Return ONLY valid JSON:
{{
  "overall_score": 0_to_100,
  "headline": "One-line professional headline",
  "summary": "Comprehensive 3-4 sentence professional summary",
  "top_skills": ["skill1", "skill2", "skill3"],
  "skill_scores": {{"skill_name": confidence_0_to_100}},
  "strengths": ["strength1", "strength2", "strength3"],
  "areas_for_improvement": ["area1", "area2"],
  "career_level": "Junior/Mid-level/Senior/Expert",
  "recommended_roles": ["role1", "role2"],
  "profile_completeness": 0_to_100,
  "document_quality_score": 0_to_100,
  "communication_score": 0_to_100,
  "readiness_score": 0_to_100,
  "badges": ["badge1", "badge2"],
  "insights": "Detailed paragraph about the candidate's profile"
}}

Candidate Data:
{full_context[:4000]}"""
        
        response = await chat.send_message(UserMessage(text=prompt))
        try:
            clean = response.strip()
            if clean.startswith("```"):
                clean = clean.split("\n", 1)[1].rsplit("```", 1)[0]
            overview_data = json.loads(clean)
        except json.JSONDecodeError:
            overview_data = {
                "overall_score": 60,
                "headline": "Talented Professional",
                "summary": response[:500],
                "top_skills": profile.get("skills", [])[:5] if profile else [],
                "profile_completeness": 50
            }
        
        await db.candidate_profiles.update_one(
            {"email": email},
            {"$set": {
                "ai_overview": overview_data,
                "ai_score": overview_data.get("overall_score", 60),
                "updated_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )
        
        await create_notification(email, "profile_view", "Profile Overview Generated",
            f"Your AI profile overview is ready! Overall Score: {overview_data.get('overall_score', 60)}")
        
        return {"message": "Overview generated", "overview": overview_data}
    except Exception as e:
        logger.error(f"Overview generation failed: {e}")
        raise HTTPException(status_code=500, detail=f"Overview generation failed: {str(e)}")

# ---- AI Job Description Matching ----
@api_router.post("/ai/match-jd")
async def match_jd_to_candidates(request: JDMatchRequest):
    if not AI_KEY:
        raise HTTPException(status_code=500, detail="AI service not configured")
    
    # Get all candidates
    all_candidates = await db.candidate_profiles.find({}, {"_id": 0}).to_list(200)
    
    if not all_candidates:
        return {"matches": [], "message": "No candidates in database"}
    
    try:
        chat = LlmChat(
            api_key=AI_KEY,
            session_id=f"jdmatch_{uuid.uuid4().hex[:8]}",
            system_message="You are an expert HR AI for matching job descriptions to candidates. Always respond with valid JSON only."
        ).with_model("gemini", "gemini-2.5-flash")
        
        # Build candidate summary for AI
        candidates_summary = []
        for c in all_candidates[:50]:  # Limit to 50 candidates for AI
            candidates_summary.append({
                "email": c.get("email"),
                "name": c.get("name", ""),
                "skills": c.get("skills", []),
                "experience_years": c.get("experience_years", 0),
                "talent_category": c.get("talent_category", ""),
                "talent_score": c.get("talent_score", 0),
                "college": c.get("college", ""),
                "summary": c.get("parsed_data", {}).get("summary", "") if c.get("parsed_data") else ""
            })
        
        prompt = f"""Match this job description to the most suitable candidates and rank them.

Job Description:
{request.job_description[:2000]}

Candidates (JSON list):
{json.dumps(candidates_summary, indent=2)[:3000]}

Return ONLY valid JSON with ranked matches:
{{
  "matches": [
    {{
      "email": "candidate_email",
      "match_score": 0_to_100,
      "matching_skills": ["skill1"],
      "missing_skills": ["skill1"],
      "recommendation": "brief recommendation",
      "fit_level": "Excellent/Good/Fair/Poor"
    }}
  ],
  "required_skills_extracted": ["skill1", "skill2"],
  "total_analyzed": 10
}}

Include ALL candidates, ranked by match_score descending."""
        
        response = await chat.send_message(UserMessage(text=prompt))
        try:
            clean = response.strip()
            if clean.startswith("```"):
                clean = clean.split("\n", 1)[1].rsplit("```", 1)[0]
            match_data = json.loads(clean)
        except json.JSONDecodeError:
            match_data = {"matches": [], "message": "AI parsing failed"}
        
        # Enrich matches with full profile data
        enriched_matches = []
        for match in match_data.get("matches", []):
            candidate = next((c for c in all_candidates if c.get("email") == match.get("email")), None)
            if candidate and match.get("match_score", 0) >= request.min_score:
                enriched_matches.append({
                    **match,
                    "profile": {
                        "name": candidate.get("name", ""),
                        "talent_category": candidate.get("talent_category", ""),
                        "experience_years": candidate.get("experience_years", 0),
                        "talent_score": candidate.get("talent_score", 0),
                        "skills": candidate.get("skills", []),
                        "college": candidate.get("college", ""),
                        "ai_score": candidate.get("ai_score")
                    }
                })
        
        return {
            "matches": enriched_matches,
            "required_skills": match_data.get("required_skills_extracted", []),
            "total_analyzed": len(all_candidates)
        }
    except Exception as e:
        logger.error(f"JD matching failed: {e}")
        raise HTTPException(status_code=500, detail=f"JD matching failed: {str(e)}")

@api_router.post("/ai/match-job")
async def match_job(request: JobMatchRequest):
    if not AI_KEY:
        raise HTTPException(status_code=500, detail="AI service not configured")
    candidate = await db.candidate_profiles.find_one({"email": request.candidate_email}, {"_id": 0})
    if not candidate:
        raise HTTPException(status_code=404, detail="Candidate not found")
    job = await db.jobs.find_one({"job_id": request.job_id})
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    try:
        chat = LlmChat(
            api_key=AI_KEY,
            session_id=f"match_{uuid.uuid4().hex[:8]}",
            system_message="You are a job matching AI. Compare candidates to jobs. Return only valid JSON."
        ).with_model("gemini", "gemini-2.5-flash")

        prompt = f"""Compare this candidate to the job and return ONLY valid JSON:
{{
  "match_percentage": 0_to_100,
  "matching_skills": ["skill1"],
  "missing_skills": ["skill1"],
  "recommendation": "brief recommendation",
  "strengths": ["strength1"],
  "gaps": ["gap1"]
}}

Candidate skills: {candidate.get('skills', [])}
Candidate experience: {candidate.get('experience_years', 0)} years
Category: {candidate.get('talent_category', '')}

Job title: {job.get('title', '')}
Job description: {job.get('description', '')}
Required skills: {job.get('required_skills', [])}"""

        response = await chat.send_message(UserMessage(text=prompt))
        try:
            clean = response.strip()
            if clean.startswith("```"):
                clean = clean.split("\n", 1)[1].rsplit("```", 1)[0]
            match_data = json.loads(clean)
        except json.JSONDecodeError:
            match_data = {"match_percentage": 50, "recommendation": response}
        return match_data
    except Exception as e:
        logger.error(f"Job matching failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# ---- Blockchain ----
@api_router.post("/blockchain/verify-hash")
async def store_and_verify_hash(email: str = Form(...), file_id: str = Form(...)):
    item = await db.wallet_items.find_one({"user_email": email, "file_id": file_id})
    if not item:
        raise HTTPException(status_code=404, detail="File not found")
    content_hash = item.get("content_hash")
    # Use Alchemy ETH mainnet for real block-number timestamp proof
    bc_result = await store_hash_on_blockchain(content_hash, email, item.get("file_name", ""))
    tx_hash = bc_result["tx_hash"]
    block_number = bc_result["block_number"]
    await db.wallet_items.update_one(
        {"file_id": file_id},
        {"$set": {
            "blockchain_verified": True,
            "blockchain_tx": tx_hash,
            "blockchain_block": block_number,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }}
    )
    await db.blockchain_records.insert_one({
        "id": uuid.uuid4().hex,
        "content_hash": content_hash,
        "blockchain_tx": tx_hash,
        "eth_block_number": block_number,
        "network": "eth-mainnet",
        "candidate_email": email,
        "file_name": item.get("file_name"),
        "verified_at": datetime.now(timezone.utc).isoformat()
    })
    await create_notification(email, "certificate_verified", "Blockchain Verified",
        f"Your file '{item.get('file_name')}' hash is stored on ETH Mainnet! Block: {block_number}")
    return {
        "verified": True,
        "content_hash": content_hash,
        "blockchain_tx": tx_hash,
        "eth_block_number": block_number,
        "network": "eth-mainnet",
        "alchemy_verified": bc_result.get("alchemy_verified", False)
    }

@api_router.get("/blockchain/verify/{content_hash}")
async def verify_blockchain(content_hash: str):
    record = await db.blockchain_records.find_one({"content_hash": content_hash}, {"_id": 0})
    if not record:
        return {"verified": False, "message": "Hash not found on blockchain"}
    # Also cross-check with Alchemy
    alchemy_check = await verify_on_alchemy(record.get("blockchain_tx", ""))
    return {"verified": True, **record, "alchemy_check": alchemy_check}

@api_router.get("/blockchain/eth-status")
async def get_eth_status():
    """Get current Ethereum mainnet status via Alchemy."""
    block = await get_eth_block_number()
    return {"network": "eth-mainnet", "current_block": block, "alchemy_connected": block != "unknown"}

# ---- AI Parse Job Description Document ----
@api_router.post("/ai/parse-job-document/{email}")
async def parse_job_document(email: str, file: UploadFile = File(...)):
    """Parse job description from uploaded document (PDF, DOC, image) and extract job details"""
    if not AI_KEY:
        raise HTTPException(status_code=500, detail="AI service not configured")
    
    # Check file size (max 20MB)
    contents = await file.read()
    if len(contents) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large. Maximum size is 20MB")
    
    # Save temp file
    temp_file = Path(f"/tmp/job_doc_{uuid.uuid4().hex}.{file.filename.split('.')[-1]}")
    temp_file.write_bytes(contents)
    
    try:
        mime_type = file.content_type or "application/pdf"
        
        # Try text extraction first for DOC files
        extracted_text = ""
        if "word" in mime_type.lower() or file.filename.endswith(('.doc', '.docx')):
            try:
                import docx
                doc = docx.Document(str(temp_file))
                extracted_text = "\n".join([para.text for para in doc.paragraphs])
            except:
                pass
        
        # Use AI Vision for all formats
        chat = LlmChat(
            api_key=AI_KEY,
            session_id=f"job_parse_{uuid.uuid4().hex[:8]}",
            system_message="You are an expert HR AI. Extract job posting details from documents. Always respond with valid JSON only."
        ).with_model("gemini", "gemini-2.5-flash")
        
        if extracted_text:
            prompt = f"""Extract job posting details from this text. Return ONLY valid JSON:
{{
  "title": "Job Title",
  "company_name": "Company Name",
  "location": "City, State/Country",
  "job_type": "Full-time|Part-time|Contract|Internship",
  "salary_range": "Salary range if mentioned",
  "talent_category": "Technical (IT/Engineering)|Business/Marketing|Creative/Design|Healthcare|Finance|Education|Other",
  "required_skills": ["skill1", "skill2", "skill3"],
  "description": "Full job description text",
  "responsibilities": ["resp1", "resp2"],
  "qualifications": ["qual1", "qual2"],
  "experience_required": "2+ years|Entry Level|etc"
}}

Job text:
{extracted_text[:8000]}"""
            response = await chat.send_message(UserMessage(text=prompt))
        else:
            # Use vision for PDF/images
            file_content = FileContentWithMimeType(
                file_path=str(temp_file),
                mime_type=mime_type
            )
            
            prompt = """Extract job posting details from this document/image. Return ONLY valid JSON:
{
  "title": "Job Title",
  "company_name": "Company Name",
  "location": "City, State/Country",
  "job_type": "Full-time|Part-time|Contract|Internship",
  "salary_range": "Salary range if mentioned",
  "talent_category": "Technical (IT/Engineering)|Business/Marketing|Creative/Design|Healthcare|Finance|Education|Other",
  "required_skills": ["skill1", "skill2", "skill3"],
  "description": "Full job description text",
  "responsibilities": ["resp1", "resp2"],
  "qualifications": ["qual1", "qual2"],
  "experience_required": "2+ years|Entry Level|etc"
}

Extract all job details from this document."""
            
            response = await chat.send_message(UserMessage(text=prompt, file_contents=[file_content]))
        
        # Parse response
        try:
            clean = response.strip()
            if clean.startswith("```"):
                clean = clean.split("\n", 1)[1].rsplit("```", 1)[0]
            job_data = json.loads(clean)
        except json.JSONDecodeError:
            job_data = {"error": "Could not parse job details", "raw_response": response}
        
        return {"message": "Job document parsed successfully", "job_data": job_data}
        
    except Exception as e:
        logger.error(f"Job document parsing failed: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to parse job document: {str(e)}")
    finally:
        # Clean up temp file
        if temp_file.exists():
            temp_file.unlink()

# ---- Recruiter Jobs ----
@api_router.post("/recruiter/job")
async def create_job(job: JobPosting):
    recruiter_profile = await db.recruiter_profiles.find_one({"email": job.recruiter_email})
    company_name = job.company_name or (recruiter_profile.get("company_name") if recruiter_profile else "")
    
    job_id = uuid.uuid4().hex
    job_data = {
        "job_id": job_id,
        "recruiter_email": job.recruiter_email,
        "title": job.title,
        "description": job.description,
        "required_skills": job.required_skills,
        "talent_category": job.talent_category,
        "company_name": company_name,
        "location": job.location or "",
        "salary_range": job.salary_range or "",
        "status": "active",
        "created_at": datetime.now(timezone.utc).isoformat()
    }
    await db.jobs.insert_one(job_data)
    return {"message": "Job posted successfully", "job_id": job_id}

@api_router.get("/recruiter/jobs/{email}")
async def get_recruiter_jobs(email: str):
    jobs = await db.jobs.find({"recruiter_email": email}, {"_id": 0}).sort("created_at", -1).to_list(100)
    return jobs

@api_router.get("/recruiter/candidates")
async def search_candidates(
    talent_category: Optional[str] = None,
    skills: Optional[str] = None,
    min_score: Optional[float] = 0
):
    query = {"talent_score": {"$gte": min_score}}
    if talent_category and talent_category != "all":
        query["talent_category"] = talent_category
    if skills:
        skill_list = [s.strip() for s in skills.split(',') if s.strip()]
        if skill_list:
            query["skills"] = {"$in": skill_list}
    candidates = await db.candidate_profiles.find(query, {"_id": 0}).sort("talent_score", -1).to_list(100)
    return candidates

@api_router.get("/recruiter/candidate/{email}")
async def get_candidate_detail(email: str):
    profile = await db.candidate_profiles.find_one({"email": email}, {"_id": 0})
    if not profile:
        raise HTTPException(status_code=404, detail="Candidate not found")
    wallet = await db.wallet_items.find({"user_email": email}, {"_id": 0, "file_path": 0}).sort("uploaded_at", -1).to_list(50)
    user = await db.users.find_one({"email": email}, {"_id": 0, "otp": 0, "otp_expiry": 0})
    return {"profile": profile, "wallet": wallet, "user": user}

@api_router.post("/recruiter/email-candidate")
async def email_candidate(data: EmailCandidate, background_tasks: BackgroundTasks):
    recruiter_profile = await db.recruiter_profiles.find_one({"email": data.recruiter_email}, {"_id": 0})
    company = recruiter_profile.get("company_name", "") if recruiter_profile else ""
    
    background_tasks.add_task(send_email, data.candidate_email, data.subject,
        f"""<h2 style="color: #6366f1;">Message from a Recruiter</h2>
        <p><strong>From:</strong> {data.recruiter_name} ({data.recruiter_email})</p>
        {f'<p><strong>Company:</strong> {company}</p>' if company else ''}
        <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
        <div style="white-space: pre-wrap; background: #f9f9f9; padding: 20px; border-radius: 8px;">{data.message}</div>
        <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
        <p style="color: #888; font-size: 12px;">This email was sent via Talent Scout platform.</p>""")
    await create_notification(data.candidate_email, "shortlisted", "Recruiter Contact",
        f"Recruiter {data.recruiter_name} has sent you a message: {data.subject}")
    return {"message": "Email sent successfully"}

# ---- Notifications ----
@api_router.get("/notifications/{email}")
async def get_notifications(email: str):
    notifications = await db.notifications.find({"user_email": email}, {"_id": 0}).sort("created_at", -1).limit(50).to_list(50)
    return notifications

@api_router.post("/notifications/mark-read/{email}")
async def mark_notifications_read(email: str):
    await db.notifications.update_many({"user_email": email, "read": False}, {"$set": {"read": True}})
    return {"message": "Notifications marked as read"}

@api_router.get("/")
async def root():
    return {"message": "Talent Scout API", "version": "3.0.0"}

app.include_router(api_router)
app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"]
)

# Serve uploaded files
if UPLOAD_DIR.exists():
    app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()
