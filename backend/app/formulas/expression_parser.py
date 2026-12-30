import ast
import math

from .formula_result import FormulaSecurityError, FormulaSyntaxError

MAX_EXPRESSION_LENGTH = 500
MAX_AST_DEPTH = 32

_ALLOWED_BIN_OPS = (ast.Add, ast.Sub, ast.Mult, ast.Div)
_ALLOWED_UNARY_OPS = (ast.UAdd, ast.USub)


def _validate_ast(node: ast.AST, dependencies: list[str], depth: int) -> None:
    if depth > MAX_AST_DEPTH:
        raise FormulaSyntaxError(f"Formula nesting exceeds maximum depth ({MAX_AST_DEPTH})")

    if isinstance(node, ast.Expression):
        _validate_ast(node.body, dependencies, depth + 1)
        return

    if isinstance(node, ast.BinOp):
        if not isinstance(node.op, _ALLOWED_BIN_OPS):
            raise FormulaSecurityError(f"Unsupported binary operator: {type(node.op).__name__}")
        _validate_ast(node.left, dependencies, depth + 1)
        _validate_ast(node.right, dependencies, depth + 1)
        return

    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, _ALLOWED_UNARY_OPS):
            raise FormulaSecurityError(f"Unsupported unary operator: {type(node.op).__name__}")
        _validate_ast(node.operand, dependencies, depth + 1)
        return

    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load):
            raise FormulaSecurityError("Only variable reads are permitted in formulas")
        if node.id.startswith("_"):
            raise FormulaSecurityError(f"Disallowed identifier in formula: {node.id!r}")
        if node.id not in dependencies:
            dependencies.append(node.id)
        return

    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise FormulaSecurityError(
                f"Only numeric constants are allowed in formulas, got {type(node.value).__name__}"
            )
        if not math.isfinite(float(node.value)):
            raise FormulaSyntaxError(f"Non-finite numeric constant in formula: {node.value!r}")
        return

    raise FormulaSecurityError(f"Disallowed expression construct in formula: {type(node).__name__}")


def parse_formula_expression(expression: str) -> tuple[ast.Expression, list[str]]:
    """Safely parse a mathematical formula string into a validated AST and dependency list."""
    if not isinstance(expression, str):
        raise FormulaSyntaxError("Formula must be a string")
    stripped = expression.strip()
    if not stripped:
        raise FormulaSyntaxError("Formula cannot be empty")
    if len(stripped) > MAX_EXPRESSION_LENGTH:
        raise FormulaSyntaxError(f"Formula exceeds maximum length of {MAX_EXPRESSION_LENGTH} characters")

    try:
        tree = ast.parse(stripped, mode="eval")
    except SyntaxError as exc:
        raise FormulaSyntaxError(f"Invalid formula syntax: {exc.msg}") from exc

    dependencies: list[str] = []
    _validate_ast(tree, dependencies, depth=0)
    return tree, dependencies
