# Code-scanning triage

## CLI startup tests: `py/call-to-non-callable`

Alerts [679](https://github.com/sblisesivdin/aestimo/security/code-scanning/679)
and [680](https://github.com/sblisesivdin/aestimo/security/code-scanning/680)
flag the two `aestimo.main(...)` calls in `examples/test_cli_startup.py` with
`Call to a non-callable of builtin-class module.` The
[diagnostic run](https://github.com/sblisesivdin/aestimo/actions/runs/50506835452)
records these messages. The same findings originally appeared as alerts 554 and
555; GitHub assigned new numbers after the test-isolation change moved the calls.
Track the rule and call sites as well as the alert numbers.

At runtime, the checkout test imports the top-level `aestimo.py`, whose `main`
attribute is a function. The wheel also installs this file as a Python module;
`pyproject.toml` declares the console entry point as `aestimo:main`. The test
calls that function twice, verifies both return statuses and checks that the
plot flag is reset between calls. The installed-package check exercises the
console launcher separately.

The static result instead identifies the attribute as a module. The repository
also contains a legacy package initializer (`__init__.py`) and a legacy script
(`main.py`); this overlapping layout is the likely source of the resolution
ambiguity. The exact analyzer resolution path has not been established.

These two findings are classified as false positives for the supported checkout
and wheel workflows. They remain open and are not suppressed. Retain the direct
function calls in the tests and the legacy files for compatibility; revisit this
classification if the packaging or imports change. This classification does not
cover importing the checkout itself as a package from its parent directory.
