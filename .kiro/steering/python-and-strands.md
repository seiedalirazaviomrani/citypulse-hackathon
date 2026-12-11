---
inclusion: fileMatch
fileMatchPattern: "**/*.py"
---

# Python and Strands conventions

## Python style

- Add type hints to all function parameters and return values.
- Add short comments that explain why a block exists or what concept it shows. Do not restate the code line by line.
- Keep functions small and single-purpose.

## Agent tools

- Define every agent tool with the Strands `@tool` decorator.
- Give each tool a type-hinted signature and a docstring. Strands uses the docstring as the tool description for the model.
- Return simple, serializable values.
- Confirm the current decorator usage in the Strands documentation before writing a tool (see `documentation-first.md`).

```python
from strands import tool


@tool
def get_greeting(name: str) -> str:
    """Return a greeting for the given name.

    Args:
        name: The person to greet.
    """
    # Keep the tool body focused on one action
    return f"Hello, {name}!"
```

## Minimal code

- Show only the concept being demonstrated. Leave out extra features, abstractions, config layers, and error handling the example does not need.
- Add a dependency only when the example requires it.
- Do not add files, tests, or scaffolding that were not requested.
