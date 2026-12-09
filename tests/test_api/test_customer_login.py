"""A registered customer signs in through the shared /auth/login with their email."""

import pytest
from fastapi.testclient import TestClient

from backend.core.enums import UserRole
from backend.core.mysql_client import get_db
from backend.core.security import decode_token
from backend.main import app
from backend.repositories.user import create_user


@pytest.fixture
def client_with_customer(db_session):
    create_user(
        db_session,
        username="khach@example.com",
        email="khach@example.com",
        password="matkhau123",
        role=UserRole.CUSTOMER,
    )
    app.dependency_overrides[get_db] = lambda: db_session
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_customer_logs_in_with_their_email_and_gets_the_customer_role(client_with_customer):
    response = client_with_customer.post(
        "/api/v1/auth/login", data={"username": "khach@example.com", "password": "matkhau123"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["user"]["role"] == "customer"
    assert decode_token(response.json()["access_token"])["role"] == "customer"


def test_wrong_password_is_rejected(client_with_customer):
    response = client_with_customer.post(
        "/api/v1/auth/login", data={"username": "khach@example.com", "password": "sai"}
    )

    assert response.status_code == 401
