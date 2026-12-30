from .formula_result import FormulaDependencyError


def resolve_formula_dependencies(
    formula_deps: dict[str, list[str]],
    all_properties: set[str],
) -> list[str]:
    """Return a deterministic topological evaluation order for formula fields.

    Raises FormulaDependencyError for unknown property references or circular dependencies.
    """
    for field_name in sorted(formula_deps):
        for dep in formula_deps[field_name]:
            if dep not in all_properties:
                raise FormulaDependencyError(
                    f"Formula for field {field_name!r} references unknown property {dep!r}"
                )

    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=visited
    order: list[str] = []
    stack: list[str] = []

    def visit(node: str) -> None:
        current = state.get(node, 0)
        if current == 2:
            return
        if current == 1:
            cycle_start = stack.index(node)
            cycle = " -> ".join([*stack[cycle_start:], node])
            raise FormulaDependencyError(f"Circular formula dependency detected: {cycle}")
        state[node] = 1
        stack.append(node)
        for dep in formula_deps.get(node, []):
            if dep in formula_deps:
                visit(dep)
        stack.pop()
        state[node] = 2
        if node in formula_deps:
            order.append(node)

    for field_name in sorted(formula_deps):
        visit(field_name)

    return order
