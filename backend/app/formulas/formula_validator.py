import ast
from dataclasses import dataclass
from typing import Any

from .dependency_resolver import resolve_formula_dependencies
from .expression_parser import parse_formula_expression
from .formula_result import (
    CompiledFormula,
    FormulaDependencyError,
    FormulaError,
    FormulaUnitError,
)
from .unit_system import (
    DIMENSIONLESS,
    Dimension,
    add_dimensions,
    canonical_unit_symbol,
    dimension_label,
    preferred_output_symbol,
    resolve_unit,
    sub_dimensions,
)

NUMERIC_TYPES = {"number", "integer"}


@dataclass(frozen=True)
class _DimInfo:
    dimension: Dimension | None  # None means bare numeric literal (adopts unit in +/-).
    symbol: str | None = None
    is_literal: bool = False


def _primary_type(node: dict[str, Any]) -> str | None:
    node_type = node.get("type")
    if isinstance(node_type, str):
        return node_type
    if isinstance(node_type, list):
        non_null = [t for t in node_type if t != "null"]
        return non_null[0] if len(non_null) == 1 else None
    return None


def _is_numeric_property(node: dict[str, Any]) -> bool:
    return _primary_type(node) in NUMERIC_TYPES


def _infer_node_dimension(
    node: ast.AST,
    field_name: str,
    field_dims: dict[str, _DimInfo],
) -> _DimInfo:
    if isinstance(node, ast.Expression):
        return _infer_node_dimension(node.body, field_name, field_dims)

    if isinstance(node, ast.Constant):
        return _DimInfo(dimension=None, symbol=None, is_literal=True)

    if isinstance(node, ast.Name):
        return field_dims[node.id]

    if isinstance(node, ast.UnaryOp):
        return _infer_node_dimension(node.operand, field_name, field_dims)

    if isinstance(node, ast.BinOp):
        left = _infer_node_dimension(node.left, field_name, field_dims)
        right = _infer_node_dimension(node.right, field_name, field_dims)

        if isinstance(node.op, (ast.Add, ast.Sub)):
            op_sym = "+" if isinstance(node.op, ast.Add) else "-"
            # Bare numeric literal adopts the other operand's dimension.
            if left.dimension is None and right.dimension is None:
                return _DimInfo(dimension=DIMENSIONLESS, symbol=None, is_literal=left.is_literal and right.is_literal)
            if left.dimension is None:
                return _DimInfo(dimension=right.dimension, symbol=right.symbol)
            if right.dimension is None:
                return _DimInfo(dimension=left.dimension, symbol=left.symbol)
            if left.dimension != right.dimension:
                raise FormulaUnitError(
                    f"Formula for field {field_name!r} has incompatible units for {op_sym!r}: "
                    f"{left.symbol or dimension_label(left.dimension)} ({dimension_label(left.dimension)}) "
                    f"and {right.symbol or dimension_label(right.dimension)} ({dimension_label(right.dimension)})"
                )
            symbol = preferred_output_symbol(left.symbol, right.symbol, op_sym, left.dimension)
            return _DimInfo(dimension=left.dimension, symbol=symbol)

        if isinstance(node.op, ast.Mult):
            ld = DIMENSIONLESS if left.dimension is None else left.dimension
            rd = DIMENSIONLESS if right.dimension is None else right.dimension
            res_dim = add_dimensions(ld, rd)
            if left.dimension is None:
                symbol = right.symbol
            elif right.dimension is None:
                symbol = left.symbol
            else:
                symbol = preferred_output_symbol(left.symbol, right.symbol, "*", res_dim)
            return _DimInfo(dimension=res_dim, symbol=symbol)

        if isinstance(node.op, ast.Div):
            ld = DIMENSIONLESS if left.dimension is None else left.dimension
            rd = DIMENSIONLESS if right.dimension is None else right.dimension
            res_dim = sub_dimensions(ld, rd)
            if right.dimension is None:
                symbol = left.symbol
            else:
                symbol = preferred_output_symbol(left.symbol, right.symbol, "/", res_dim)
            return _DimInfo(dimension=res_dim, symbol=symbol)

    raise FormulaError(f"Unable to infer dimensions for field {field_name!r}")


