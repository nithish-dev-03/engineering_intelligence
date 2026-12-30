import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from pgvector.sqlalchemy import Vector
from sqlalchemy import create_engine, event
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.ai.model_factory import ModelConfigurationError
from app.database import Base
from app.formulas import (
    FormulaDependencyError,
    FormulaSecurityError,
    FormulaSyntaxError,
    FormulaUnitError,
    evaluate_member_formulas,
    parse_formula_expression,
    resolve_formula_dependencies,
    validate_object_formulas,
)
from app.models import (
    Document,
    DocumentChunk,
    DocumentRevision,
    EvidenceRecord,
    Project,
    ProjectOutputSchema,
    StructuralQuery,
)
from app.services.dynamic_schema import SchemaValidationError, validate_schema
from app.services.structural_query import execute_structural_query


@compiles(Vector, "sqlite")
def _compile_vector_sqlite(type_, compiler, **kw):
    return "TEXT"


@pytest.fixture(autouse=True)
def _disable_live_ai_models():
    with (
        patch(
            "app.services.structural_query.configured_chat_model",
            side_effect=ModelConfigurationError("Live chat model disabled in unit tests"),
        ),
        patch(
            "app.retrieval.hybrid_search.configured_embedding_model",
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

    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = Session()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _seed_evidence(db, project: Project, text: str, filename: str = "sheet.pdf"):
    doc = Document(
        id=uuid4(),
        project_id=project.id,
        original_filename=filename,
        storage_key=f"storage/{uuid4()}.pdf",
        extension=".pdf",
        content_hash=uuid4().hex + uuid4().hex,
        size_bytes=512,
        status="completed",
        current_revision=1,
    )
    db.add(doc)
    db.flush()
    rev = DocumentRevision(
        id=uuid4(),
        document_id=doc.id,
        revision_number=1,
        storage_key=f"storage/{uuid4()}.pdf",
        content_hash=uuid4().hex + uuid4().hex,
        is_current=True,
    )
    db.add(rev)
    db.flush()
    ev = EvidenceRecord(
        id=uuid4(),
        project_id=project.id,
        document_id=doc.id,
        revision_id=rev.id,
        source_type="pdf",
        location={"page_number": 1},
        original_text=text,
        extraction_method="pymupdf",
        status="extracted",
    )
    db.add(ev)
    db.flush()
    chunk = DocumentChunk(
        id=uuid4(),
        project_id=project.id,
        document_id=doc.id,
        revision_id=rev.id,
        page_number=1,
        chunk_index=0,
        content=text,
        chunk_metadata={"evidence_id": str(ev.id)},
    )
    db.add(chunk)
    db.flush()
    return ev


# ── Formula parser tests ──────────────────────────────────────────────────────

def test_parser_accepts_valid_math_expressions():
    for expr, expected_deps in [
        ("a + b", ["a", "b"]),
        ("a - b", ["a", "b"]),
        ("a * b", ["a", "b"]),
        ("a / b", ["a", "b"]),
        ("(length - width) / 2", ["length", "width"]),
        ("-a + +b * 2.5", ["a", "b"]),
        ("100 + 25.5", []),
    ]:
        _, deps = parse_formula_expression(expr)
        assert deps == expected_deps


@pytest.mark.parametrize(
    "expr",
    [
        "abs(width)",
        "__import__('os').system('ls')",
        "width.real",
        "width[0]",
        "[x for x in items]",
        "lambda x: x + 1",
        "width := 5",
        "width ** 2",
        "width // 2",
        "width % 2",
        "width if width > 0 else 0",
        "'hello' + width",
        "True + 1",
        "_secret + 1",
    ],
)
def test_parser_rejects_unsafe_or_unsupported_expressions(expr):
    with pytest.raises((FormulaSecurityError, FormulaSyntaxError)):
        parse_formula_expression(expr)


def test_parser_rejects_invalid_syntax():
    for expr in ["", "   ", "(length - width", "length + * width", "1 +"]:
        with pytest.raises(FormulaSyntaxError):
            parse_formula_expression(expr)


# ── Dependency resolution tests ───────────────────────────────────────────────

def test_dependency_resolver_orders_nested_and_out_of_order_formulas():
    deps = {
        "result": ["area", "depth"],
        "area": ["length", "width"],
    }
    order = resolve_formula_dependencies(deps, {"length", "width", "depth", "area", "result"})
    assert order == ["area", "result"]


def test_dependency_resolver_detects_cycles_and_missing_refs():
    with pytest.raises(FormulaDependencyError, match="Circular"):
        resolve_formula_dependencies({"a": ["b"], "b": ["a"]}, {"a", "b"})

    with pytest.raises(FormulaDependencyError, match="Circular"):
        resolve_formula_dependencies({"a": ["a"]}, {"a"})

    with pytest.raises(FormulaDependencyError, match="unknown property"):
        resolve_formula_dependencies({"offset": ["length", "missing_prop"]}, {"length", "offset"})


def test_formula_validator_rejects_non_numeric_and_missing_dependencies():
    with pytest.raises(SchemaValidationError, match="non-numeric"):
        validate_schema(
            {
                "type": "object",
                "properties": {
                    "member": {"type": "string"},
                    "bad": {"type": "number", "formula": "member + 1"},
                },
            }
        )
    with pytest.raises(SchemaValidationError, match="numeric type"):
        validate_schema(
            {
                "type": "object",
                "properties": {
                    "width": {"type": "number"},
                    "label": {"type": "string", "formula": "width + 1"},
                },
            }
        )


# ── Unit validation tests ─────────────────────────────────────────────────────

def test_unit_dimensional_analysis_rules():
    # mm + mm -> mm, mm - mm -> mm, mm * mm -> mm², mm / mm -> dimensionless
    props = {
        "a": {"type": "number", "unit": "mm"},
        "b": {"type": "number", "unit": "mm"},
        "sum_ab": {"type": "number", "formula": "a + b", "unit": "mm"},
        "diff_ab": {"type": "number", "formula": "a - b", "unit": "mm"},
        "area_ab": {"type": "number", "formula": "a * b", "unit": "mm²"},
        "ratio_ab": {"type": "number", "formula": "a / b"},
    }
    compiled, order = validate_object_formulas(props)
    assert set(order) == {"sum_ab", "diff_ab", "area_ab", "ratio_ab"}
    assert compiled["sum_ab"].declared_unit == "mm"
    assert compiled["area_ab"].declared_unit == "mm²"
    assert compiled["ratio_ab"].inferred_unit is None

    # m + mm allowed (converted via SI)
    mixed_props = {
        "a": {"type": "number", "unit": "m"},
        "b": {"type": "number", "unit": "mm"},
        "total": {"type": "number", "formula": "a + b", "unit": "mm"},
    }
    vals, res = evaluate_member_formulas(
        member_id="F-1",
        compiled_formulas=validate_object_formulas(mixed_props)[0],
        execution_order=["total"],
        extracted_values={"a": 2, "b": 500},
        extracted_units={"a": "m", "b": "mm"},
        conflicted_fields=set(),
        missing_fields=set(),
        field_schemas=mixed_props,
    )
    assert vals["total"] == 2500
    assert res["total"].unit == "mm"


def test_unit_validator_rejects_incompatible_units_and_wrong_output_unit():
    # mm + mm² -> invalid
    with pytest.raises(FormulaUnitError, match="incompatible"):
        validate_object_formulas(
            {
                "len": {"type": "number", "unit": "mm"},
                "area": {"type": "number", "unit": "mm²"},
                "bad": {"type": "number", "formula": "len + area"},
            }
        )

    # length * width declared as mm -> invalid (area != length)
    with pytest.raises(SchemaValidationError, match="incompatible"):
        validate_schema(
            {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "width": {"type": "number", "unit": "mm"},
                        "length": {"type": "number", "unit": "mm"},
                        "area": {"type": "number", "formula": "length * width", "unit": "mm"},
                    },
                },
            }
        )


