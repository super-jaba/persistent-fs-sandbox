---
name: code-contribution
description: The user's standards for contributing Python code — every reusable function gets a Google-style docstring covering purpose, Args, Returns, and Raises (plus usage examples for extensible or widely used APIs such as interfaces and connection wrappers), imports follow a fixed group order (stdlib, third-party, cross-workspace, workspace packages, local, TYPE_CHECKING), and finished changes are formatted with `make format` scoped to the affected uv workspace members. Use whenever writing, editing, or reviewing Python functions, methods, or imports in any project.
---

# Code contribution standards

## Docstrings on reusable functions

Every function meant to be reused must have a Google-style docstring. This covers public functions, public methods, abstract methods, and anything another module imports or a subclass implements. Write it in the same change that adds or alters the function, and update it whenever the signature or behavior changes.

**Reusable:** part of a module's or class's interface, called from more than one place, or meant to be.
**One-off (no docstring required):** private helpers (`_name`) used at a single call site, nested closures, `main()`-style entry points, test functions, and dunder methods whose meaning is standard (`__repr__`, `__eq__`). If you're unsure, treat the function as reusable.

### Format

```python
def read_file(self, path: str, *, encoding: str | None = None) -> str | bytes:
    """Read a file from the sandbox.

    Longer explanation only when the purpose, side effects, or caveats aren't obvious
    from the summary line.

    Args:
        path: Absolute path of the file inside the sandbox.
        encoding: Decode the contents with this codec. If None, return raw bytes.

    Returns:
        The file contents, as str when ``encoding`` is set and bytes otherwise.

    Raises:
        FileNotFoundError: If ``path`` does not exist.
        PermissionError: If the sandbox user cannot read ``path``.
    """
```

Rules:
- **Summary line:** one sentence in the imperative mood ("Read…", not "Reads…") that says what the function is for, not how it works.
- **Args:** one entry per parameter, excluding `self`/`cls`. Don't repeat the type annotation; describe meaning, units, valid ranges, and what `None` or the default means.
- **Returns:** say what the value represents. For generators use `Yields:`; for async context managers, describe what the `async with` block receives. Omit the section for `-> None`.
- **Raises:** list exceptions that are part of the contract, meaning ones the function raises deliberately or lets propagate as documented behavior, with the condition that triggers each one. Don't list incidental errors like a stray `KeyError` from a bug. Omit the section when nothing is raised by contract.
- **Abstract methods:** the docstring is the contract for implementers. State the guarantees they must uphold, such as idempotency, overwrite semantics, and which exceptions to raise.
- **Sections:** leave out empty ones rather than writing "None."
- Classes get a short docstring describing what an instance represents. Document public attributes under an `Attributes:` section when they aren't obvious.
- **Usage examples:** add an `Example::` section with a short, realistic snippet to anything clearly meant to be extended, tailored, or widely used. That includes ABCs and interfaces services depend on, connection/client/lifecycle wrappers, extension hooks, and shared helpers. Show the typical call site: how it is built, wired in, and used. For a class meant to be subclassed, also show the minimal subclass. Leave examples off internal implementation classes (ones callers only get through a factory) and off simple, self-explanatory functions. Keep examples in sync with the API, since a broken example misleads more than a missing one.

  ```python
  class TaskConsumerABC(ABC):
      """Receives tasks from one queue.

      Example::

          async with lifecycle.provide_consumer("jobs") as consumer:
              while (received := await consumer.receive(max_wait=30)) is not None:
                  async with received:
                      await run(Job.model_validate(received.task.body))
      """
  ```
- Keep docstrings accurate rather than long. A wrong docstring is worse than a short one.

## Import order

Group imports in this order, with exactly one blank line between groups:

1. **Built-in libraries** (the standard library): `import asyncio`, `from pathlib import Path`.
2. **Third-party libraries**: anything installed from PyPI, such as `pydantic` or `azure.*`.
3. **Cross-workspace libraries**: shared packages from the uv workspace that many apps build on, such as `from core ...` (packages under `packages/`).
4. **Other package libraries**: other members of the same uv workspace, such as sibling apps under `apps/`.
5. **Local imports**: relative imports from the current package or its subpackages, such as `from .config import settings` or `from .sandboxes.base import SandboxABC`.
6. **`TYPE_CHECKING` block**, if one is needed. Order the imports inside it by the same groups 1–5, with blank lines between them.

```python
import asyncio
import logging
from typing import TYPE_CHECKING

from azure.identity.aio import DefaultAzureCredential
from pydantic import SecretStr

from core.infra.sandboxes.azure import AzureSandboxLifecycle

from sandbox.main import run_cli

from .config import settings

if TYPE_CHECKING:
    from collections.abc import Mapping

    from azure.core.credentials_async import AsyncTokenCredential

    from core.infra.sandboxes.base import SandboxABC
```

Rules:
- Use relative imports only for modules in the current package or below it (`from .x import y`, `from .sub.x import y`). Never climb out with a relative import (`from ..x import y`). To reach a sibling or parent package, use an absolute import and place it in the group of its top-level package. For example, `core/services/tasks.py` imports `from core.infra.sandboxes.base import SandboxABC`, not `from ..infra.sandboxes.base import SandboxABC`.
- Leave out empty groups. Don't add an extra blank line for a group that has no imports.
- Within a group, follow the project's sorter (for example ruff/isort): `import x` lines before `from x import y` lines, alphabetical.
- If the project runs an import sorter, configure it to produce these groups (for ruff: custom `sections` and `section-order` under `[tool.ruff.lint.isort]`). Otherwise the formatter will merge the groups back together.

## Format when done

When a code contribution is finished, before reporting it done or committing, run the project's formatter through `make format`, scoped to the uv workspace members the change touched. Don't format the whole repo.

- Work out the affected members from the files you changed: each one sits in a member directory such as `apps/<name>/` or `packages/<name>/`. Run the target once per member, passing the directory name:

  ```sh
  make format package=core
  make format package=sandbox_client
  ```

- Only files outside every member changed (for example the root `pyproject.toml` or the `Makefile`)? There is nothing to format; skip it. Never fall back to a bare `make format`, which formats the whole repo.
- The formatter rewrites whole members, so it can touch files your change didn't. Check `git status` afterwards and revert those (`git checkout <file>`) so the change stays limited to what you contributed; mention any lint the formatter can't fix in a file you left alone rather than fixing it.
- If the project has no `make format` target, use its formatter directly with the same scope (for ruff: `ruff check --select I --fix <dirs>` then `ruff format <dirs>`).
