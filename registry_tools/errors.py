"""The error every tool raises for a refused input or a failed step.

The command line entry points catch only this class, so a bug still shows a
traceback instead of passing as "verification failed".
"""


import sys


class RegistryToolError(Exception):
    pass


def fail(error: object) -> int:
    """Prints `error` for a command line entry point and returns its exit code."""
    print(f"error: {error}", file=sys.stderr)
    return 1