# ── Formula execution tests ───────────────────────────────────────────────────

def test_execution_division_by_zero_and_invalid_integer_result():
    props = {
        "a": {"type": "number", "unit": "mm"},
        "b": {"type": "number", "unit": "mm"},
        "ratio": {"type": "number", "formula": "a / b"},
        "int_half": {"type": "integer", "formula": "a / 2", "unit": "mm"},
    }
    compiled, order = validate_object_formulas(props)
    vals, results = evaluate_member_formulas(
        member_id="F-1",
        compiled_formulas=compiled,
        execution_order=order,
        extracted_values={"a": 5, "b": 0},
        extracted_units={"a": "mm", "b": "mm"},
        conflicted_fields=set(),
        missing_fields=set(),
        field_schemas=props,
    )
    assert vals["ratio"] is None
    assert results["ratio"].status == "error"
    assert results["ratio"].error == "division_by_zero"

    assert vals["int_half"] is None
    assert results["int_half"].status == "error"
    assert "not an integer" in (results["int_half"].error or "")


def test_execution_nested_formula_with_formula_declared_first():
    props = {
        "volume": {"type": "number", "formula": "area * depth", "unit": "m³"},
        "area": {"type": "number", "formula": "length * width", "unit": "mm²"},
        "length": {"type": "number", "unit": "mm"},
        "width": {"type": "number", "unit": "mm"},
        "depth": {"type": "number", "unit": "mm"},
    }
    compiled, order = validate_object_formulas(props)
    assert order == ["area", "volume"]
    vals, results = evaluate_member_formulas(
        member_id="F-1",
        compiled_formulas=compiled,
        execution_order=order,
        extracted_values={"length": 6000, "width": 300, "depth": 400},
        extracted_units={"length": "mm", "width": "mm", "depth": "mm"},
        conflicted_fields=set(),
        missing_fields=set(),
        field_schemas=props,
    )
    assert vals["area"] == 1800000
    assert vals["volume"] == 0.72
    assert results["area"].unit == "mm²"
    assert results["volume"].unit == "m³"


