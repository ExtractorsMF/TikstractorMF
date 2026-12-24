"""Compatibility imports for cookies and browser authentication.

Callers can keep importing from ``tikstractormf.auth``; implementation lives
in focused modules without changing the cookie or browser selection behavior.
"""

from tikstractormf._internal.cookies.browser import _brave_variant as _brave_variant
from tikstractormf._internal.cookies.browser import (
    _chromium_key_from_secret_service as _chromium_key_from_secret_service,
)
from tikstractormf._internal.cookies.browser import (
    _decrypt_chromium_value as _decrypt_chromium_value,
)
from tikstractormf._internal.cookies.browser import _flatpak_profile_dir as _flatpak_profile_dir
from tikstractormf._internal.cookies.browser import _is_flatpak_browser as _is_flatpak_browser
from tikstractormf._internal.cookies.browser import _load_brave_profile as _load_brave_profile
from tikstractormf._internal.cookies.browser import _load_firefox_direct as _load_firefox_direct
from tikstractormf._internal.cookies.browser import (
    _load_flatpak_chromium as _load_flatpak_chromium,
)
from tikstractormf._internal.cookies.browser import load_from_browser as load_from_browser
from tikstractormf._internal.cookies.headers import (
    _CDN_FORWARD_COOKIE_NAMES as _CDN_FORWARD_COOKIE_NAMES,
)
from tikstractormf._internal.cookies.headers import (
    _TIKTOK_CDN_HOST_SUFFIXES as _TIKTOK_CDN_HOST_SUFFIXES,
)
from tikstractormf._internal.cookies.headers import cookie_header_for_url as cookie_header_for_url
from tikstractormf._internal.cookies.headers import get_csrf_token as get_csrf_token
from tikstractormf._internal.cookies.netscape import (
    _parse_netscape_lines as _parse_netscape_lines,
)
from tikstractormf._internal.cookies.netscape import (
    ensure_netscape_header as ensure_netscape_header,
)
from tikstractormf._internal.cookies.netscape import load_cookies_dict as load_cookies_dict
from tikstractormf._internal.cookies.netscape import (
    load_netscape_cookies as load_netscape_cookies,
)
