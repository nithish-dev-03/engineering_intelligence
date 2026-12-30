import ast
import math
from dataclasses import dataclass
from typing import Any

from .formula_result import CompiledFormula, FieldCalculationResult, FormulaUnitError
from .unit_system import (
    DIMENSIONLESS,
    Dimension,
    add_dimensions,
    convert_from_si,
    convert_to_si,
    dimension_label,
    preferred_output_symbol,
    sub_dimensions,
)


@dataclass(frozen=True)
class _Quantity:
    si_value: float
    dimension: Dimension | None  # None represents a bare numeric literal constant.
    symbol: str | None = None


def _clean_number(value: float) -> int | float:
    rounded = round(value, 10)
    if rounded == int(rounded):
        return int(rounded)
    return rounded


def _eval_node(node: ast.AST, quantities: dict[str, _Quantity], target_unit: str | None) -> _Quantity:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, quantities, target_unit)

    if isinstance(node, ast.Constant):
        return _Quantity(si_value=float(node.value), dimension=None, symbol=None)

    if isinstance(node, ast.Name):
        return quantities[node.id]

    if isinstance(node, ast.UnaryOp):
        operand = _eval_node(node.operand, quantities, target_unit)
        if isinstance(node.op, ast.USub):
            return _Quantity(si_value=-operand.si_value, dimension=operand.dimension, symbol=operand.symbol)
        return operand

    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, quantities, target_unit)
        right = _eval_node(node.right, quantities, target_unit)

        if isinstance(node.op, (ast.Add, ast.Sub)):
            op_sym = "+" if isinstance(node.op, ast.Add) else "-"
            # Bare numeric constants adopt the dimensional operand's unit when unambiguous.
            if left.dimension is None and right.dimension is not None:
                unit_for_const = target_unit or right.symbol
                scaled_left, _ = convert_to_si(left.si_value, unit_for_const)
                left_val, right_val, res_dim, res_sym = scaled_left, right.si_value, right.dimension, right.symbol
            elif right.dimension is None and left.dimension is not None:
                unit_for_const = target_unit or left.symbol
                scaled_right, _ = convert_to_si(right.si_value, unit_for_const)
                left_val, right_val, res_dim, res_sym = left.si_value, scaled_right, left.dimension, left.symbol
            elif left.dimension is None and right.dimension is None:
                left_val, right_val, res_dim, res_sym = left.si_value, right.si_value, DIMENSIONLESS, None
            else:
                if left.dimension != right.dimension:
                    raise FormulaUnitError(
                        f"Runtime unit mismatch for {op_sym!r}: "
                        f"{dimension_label(left.dimension)} vs {dimension_label(right.dimension)}"
                    )
                left_val, right_val = left.si_value, right.si_value
                res_dim = left.dimension
                res_sym = preferred_output_symbol(left.symbol, right.symbol, op_sym, res_dim)

            result = left_val + right_val if isinstance(node.op, ast.Add) else left_val - right_val
            return _Quantity(si_value=result, dimension=res_dim, symbol=res_sym)

        if isinstance(node.op, ast.Mult):
            ld = DIMENSIONLESS if left.dimension is None else left.dimension
            rd = DIMENSIONLESS if right.dimension is None else right.dimension
            res_dim = add_dimensions(ld, rd)
            if left.dimension is None:
                res_sym = right.symbol
            elif right.dimension is None:
                res_sym = left.symbol
            else:
                res_sym = preferred_output_symbol(left.symbol, right.symbol, "*", res_dim)
            return _Quantity(si_value=left.si_value * right.si_value, dimension=res_dim, symbol=res_sym)

        if isinstance(node.op, ast.Div):
            if right.si_value == 0:
                raise ZeroDivisionError("division_by_zero")
            ld = DIMENSIONLESS if left.dimension is None else left.dimension
            rd = DIMENSIONLESS if right.dimension is None else right.dimension
            res_dim = sub_dimensions(ld, rd)
            res_sym = left.symbol if right.dimension is None else preferred_output_symbol(left.symbol, right.symbol, "/", res_dim)
            return _Quantity(si_value=left.si_value / right.si_value, dimension=res_dim, symbol=res_sym)

    raise ValueError("Unsupported AST node during formula evaluation")


