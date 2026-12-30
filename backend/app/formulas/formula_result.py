from dataclasses import dataclass, field
from typing import Any


class FormulaError(ValueError):
    """Base error for formula parsing, validation, or dimensional analysis."""


class FormulaSyntaxError(FormulaError):
    pass


class FormulaSecurityError(FormulaError):
    pass


class FormulaDependencyError(FormulaError):
    pass


class FormulaUnitError(FormulaError):
    pass


@dataclass
class CompiledFormula:
    field_name: str
    expression: str
    ast_node: Any
    dependencies: list[str]
    declared_unit: str | None
    inferred_unit: str | None
    target_type: str
    dimension_key: tuple[int, int, int] | None


@dataclass
class FieldCalculationResult:
    field_name: str
    member_id: str
    value: int | float | None
    unit: str | None
    formula: str
    dependencies: list[str]
    dependency_values: dict[str, Any] = field(default_factory=dict)
    dependency_units: dict[str, str | None] = field(default_factory=dict)
    status: str = "calculated"
    error: str | None = None
    missing_dependencies: list[str] = field(default_factory=list)
    conflicting_dependencies: list[str] = field(default_factory=list)

    def to_provenance(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "value": self.value,
            "unit": self.unit,
            "origin": "derived",
            "formula": self.formula,
            "dependencies": list(self.dependencies),
            "dependency_values": dict(self.dependency_values),
            "dependency_units": dict(self.dependency_units),
            "status": self.status,
            "error": self.error,
        }
        if self.missing_dependencies:
            payload["missing_dependencies"] = list(self.missing_dependencies)
        if self.conflicting_dependencies:
            payload["conflicting_dependencies"] = list(self.conflicting_dependencies)
        return payload
