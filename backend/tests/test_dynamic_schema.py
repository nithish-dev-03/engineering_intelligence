import pytest

from app.services.dynamic_schema import SchemaValidationError, effective_nullable_schema, validate_schema
from app.services.structural_query import _structured_field, requested_member_ids

def test_valid_schema_is_preserved_and_nullable_copy_is_separate():
    schema = {"type": "array", "items": {"type": "object", "properties": {"member": {"type": "string"}, "width": {"type": "number"}}, "required": ["member", "width"]}}
    assert validate_schema(schema) is schema
    nullable = effective_nullable_schema(schema)
    assert nullable["items"]["properties"]["width"]["type"] == ["number", "null"]
    assert schema["items"]["required"] == ["member", "width"]

def test_invalid_schema_keywords_and_required_fields_are_rejected():
    with pytest.raises(SchemaValidationError):
        validate_schema({"type": "object", "properties": {"width": {"type": "number"}}, "required": ["missing"]})
    with pytest.raises(SchemaValidationError):
        validate_schema({"type": "object", "properties": {}, "patternProperties": {}})

def test_member_ids_are_normalized_and_deduplicated():
    assert requested_member_ids("Compare F1, F-2 and f3") == ["F-1", "F-2", "F-3"]

def test_structured_field_supports_rc_thickness_alias():
    attributes = {"rc_thickness": {"value": 400, "source_evidence_ids": ["evidence-1"]}}
    assert _structured_field(attributes, "thickness")["value"] == 400
    assert _structured_field(attributes, "concrete_depth", ["rc_thickness"])["value"] == 400
