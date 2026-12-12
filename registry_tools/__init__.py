"""Tools for the jobworkerp plugin registry.

Only the Python standard library may be used here: the manifest action runs
inside plugin release jobs that hold write and signing permissions, so it must
not fetch third-party code.
"""
