"""API-тесты FitLife: 34 сценария, воссозданные по скриншотам и исходному API. Используют временные SQLite-базы."""
import importlib
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel, Session, create_engine

SERVICE_DIRS = {
    "auth": "auth_service",
    "booking": "booking_service",
    "subscriptions": "subscriptions_service",
}
MODULES = [
    "main", "database", "database.connection", "models", "models.users",
    "models.classes", "models.bookings", "models.tariffs", "models.subscriptions",
    "routes", "routes.auth", "routes.classes", "routes.bookings",
    "routes.tariffs", "routes.subscriptions", "security", "auth_utils",
    "services", "services.payment_gateway", "services.subscriptions_client",
]

@pytest.fixture
def app_factory(tmp_path):
    added_paths = []

    def build(service):
        # В каждом сервисе есть модули с одинаковыми именами, поэтому импортируем
        # приложение изолированно и очищаем кэш импортов перед следующим сервисом.
        for name in MODULES:
            sys.modules.pop(name, None)
        SQLModel.metadata.clear()
        service_path = str(Path(__file__).resolve().parents[1] / SERVICE_DIRS[service])
        sys.path.insert(0, service_path)
        added_paths.append(service_path)

        main = importlib.import_module("main")
        connection = importlib.import_module("database.connection")
        engine = create_engine(
            f"sqlite:///{tmp_path / (service + '_tests.db')}",
            connect_args={"check_same_thread": False},
        )
        SQLModel.metadata.create_all(engine)

        def override_session():
            with Session(engine) as session:
                yield session

        main.app.dependency_overrides[connection.get_session] = override_session
        # TestClient без контекстного менеджера не запускает lifespan с conn(),
        # поэтому реальные файлы БД приложения не затрагиваются.
        return TestClient(main.app), engine

    yield build
    for name in MODULES:
        sys.modules.pop(name, None)
    SQLModel.metadata.clear()
    for path in added_paths:
        while path in sys.path:
            sys.path.remove(path)


def auth_headers(service, role="client", user_id=100):
    auth_utils = importlib.import_module("auth_utils")
    payload = {
        "sub": str(user_id), "name": "Тестовый пользователь", "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(hours=1),
    }
    token = jwt.encode(payload, auth_utils.SECRET_KEY, algorithm=auth_utils.ALGORITHM)
    return {"Authorization": f"Bearer {token}"}

def add_tariff(engine):
    model = importlib.import_module("models.tariffs").Tariff
    with Session(engine) as session:
        tariff = model(name="Месяц", price=2500, duration_days=30)
        session.add(tariff)
        session.commit()
        session.refresh(tariff)
        return tariff.id


def add_class(engine, capacity=5):
    model = importlib.import_module("models.classes").FitClass
    with Session(engine) as session:
        item = model(title="Тестовая тренировка", trainer="Тестовый тренер",
                     starts_at=datetime.now() + timedelta(days=2), capacity=capacity)
        session.add(item)
        session.commit()
        session.refresh(item)
        return item.id



# Вспомогательные данные для отдельных сценариев.
def register(client, **changes):
    data = {"name": "Анна", "email": "anna@example.com", "password": "secret123"}
    data.update(changes)
    return client.post("/auth/register", json=data)


def login(client, **changes):
    data = {"email": "anna@example.com", "password": "secret123"}
    data.update(changes)
    return client.post("/auth/login", json=data)


def tariff_data():
    return {"name": "Новый тариф", "price": 3000, "duration_days": 30}


def class_data():
    return {"title": "Пилатес", "trainer": "Орлова Е.",
            "starts_at": (datetime.now() + timedelta(days=3)).isoformat(), "capacity": 12}


def purchase(client, tariff_id, token="tok_visa_4242", headers=None):
    return client.post("/subscriptions/buy", json={"tariff_id": tariff_id, "card_token": token}, headers=headers)


def book(client, class_id, headers=None):
    return client.post("/bookings/", json={"class_id": class_id}, headers=headers)


def mock_subscription(monkeypatch, active):
    monkeypatch.setattr(importlib.import_module("routes.bookings"), "has_active_subscription", lambda token, on_date: active)



@pytest.mark.positive
def test_registration_positive_new_email_is_accepted(app_factory):
    client, engine = app_factory("auth")
    r = register(client)
    assert r.status_code == 201
    assert r.json()["message"] == "User registered successfully"
    User = importlib.import_module("models.users").User
    with Session(engine) as session:
        user = session.get(User, r.json()["id"])
        assert user.email == "anna@example.com"
        assert user.role == "client"


@pytest.mark.positive
def test_registration_positive_two_different_emails_are_accepted(app_factory):
    client, _ = app_factory("auth")
    assert register(client).status_code == 201
    assert register(client, email="other@example.com").status_code == 201


