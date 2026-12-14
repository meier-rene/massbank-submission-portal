import os
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")

from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from starlette.middleware.sessions import SessionMiddleware

from app.auth_store import create_session, get_access_token
from app.db.models import PortalSession
from app.db.session import get_db
from app.routes.auth import router
from app.web import templates, url


class LogoutTest(unittest.TestCase):
    def test_logout_clears_cookie_and_server_token(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        self.addCleanup(engine.dispose)
        PortalSession.__table__.create(engine)
        app = FastAPI()
        app.add_middleware(SessionMiddleware, secret_key="test-secret")
        app.include_router(router)

        def test_db():
            with Session(engine) as db:
                yield db

        app.dependency_overrides[get_db] = test_db

        @app.get("/")
        async def home(request: Request):
            return templates.TemplateResponse(
                request=request,
                name="index.html",
                context={
                    "github_user": request.session.get("github_user"),
                    "latest_submissions": [],
                },
            )

        @app.post("/test/login")
        async def login(request: Request, db: Session = Depends(get_db)):
            request.session["sid"] = create_session(db, "testuser", "test-token")
            request.session["github_user"] = {
                "username": "testuser",
                "avatar_url": "https://example.com/avatar",
            }

        @app.get("/test/token")
        async def token(request: Request, db: Session = Depends(get_db)):
            return {"token": get_access_token(db, request)}

        with patch.dict(templates.env.globals, {"base": "/portal"}), TestClient(app) as client:
            response = client.get("/")
            self.assertIn("Login with GitHub", response.text)
            self.assertNotIn("/portal/auth/logout", response.text)

            client.post("/test/login")
            cookie = client.cookies.get("session")
            response = client.get("/")
            self.assertIn("testuser", response.text)
            self.assertIn('href="/portal/auth/logout"', response.text)
            self.assertEqual(client.get("/test/token").json(), {"token": "test-token"})

            response = client.get("/auth/logout", follow_redirects=False)
            self.assertEqual(response.status_code, 303)
            self.assertEqual(response.headers["location"], url("/upload"))
            self.assertIsNone(client.cookies.get("session"))
            with Session(engine) as db:
                self.assertIsNone(db.scalar(select(PortalSession)))

            response = client.get("/")
            self.assertIn("Login with GitHub", response.text)
            self.assertNotIn("/portal/auth/logout", response.text)
            client.cookies.set("session", cookie)
            self.assertEqual(client.get("/test/token").json(), {"token": None})


if __name__ == "__main__":
    unittest.main()
