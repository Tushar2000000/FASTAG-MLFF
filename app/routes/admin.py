from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

router = APIRouter()

templates = Jinja2Templates(directory="templates")


@router.get("/admin")
def admin_dashboard(request: Request):

    if not request.session.get("logged_in"):

        return RedirectResponse("/login")

    return templates.TemplateResponse(
        "admin.html",
        {
            "request": request
        }
    )