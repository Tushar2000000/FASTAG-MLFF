from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

router = APIRouter()

templates = Jinja2Templates(directory="templates")

USERNAME = "tushar"
PASSWORD = "tushar2006"


@router.get("/login")
def login_page(request: Request):

    return templates.TemplateResponse(
        "login.html",
        {"request": request}
    )


@router.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...)
):

    if username == USERNAME and password == PASSWORD:

        request.session["logged_in"] = True

        return RedirectResponse(
            "/admin",
            status_code=303
        )

    return templates.TemplateResponse(
        "login.html",
        {
            "request": request,
            "error": "Invalid Username or Password"
        }
    )


@router.get("/logout")
def logout(request: Request):

    request.session.clear()

    return RedirectResponse(
        "/login",
        status_code=303
    )
@router.get("/how-it-works")
def how_it_works(request: Request):
    return templates.TemplateResponse(
        "howitwork.html",
        {"request": request}
    )


@router.get("/e-notice")
def e_notice(request: Request):
    return templates.TemplateResponse(
        "e_notice.html",
        {"request": request}
    )