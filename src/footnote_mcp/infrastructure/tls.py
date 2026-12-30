"""CA bundle selection for curl_cffi requests.

curl_cffi's type stub narrows ``verify`` to ``bool | None``, but libcurl also
accepts a path to a CA bundle. Passing certifi's path explicitly matters on
macOS with uv or Homebrew Pythons, where libcurl otherwise fails with
"unable to get local issuer certificate (60)".
"""

from __future__ import annotations

from typing import Any

import certifi

CA_VERIFY: Any = certifi.where()

__all__ = ["CA_VERIFY"]
