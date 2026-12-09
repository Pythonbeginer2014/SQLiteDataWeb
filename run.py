import sys

import uvicorn
from datasette.cli import cli

# Silence Uvicorn INFO & HTTP access logs across Datasette 0.65.x and 1.0+
_original_config_init = uvicorn.Config.__init__


def _quiet_config_init(self, *args, **kwargs):
    kwargs["log_level"] = "warning"
    kwargs["access_log"] = False
    return _original_config_init(self, *args, **kwargs)


uvicorn.Config.__init__ = _quiet_config_init

# Default Datasette launch arguments
DEFAULT_ARGS = [
    "serve",
    "--host", "0.0.0.0",
    "--port", "8001",
    "--template-dir", "templates",
    "--plugins-dir", "plugins",
    "--static", "static:static",
    "--internal", "internal.db",
    "--default-deny"
]

if __name__ == "__main__":
    print("Starting Datasette on http://0.0.0.0:8001 (warnings/errors only)...")
    # Uses DEFAULT_ARGS unless you manually pass extra CLI flags
    args = sys.argv[1:] if len(sys.argv) > 1 else DEFAULT_ARGS
    sys.exit(cli(args))
