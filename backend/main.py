import ssl
import certifi
import os
import asyncio
import sys

# Set ProactorEventLoop on Windows to support subprocesses
# Only do this if not running in pytest (pytest-asyncio handles its own event loops)
if sys.platform == "win32" and "PYTEST_CURRENT_TEST" not in os.environ:
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

# ΓöÇΓöÇ SSL fix ΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇ
# On Windows, Python uses its own bundled certifi CA store instead of the
# Windows system store, which causes certificate verification failures on some
# networks.  We patch the default SSL context to trust the certifi bundle and
# also inject the Windows system certificates via the truststore package when
# available.
try:
    import truststore
    truststore.inject_into_ssl()          # use Windows / macOS / Linux system CAs
except ImportError:
    # truststore not installed ΓÇô fall back to pointing httpx/requests at certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    os.environ.setdefault("REQUESTS_CA_BUNDLE", certifi.where())
    os.environ.setdefault("HTTPX_SSL_VERIFY", "1")
# ΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇΓöÇ

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.util import get_remote_address
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from starlette.responses import HTMLResponse, FileResponse, JSONResponse
from .controllers.auth_routes import router as auth_router
from .controllers.oauth_routes import router as oauth_router
from .controllers.resume_routes import router as resume_router
from .controllers.interview_routes import router as interview_router
from .controllers.admin_routes import router as admin_router
from .controllers.job_routes import router as job_router
from .controllers.assist_routes import router as assist_router
from .services.rag_engine import rag_engine
from .services.utils import get_malaysia_time
from .core.db import users, interviews, pending_users, reset_tokens, client
import os
import logging

# Suppress noisy httpx logging
logging.getLogger("httpx").setLevel(logging.WARNING)

# Helper to get the real client IP behind Nginx/Proxy
def get_real_ip(request: Request):
    # Check for standard proxy headers (X-Forwarded-For)
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        # The first IP in the list is the original client
        return forwarded.split(",")[0].strip()
    
    # Check for X-Real-IP (another common proxy header)
    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        return real_ip
        
    # Fallback to direct connection IP (for local dev without Nginx)
    # This ensures it works even if you run `uvicorn` directly
    return request.client.host if request.client else "127.0.0.1"

limiter = Limiter(key_func=get_real_ip)
app = FastAPI()
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

@app.middleware("http")
async def log_origins(request: Request, call_next):
    origin = request.headers.get("Origin")
    if origin and "tauri" in origin.lower():
        print(f"[AUTH DEBUG] Incoming Tauri request from origin: {origin}")
        print(f"  - Path: {request.url.path}")
        print(f"  - Method: {request.method}")
    return await call_next(request)

@app.middleware("http")
async def no_cache_auth_pages(request: Request, call_next):
    """Prevent browser caching of auth HTML pages so stale JS state cannot persist."""
    response = await call_next(request)
    path = request.url.path
    auth_pages = [
        "login.html",
        "register.html",
        "forgot_password.html",
        "reset_password.html",
        "icp-admin-auth-",
    ]
    if any(p in path for p in auth_pages):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