def evaluate_member_formulas(
    *,
    member_id: str,
    compiled_formulas: dict[str, CompiledFormula],
    execution_order: list[str],
    extracted_values: dict[str, Any],
    extracted_units: dict[str, str | None],
    conflicted_fields: set[str],
    missing_fields: set[str],
    field_schemas: dict[str, dict[str, Any]],
) -> tuple[dict[str, int | float | None], dict[str, FieldCalculationResult]]:
    """Deterministically evaluate all formula fields for a single member."""
    values: dict[str, Any] = dict(extracted_values)
    units: dict[str, str | None] = dict(extracted_units)
    calculated_values: dict[str, int | float | None] = {}
    results: dict[str, FieldCalculationResult] = {}

    for field_name in execution_order:
        compiled = compiled_formulas[field_name]
        dep_values: dict[str, Any] = {}
        dep_units: dict[str, str | None] = {}
        missing_deps: list[str] = []
        conflicting_deps: list[str] = []
        upstream_error: str | None = None

        for dep in compiled.dependencies:
            dep_val = values.get(dep)
            dep_unit = units.get(dep)
            dep_values[dep] = dep_val
            dep_units[dep] = dep_unit

            if dep in conflicted_fields:
                conflicting_deps.append(dep)
                continue
            if dep in results:
                dep_res = results[dep]
                if dep_res.status == "blocked_conflict":
                    conflicting_deps.append(dep)
                    continue
                if dep_res.status == "blocked_missing":
                    missing_deps.append(dep)
                    continue
                if dep_res.status == "error":
                    upstream_error = f"dependency_error:{dep}"
                    continue
            if dep in missing_fields or dep_val is None:
                missing_deps.append(dep)

        if conflicting_deps:
            calculated_values[field_name] = None
            values[field_name] = None
            units[field_name] = compiled.declared_unit or compiled.inferred_unit
            results[field_name] = FieldCalculationResult(
                field_name=field_name,
                member_id=member_id,
                value=None,
                unit=units[field_name],
                formula=compiled.expression,
                dependencies=list(compiled.dependencies),
                dependency_values=dep_values,
                dependency_units=dep_units,
                status="blocked_conflict",
                error="conflicting_dependency",
                conflicting_dependencies=conflicting_deps,
            )
            continue

        if missing_deps:
            calculated_values[field_name] = None
            values[field_name] = None
            units[field_name] = compiled.declared_unit or compiled.inferred_unit
            results[field_name] = FieldCalculationResult(
                field_name=field_name,
                member_id=member_id,
                value=None,
                unit=units[field_name],
                formula=compiled.expression,
                dependencies=list(compiled.dependencies),
                dependency_values=dep_values,
                dependency_units=dep_units,
                status="blocked_missing",
                error="missing_dependency",
                missing_dependencies=missing_deps,
            )
            continue

        if upstream_error:
            calculated_values[field_name] = None
            values[field_name] = None
            units[field_name] = compiled.declared_unit or compiled.inferred_unit
            results[field_name] = FieldCalculationResult(
                field_name=field_name,
                member_id=member_id,
                value=None,
                unit=units[field_name],
                formula=compiled.expression,
                dependencies=list(compiled.dependencies),
                dependency_values=dep_values,
                dependency_units=dep_units,
                status="error",
                error=upstream_error,
            )
            continue

        try:
            quantities: dict[str, _Quantity] = {}
            for dep in compiled.dependencies:
                raw_val = values[dep]
                if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                    raise TypeError(f"Dependency {dep!r} is not numeric")
                dep_unit = units.get(dep)
                si_val, dim = convert_to_si(float(raw_val), dep_unit)
                quantities[dep] = _Quantity(si_value=si_val, dimension=dim, symbol=dep_unit)

            target_unit = compiled.declared_unit or compiled.inferred_unit
            out_qty = _eval_node(compiled.ast_node, quantities, target_unit)
            if not math.isfinite(out_qty.si_value):
                raise ValueError("non_finite_result")

            out_dim = DIMENSIONLESS if out_qty.dimension is None else out_qty.dimension
            if compiled.dimension_key is not None and out_dim != compiled.dimension_key:
                raise FormulaUnitError(
                    f"Runtime dimension mismatch for {field_name!r}: expected "
                    f"{dimension_label(compiled.dimension_key)}, got {dimension_label(out_dim)}"
                )

            converted_val, resolved_unit = convert_from_si(
                out_qty.si_value,
                compiled.declared_unit or out_qty.symbol,
                out_dim,
            )
            if not math.isfinite(converted_val):
                raise ValueError("non_finite_result")

            final_value: int | float = _clean_number(converted_val)

            # Enforce schema target type and enum constraints.
            if compiled.target_type == "integer":
                if not isinstance(final_value, int):
                    raise ValueError(f"Calculated value {final_value!r} is not an integer")
            target_schema = field_schemas.get(field_name, {})
            if isinstance(target_schema, dict) and "enum" in target_schema:
                allowed = target_schema["enum"]
                if not any((type(final_value) is not bool) and final_value == item for item in allowed):
                    raise ValueError(f"Calculated value {final_value!r} is not in allowed enum {allowed!r}")

            calculated_values[field_name] = final_value
            values[field_name] = final_value
            units[field_name] = resolved_unit
            results[field_name] = FieldCalculationResult(
                field_name=field_name,
                member_id=member_id,
                value=final_value,
                unit=resolved_unit,
                formula=compiled.expression,
                dependencies=list(compiled.dependencies),
                dependency_values=dep_values,
                dependency_units=dep_units,
                status="calculated",
                error=None,
            )
        except ZeroDivisionError:
            calculated_values[field_name] = None
            values[field_name] = None
            units[field_name] = compiled.declared_unit or compiled.inferred_unit
            results[field_name] = FieldCalculationResult(
                field_name=field_name,
                member_id=member_id,
                value=None,
                unit=units[field_name],
                formula=compiled.expression,
                dependencies=list(compiled.dependencies),
                dependency_values=dep_values,
                dependency_units=dep_units,
                status="error",
                error="division_by_zero",
            )
        except Exception as exc:
            calculated_values[field_name] = None
            values[field_name] = None
            units[field_name] = compiled.declared_unit or compiled.inferred_unit
            results[field_name] = FieldCalculationResult(
                field_name=field_name,
                member_id=member_id,
                value=None,
                unit=units[field_name],
                formula=compiled.expression,
                dependencies=list(compiled.dependencies),
                dependency_values=dep_values,
                dependency_units=dep_units,
                status="error",
                error=str(exc),
            )

    return calculated_values, results
