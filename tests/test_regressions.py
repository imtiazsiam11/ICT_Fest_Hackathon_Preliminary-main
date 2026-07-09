import csv
import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.database import Base, engine
from app.main import app


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


@pytest.fixture()
def client():
    return TestClient(app)


def _future_iso(hours: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).replace(
        minute=0, second=0, microsecond=0
    ).isoformat()


def _auth_headers(client: TestClient, org_name: str, username: str = "alice", password: str = "pw12345"):
    reg = client.post(
        "/auth/register",
        json={"org_name": org_name, "username": username, "password": password},
    )
    assert reg.status_code == 201
    login = client.post(
        "/auth/login",
        json={"org_name": org_name, "username": username, "password": password},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_booking_rejects_start_times_that_are_not_strictly_in_the_future(client):
    org = f"org-{datetime.now().timestamp()}"
    headers = _auth_headers(client, org)

    now = datetime.now(timezone.utc)
    start = (now - timedelta(minutes=1)).replace(microsecond=0).isoformat()
    end = (now + timedelta(hours=1)).replace(microsecond=0).isoformat()
    response = client.post(
        "/bookings",
        json={"room_id": 1, "start_time": start, "end_time": end},
        headers=headers,
    )

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_BOOKING_WINDOW"


def test_back_to_back_bookings_are_allowed(client):
    org = f"org-{datetime.now().timestamp()}"
    headers = _auth_headers(client, org)

    room = client.post(
        "/rooms",
        json={"name": "Room", "capacity": 4, "hourly_rate_cents": 1000},
        headers=headers,
    )
    room_id = room.json()["id"]

    first = client.post(
        "/bookings",
        json={
            "room_id": room_id,
            "start_time": _future_iso(5),
            "end_time": _future_iso(6),
        },
        headers=headers,
    )
    assert first.status_code == 201

    second = client.post(
        "/bookings",
        json={
            "room_id": room_id,
            "start_time": _future_iso(6),
            "end_time": _future_iso(7),
        },
        headers=headers,
    )

    assert second.status_code == 201


def test_cancellation_refund_is_zero_for_less_than_24_hours_notice(client):
    org = f"org-{datetime.now().timestamp()}"
    headers = _auth_headers(client, org)

    room = client.post(
        "/rooms",
        json={"name": "Room", "capacity": 4, "hourly_rate_cents": 1001},
        headers=headers,
    )
    room_id = room.json()["id"]

    booking = client.post(
        "/bookings",
        json={
            "room_id": room_id,
            "start_time": (datetime.now(timezone.utc) + timedelta(hours=12)).replace(
                minute=0, second=0, microsecond=0
            ).isoformat(),
            "end_time": (datetime.now(timezone.utc) + timedelta(hours=13)).replace(
                minute=0, second=0, microsecond=0
            ).isoformat(),
        },
        headers=headers,
    )
    assert booking.status_code == 201

    cancel = client.post(f"/bookings/{booking.json()['id']}/cancel", headers=headers)
    assert cancel.status_code == 200
    assert cancel.json()["refund_amount_cents"] == 0


def test_logging_out_revokes_the_presented_access_token(client):
    org = f"org-{datetime.now().timestamp()}"
    headers = _auth_headers(client, org)

    logout = client.post("/auth/logout", headers=headers)
    assert logout.status_code == 200

    rooms = client.get("/rooms", headers=headers)
    assert rooms.status_code == 401


def test_refresh_token_is_single_use(client):
    org = f"org-{datetime.now().timestamp()}"
    headers = _auth_headers(client, org)
    login = client.post(
        "/auth/login",
        json={"org_name": org, "username": "alice", "password": "pw12345"},
    )
    refresh_token = login.json()["refresh_token"]

    first_refresh = client.post("/auth/refresh", json={"refresh_token": refresh_token})
    assert first_refresh.status_code == 200

    second_refresh = client.post("/auth/refresh", json={"refresh_token": refresh_token})
    assert second_refresh.status_code == 401


def test_usage_report_is_invalidated_when_a_room_is_created(client):
    org = f"org-{datetime.now().timestamp()}"
    headers = _auth_headers(client, org)

    first = client.get("/admin/usage-report", params={"from": "2024-01-01", "to": "2024-01-31"}, headers=headers)
    assert first.status_code == 200
    assert first.json()["rooms"] == []

    room = client.post(
        "/rooms",
        json={"name": "Room", "capacity": 4, "hourly_rate_cents": 1000},
        headers=headers,
    )
    assert room.status_code == 201

    second = client.get("/admin/usage-report", params={"from": "2024-01-01", "to": "2024-01-31"}, headers=headers)
    assert second.status_code == 200
    assert len(second.json()["rooms"]) == 1
    assert second.json()["rooms"][0]["room_name"] == "Room"


def test_export_defaults_to_org_wide_scope(client):
    org = f"org-{datetime.now().timestamp()}"
    admin_headers = _auth_headers(client, org, username="alice")
    member_headers = _auth_headers(client, org, username="bob")

    room = client.post(
        "/rooms",
        json={"name": "Room", "capacity": 4, "hourly_rate_cents": 1000},
        headers=admin_headers,
    )
    assert room.status_code == 201
    room_id = room.json()["id"]

    first_booking = client.post(
        "/bookings",
        json={
            "room_id": room_id,
            "start_time": _future_iso(5),
            "end_time": _future_iso(6),
        },
        headers=admin_headers,
    )
    assert first_booking.status_code == 201

    second_booking = client.post(
        "/bookings",
        json={
            "room_id": room_id,
            "start_time": _future_iso(7),
            "end_time": _future_iso(8),
        },
        headers=member_headers,
    )
    assert second_booking.status_code == 201

    export = client.get("/admin/export", headers=admin_headers)
    assert export.status_code == 200

    rows = list(csv.reader(io.StringIO(export.text)))
    assert len(rows) == 3
    assert rows[1][2] == str(room_id)
    assert rows[2][2] == str(room_id)
