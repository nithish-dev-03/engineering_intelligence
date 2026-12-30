from dataclasses import dataclass

from .formula_result import FormulaUnitError

# Base dimension exponents: (Length [m], Mass [kg], Time [s])
Dimension = tuple[int, int, int]
DIMENSIONLESS: Dimension = (0, 0, 0)
LENGTH: Dimension = (1, 0, 0)
AREA: Dimension = (2, 0, 0)
VOLUME: Dimension = (3, 0, 0)
MASS: Dimension = (0, 1, 0)
FORCE: Dimension = (1, 1, -2)
LINE_LOAD: Dimension = (0, 1, -2)
STRESS: Dimension = (-1, 1, -2)


@dataclass(frozen=True)
class UnitSpec:
    symbol: str
    dimension: Dimension
    to_si: float


# Canonical SI-anchored unit definitions.
_UNIT_DEFS: tuple[UnitSpec, ...] = (
    # Dimensionless
    UnitSpec("dimensionless", DIMENSIONLESS, 1.0),
    UnitSpec("%", DIMENSIONLESS, 0.01),
    # Length
    UnitSpec("mm", LENGTH, 1e-3),
    UnitSpec("cm", LENGTH, 1e-2),
    UnitSpec("m", LENGTH, 1.0),
    UnitSpec("in", LENGTH, 0.0254),
    UnitSpec("ft", LENGTH, 0.3048),
    # Area
    UnitSpec("mm²", AREA, 1e-6),
    UnitSpec("cm²", AREA, 1e-4),
    UnitSpec("m²", AREA, 1.0),
    UnitSpec("in²", AREA, 0.0254**2),
    UnitSpec("ft²", AREA, 0.3048**2),
    # Volume
    UnitSpec("mm³", VOLUME, 1e-9),
    UnitSpec("cm³", VOLUME, 1e-6),
    UnitSpec("m³", VOLUME, 1.0),
    UnitSpec("in³", VOLUME, 0.0254**3),
    UnitSpec("ft³", VOLUME, 0.3048**3),
    # Mass
    UnitSpec("g", MASS, 1e-3),
    UnitSpec("kg", MASS, 1.0),
    UnitSpec("t", MASS, 1000.0),
    # Force
    UnitSpec("N", FORCE, 1.0),
    UnitSpec("kN", FORCE, 1000.0),
    # Line load (force / length)
    UnitSpec("N/m", LINE_LOAD, 1.0),
    UnitSpec("N/mm", LINE_LOAD, 1000.0),
    UnitSpec("kN/m", LINE_LOAD, 1000.0),
    # Stress / pressure (force / area)
    UnitSpec("Pa", STRESS, 1.0),
    UnitSpec("kPa", STRESS, 1000.0),
    UnitSpec("MPa", STRESS, 1e6),
)

_UNIT_BY_KEY: dict[str, UnitSpec] = {}
for _spec in _UNIT_DEFS:
    _UNIT_BY_KEY[_spec.symbol.lower()] = _spec

_ALIASES: dict[str, str] = {
    "": "dimensionless",
    "1": "dimensionless",
    "none": "dimensionless",
    "unitless": "dimensionless",
    "ratio": "dimensionless",
    "percent": "%",
    "mm2": "mm²",
    "mm^2": "mm²",
    "cm2": "cm²",
    "cm^2": "cm²",
    "m2": "m²",
    "m^2": "m²",
    "in2": "in²",
    "in^2": "in²",
    "ft2": "ft²",
    "ft^2": "ft²",
    "mm3": "mm³",
    "mm^3": "mm³",
    "cm3": "cm³",
    "cm^3": "cm³",
    "m3": "m³",
    "m^3": "m³",
    "in3": "in³",
    "in^3": "in³",
    "ft3": "ft³",
    "ft^3": "ft³",
    "tonne": "t",
    "tonnes": "t",
    "n/mm2": "MPa",
    "n/mm²": "MPa",
    "n/mm^2": "MPa",
}

_DIMENSION_LABELS: dict[Dimension, str] = {
    DIMENSIONLESS: "dimensionless",
    LENGTH: "length",
    AREA: "area",
    VOLUME: "volume",
    MASS: "mass",
    FORCE: "force",
    LINE_LOAD: "force/length",
    STRESS: "stress/pressure",
}

_DEFAULT_SI_SYMBOL: dict[Dimension, str | None] = {
    DIMENSIONLESS: None,
    LENGTH: "m",
    AREA: "m²",
    VOLUME: "m³",
    MASS: "kg",
    FORCE: "N",
    LINE_LOAD: "N/m",
    STRESS: "Pa",
}