@pytest.mark.positive
def test_login_positive_correct_password_returns_token(app_factory):
    client, _ = app_factory("auth")
    assert register(client).status_code == 201
    r = login(client)
    assert r.status_code == 200
    assert r.json()["access_token"]
    assert r.json()["token_type"] == "bearer"


@pytest.mark.positive
def test_login_positive_email_in_other_case_is_accepted(app_factory):
    client, _ = app_factory("auth")
    assert register(client).status_code == 201
    assert login(client, email="ANNA@EXAMPLE.COM").status_code == 200


@pytest.mark.positive
def test_profile_positive_with_token_returns_user_without_password(app_factory):
    client, _ = app_factory("auth")
    assert register(client).status_code == 201
    r = login(client)
    assert r.status_code == 200
    profile = client.get("/auth/me", headers={"Authorization": "Bearer " + r.json()["access_token"]})
    assert profile.status_code == 200
    assert profile.json()["email"] == "anna@example.com"
    assert "password_hash" not in profile.json()
    assert "password" not in profile.json()


@pytest.mark.positive
def test_tariff_list_positive_sorted_by_price(app_factory):
    client, engine = app_factory("subscriptions")
    Tariff = importlib.import_module("models.tariffs").Tariff
    with Session(engine) as session:
        session.add_all([Tariff(name="Год", price=21000, duration_days=365), Tariff(name="Месяц", price=2500, duration_days=30)])
        session.commit()
    r = client.get("/tariffs/")
    assert r.status_code == 200
    assert [item["price"] for item in r.json()] == [2500, 21000]


@pytest.mark.positive
def test_tariff_get_positive_existing_id_returns_tariff(app_factory):
    client, engine = app_factory("subscriptions")
    tariff_id = add_tariff(engine)
    r = client.get(f"/tariffs/{tariff_id}")
    assert r.status_code == 200
    assert r.json()["id"] == tariff_id
    assert r.json()["price"] == 2500


@pytest.mark.positive
def test_tariff_creation_positive_admin_can_create(app_factory):
    client, _ = app_factory("subscriptions")
    r = client.post("/tariffs/new", json=tariff_data(), headers=auth_headers("subscriptions", role="admin", user_id=1))
    assert r.status_code == 201
    assert client.get(f'/tariffs/{r.json()["id"]}').json()["name"] == tariff_data()["name"]


@pytest.mark.positive
def test_subscription_purchase_positive_valid_card_activates_subscription(app_factory):
    client, engine = app_factory("subscriptions")
    headers = auth_headers("subscriptions")
    r = purchase(client, add_tariff(engine), headers=headers)
    assert r.status_code == 201
    history = client.get("/subscriptions/my", headers=headers)
    assert history.status_code == 200
    assert len(history.json()) == 1
    assert history.json()[0]["status"] == "active"


@pytest.mark.positive
def test_class_schedule_positive_shows_free_places(app_factory):
    client, engine = app_factory("booking")
    add_class(engine, capacity=5)
    r = client.get("/classes/")
    assert r.status_code == 200
    assert r.json()[0]["free_places"] == 5


@pytest.mark.positive
def test_class_creation_positive_admin_can_create(app_factory):
    client, _ = app_factory("booking")
    r = client.post("/classes/new", json=class_data(), headers=auth_headers("booking", role="admin", user_id=1))
    assert r.status_code == 201
    assert client.get(f'/classes/{r.json()["id"]}').json()["capacity"] == 12


@pytest.mark.positive
def test_booking_positive_with_subscription_creates_booking(app_factory, monkeypatch):
    client, engine = app_factory("booking")
    class_id = add_class(engine)
    mock_subscription(monkeypatch, True)
    headers = auth_headers("booking")
    r = book(client, class_id, headers)
    assert r.status_code == 201
    assert client.get("/bookings/my", headers=headers).json()[0]["class_id"] == class_id
    assert client.get(f"/classes/{class_id}").json()["free_places"] == 4


@pytest.mark.negative
def test_registration_negative_same_email_twice_is_rejected(app_factory):
    client, _ = app_factory("auth")
    assert register(client).status_code == 201
    assert register(client).status_code == 409


@pytest.mark.negative
def test_registration_negative_same_email_in_other_case_is_rejected(app_factory):
    client, _ = app_factory("auth")
    assert register(client).status_code == 201
    assert register(client, email="ANNA@EXAMPLE.COM").status_code == 409


@pytest.mark.negative
def test_registration_negative_empty_name_is_rejected(app_factory):
    client, _ = app_factory("auth")
    assert register(client, name=" ").status_code == 422


@pytest.mark.negative
def test_registration_negative_email_without_at_sign_is_rejected(app_factory):
    client, _ = app_factory("auth")
    assert register(client, email="bad-email").status_code == 422