def validate_object_formulas(
    properties: dict[str, Any],
) -> tuple[dict[str, CompiledFormula], list[str]]:
    """Validate all custom `formula` and `unit` extensions on an object schema's properties.

    Returns `(compiled_by_field, topological_execution_order)`.
    """
    # Validate `unit` on every property first.
    unit_symbols: dict[str, str | None] = {}
    for prop_name, prop_schema in properties.items():
        if not isinstance(prop_schema, dict):
            continue
        if "unit" in prop_schema and prop_schema["unit"] is not None:
            try:
                unit_symbols[prop_name] = canonical_unit_symbol(prop_schema["unit"])
            except FormulaUnitError as exc:
                raise FormulaUnitError(f"Invalid unit on field {prop_name!r}: {exc}") from exc
        else:
            unit_symbols[prop_name] = None

    # Parse formulas and verify target property types.
    parsed: dict[str, tuple[str, ast.Expression, list[str], str]] = {}
    for prop_name, prop_schema in properties.items():
        if not isinstance(prop_schema, dict) or "formula" not in prop_schema:
            continue
        expression = prop_schema["formula"]
        if not isinstance(expression, str) or not expression.strip():
            raise FormulaError(f"Formula on field {prop_name!r} must be a non-empty string")
        target_type = _primary_type(prop_schema)
        if target_type not in NUMERIC_TYPES:
            raise FormulaError(
                f"Formula field {prop_name!r} must have a numeric type ('number' or 'integer'), "
                f"got {prop_schema.get('type')!r}"
            )
        try:
            tree, deps = parse_formula_expression(expression)
        except FormulaError as exc:
            raise type(exc)(f"Invalid formula on field {prop_name!r}: {exc}") from exc
        parsed[prop_name] = (expression.strip(), tree, deps, target_type)

    if not parsed:
        return {}, []

    # Resolve dependency graph and detect cycles.
    dep_map = {name: entry[2] for name, entry in parsed.items()}
    execution_order = resolve_formula_dependencies(dep_map, set(properties.keys()))

    # Verify every dependency is numeric.
    for field_name, (_, _, deps, _) in parsed.items():
        for dep in deps:
            dep_schema = properties.get(dep)
            if not isinstance(dep_schema, dict) or not _is_numeric_property(dep_schema):
                raise FormulaDependencyError(
                    f"Formula for field {field_name!r} references non-numeric property {dep!r}"
                )

    # Seed dimensional info for non-formula numeric properties.
    field_dims: dict[str, _DimInfo] = {}
    for prop_name, prop_schema in properties.items():
        if prop_name in parsed or not isinstance(prop_schema, dict) or not _is_numeric_property(prop_schema):
            continue
        raw_unit = prop_schema.get("unit")
        spec = resolve_unit(raw_unit) if raw_unit is not None else None
        dim = spec.dimension if spec is not None else DIMENSIONLESS
        field_dims[prop_name] = _DimInfo(dimension=dim, symbol=unit_symbols.get(prop_name))

    # Validate dimensional compatibility in topological order.
    compiled: dict[str, CompiledFormula] = {}
    for field_name in execution_order:
        expression, tree, deps, target_type = parsed[field_name]
        inferred = _infer_node_dimension(tree, field_name, field_dims)
        inferred_dim = DIMENSIONLESS if inferred.dimension is None else inferred.dimension
        declared_unit = unit_symbols.get(field_name)
        raw_declared = properties[field_name].get("unit")

        if raw_declared is not None:
            declared_spec = resolve_unit(raw_declared)
            expected_dim = declared_spec.dimension if declared_spec is not None else DIMENSIONLESS
            if inferred_dim != expected_dim:
                raise FormulaUnitError(
                    f"Formula for field {field_name!r} produces {dimension_label(inferred_dim)}, "
                    f"which is incompatible with declared unit {raw_declared!r} "
                    f"({dimension_label(expected_dim)})"
                )
            resolved_unit = None if declared_spec is None or declared_spec.symbol == "dimensionless" else declared_spec.symbol
        else:
            resolved_unit = inferred.symbol

        field_dims[field_name] = _DimInfo(dimension=inferred_dim, symbol=resolved_unit)
        compiled[field_name] = CompiledFormula(
            field_name=field_name,
            expression=expression,
            ast_node=tree,
            dependencies=deps,
            declared_unit=declared_unit,
            inferred_unit=resolved_unit,
            target_type=target_type,
            dimension_key=inferred_dim,
        )

    return compiled, execution_order
