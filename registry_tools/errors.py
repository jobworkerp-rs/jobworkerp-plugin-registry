"""The error every tool raises for a refused input or a failed step.

The command line entry points catch only this class, so a bug still shows a
traceback instead of passing as "verification failed".
"""


class RegistryToolError(Exception):
    pass
