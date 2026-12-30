import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from pgvector.sqlalchemy import Vector
from sqlalchemy import create_engine, event
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.ai.model_factory import (
    EmbeddingDimensionError,
    ModelConfigurationError,
    ensure_embedding_dimension_compatibility,
    validate_embedding_vector,
)
from app.core.config import Settings
from app.database import Base
from app.models import (
    Document,
    DocumentChunk,
    DocumentRevision,
    EvidenceRecord,
    Project,
    StructuralMember,
)
from app.retrieval.hybrid_search import retrieve_chunks, retrieve_evidence
from app.services.dynamic_schema import (
    SchemaValidationError,
    effective_nullable_schema,
    validate_output_against_schema,
    validate_schema,
)
from app.services.indexing import index_revision
from app.services.structural_query import execute_structural_query, validate_field_evidence


@compiles(Vector, "sqlite")
def _compile_vector_sqlite(type_, compiler, **kw):
    return "TEXT"


@pytest.fixture(autouse=True)
def _disable_live_ai_models():
    """Keep unit tests deterministic and offline unless a test explicitly mocks a model."""
    with (
        patch(
            "app.services.structural_query.configured_chat_model",
            side_effect=ModelConfigurationError("Live chat model disabled in unit tests"),
        ),
        patch(
            "app.retrieval.hybrid_search.configured_embedding_model",
            side_effect=ModelConfigurationError("Live embedding model disabled in unit tests"),
        ),
        patch(
            "app.services.indexing.configured_embedding_model",
            side_effect=ModelConfigurationError("Live embedding model disabled in unit tests"),
        ),
    ):
        yield


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_sqlite_fks(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    # Create tables compatible with SQLite (DocumentChunk.embedding compiles to TEXT above).
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_doc_and_revision(
    db,
    project: Project,
    *,
    filename: str = "drawing.pdf",
    revision_number: int = 1,
    is_current: bool = True,
    document: Document | None = None,
) -> tuple[Document, DocumentRevision]:
    if document is None:
        document = Document(
            id=uuid4(),
            project_id=project.id,
            original_filename=filename,
            storage_key=f"storage/{uuid4()}.pdf",
            extension=".pdf",
            content_hash=uuid4().hex + uuid4().hex,
            size_bytes=1234,
            status="completed",
            current_revision=revision_number,
        )
        db.add(document)
        db.flush()
    revision = DocumentRevision(
        id=uuid4(),
        document_id=document.id,
        revision_number=revision_number,
        storage_key=f"storage/{uuid4()}.pdf",
        content_hash=uuid4().hex + uuid4().hex,
        is_current=is_current,
    )
    db.add(revision)
    db.flush()
    return document, revision


def _add_evidence(
    db,
    project: Project,
    document: Document,
    revision: DocumentRevision,
    text: str,
    location: dict | None = None,
    source_type: str = "pdf",
) -> EvidenceRecord:
    record = EvidenceRecord(
        id=uuid4(),
        project_id=project.id,
        document_id=document.id,
        revision_id=revision.id,
        source_type=source_type,
        location=location or {"page_number": 1},
        original_text=text,
        extraction_method="pymupdf",
        status="extracted",
    )
    db.add(record)
    db.flush()
    return record


def _add_chunk(
    db,
    project: Project,
    document: Document,
    revision: DocumentRevision,
    evidence: EvidenceRecord,
    *,
    chunk_index: int = 0,
    embedding_model: str | None = None,
    embedding_dimensions: int | None = None,
) -> DocumentChunk:
    chunk = DocumentChunk(
        id=uuid4(),
        project_id=project.id,
        document_id=document.id,
        revision_id=revision.id,
        page_number=1,
        chunk_index=chunk_index,
        content=evidence.original_text,
        chunk_metadata={"evidence_id": str(evidence.id)},
        embedding=None,
        embedding_model=embedding_model,
        embedding_dimensions=embedding_dimensions,
    )
    db.add(chunk)
    db.flush()
    return chunk


def _mock_ai_model(payload: dict):
    return SimpleNamespace(invoke=lambda _prompt: SimpleNamespace(content=json.dumps(payload)))


# 1. Evidence ID exists but does not support the requested field.
def test_evidence_id_exists_but_does_not_support_requested_field(db_session):
    project = Project(id=uuid4(), name="Proj A")
    db_session.add(project)
    db_session.flush()
    doc, rev = _seed_doc_and_revision(db_session, project)
    ev = _add_evidence(db_session, project, doc, rev, "F-1 general footing note: concrete cover is 40 mm")
    _add_chunk(db_session, project, doc, rev, ev)

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"member": {"type": "string"}, "width": {"type": "number"}},
            "required": ["member", "width"],
        },
    }
    mocked = {
        "data": [{"member": "F-1", "width": 1500}],
        "evidence": [{"member": "F-1", "field": "width", "evidence_ids": [str(ev.id)]}],
    }
    with patch("app.services.structural_query.configured_chat_model", return_value=_mock_ai_model(mocked)):
        result = execute_structural_query(db_session, project.id, "width of F1", schema)

    assert result["data"] == [{"member": "F-1", "width": None}]
    assert result["status"] == "partially_supported"
    assert any(m["member"] == "F-1" and m["field"] == "width" for m in result["missing_fields"])