app.add_middleware(
    CORSMiddleware,
    # In production, we should list the exact frontend domains
    # But for now, we use a wildcard but enable credentials carefully
    allow_origins=[
        "http://localhost",
        "http://localhost:8000",
        "https://interview-coach-prep.onrender.com",
        "https://fyp-frontend.onrender.com",
        "https://*.onrender.com",
        "tauri://localhost",
        "https://tauri.localhost",
        "http://tauri.localhost",
        "tauri://com.icp.dev",
        "https://tauri.com.icp.dev",
        "tauri://*",
        "https://tauri.*"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(oauth_router)
app.include_router(resume_router)
app.include_router(interview_router)
app.include_router(admin_router)
app.include_router(job_router)
app.include_router(assist_router)

# --- Admin Portal Entry Route ---
# Obscured URL — only known admins have this link. Hidden from Swagger docs.
# Must be defined BEFORE app.mount("/static") so FastAPI handles it first.
@app.get("/icp/admin/x7k2mP9a", include_in_schema=False)
async def admin_portal_entry():
    return FileResponse("frontend/static/pages/icp-admin-hub-v1.html")

# --- Robots.txt ---
@app.get("/robots.txt", include_in_schema=False)
async def robots_txt():
    return FileResponse("frontend/robots.txt", media_type="text/plain")

# --- Google Search Console Verification ---
@app.get("/google5fbbd5716e23b9ac.html", include_in_schema=False)
async def google_site_verification():
    return FileResponse("frontend/google5fbbd5716e23b9ac.html", media_type="text/html")

# --- llms.txt ---
@app.get("/llms.txt", include_in_schema=False)
async def llms_txt():
    return FileResponse("frontend/llms.txt", media_type="text/plain")

# --- App Download Routes ---
@app.get("/downloads/apk/app-release.apk")
async def download_apk():
    possible_paths = [
        os.path.join(os.getcwd(), "apps", "apk", "app-release.apk"),
        os.path.join(os.getcwd(), "mobile_app", "android", "app", "build", "outputs", "flutter-apk", "app-release.apk"),
        os.path.join(os.getcwd(), "mobile_app", "build", "app", "outputs", "flutter-apk", "app-release.apk"),
    ]
    for apk_path in possible_paths:
        apk_path = os.path.abspath(apk_path)
        if os.path.exists(apk_path):
            return FileResponse(apk_path, filename="icp-android.apk", media_type="application/vnd.android.package-archive")
    return Response(content="APK file not found on server", status_code=404)

@app.get("/downloads/msi/installer")
async def download_msi():
    possible_paths = [
        os.path.join(os.getcwd(), "apps", "msi", "Interview Coach Prep_0.1.0_x64_en-US.msi"),
        os.path.join(os.getcwd(), "apps", "msi", "Interview_Coach_Prep_0.1.0_x64_en-US.msi"),
        os.path.join(os.getcwd(), "src-tauri", "target", "release", "bundle", "msi", "Interview Coach Prep_0.1.0_x64_en-US.msi"),
        os.path.join(os.getcwd(), "src-tauri", "target", "release", "bundle", "msi", "Interview_Coach_Prep_0.1.0_x64_en-US.msi"),
    ]
    for msi_path in possible_paths:
        msi_path = os.path.abspath(msi_path)
        if os.path.exists(msi_path):
            return FileResponse(msi_path, filename="Interview_Coach_Prep_0.1.0_x64.msi", media_type="application/x-msi")
    return Response(content="MSI installer not found on server", status_code=404)

app.mount("/static", StaticFiles(directory="frontend/static"), name="static")

@app.on_event("startup")
async def startup():
    # Check DB Connection
    try:
        await client.admin.command('ping')
        print("Successfully connected to MongoDB")
    except Exception as e:
        print(f"CRITICAL: Failed to connect to MongoDB: {e}")

    # ── Migration: backfill auth_providers for existing users ────────────────
    # All users registered before OAuth was introduced have no auth_providers
    # field. Set them to ["local"] so the OAuth login check works correctly.
    try:
        result = await users.update_many(
            {"auth_providers": {"$exists": False}},
            {"$set": {"auth_providers": ["local"]}}
        )
        if result.modified_count > 0:
            print(f"Migration: set auth_providers=['local'] on {result.modified_count} existing user(s).")
    except Exception as e:
        print(f"Warning: auth_providers migration failed: {e}")

    # Create TTL index for pending_users (expires after 15 minutes)
    try:
        await pending_users.create_index("created_at", expireAfterSeconds=900)
    except Exception as e:
        print(f"Error creating TTL index for pending_users: {e}")

    # Create TTL index for reset_tokens (expires at the specific time in expires_at)
    try:
        await reset_tokens.create_index("expires_at", expireAfterSeconds=0)
    except Exception as e:
        print(f"Error creating TTL index for reset_tokens: {e}")

    # Initialize RAG Engine during startup
    rag_engine.initialize()
    try:
        await interviews.update_many({"ended_at": None}, {"$set": {"ended_at": get_malaysia_time()}})
    except Exception:
        pass
    app.state.startup_id = str(get_malaysia_time().timestamp())

@app.get("/api/meta/startup_id")
async def startup_id():
    return {"startup_id": getattr(app.state, "startup_id", "")}

@app.get("/api/meta/deploy")
async def deploy_info():
    # Render injects the commit it built, so this reports what is actually
    # serving rather than what we believe was deployed. The Telegram workflow
    # polls it to know when a merge has gone live; locally it reports
    # "unknown", which matches no commit and so never reads as a deploy.
    commit = os.getenv("RENDER_GIT_COMMIT", "") or ""
    return {
        "commit": commit[:7] if commit else "unknown",
        "branch": os.getenv("RENDER_GIT_BRANCH", "") or "unknown",
    }

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)

# Careerjet widget redirects the iframe to /find-jobs/?s=...&l=... when
# showing results or "no results". This route serves the find-jobs page so
# the widget gets a valid response instead of 404ing.
@app.get("/find-jobs/", response_class=HTMLResponse, include_in_schema=False)
@app.get("/find-jobs", response_class=HTMLResponse, include_in_schema=False)
async def find_jobs_page():
    page = os.path.join("frontend", "static", "pages", "find-jobs.html")
    if os.path.exists(page):
        return FileResponse(page)
    index_path = os.path.join("frontend", "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return HTMLResponse("Not Found", status_code=404)

FRONTEND_DIR = "frontend"

# The only files the catch-all serves. A request supplies a *name* to compare
# against these constants, so `full_path` never reaches `os.path.join`: /../.env
# is a miss rather than a file read. Everything else under frontend/ is served
# by the /static mount or by one of the explicit routes above.
ROOT_FILES = ("index.html", "manifest.json", "sw.js")

# Catch-all to serve the appropriate HTML file for any unknown routes
@app.get("/{full_path:path}", response_class=HTMLResponse)
async def catch_all(request: Request, full_path: str):
    for name in ROOT_FILES:
        if full_path == name:
            return FileResponse(os.path.join(FRONTEND_DIR, name))

    # API clients must get an honest JSON 404, never the SPA shell.
    if full_path == "api" or full_path.startswith("api/"):
        return JSONResponse({"detail": "Not Found"}, status_code=404)

    # The SPA shell is only served for the root route. Any other unknown path
    # (/.env, /Dockerfile, /random) is an honest 404, never a disguised shell,
    # so reconnaissance probes cannot read a misleading 200.
    if full_path:
        return HTMLResponse("Not Found", status_code=404)

    index_path = os.path.join(FRONTEND_DIR, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)

    return HTMLResponse("Not Found", status_code=404)
