"""Compatibility entry point for the official-core migration installer.

Use --backup with a completed private backup. This retired entry point no
longer installs or updates the former Python/Shell plugin branch.
"""

from install_official_core_clients import main

if __name__ == "__main__":
    main()