# 2. Evidence supports width but is cited for length.
def test_evidence_for_width_cannot_authorize_length(db_session):
    project = Project(id=uuid4(), name="Proj B")
    db_session.add(project)
    db_session.flush()
    doc, rev = _seed_doc_and_revision(db_session, project)
    ev = _add_evidence(db_session, project, doc, rev, "F-1 width: 1500 mm")
    _add_chunk(db_session, project, doc, rev, ev)

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "member": {"type": "string"},
                "width": {"type": "number"},
                "length": {"type": "number"},
            },
            "required": ["member", "width", "length"],
        },
    }
    mocked = {
        "data": [{"member": "F-1", "width": 1500, "length": 1500}],
        "evidence": [
            {"member": "F-1", "field": "width", "evidence_ids": [str(ev.id)]},
            {"member": "F-1", "field": "length", "evidence_ids": [str(ev.id)]},
        ],
    }
    with patch("app.services.structural_query.configured_chat_model", return_value=_mock_ai_model(mocked)):
        result = execute_structural_query(db_session, project.id, "F1 width and length", schema)

    assert result["data"] == [{"member": "F-1", "width": 1500, "length": None}]
    missing_length = [m for m in result["missing_fields"] if m["field"] == "length"]
    assert len(missing_length) == 1
    assert missing_length[0]["reason"] == "field_not_supported"

    # Also verify direct unit-level validation rejects length citing width evidence.
    check = validate_field_evidence(
        db_session,
        project_id=project.id,
        member_id="F-1",
        field_name="length",
        candidate_value=1500,
        cited_evidence_ids=[str(ev.id)],
        field_schema={"type": ["number", "null"]},
    )
    assert not check.accepted
    assert check.rejected[0]["reason"] == "field_not_supported"


# 3. Evidence belongs to another project.
def test_evidence_from_another_project_is_rejected(db_session):
    proj_a = Project(id=uuid4(), name="Proj A")
    proj_b = Project(id=uuid4(), name="Proj B")
    db_session.add_all([proj_a, proj_b])
    db_session.flush()

    doc_b, rev_b = _seed_doc_and_revision(db_session, proj_b)
    ev_b = _add_evidence(db_session, proj_b, doc_b, rev_b, "F-1 width: 1800 mm")
    _add_chunk(db_session, proj_b, doc_b, rev_b, ev_b)

    check = validate_field_evidence(
        db_session,
        project_id=proj_a.id,
        member_id="F-1",
        field_name="width",
        candidate_value=1800,
        cited_evidence_ids=[str(ev_b.id)],
        field_schema={"type": ["number", "null"]},
    )
    assert not check.accepted
    assert check.rejected[0]["reason"] == "wrong_project"

    # End-to-end query on proj_a must NOT leak proj_b evidence even if AI cites it.
    schema = {
        "type": "array",
        "items": {"type": "object", "properties": {"member": {"type": "string"}, "width": {"type": "number"}}},
    }
    mocked = {
        "data": [{"member": "F-1", "width": 1800}],
        "evidence": [{"member": "F-1", "field": "width", "evidence_ids": [str(ev_b.id)]}],
    }
    with patch("app.services.structural_query.configured_chat_model", return_value=_mock_ai_model(mocked)):
        result = execute_structural_query(db_session, proj_a.id, "F1 width", schema)

    assert result["data"] == [{"member": "F-1", "width": None}]
    assert result["evidence"] == []
    assert result["status"] == "unsupported"