def resolve_unit(unit: str | None) -> UnitSpec | None:
    """Resolve a unit string to its canonical UnitSpec, or None for undeclared/dimensionless."""
    if unit is None:
        return None
    if not isinstance(unit, str):
        raise FormulaUnitError(f"Unit must be a string, got {type(unit).__name__}")
    raw = unit.strip()
    if not raw:
        return None
    lower = raw.lower()
    if lower in _ALIASES:
        return _UNIT_BY_KEY[_ALIASES[lower]]
    if lower in _UNIT_BY_KEY:
        return _UNIT_BY_KEY[lower]
    raise FormulaUnitError(f"Unsupported unit: {unit!r}")


def canonical_unit_symbol(unit: str | None) -> str | None:
    spec = resolve_unit(unit)
    if spec is None or spec.symbol == "dimensionless":
        return None
    return spec.symbol


def dimension_label(dimension: Dimension) -> str:
    if dimension in _DIMENSION_LABELS:
        return _DIMENSION_LABELS[dimension]
    l_exp, m_exp, t_exp = dimension
    parts = []
    if l_exp:
        parts.append(f"L^{l_exp}" if l_exp != 1 else "L")
    if m_exp:
        parts.append(f"M^{m_exp}" if m_exp != 1 else "M")
    if t_exp:
        parts.append(f"T^{t_exp}" if t_exp != 1 else "T")
    return "*".join(parts) or "dimensionless"


def add_dimensions(left: Dimension, right: Dimension) -> Dimension:
    return (left[0] + right[0], left[1] + right[1], left[2] + right[2])


def sub_dimensions(left: Dimension, right: Dimension) -> Dimension:
    return (left[0] - right[0], left[1] - right[1], left[2] - right[2])


def default_symbol_for_dimension(dimension: Dimension) -> str | None:
    return _DEFAULT_SI_SYMBOL.get(dimension)


def convert_to_si(value: float, unit: str | None) -> tuple[float, Dimension]:
    spec = resolve_unit(unit)
    if spec is None:
        return float(value), DIMENSIONLESS
    return float(value) * spec.to_si, spec.dimension


def convert_from_si(si_value: float, target_unit: str | None, dimension: Dimension) -> tuple[float, str | None]:
    if target_unit is None:
        if dimension == DIMENSIONLESS:
            return float(si_value), None
        return float(si_value), default_symbol_for_dimension(dimension)
    spec = resolve_unit(target_unit)
    assert spec is not None
    if spec.dimension != dimension:
        raise FormulaUnitError(
            f"Incompatible unit conversion: cannot convert {dimension_label(dimension)} "
            f"to {spec.symbol!r} ({dimension_label(spec.dimension)})"
        )
    if spec.symbol == "dimensionless":
        return float(si_value), None
    return float(si_value) / spec.to_si, spec.symbol


def convert_value(value: float, from_unit: str | None, to_unit: str | None) -> float:
    si_value, from_dim = convert_to_si(value, from_unit)
    to_spec = resolve_unit(to_unit)
    if to_spec is None:
        if from_dim != DIMENSIONLESS:
            raise FormulaUnitError(
                f"Cannot convert {from_unit!r} ({dimension_label(from_dim)}) to dimensionless"
            )
        return float(si_value)
    if from_dim != to_spec.dimension:
        raise FormulaUnitError(
            f"Incompatible units: {from_unit!r} ({dimension_label(from_dim)}) "
            f"and {to_unit!r} ({dimension_label(to_spec.dimension)})"
        )
    return float(si_value) / to_spec.to_si


def preferred_output_symbol(
    left_symbol: str | None,
    right_symbol: str | None,
    op: str,
    result_dimension: Dimension,
) -> str | None:
    """Choose a clean display unit symbol when no explicit output unit is declared."""
    if result_dimension == DIMENSIONLESS:
        return None
    if op in {"+", "-"}:
        if left_symbol and right_symbol and left_symbol == right_symbol:
            return left_symbol
        return left_symbol or right_symbol or default_symbol_for_dimension(result_dimension)
    if op == "*":
        if left_symbol == right_symbol and left_symbol in {"mm", "cm", "m", "in", "ft"}:
            return f"{left_symbol}²"
        if {left_symbol, right_symbol} in ({"mm", "mm²"}, {"cm", "cm²"}, {"m", "m²"}, {"in", "in²"}, {"ft", "ft²"}):
            base = left_symbol if left_symbol in {"mm", "cm", "m", "in", "ft"} else right_symbol
            return f"{base}³"
        return default_symbol_for_dimension(result_dimension)
    if op == "/":
        if left_symbol == "mm²" and right_symbol == "mm":
            return "mm"
        if left_symbol == "m²" and right_symbol == "m":
            return "m"
        if left_symbol == "mm³" and right_symbol == "mm²":
            return "mm"
        if left_symbol == "m³" and right_symbol == "m²":
            return "m"
        if left_symbol == "mm³" and right_symbol == "mm":
            return "mm²"
        if left_symbol == "m³" and right_symbol == "m":
            return "m²"
        return default_symbol_for_dimension(result_dimension)
    return default_symbol_for_dimension(result_dimension)