# ── End-to-end structural query integration tests ────────────────────────────

def test_structural_query_calculates_formulas_per_member_with_provenance(db_session):
    project = Project(id=uuid4(), name="Formula Project")
    db_session.add(project)
    db_session.flush()

    ev1 = _seed_evidence(db_session, project, "F-1 width: 300 mm, length: 6000 mm", filename="f1.pdf")
    ev2 = _seed_evidence(db_session, project, "F-2 width: 400 mm, length: 8000 mm", filename="f2.pdf")

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "member": {"type": "string"},
                "offset": {"type": "number", "formula": "(length - width) / 2", "unit": "mm"},
                "width": {"type": "number", "unit": "mm"},
                "length": {"type": "number", "unit": "mm"},
            },
            "required": ["member", "width", "length", "offset"],
        },
    }
    result = execute_structural_query(db_session, project.id, "Details of F1 and F2", schema)

    assert result["status"] == "completed"
    assert result["data"] == [
        {"member": "F-1", "offset": 2850, "width": 300, "length": 6000},
        {"member": "F-2", "offset": 3800, "width": 400, "length": 8000},
    ]
    assert result["missing_fields"] == []
    assert result["conflicts"] == []

    # Derived provenance must be distinct from extracted evidence provenance.
    f1_prov = next(p for p in result["provenance"] if p["member"] == "F-1")["fields"]
    assert f1_prov["width"]["origin"] == "extracted"
    assert f1_prov["width"]["evidence_ids"] == [str(ev1.id)]
    assert f1_prov["offset"]["origin"] == "derived"
    assert f1_prov["offset"]["formula"] == "(length - width) / 2"
    assert f1_prov["offset"]["dependencies"] == ["length", "width"]
    assert f1_prov["offset"]["dependency_values"] == {"length": 6000, "width": 300}
    assert f1_prov["offset"]["status"] == "calculated"
    assert "evidence_ids" not in f1_prov["offset"]

    f2_prov = next(p for p in result["provenance"] if p["member"] == "F-2")["fields"]
    assert f2_prov["width"]["evidence_ids"] == [str(ev2.id)]
    assert f2_prov["offset"]["value"] == 3800

    # Ensure derived values are NOT attached directly to evidence records.
    assert all(item.get("field") != "offset" for item in result["evidence"])


def test_formula_never_sent_to_ai_model(db_session):
    project = Project(id=uuid4(), name="AI Exclusion")
    db_session.add(project)
    db_session.flush()
    _seed_evidence(db_session, project, "F-1 width: 300 mm, notes: footing")

    captured_prompts: list[str] = []

    def fake_invoke(prompt: str):
        captured_prompts.append(prompt)
        return SimpleNamespace(content=json.dumps({"data": [{"member": "F-1", "width": 300, "length": 6000}], "evidence": []}))

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "member": {"type": "string"},
                "width": {"type": "number", "unit": "mm"},
                "length": {"type": "number", "unit": "mm"},
                "offset": {"type": "number", "formula": "(length - width) / 2", "unit": "mm"},
            },
        },
    }
    with patch("app.services.structural_query.configured_chat_model", return_value=SimpleNamespace(invoke=fake_invoke)):
        result = execute_structural_query(db_session, project.id, "F1 details", schema)

    assert len(captured_prompts) == 1
    assert '"offset"' not in captured_prompts[0]
    # length had no valid supporting evidence -> offset MUST remain null (never calculated from unvalidated AI output!).
    assert result["data"] == [{"member": "F-1", "width": 300, "length": None, "offset": None}]
    offset_prov = result["provenance"][0]["fields"]["offset"]
    assert offset_prov["status"] == "blocked_missing"
    assert offset_prov["missing_dependencies"] == ["length"]


def test_missing_dependency_returns_null_not_zero(db_session):
    project = Project(id=uuid4(), name="Missing Dep")
    db_session.add(project)
    db_session.flush()
    _seed_evidence(db_session, project, "F-1 width: 300 mm")

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "member": {"type": "string"},
                "width": {"type": "number", "unit": "mm"},
                "length": {"type": "number", "unit": "mm"},
                "offset": {"type": "number", "formula": "(length - width) / 2", "unit": "mm"},
            },
        },
    }
    result = execute_structural_query(db_session, project.id, "F1 details", schema)
    assert result["data"] == [{"member": "F-1", "width": 300, "length": None, "offset": None}]
    offset_prov = result["provenance"][0]["fields"]["offset"]
    assert offset_prov["status"] == "blocked_missing"
    assert offset_prov["missing_dependencies"] == ["length"]


