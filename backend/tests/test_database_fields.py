import pytest
from sqlalchemy import create_engine, event, inspect, select, String
from sqlalchemy.orm import Session

from app.db.models import (
    Base,
    Conflict,
    Document,
    EntityCandidate,
    EntityCluster,
    FieldDefinition,
    FieldResult,
    ProcessingRun,
    RecoveryRequest,
    ResolvedField,
)


FIELD_TABLES = (
    FieldResult, EntityCandidate, ResolvedField, EntityCluster, Conflict, RecoveryRequest,
)


@pytest.fixture
def database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/dynamic.db")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def test_field_names_are_not_restricted_by_database_schema(database):
    schema = inspect(database)
    for model, column in [(FieldDefinition, "key"), *[(model, "field_key") for model in FIELD_TABLES]]:
        table = model.__tablename__
        stored = next(item for item in schema.get_columns(table) if item["name"] == column)
        assert isinstance(stored["type"], String)
        assert not schema.get_check_constraints(table)
        assert all(
            column not in fk["constrained_columns"]
            for fk in schema.get_foreign_keys(table)
        )


def test_custom_field_history_survives_definition_deletion(database):
    key = "campo_personalizzato_senza_migrazione"
    with Session(database) as db:
        document = Document(filename="test.pdf", sha256="a" * 64, storage_path="test.pdf")
        definition = FieldDefinition(key=key, label="Campo personalizzato", instructions="")
        db.add_all([document, definition])
        db.flush()
        run = ProcessingRun(document_id=document.id, model_name="test", prompt_hash="b" * 64)
        db.add(run)
        db.flush()
        candidate = EntityCandidate(
            run_id=run.id, document_id=document.id, field_key=key, entity_type="text",
            raw_value="ABC123", normalized_value="ABC123", page_number=1, source_engine="test",
        )
        db.add(candidate)
        db.flush()
        candidate_id = candidate.id
        rows = [
            FieldResult(document_id=document.id, field_key=key, value="ABC123"),
            ResolvedField(run_id=run.id, document_id=document.id, field_key=key,
                          value="ABC123", selected_candidate_id=candidate.id),
            EntityCluster(run_id=run.id, field_key=key, normalized_value="ABC123",
                          representative_value="ABC123"),
            Conflict(run_id=run.id, field_key=key, description="Test"),
            RecoveryRequest(run_id=run.id, field_key=key, reason="Test"),
        ]
        db.add_all(rows)
        db.commit()
        db.delete(definition)
        db.commit()

    with Session(database) as db:
        assert db.scalar(select(FieldDefinition).where(FieldDefinition.key == key)) is None
        for model in FIELD_TABLES:
            row = db.scalar(select(model).where(model.field_key == key))
            assert row is not None
        assert db.scalar(select(FieldResult)).value == "ABC123"
        assert db.scalar(select(ResolvedField)).selected_candidate_id == candidate_id
