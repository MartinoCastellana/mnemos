import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.routes import router
from app.db.models import Base, FieldDefinition
from app.db.session import get_db
from app.services.default_fields import seed_default_fields
from app.services.deterministic_memory import DeterministicMicroMemoryEngine
from app.services.memory import OCRBlock, PageMemory


@pytest.fixture
def configured_api(tmp_path):
    engine = create_engine(
        f"sqlite:///{tmp_path}/fields.db", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    app = FastAPI()
    app.include_router(router)

    def database():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_db] = database
    with TestClient(app) as client:
        yield client, engine
    engine.dispose()


def definition(key="codice_fiscale", **changes):
    return {
        "key": key,
        "label": "Codice fiscale",
        "instructions": "Scegli il codice del richiedente",
        "strategy": {"keywords": ["Codice fiscale", "C.F."]},
        **changes,
    }


def test_configuration_persists_after_restart_and_supports_custom_fields(configured_api):
    client, engine = configured_api
    with Session(engine) as db:
        seed_default_fields(db)
    fields = client.get("/api/fields").json()
    evaluation = next(field for field in fields if field["key"] == "data_valutazione")
    evaluation["strategy"]["pattern"] = r"Data scelta: (?P<value>\S+)"
    evaluation["strategy"]["keywords"] = ["Data scelta"]
    evaluation["enabled"] = False
    fields = [field for field in fields if field["key"] != "protocollo"]
    saved = client.put("/api/fields", json=[*fields, definition()])
    assert saved.status_code == 200
    before_restart = saved.json()
    with Session(engine) as db:
        seed_default_fields(db)
    assert client.get("/api/fields").json() == before_restart
    assert not any(field["key"] == "protocollo" for field in before_restart)
    custom = next(field for field in before_restart if field["key"] == "codice_fiscale")
    updated = client.put(
        f"/api/fields/{custom['id']}", json=definition(label="Codice del richiedente")
    )
    assert updated.status_code == 200
    assert updated.json()["label"] == "Codice del richiedente"
    assert client.delete(f"/api/fields/{custom['id']}").status_code == 204


@pytest.mark.parametrize("changes", [
    {"label": " "},
    {"strategy": {"pattern": "("}},
    {"strategy": {"pattern": "[A-Z]+"}},
    {"strategy": {"keywords": "Codice fiscale"}},
    {"validator": {"value_pattern": "["}},
])
def test_invalid_configuration_is_rejected_without_overwriting(configured_api, changes):
    client, _ = configured_api
    original = client.post("/api/fields", json=definition()).json()
    assert client.put("/api/fields", json=[definition(**changes)]).status_code == 422
    assert client.put(f"/api/fields/{original['id']}", json=definition(**changes)).status_code == 422
    assert client.post("/api/fields", json=definition(key="altro", **changes)).status_code == 422
    assert client.get("/api/fields").json() == [original]


def test_duplicate_keys_are_rejected_atomically(configured_api):
    client, _ = configured_api
    assert client.put("/api/fields", json=[definition(), definition()]).status_code == 422
    assert client.get("/api/fields").json() == []


def test_keyword_extraction_is_literal_and_pattern_takes_precedence():
    text = "C.F.: RSSMRA80A01H501U\nCF: INVALIDO\nCodice fiscale: ABC123"
    page = PageMemory(
        number=1, text=text,
        blocks=[OCRBlock(text, [0.1, 0.1, 0.9, 0.3])],
        vision_features={"text_source": "minicpm_ocr", "text_quality": 1},
    )
    field = FieldDefinition(**definition())
    engine = DeterministicMicroMemoryEngine()
    candidates = engine.analyze(page, [field], None).candidates
    assert [item["raw_value"] for item in candidates] == ["RSSMRA80A01H501U", "ABC123"]
    assert all(item["field_key"] == "codice_fiscale" for item in candidates)
    field.strategy = {**field.strategy, "pattern": r"Codice fiscale: (?P<value>\w+)"}
    assert [item["raw_value"] for item in engine.analyze(page, [field], None).candidates] == ["ABC123"]