def test_conflicting_dependency_blocks_formula_calculation(db_session):
    project = Project(id=uuid4(), name="Conflict Formula")
    db_session.add(project)
    db_session.flush()
    _seed_evidence(db_session, project, "F-1 width: 300 mm, length: 6000 mm", filename="a.pdf")
    _seed_evidence(db_session, project, "F-1 width: 450 mm", filename="b.pdf")

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "member": {"type": "string"},
                "width": {"type": "number", "unit": "mm"},
                "length": {"type": "number", "unit": "mm"},
                "offset": {"type": "number", "formula": "(length - width) / 2", "unit": "mm"},
                "double_offset": {"type": "number", "formula": "offset * 2", "unit": "mm"},
            },
        },
    }
    result = execute_structural_query(db_session, project.id, "F1 details", schema)

    assert result["status"] == "conflicting"
    assert result["data"] == [
        {"member": "F-1", "width": None, "length": 6000, "offset": None, "double_offset": None}
    ]
    assert len(result["conflicts"]) == 1
    assert result["conflicts"][0]["field"] == "width"
    assert set(result["conflicts"][0]["blocked_formulas"]) == {"offset", "double_offset"}

    fields_prov = result["provenance"][0]["fields"]
    assert fields_prov["offset"]["status"] == "blocked_conflict"
    assert fields_prov["double_offset"]["status"] == "blocked_conflict"
    # Blocked-by-conflict formulas must not be misclassified as missing.
    assert result["missing_fields"] == []


def test_saved_schema_versioning_preserves_historical_formula_queries(db_session):
    project = Project(id=uuid4(), name="Versioned Schema")
    db_session.add(project)
    db_session.flush()
    _seed_evidence(db_session, project, "F-1 width: 300 mm, length: 6000 mm")

    schema_v1_def = {
        "type": "object",
        "properties": {
            "member": {"type": "string"},
            "width": {"type": "number", "unit": "mm"},
            "length": {"type": "number", "unit": "mm"},
            "offset": {"type": "number", "formula": "(length - width) / 2", "unit": "mm"},
        },
    }
    schema_v1 = ProjectOutputSchema(
        id=uuid4(),
        project_id=project.id,
        name="Footing Offset",
        schema_definition=schema_v1_def,
        version=1,
        is_active=True,
    )
    db_session.add(schema_v1)
    db_session.flush()

    r1 = execute_structural_query(
        db_session, project.id, "F1 details", schema_v1.schema_definition, schema_v1.id, schema_v1.version
    )
    assert r1["data"]["offset"] == 2850

    schema_v1.is_active = False
    schema_v2_def = {
        "type": "object",
        "properties": {
            "member": {"type": "string"},
            "width": {"type": "number", "unit": "mm"},
            "length": {"type": "number", "unit": "mm"},
            "offset": {"type": "number", "formula": "length - width", "unit": "mm"},
        },
    }
    schema_v2 = ProjectOutputSchema(
        id=uuid4(),
        project_id=project.id,
        name="Footing Offset",
        schema_definition=schema_v2_def,
        version=2,
        is_active=True,
    )
    db_session.add(schema_v2)
    db_session.flush()

    r2 = execute_structural_query(
        db_session, project.id, "F1 details", schema_v2.schema_definition, schema_v2.id, schema_v2.version
    )
    assert r2["data"]["offset"] == 5700

    # Verify historical query 1 still reflects v1 formula and output.
    q1 = db_session.get(StructuralQuery, r1["query_id"])
    q2 = db_session.get(StructuralQuery, r2["query_id"])
    assert q1.schema_version == 1
    assert q1.schema_definition["properties"]["offset"]["formula"] == "(length - width) / 2"
    assert q1.extracted_output["offset"] == 2850
    assert q2.schema_version == 2
    assert q2.schema_definition["properties"]["offset"]["formula"] == "length - width"
    assert q2.extracted_output["offset"] == 5700


def test_schema_without_formulas_remains_compatible(db_session):
    project = Project(id=uuid4(), name="No Formula")
    db_session.add(project)
    db_session.flush()
    _seed_evidence(db_session, project, "F-1 width: 300 mm, length: 6000 mm")

    schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "member": {"type": "string"},
                "width": {"type": "number"},
                "length": {"type": "number"},
            },
        },
    }
    result = execute_structural_query(db_session, project.id, "F1 details", schema)
    assert result["status"] == "completed"
    assert result["data"] == [{"member": "F-1", "width": 300, "length": 6000}]
    assert result["provenance"][0]["fields"]["width"]["origin"] == "extracted"