# 4. Evidence belongs to an invalid / superseded revision.
def test_evidence_from_superseded_revision_is_excluded(db_session):
    project = Project(id=uuid4(), name="Proj Rev")
    db_session.add(project)
    db_session.flush()

    doc, rev_old = _seed_doc_and_revision(db_session, project, revision_number=1, is_current=False)
    ev_old = _add_evidence(db_session, project, doc, rev_old, "F-1 width: 1200 mm")
    _add_chunk(db_session, project, doc, rev_old, ev_old, chunk_index=0)

    _, rev_new = _seed_doc_and_revision(db_session, project, document=doc, revision_number=2, is_current=True)
    ev_new = _add_evidence(db_session, project, doc, rev_new, "F-1 width: 1500 mm")
    _add_chunk(db_session, project, doc, rev_new, ev_new, chunk_index=0)

    check_old = validate_field_evidence(
        db_session,
        project_id=project.id,
        member_id="F-1",
        field_name="width",
        candidate_value=1200,
        cited_evidence_ids=[str(ev_old.id)],
        field_schema={"type": ["number", "null"]},
    )
    assert not check_old.accepted
    assert check_old.rejected[0]["reason"] == "superseded_revision"

    retrieved = retrieve_evidence(db_session, project.id, "F-1 width")
    assert [r.id for r in retrieved] == [ev_new.id]

    schema = {
        "type": "array",
        "items": {"type": "object", "properties": {"member": {"type": "string"}, "width": {"type": "number"}}},
    }
    result = execute_structural_query(db_session, project.id, "F1 width", schema)
    assert result["data"] == [{"member": "F-1", "width": 1500}]
    assert result["conflicts"] == []
    assert all(item["revision_id"] == str(rev_new.id) for item in result["evidence"])


# 5. Conflicting values across two sources (plus unit conflict).
def test_conflicting_values_across_two_sources_return_null_and_conflict(db_session):
    project = Project(id=uuid4(), name="Proj Conflict")
    db_session.add(project)
    db_session.flush()

    doc_1, rev_1 = _seed_doc_and_revision(db_session, project, filename="sheet1.pdf")
    ev_1 = _add_evidence(db_session, project, doc_1, rev_1, "F-1 width: 1500 mm")
    _add_chunk(db_session, project, doc_1, rev_1, ev_1)

    doc_2, rev_2 = _seed_doc_and_revision(db_session, project, filename="sheet2.pdf")
    ev_2 = _add_evidence(db_session, project, doc_2, rev_2, "F-1 width: 1800 mm")
    _add_chunk(db_session, project, doc_2, rev_2, ev_2)

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "member": {"type": "string"},
                "width": {"type": "number"},
                "depth": {"type": "number"},
            },
        },
    }
    result = execute_structural_query(db_session, project.id, "F1 width and depth", schema)

    assert result["status"] == "conflicting"
    assert result["data"] == [{"member": "F-1", "width": None, "depth": None}]
    assert len(result["conflicts"]) == 1
    conflict = result["conflicts"][0]
    assert conflict["member"] == "F-1"
    assert conflict["field"] == "width"
    assert set(conflict["evidence_ids"]) == {str(ev_1.id), str(ev_2.id)}
    # Conflicts must be distinguished from missing fields.
    assert [m["field"] for m in result["missing_fields"]] == ["depth"]
    assert {e["evidence_id"] for e in result["evidence"]} >= {str(ev_1.id), str(ev_2.id)}


