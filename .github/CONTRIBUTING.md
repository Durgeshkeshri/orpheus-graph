# Contributing

## Development setup

Use Python 3.11 or later and install the development dependencies.

```bash
python -m pip install -e ".[dev]"
pytest
ruff check src tests examples
mypy src
```

## Changes

- Add tests for behavior changes and bug fixes.
- Keep the core free of runtime dependencies. Put integrations behind optional extras.
- Preserve the public API where possible. Document breaking changes in the pull request.
- Explain non-obvious constraints in comments. Keep examples and docstrings consistent with the implementation.
- Run the checks above before opening a pull request.

## Releases

Use a version tag in the form `vX.Y.Z` and update the version in `pyproject.toml` for each release.