@pytest.mark.negative
def test_registration_negative_short_password_is_rejected(app_factory):
    client, _ = app_factory("auth")
    assert register(client, password="123").status_code == 422


@pytest.mark.negative
def test_login_negative_wrong_password_is_rejected(app_factory):
    client, _ = app_factory("auth")
    assert register(client).status_code == 201
    assert login(client, password="wrongpass").status_code == 401


@pytest.mark.negative
def test_login_negative_unknown_email_is_rejected(app_factory):
    client, _ = app_factory("auth")
    assert login(client, email="unknown@example.com").status_code == 401


@pytest.mark.negative
def test_profile_negative_without_token_is_rejected(app_factory):
    client, _ = app_factory("auth")
    assert client.get("/auth/me").status_code == 401


@pytest.mark.negative
def test_profile_negative_garbage_token_is_rejected(app_factory):
    client, _ = app_factory("auth")
    assert client.get("/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


@pytest.mark.negative
def test_profile_negative_expired_token_is_rejected(app_factory):
    client, _ = app_factory("auth")
    r = register(client)
    assert r.status_code == 201
    utils = importlib.import_module("auth_utils")
    token = jwt.encode({"sub": str(r.json()["id"]), "exp": datetime.now(timezone.utc) - timedelta(hours=1)}, utils.SECRET_KEY, algorithm=utils.ALGORITHM)
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


@pytest.mark.negative
def test_tariff_get_negative_unknown_id_returns_not_found(app_factory):
    client, _ = app_factory("subscriptions")
    assert client.get("/tariffs/999").status_code == 404


@pytest.mark.negative
def test_tariff_creation_negative_client_is_forbidden(app_factory):
    client, _ = app_factory("subscriptions")
    assert client.post("/tariffs/new", json=tariff_data(), headers=auth_headers("subscriptions")).status_code == 403


@pytest.mark.negative
def test_tariff_creation_negative_without_token_is_rejected(app_factory):
    client, _ = app_factory("subscriptions")
    assert client.post("/tariffs/new", json=tariff_data()).status_code == 401


@pytest.mark.negative
def test_subscription_purchase_negative_declined_card_creates_nothing(app_factory):
    client, engine = app_factory("subscriptions")
    headers = auth_headers("subscriptions")
    assert purchase(client, add_tariff(engine), token="declined", headers=headers).status_code == 402
    history = client.get("/subscriptions/my", headers=headers)
    assert history.status_code == 200
    assert history.json() == []


@pytest.mark.negative
def test_subscription_purchase_negative_unknown_tariff_returns_not_found(app_factory):
    client, _ = app_factory("subscriptions")
    assert purchase(client, 999, headers=auth_headers("subscriptions")).status_code == 404


@pytest.mark.negative
def test_subscription_purchase_negative_without_token_is_rejected(app_factory):
    client, engine = app_factory("subscriptions")
    assert purchase(client, add_tariff(engine)).status_code == 401


@pytest.mark.negative
def test_class_creation_negative_client_is_forbidden(app_factory):
    client, _ = app_factory("booking")
    assert client.post("/classes/new", json=class_data(), headers=auth_headers("booking")).status_code == 403


@pytest.mark.negative
def test_booking_negative_without_subscription_is_forbidden(app_factory, monkeypatch):
    client, engine = app_factory("booking")
    class_id = add_class(engine)
    mock_subscription(monkeypatch, False)
    assert book(client, class_id, auth_headers("booking")).status_code == 403


@pytest.mark.negative
def test_booking_negative_same_class_twice_is_rejected(app_factory, monkeypatch):
    client, engine = app_factory("booking")
    class_id = add_class(engine)
    mock_subscription(monkeypatch, True)
    headers = auth_headers("booking")
    assert book(client, class_id, headers).status_code == 201
    assert book(client, class_id, headers).status_code == 409


@pytest.mark.negative
def test_booking_negative_full_class_is_rejected(app_factory, monkeypatch):
    client, engine = app_factory("booking")
    class_id = add_class(engine, capacity=1)
    Booking = importlib.import_module("models.bookings").Booking
    with Session(engine) as session:
        session.add(Booking(class_id=class_id, client_id=999, status="active", created_at=datetime.now()))
        session.commit()
    mock_subscription(monkeypatch, True)
    assert book(client, class_id, auth_headers("booking")).status_code == 409


@pytest.mark.negative
def test_booking_negative_unknown_class_returns_not_found(app_factory):
    client, _ = app_factory("booking")
    assert book(client, 999, auth_headers("booking")).status_code == 404


@pytest.mark.negative
def test_booking_negative_without_token_is_rejected(app_factory):
    client, engine = app_factory("booking")
    assert book(client, add_class(engine)).status_code == 401