def test_unit_mismatch_and_unit_drop_validation(db_session):
    project = Project(id=uuid4(), name="Proj Unit")
    db_session.add(project)
    db_session.flush()
    doc, rev = _seed_doc_and_revision(db_session, project)
    ev = _add_evidence(db_session, project, doc, rev, "F-1 width: 1500 mm")

    dropped = validate_field_evidence(
        db_session,
        project_id=project.id,
        member_id="F-1",
        field_name="width",
        candidate_value="1500",
        cited_evidence_ids=[str(ev.id)],
        field_schema={"type": ["string", "null"]},
    )
    assert not dropped.accepted
    assert dropped.rejected[0]["reason"] == "unit_dropped"

    wrong_unit = validate_field_evidence(
        db_session,
        project_id=project.id,
        member_id="F-1",
        field_name="width",
        candidate_value="1500 m",
        cited_evidence_ids=[str(ev.id)],
        field_schema={"type": ["string", "null"]},
    )
    assert not wrong_unit.accepted
    assert wrong_unit.rejected[0]["reason"] == "unit_mismatch"

    exact = validate_field_evidence(
        db_session,
        project_id=project.id,
        member_id="F-1",
        field_name="width",
        candidate_value="1500 mm",
        cited_evidence_ids=[str(ev.id)],
        field_schema={"type": ["string", "null"]},
    )
    assert exact.accepted
    assert exact.units_by_evidence[str(ev.id)] == "mm"


# 6. Missing evidence returns null.
def test_missing_evidence_returns_null(db_session):
    project = Project(id=uuid4(), name="Proj Empty")
    db_session.add(project)
    db_session.flush()

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "member": {"type": "string"},
                "width": {"type": "number"},
                "thickness": {"type": "number"},
            },
            "required": ["member", "width", "thickness"],
        },
    }
    result = execute_structural_query(db_session, project.id, "F9 details", schema)
    assert result["data"] == [{"member": "F-9", "width": None, "thickness": None}]
    assert result["status"] == "unsupported"
    assert len(result["missing_fields"]) == 2
    assert result["conflicts"] == []


# 7. Invalid schema keywords.
def test_invalid_schema_keywords_and_malformed_fields():
    bad_schemas = [
        {"type": "object", "properties": {}, "patternProperties": {}},
        {"type": "object", "properties": {}, "additionalProperties": "false"},
        {"type": "object", "properties": {"a": {"type": "number"}}, "required": ["a", "a"]},
        {"type": "object", "properties": {"": {"type": "number"}}},
        {"type": "string", "properties": {}},
        {"type": "string", "items": {"type": "number"}},
        {"type": "object", "properties": "not-a-dict"},
        {"type": "object", "properties": {"a": {"type": "number"}}, "aliases": ["ok", ""]},
    ]
    for schema in bad_schemas:
        with pytest.raises(SchemaValidationError):
            validate_schema(schema)


# 8. Invalid enum definitions & nullable enum preservation.
def test_invalid_enum_definitions_and_effective_nullable_enum():
    bad_enums = [
        {"type": "string", "enum": []},
        {"type": "string", "enum": "beam"},
        {"type": "string", "enum": ["beam", 123]},
        {"type": "integer", "enum": [1, True]},
        {"type": "string", "enum": ["beam", "beam"]},
    ]
    for schema in bad_enums:
        with pytest.raises(SchemaValidationError):
            validate_schema(schema)

    valid = {
        "type": "object",
        "properties": {"grade": {"type": "string", "enum": ["M25", "M30"]}},
        "required": ["grade"],
        "additionalProperties": False,
    }
    nullable = effective_nullable_schema(valid)
    assert valid["properties"]["grade"]["enum"] == ["M25", "M30"]
    assert valid["required"] == ["grade"]
    assert nullable["properties"]["grade"]["enum"] == ["M25", "M30", None]
    assert validate_output_against_schema({"grade": None}, valid) == {"grade": None}
    with pytest.raises(SchemaValidationError):
        validate_output_against_schema({"grade": "M40"}, valid)


