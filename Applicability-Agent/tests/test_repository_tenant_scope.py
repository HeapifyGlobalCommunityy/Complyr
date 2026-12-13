import pytest
from fastapi.testclient import TestClient

from compli_core.db import repository
from compli_core.db.repository import ComplyrRepository
import web.app as applicability_web


class EmptyResult:
    def fetchall(self):
        return []

    def fetchone(self):
        return None


class RecordingConnection:
    def __init__(self):
        self.calls = []

    def execute(self, statement, parameters=()):
        self.calls.append((" ".join(statement.split()), tuple(parameters)))
        return EmptyResult()

    def commit(self):
        pass

    def close(self):
        pass


@pytest.fixture
def scoped_connections(monkeypatch):
    connections = []

    def connect():
        connection = RecordingConnection()
        connections.append(connection)
        return connection

    monkeypatch.setattr(repository, "get_db_connection", connect)
    token = repository._company_scope.set("profile-a")
    try:
        yield connections
    finally:
        repository._company_scope.reset(token)


def test_profile_and_assessment_reads_are_scoped_to_linked_company(scoped_connections):
    assert ComplyrRepository.get_companies() == []
    assert ComplyrRepository.get_assessments() == []
    assert ComplyrRepository.get_assessment("assessment-a") is None
    assert ComplyrRepository.get_pending_reviews() == []

    calls = [call for connection in scoped_connections for call in connection.calls]
    assert "WHERE id = ?" in calls[0][0]
    assert calls[0][1] == ("profile-a",)
    assert "WHERE company_id = ?" in calls[1][0]
    assert calls[1][1] == ("profile-a",)
    assert "AND company_id = ?" in calls[2][0]
    assert calls[2][1] == ("assessment-a", "profile-a")
    assert "WHERE company_id = ? AND human_review_required" in calls[3][0]
    assert calls[3][1] == ("profile-a",)


def test_cross_company_lookups_short_circuit(scoped_connections):
    assert ComplyrRepository.get_company("profile-b") is None
    assert ComplyrRepository.get_assessments_for_company("profile-b") == []
    assert scoped_connections == []


@pytest.mark.parametrize("final_status", [None, "APPLICABLE"])
def test_cross_company_writes_are_rejected_or_filtered(scoped_connections, final_status):
    with pytest.raises(PermissionError, match="does not match"):
        ComplyrRepository.create_company({"id": "profile-b"})
    with pytest.raises(ValueError, match="does not match"):
        ComplyrRepository.save_assessment({"company_id": "profile-b"})

    assert ComplyrRepository.submit_human_review(
        "assessment-b", "reviewer", "comment", final_status
    ) is None
    update_sql, update_parameters = scoped_connections[0].calls[0]
    assert "WHERE assessment_id = ? AND company_id = ?" in update_sql
    assert update_parameters[-2:] == ("assessment-b", "profile-a")


class AuthResponse:
    status_code = 200
    is_error = False

    @staticmethod
    def json():
        return {
            "tenant_id": "tenant-a",
            "applicability_company_id": "profile-a",
            "permission": "read_only",
            "scopes": ["applicability:read"],
        }


class AuthClient:
    def __init__(self, *_args, **_kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def get(self, *_args, **_kwargs):
        return AuthResponse()


def test_http_middleware_uses_explicit_profile_mapping(monkeypatch):
    monkeypatch.setattr(applicability_web.httpx, "AsyncClient", AuthClient)
    monkeypatch.setattr(
        ComplyrRepository,
        "get_company",
        lambda company_id: {"id": company_id} if company_id == "profile-a" else None,
    )
    monkeypatch.setattr(
        ComplyrRepository,
        "get_companies",
        lambda: [repository._company_scope.get()],
    )
    client = TestClient(applicability_web.app)

    response = client.get(
        "/api/companies",
        headers={"Authorization": "Bearer test-key"},
    )

    assert response.status_code == 200
    assert response.json() == ["profile-a"]
    assert repository._company_scope.get() is None
