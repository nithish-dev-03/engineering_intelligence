import copy
import json
from typing import Any

from ..formulas import FormulaError, canonical_unit_symbol, validate_object_formulas

SUPPORTED_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}
SUPPORTED_KEYS = {
    "type",
    "properties",
    "items",
    "required",
    "description",
    "title",
    "enum",
    "additionalProperties",
    "aliases",
    "formula",
    "unit",
}
OBJECT_ONLY_KEYS = {"properties", "required", "additionalProperties"}
ARRAY_ONLY_KEYS = {"items"}


class SchemaValidationError(ValueError):
    pass


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _matches_single_type(value: Any, schema_type: str) -> bool:
    if schema_type == "null":
        return value is None
    if schema_type == "boolean":
        return isinstance(value, bool)
    if schema_type == "integer":
        return _is_integer(value)
    if schema_type == "number":
        return _is_number(value)
    if schema_type == "string":
        return isinstance(value, str)
    if schema_type == "object":
        return isinstance(value, dict)
    if schema_type == "array":
        return isinstance(value, list)
    return False


def _node_types(node: dict[str, Any]) -> list[str]:
    node_type = node.get("type")
    if isinstance(node_type, str):
        return [node_type]
    if isinstance(node_type, list):
        return list(node_type)
    return []


def _values_equal_strict(left: Any, right: Any) -> bool:
    # Avoid Python treating True == 1 or False == 0.
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return left == right