# 9. Root object output.
def test_root_object_output_structure(db_session):
    project = Project(id=uuid4(), name="Proj Obj")
    db_session.add(project)
    db_session.flush()
    doc, rev = _seed_doc_and_revision(db_session, project)
    ev = _add_evidence(db_session, project, doc, rev, "F-1 width: 1500 mm, length: 2000 mm")
    _add_chunk(db_session, project, doc, rev, ev)

    schema = {
        "type": "object",
        "properties": {
            "member": {"type": "string"},
            "width": {"type": "number"},
            "length": {"type": "number"},
            "thickness": {"type": "number"},
        },
        "required": ["member", "width", "length", "thickness"],
        "additionalProperties": False,
    }
    result = execute_structural_query(db_session, project.id, "Details of F1", schema)

    assert isinstance(result["data"], dict)
    assert result["data"] == {"member": "F-1", "width": 1500, "length": 2000, "thickness": None}
    assert schema["required"] == ["member", "width", "length", "thickness"]


def test_root_object_rejects_multiple_members(db_session):
    project = Project(id=uuid4(), name="Proj Obj Multi")
    db_session.add(project)
    db_session.flush()
    schema = {
        "type": "object",
        "properties": {"member": {"type": "string"}, "width": {"type": "number"}},
    }
    with pytest.raises(SchemaValidationError):
        execute_structural_query(db_session, project.id, "Details of F1 and F2", schema)


# 10. Root array output.
def test_root_array_output_structure(db_session):
    project = Project(id=uuid4(), name="Proj Arr")
    db_session.add(project)
    db_session.flush()
    doc, rev = _seed_doc_and_revision(db_session, project)
    ev = _add_evidence(
        db_session,
        project,
        doc,
        rev,
        "F-1 width: 1500 mm\nF-2 width: 1800 mm",
    )
    _add_chunk(db_session, project, doc, rev, ev)

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"member": {"type": "string"}, "width": {"type": "number"}},
            "required": ["member", "width"],
            "additionalProperties": False,
        },
    }
    result = execute_structural_query(db_session, project.id, "F1 and F2 width", schema)

    assert isinstance(result["data"], list)
    assert result["data"] == [
        {"member": "F-1", "width": 1500},
        {"member": "F-2", "width": 1800},
    ]
    assert result["status"] == "completed"


# 11. Retrieval failure does not roll back unrelated database changes.
def test_semantic_retrieval_failure_preserves_outer_transaction(db_session):
    project = Project(id=uuid4(), name="Proj Tx")
    db_session.add(project)
    db_session.flush()
    doc, rev = _seed_doc_and_revision(db_session, project)
    ev = _add_evidence(db_session, project, doc, rev, "F-1 width: 1500 mm")
    _add_chunk(db_session, project, doc, rev, ev, embedding_model="embed-test", embedding_dimensions=768)
    db_session.commit()

    # Create an unrelated pending record in the current transaction (NOT committed yet).
    pending_member = StructuralMember(
        id=uuid4(),
        project_id=project.id,
        member_id="C-99",
        member_type="column",
        attributes={},
        status="requires_review",
    )
    db_session.add(pending_member)
    db_session.flush()

    fake_embedding_model = SimpleNamespace(
        model="embed-test",
        embed_query=lambda _q: [0.1] * 768,
    )
    diagnostics: dict = {}
    with patch("app.retrieval.hybrid_search.configured_embedding_model", return_value=fake_embedding_model):
        # SQLite has no pgvector cosine_distance operator, so the semantic query inside the savepoint fails.
        chunks = retrieve_chunks(db_session, project.id, "F-1 width", diagnostics=diagnostics)

    assert len(chunks) == 1
    assert diagnostics["semantic_attempted"] is True
    assert diagnostics["semantic_error"] is not None

    # The unrelated pending change MUST still exist and be committable.
    assert db_session.get(StructuralMember, pending_member.id) is not None
    db_session.commit()
    assert db_session.get(StructuralMember, pending_member.id) is not None


