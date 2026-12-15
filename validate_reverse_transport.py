"""Legacy reverse-transport validation placeholder.

This entry point never performed a solver calculation: its original draft used
constant zero currents as placeholders. Use run_reverse_transport_validation.py
for the implemented, solver-backed reverse-transport study instead.
"""


def validate_tat_effect():
    """Do not report invented tunneling-assisted current densities."""
    raise NotImplementedError(
        "TAT sensitivity validation was not implemented in this legacy script. "
        "Run run_reverse_transport_validation.py for solver-backed studies."
    )


if __name__ == "__main__":
    validate_tat_effect()
