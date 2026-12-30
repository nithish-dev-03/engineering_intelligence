import json
from typing import Any

SUPPORTED_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}
SUPPORTED_KEYS = {"type", "properties", "items", "required", "description", "title", "enum", "additionalProperties", "aliases"}

class SchemaValidationError(ValueError):
    pass

def validate_schema(schema: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(schema, dict):
        raise SchemaValidationError("Schema must be a JSON object")
    if len(json.dumps(schema)) > 100_000:
        raise SchemaValidationError("Schema is too large")
    _validate_node(schema, depth=0, property_count=[0])
    return schema

def _validate_node(node: Any, depth: int, property_count: list[int]) -> None:
    if depth > 8:
        raise SchemaValidationError("Schema nesting cannot exceed 8 levels")
    if not isinstance(node, dict):
        raise SchemaValidationError("Every schema node must be an object")
    unknown = set(node) - SUPPORTED_KEYS
    if unknown:
        raise SchemaValidationError(f"Unsupported schema keywords: {', '.join(sorted(unknown))}")
    if "aliases" in node and (not isinstance(node["aliases"], list) or any(not isinstance(value, str) for value in node["aliases"])):
        raise SchemaValidationError("aliases must be a list of strings")
    node_type = node.get("type")
    if node_type not in SUPPORTED_TYPES:
        raise SchemaValidationError("Every schema node requires a supported type")
    if node_type == "object":
        properties = node.get("properties", {})
        if not isinstance(properties, dict):
            raise SchemaValidationError("Object properties must be an object")
        property_count[0] += len(properties)
        if property_count[0] > 100:
            raise SchemaValidationError("Schema cannot contain more than 100 properties")
        required = node.get("required", [])
        if not isinstance(required, list) or any(not isinstance(value, str) for value in required):
            raise SchemaValidationError("required must be a list of field names")
        if any(value not in properties for value in required):
            raise SchemaValidationError("required contains an unknown property")
        for child in properties.values():
            _validate_node(child, depth + 1, property_count)
    elif node_type == "array":
        if "items" not in node:
            raise SchemaValidationError("Array schemas require items")
        _validate_node(node["items"], depth + 1, property_count)

def effective_nullable_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a response schema without mutating the user's saved schema."""
    def transform(node: dict[str, Any]) -> dict[str, Any]:
        result = dict(node)
        node_type = node.get("type")
        if node_type in {"string", "number", "integer", "boolean"}:
            result["type"] = [node_type, "null"]
        if node_type == "object":
            result["properties"] = {key: transform(value) for key, value in node.get("properties", {}).items()}
            result["required"] = []
        if node_type == "array" and isinstance(node.get("items"), dict):
            result["items"] = transform(node["items"])
        return result
    return transform(schema)

def output_item_schema(schema: dict[str, Any]) -> dict[str, Any]:
    if schema.get("type") == "array":
        items = schema.get("items")
        if isinstance(items, dict) and items.get("type") == "object":
            return items
    if schema.get("type") == "object":
        return schema
    raise SchemaValidationError("The output schema must be an object or an array of objects")
