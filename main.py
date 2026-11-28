# Must be imported first: points temp files for uploads at host storage.
from app.utils import storage as _storage  # noqa: F401
from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware
from app.utils.upload_limits import UploadSizeLimitMiddleware
from app.database.db import initialize_database
from app.routes.analytics import router as analytics_router
from app.routes.auth import router as auth_router
from app.database.db import initialize_database, seed_database
from app.routes.vehicle import router as vehicle_router
from app.routes.mlff import router as mlff_router
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi import Request
from app.routes.admin import router as admin_router
from app.routes.anpr import router as anpr_router
from app.routes.video_routes import router as video_router
import os

app = FastAPI(
    title="FASTAG MLFF System"
)
app.add_middleware(
    SessionMiddleware,
    secret_key="FASTAG_SECRET_KEY"
)
app.add_middleware(UploadSizeLimitMiddleware)
initialize_database()
seed_database()
templates = Jinja2Templates(directory="templates")

app.mount(
    "/static",
    StaticFiles(directory="static"),
    name="static"
)

app.include_router(vehicle_router)
app.include_router(mlff_router)
app.include_router(analytics_router)
app.include_router(video_router)

@app.get("/")
def home():
    return {
        "message": "FASTAG MLFF Running"
    }
@app.get("/dashboard")
def dashboard(request: Request):

    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "request": request
        }
    )
app.include_router(anpr_router)
os.makedirs("processed", exist_ok=True)
os.makedirs("processed_video", exist_ok=True)

app.mount(
    "/processed",
    StaticFiles(directory="processed"),
    name="processed"
)

app.mount(
    "/processed_video",
    StaticFiles(directory="processed_video"),
    name="processed_video"
)
app.include_router(admin_router)
app.include_router(auth_router)

