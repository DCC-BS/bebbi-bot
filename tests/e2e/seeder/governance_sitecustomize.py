"""sitecustomize for the e2e stack: installs only the governance manager into upstream's slim image.

Mounted with image/site-packages/bebbi_bot_governance/ and post_import_hooks.py by compose.yml; the image's own
sitecustomize (image/site-packages/sitecustomize.py) installs it the same way.
"""

from post_import_hooks import when_imported  # ty: ignore[unresolved-import]


def _install(main) -> None:
    from bebbi_bot_governance.hook import install_governance_hook

    install_governance_hook(main)


when_imported("open_webui.main", _install)
