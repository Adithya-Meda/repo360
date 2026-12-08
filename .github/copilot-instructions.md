# Copilot Instructions

## Repository

- This repository is `Adithya-Meda/repo360`, maintained by `@Adithya-Meda`.
- It is a Python project that also provides a GitHub Action through `action.yml`.
- Keep changes focused, backward-compatible, and consistent with the existing project structure.

## Repository Layout

- `src/` contains the application or package implementation.
- `tests/` contains the automated test suite.
- `action.yml` defines the GitHub Action interface and entry point.
- `pyproject.toml` is authoritative for Python package metadata and tool configuration.
- `requirements.txt` contains runtime or development dependencies.
- `pytest.ini` configures pytest.
- `.github/` contains repository automation and GitHub configuration.
- `README.md`, `PRIVACY.md`, and `SECURITY.md` contain user-facing or policy documentation.

## Coding Standards

- Target the Python version declared in `pyproject.toml`; do not introduce syntax or APIs outside that version unless required.
- Use clear, idiomatic, statically typed Python when adding or modifying public APIs.
- Follow existing naming, module organization, formatting, and import conventions.
- Prefer small, single-purpose functions and explicit error handling.
- Use complete, useful docstrings for public modules, classes, and functions; do not add comments to obvious code.
- Avoid broad `except Exception` handlers, silent fallbacks, or catches that conceal failures.
- Preserve public interfaces and existing behavior unless a change is explicitly required.
- Use the standard library where it is sufficient instead of adding dependencies.
- Never commit credentials, tokens, private keys, `.env` files, or other secrets.
- Do not log sensitive repository, environment, or user data.

## GitHub Action Changes

- When changing `action.yml`, keep inputs, outputs, descriptions, defaults, and the runtime entry point synchronized with the implementation and documentation.
- Ensure action inputs are validated at the implementation boundary.
- Avoid breaking existing input names or output names.
- Update `README.md` whenever the action's user-facing interface changes.
- Test both normal and failure behavior for action-related changes.

## Implementation Workflow

1. Read the relevant implementation, tests, and configuration before editing.
2. Use the smallest coherent change that fully addresses the requirement.
3. Preserve existing behavior and add focused tests for behavior that changes or is newly introduced.
4. Update directly related documentation, examples, and type declarations.
5. Run the smallest relevant test command first, then broaden validation if warranted.

## Testing

- Use pytest as the test framework.
- Place tests in `tests/` and follow existing test naming and fixture conventions.
- Add or update tests alongside implementation changes, especially for public APIs, action inputs, error paths, and security-sensitive behavior.
- Prefer isolated tests that do not depend on network access or real repositories, secrets, credentials, or external services.
- Use mocks or fixtures for external dependencies when appropriate.
- Do not weaken existing assertions or remove tests to make a suite pass.
- Run the focused suite with:

  ```bash
  python -m pytest tests/
  ```

- If `pyproject.toml` defines an installed project or additional test dependencies, use the repository's configured environment and tooling rather than global ad hoc commands.

## Documentation

- Keep `README.md` accurate for setup, usage, supported inputs, outputs, and examples.
- Keep `SECURITY.md` and `PRIVACY.md` changes limited to repository-supported facts; do not invent policy or security guarantees.
- Update documentation directly affected by behavior changes.
- Use concise, task-oriented wording and valid Markdown.

## Validation and Delivery

- Before completion, verify that tests, imports, and any relevant formatting or linting pass.
- Prefer existing project scripts and configured tools over introducing new tooling.
- Do not reformat unrelated files or make unrelated dependency upgrades.
- Check the final diff for accidental generated files, secrets, debugging code, and unrelated changes.
- When a request cannot be completed or a validation result is uncertain, state that plainly instead of reporting success.

## Ownership and Path Expectations

- Treat `@Adithya-Meda` as the repository owner and primary maintainer.
- Apply implementation changes primarily under `src/**/*.py` and test changes under `tests/**/*.py`.
- Apply GitHub automation and policy changes under `.github/**`.
- Apply action interface changes to `action.yml` and matching user-facing documentation.