# 12. Embedding dimension mismatch.
def test_embedding_dimension_validation_and_indexing_guard(db_session):
    with pytest.raises(EmbeddingDimensionError):
        validate_embedding_vector([0.1, 0.2, 0.3], expected_dimensions=768)
    with pytest.raises(EmbeddingDimensionError):
        validate_embedding_vector([True] * 768, expected_dimensions=768)
    with pytest.raises(EmbeddingDimensionError):
        validate_embedding_vector([float("nan")] * 768, expected_dimensions=768)

    with pytest.raises(EmbeddingDimensionError):
        ensure_embedding_dimension_compatibility(db_session, Settings(embedding_dimensions=1536))

    project = Project(id=uuid4(), name="Proj Dim")
    db_session.add(project)
    db_session.flush()
    doc, rev = _seed_doc_and_revision(db_session, project)
    _add_evidence(db_session, project, doc, rev, "F-1 width: 1500 mm")

    bad_model = SimpleNamespace(model="embed-wrong", embed_documents=lambda texts: [[0.1] * 512 for _ in texts])
    with patch("app.services.indexing.configured_embedding_model", return_value=bad_model):
        with pytest.raises(EmbeddingDimensionError):
            index_revision(db_session, rev, project.id)

    # Confirm retrieve_chunks handles dimension mismatch gracefully without rolling back.
    diagnostics: dict = {}
    bad_query_model = SimpleNamespace(model="embed-wrong", embed_query=lambda _q: [0.1] * 512)
    with patch("app.retrieval.hybrid_search.configured_embedding_model", return_value=bad_query_model):
        retrieve_chunks(db_session, project.id, "F-1", diagnostics=diagnostics)
    assert diagnostics["semantic_error"].startswith("embedding_dimension_mismatch:")


def test_unit_conflict_across_two_sources_returns_null_and_conflict(db_session):
    project = Project(id=uuid4(), name="Proj Unit Conflict")
    db_session.add(project)
    db_session.flush()

    doc_1, rev_1 = _seed_doc_and_revision(db_session, project, filename="a.pdf")
    ev_1 = _add_evidence(db_session, project, doc_1, rev_1, "F-1 width: 1500 mm")
    _add_chunk(db_session, project, doc_1, rev_1, ev_1)

    doc_2, rev_2 = _seed_doc_and_revision(db_session, project, filename="b.pdf")
    ev_2 = _add_evidence(db_session, project, doc_2, rev_2, "F-1 width: 1500 m")
    _add_chunk(db_session, project, doc_2, rev_2, ev_2)

    schema = {
        "type": "array",
        "items": {"type": "object", "properties": {"member": {"type": "string"}, "width": {"type": "number"}}},
    }
    result = execute_structural_query(db_session, project.id, "F1 width", schema)

    assert result["status"] == "conflicting"
    assert result["data"] == [{"member": "F-1", "width": None}]
    assert len(result["conflicts"]) == 1
    assert {item["unit"] for item in result["conflicts"][0]["values"]} == {"mm", "m"}
    assert set(result["conflicts"][0]["evidence_ids"]) == {str(ev_1.id), str(ev_2.id)}


def test_mismatched_document_revision_is_rejected(db_session):
    project = Project(id=uuid4(), name="Proj Bad Rev")
    db_session.add(project)
    db_session.flush()
    doc_1, _ = _seed_doc_and_revision(db_session, project, filename="d1.pdf")
    _, rev_2 = _seed_doc_and_revision(db_session, project, filename="d2.pdf")

    # Corrupted evidence record pointing at doc_1 with a revision belonging to doc_2.
    bad_ev = EvidenceRecord(
        id=uuid4(),
        project_id=project.id,
        document_id=doc_1.id,
        revision_id=rev_2.id,
        source_type="pdf",
        location={"page_number": 1},
        original_text="F-1 width: 1600 mm",
        extraction_method="pymupdf",
        status="extracted",
    )
    db_session.add(bad_ev)
    db_session.flush()

    check = validate_field_evidence(
        db_session,
        project_id=project.id,
        member_id="F-1",
        field_name="width",
        candidate_value=1600,
        cited_evidence_ids=[str(bad_ev.id)],
        field_schema={"type": ["number", "null"]},
    )
    assert not check.accepted
    assert check.rejected[0]["reason"] == "invalid_revision"