def validate_schema(schema: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(schema, dict):
        raise SchemaValidationError("Schema must be a JSON object")
    if len(json.dumps(schema)) > 100_000:
        raise SchemaValidationError("Schema is too large")
    _validate_node(schema, depth=0, property_count=[0], path="$")
    return schema


def _validate_node(node: Any, depth: int, property_count: list[int], path: str) -> None:
    if depth > 8:
        raise SchemaValidationError(f"Schema nesting cannot exceed 8 levels ({path})")
    if not isinstance(node, dict):
        raise SchemaValidationError(f"Every schema node must be an object ({path})")

    unknown = set(node) - SUPPORTED_KEYS
    if unknown:
        raise SchemaValidationError(f"Unsupported schema keywords at {path}: {', '.join(sorted(unknown))}")

    for meta_key in ("title", "description"):
        if meta_key in node and not isinstance(node[meta_key], str):
            raise SchemaValidationError(f"{meta_key} must be a string at {path}")

    if "aliases" in node:
        aliases = node["aliases"]
        if (
            not isinstance(aliases, list)
            or any(not isinstance(value, str) or not value.strip() for value in aliases)
        ):
            raise SchemaValidationError(f"aliases must be a list of non-empty strings at {path}")

    if "unit" in node and node["unit"] is not None:
        try:
            canonical_unit_symbol(node["unit"])
        except FormulaError as exc:
            raise SchemaValidationError(f"Invalid unit at {path}: {exc}") from exc

    if "formula" in node:
        if depth == 0:
            raise SchemaValidationError(f"formula is only supported on object properties, not root schema ({path})")
        if not isinstance(node["formula"], str) or not node["formula"].strip():
            raise SchemaValidationError(f"formula must be a non-empty string at {path}")

    node_type = node.get("type")
    if isinstance(node_type, str):
        types = [node_type]
    elif isinstance(node_type, list):
        if (
            not node_type
            or any(not isinstance(item, str) for item in node_type)
            or len(set(node_type)) != len(node_type)
        ):
            raise SchemaValidationError(f"type list must be a non-empty list of unique type names at {path}")
        types = list(node_type)
    else:
        raise SchemaValidationError(f"Every schema node requires a supported type at {path}")

    if any(item not in SUPPORTED_TYPES for item in types):
        raise SchemaValidationError(f"Unsupported type in {types!r} at {path}")

    non_null_types = [item for item in types if item != "null"]
    if len(non_null_types) > 1:
        raise SchemaValidationError(f"Multiple non-null types are not supported at {path}: {non_null_types}")

    if "object" not in types:
        bad_object_keys = OBJECT_ONLY_KEYS & set(node)
        if bad_object_keys:
            raise SchemaValidationError(
                f"Object-only keywords ({', '.join(sorted(bad_object_keys))}) are not allowed on type {node_type!r} at {path}"
            )
    if "array" not in types:
        bad_array_keys = ARRAY_ONLY_KEYS & set(node)
        if bad_array_keys:
            raise SchemaValidationError(
                f"Array-only keywords ({', '.join(sorted(bad_array_keys))}) are not allowed on type {node_type!r} at {path}"
            )

    if "enum" in node:
        enum_values = node["enum"]
        if not isinstance(enum_values, list) or len(enum_values) == 0:
            raise SchemaValidationError(f"enum must be a non-empty list at {path}")
        seen: list[Any] = []
        for idx, enum_value in enumerate(enum_values):
            if not any(_matches_single_type(enum_value, allowed_type) for allowed_type in types):
                raise SchemaValidationError(
                    f"enum value {enum_value!r} at {path}.enum[{idx}] does not match type {node_type!r}"
                )
            if isinstance(enum_value, (dict, list)):
                raise SchemaValidationError(f"enum values must be scalar primitives at {path}.enum[{idx}]")
            if any(_values_equal_strict(enum_value, existing) for existing in seen):
                raise SchemaValidationError(f"enum contains duplicate value {enum_value!r} at {path}")
            seen.append(enum_value)

    if "object" in types:
        properties = node.get("properties")
        if properties is None:
            properties = {}
        if not isinstance(properties, dict):
            raise SchemaValidationError(f"Object properties must be an object at {path}")
        if any(not isinstance(key, str) or not key.strip() for key in properties):
            raise SchemaValidationError(f"Property names must be non-empty strings at {path}")
        property_count[0] += len(properties)
        if property_count[0] > 100:
            raise SchemaValidationError("Schema cannot contain more than 100 properties")

        if "additionalProperties" in node:
            if not isinstance(node["additionalProperties"], bool):
                raise SchemaValidationError(
                    f"additionalProperties must be a boolean at {path}"
                )

        if "required" in node:
            required = node["required"]
            if not isinstance(required, list) or any(not isinstance(value, str) or not value.strip() for value in required):
                raise SchemaValidationError(f"required must be a list of non-empty field names at {path}")
            if len(set(required)) != len(required):
                raise SchemaValidationError(f"required contains duplicate field names at {path}")
            missing_props = [value for value in required if value not in properties]
            if missing_props:
                raise SchemaValidationError(
                    f"required contains unknown properties at {path}: {', '.join(missing_props)}"
                )

        for prop_name, child in properties.items():
            _validate_node(child, depth + 1, property_count, f"{path}.properties.{prop_name}")

        # Validate custom `formula` and `unit` definitions across all properties of this object.
        try:
            validate_object_formulas(properties)
        except FormulaError as exc:
            raise SchemaValidationError(str(exc)) from exc

    if "array" in types:
        if "items" not in node:
            raise SchemaValidationError(f"Array schemas require items at {path}")
        _validate_node(node["items"], depth + 1, property_count, f"{path}.items")


def effective_nullable_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a nullable response schema copy without mutating the user's saved schema."""
    validate_schema(schema)

    def transform(node: dict[str, Any]) -> dict[str, Any]:
        result = copy.deepcopy(node)
        node_type = node.get("type")
        if node_type in {"string", "number", "integer", "boolean"}:
            result["type"] = [node_type, "null"]
            if "enum" in result and not any(v is None for v in result["enum"]):
                result["enum"] = [*result["enum"], None]
        elif node_type == "object":
            result["properties"] = {
                key: transform(value) for key, value in node.get("properties", {}).items()
            }
            result["required"] = []
        elif node_type == "array" and isinstance(node.get("items"), dict):
            result["items"] = transform(node["items"])
        return result

    return transform(schema)


def output_item_schema(schema: dict[str, Any]) -> dict[str, Any]:
    types = _node_types(schema)
    if "array" in types:
        items = schema.get("items")
        if isinstance(items, dict) and "object" in _node_types(items):
            return items
        raise SchemaValidationError("Array output schema items must be an object schema")
    if "object" in types:
        return schema
    raise SchemaValidationError("The output schema must be an object or an array of objects")


def validate_schema_formulas(schema: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Validate and compile formulas defined on the root object or array-item object schema."""
    validate_schema(schema)
    item_schema = output_item_schema(schema)
    properties = item_schema.get("properties", {})
    try:
        return validate_object_formulas(properties)
    except FormulaError as exc:
        raise SchemaValidationError(str(exc)) from exc


def root_output_kind(schema: dict[str, Any]) -> str:
    types = _node_types(schema)
    if "array" in types:
        return "array"
    if "object" in types:
        return "object"
    raise SchemaValidationError("The output schema must be an object or an array of objects")


def validate_value_against_schema(value: Any, node: dict[str, Any], path: str = "$") -> None:
    """Validate a concrete value against a validated schema node (including nullable schemas)."""
    types = _node_types(node)
    if not any(_matches_single_type(value, allowed_type) for allowed_type in types):
        raise SchemaValidationError(f"Value {value!r} at {path} does not match expected type {types}")

    if "enum" in node:
        if not any(_values_equal_strict(value, allowed) for allowed in node["enum"]):
            raise SchemaValidationError(f"Value {value!r} at {path} is not in allowed enum {node['enum']!r}")

    if value is None:
        return

    if isinstance(value, dict) and "object" in types:
        properties = node.get("properties", {})
        additional_properties = node.get("additionalProperties", True)
        if additional_properties is False:
            extras = set(value) - set(properties)
            if extras:
                raise SchemaValidationError(
                    f"Unexpected properties at {path}: {', '.join(sorted(extras))}"
                )
        for req in node.get("required", []):
            if req not in value:
                raise SchemaValidationError(f"Missing required property {req!r} at {path}")
        for prop_name, prop_schema in properties.items():
            if prop_name in value:
                validate_value_against_schema(value[prop_name], prop_schema, f"{path}.{prop_name}")

    if isinstance(value, list) and "array" in types:
        item_schema = node.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                validate_value_against_schema(item, item_schema, f"{path}[{idx}]")


def value_matches_field_schema(value: Any, field_schema: dict[str, Any]) -> bool:
    """Check whether a candidate non-null value satisfies a field's schema constraints."""
    if not isinstance(field_schema, dict):
        return False
    try:
        validate_value_against_schema(value, field_schema, path="$field")
        return True
    except SchemaValidationError:
        return False


def validate_output_against_schema(data: Any, schema: dict[str, Any], *, use_effective_nullable: bool = True) -> Any:
    """Validate final query output against the effective nullable schema (or raw schema)."""
    target_schema = effective_nullable_schema(schema) if use_effective_nullable else validate_schema(schema)
    validate_value_against_schema(data, target_schema, path="$")
    return data
