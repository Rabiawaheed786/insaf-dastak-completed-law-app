import os
import shutil
import tempfile

# Settings import hone se pehle alag temp database aur tez lock ki setting.
_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["MAX_FAILED_LOGINS"] = "3"
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["UPLOAD_DIR"] = f"{_tmp}/uploads"
# Har fixture MFA mandatory naheen maangta; 2FA ke apne tests settings ko patch karte hain.
os.environ["MFA_REQUIRED"] = "false"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402

from app import ratelimit  # noqa: E402
from app.db import engine  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture()
def client():
    ratelimit.reset()
    SQLModel.metadata.drop_all(engine)
    shutil.rmtree(os.environ["UPLOAD_DIR"], ignore_errors=True)  # har test saaf folder se shuru
    with TestClient(app) as c:
        yield c


def signup(c, email="farah@example.com", password="strongpass1", lang="roman_urdu"):
    return c.post("/api/auth/signup", json={"email": email, "password": password,
                                            "display_name": "Test", "language": lang})


def promote(client, role="admin"):
    """Test helper: signed-in user ko catalogue role dein aur role_id bhi sync rakhein."""
    from sqlmodel import Session, select

    from app.db import engine
    from app.models import Role, User

    me = client.get("/api/auth/me").json()
    with Session(engine) as db:
        user = db.get(User, me["id"])
        user.role = role
        row = db.exec(select(Role).where(Role.role == role)).first()
        user.role_id = row.id if row else None
        db.commit()
    return client
