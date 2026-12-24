"""Load browser cookie databases for authorized TikTok sessions."""

from __future__ import annotations

import http.cookiejar
from pathlib import Path
from typing import Any

from tikstractormf._internal.cookies.firefox import _load_firefox_direct as _load_firefox_direct

# Canonical Brave profile directories under ~/.config/BraveSoftware.
# Aliases are shared by the Flatpak layout and browser_cookie3 loaders so the
# two paths cannot drift; the legacy "Brave-Beta" name is a fallback only.
_BRAVE_PROFILE_DIRS: dict[str, tuple[str, ...]] = {
    "brave": ("Brave-Browser",),
    "brave-browser": ("Brave-Browser",),
    "brave-origin": ("Brave-Origin",),
    "brave-origin-beta": ("Brave-Origin-Beta",),
    "brave-origin-nightly": ("Brave-Origin-Nightly",),
    "brave-beta": ("Brave-Browser-Beta", "Brave-Beta"),
    "brave-nightly": ("Brave-Browser-Nightly",),
}


def _load_brave_profile(
    profile_dir: str | tuple[str, ...], domain: str, browser_cookie3: Any
) -> Any:
    """Read cookies from a specific Brave profile (Origin, Beta, Nightly).

    ``browser_cookie3.brave()`` only resolves the default ``Brave-Browser``
    profile, so a live session kept in ``Brave-Origin`` is invisible to it. The
    ``Brave`` class takes explicit paths, which is what this uses; the
    ``Local State`` file next to it holds the encryption key.
    """
    directories = (profile_dir,) if isinstance(profile_dir, str) else profile_dir
    base = Path.home() / ".config" / "BraveSoftware"
    cookie_file: Path | None = None
    profile_root: Path | None = None
    for name in directories:
        root = base / name
        for candidate in (root / "Default" / "Cookies", root / "Cookies"):
            if candidate.is_file():
                cookie_file = candidate
                profile_root = root
                break
        if cookie_file is not None:
            break
    if cookie_file is None or profile_root is None:
        expected = base / directories[0] / "Default" / "Cookies"
        raise FileNotFoundError(
            f"no Brave profile at {expected}. "
            f"Is '{directories[0]}' installed, or is this a non-Linux layout?"
        )
    return browser_cookie3.Brave(
        str(cookie_file),
        domain_name=domain,
        key_file=str(profile_root / "Local State"),
    ).load()


def _brave_variant(
    profile_dir: str | tuple[str, ...], browser_cookie3: Any
) -> Any:
    """Build a loader bound to one or more Brave profile directories."""
    return lambda domain: _load_brave_profile(profile_dir, domain, browser_cookie3)


# Flatpak application ids for browsers that ship as sandboxes.
_FLATPAK_IDS = {
    "brave": "com.brave.Browser",
    "brave-browser": "com.brave.Browser",
    "brave-origin": "com.brave.Browser",
    "brave-origin-beta": "com.brave.Browser",
    "brave-origin-nightly": "com.brave.Browser",
    "brave-beta": "com.brave.Browser",
    "brave-nightly": "com.brave.Browser",
    "chrome": "com.google.Chrome",
    "chromium": "org.chromium.Chromium",
    "edge": "com.microsoft.Edge",
    "vivaldi": "com.vivaldi.Vivaldi",
    "opera": "com.opera.Opera",
}


def _flatpak_profile_dir(browser: str) -> Path | None:
    """Return the Flatpak profile root for `browser`, or None if not installed
    as a Flatpak."""
    app_id = _FLATPAK_IDS.get(browser.lower())
    if app_id is None:
        return None
    home = Path.home()
    base = home / ".var" / "app" / app_id / "config"
    # Brave keeps per-channel directories; share the canonical map with the
    # non-Flatpak loaders.
    rel_map = {
        **{
            alias: f"BraveSoftware/{dirs[0]}"
            for alias, dirs in _BRAVE_PROFILE_DIRS.items()
        },
        "chrome": "google-chrome",
        "chromium": "chromium",
        "edge": "microsoft-edge",
        "vivaldi": "vivaldi",
        "opera": "opera",
    }
    rel = rel_map.get(browser.lower())
    if rel is None:
        return None
    root = base / rel
    if not root.is_dir():
        return None
    return root


def _is_flatpak_browser(browser: str) -> bool:
    return _flatpak_profile_dir(browser) is not None


def _decrypt_chromium_value(
    encrypted: bytes, key: bytes, host: str
) -> str | None:
    """Decrypt a Chromium v10/v11 cookie value. Returns None on failure."""
    if not encrypted or len(encrypted) < 4:
        return None
    prefix = encrypted[:3]
    if prefix not in (b"v10", b"v11", b"v12"):
        # Unencrypted (old) value.
        try:
            return encrypted.decode("utf-8", errors="replace")
        except Exception:
            return None
    body = encrypted[3:]
    if len(body) < 16:
        return None
    try:
        from Cryptodome.Cipher import AES
    except Exception:
        try:
            from Crypto.Cipher import AES  # type: ignore
        except Exception:
            return None
    iv = b" " * 16
    try:
        cipher = AES.new(key, AES.MODE_CBC, iv)
        padded = cipher.decrypt(body)
    except Exception:
        return None
    # PKCS#7 unpad, validated.
    if not padded:
        return None
    pad = padded[-1]
    if pad < 1 or pad > 16 or padded[-pad:] != bytes([pad]) * pad:
        return None
    plain = padded[:-pad]
    # Schema >=24 prefixes a SHA-256(host) domain hash; strip if it matches.
    import hashlib

    host_hash = hashlib.sha256(host.encode()).digest()[:32]
    if len(plain) >= 32 and plain[:32] == host_hash[:32]:
        plain = plain[32:]
    try:
        return plain.decode("utf-8")
    except Exception:
        return None


def _chromium_key_from_secret_service(apps: list[str]) -> bytes | None:
    """Try to recover the safe-storage key via secret-tool for one of `apps`."""
    import subprocess

    for app in apps:
        for schema in ("chrome_libsecret_os_crypt_password_v2", None):
            cmd = ["secret-tool", "lookup"]
            if schema:
                cmd += ["xdg:schema", schema, "application", app]
            else:
                cmd += ["application", app]
            try:
                out = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=5
                )
            except Exception:
                continue
            if out.returncode == 0 and out.stdout:
                pw = out.stdout.rstrip("\n")
                if pw:
                    import hashlib

                    key = hashlib.pbkdf2_hmac(
                        "sha1", pw.encode(), b"saltysalt", 1, dklen=16
                    )
                    return key
    # Empty key (KWallet race) fallback.
    import hashlib

    return hashlib.pbkdf2_hmac("sha1", b"", b"saltysalt", 1, dklen=16)


def _load_flatpak_chromium(browser: str, domain: str) -> http.cookiejar.CookieJar | None:
    """Read cookies directly from a Flatpak browser's SQLite DB.

    browser_cookie3 cannot be used here because it tries to load the Flatpak's
    runtime Python (libpython3.14.so.1.0), which is not visible to the host.
    """
    import sqlite3

    root = _flatpak_profile_dir(browser)
    if root is None:
        return None

    # Find the Cookies DB. Brave keeps per-profile subdirs.
    db_path = None
    for cand in (
        root / "Default" / "Cookies",
        root / "Cookies",
    ):
        if cand.is_file():
            db_path = cand
            break
    if db_path is None:
        # Search one level.
        for p in root.rglob("Cookies"):
            db_path = p
            break
    if db_path is None:
        return None

    # Secret Service app attributes to try.
    app_candidates = {
        "brave": ["brave", "brave-origin"],
        "brave-browser": ["brave", "brave-origin"],
        "brave-origin": ["brave", "brave-origin"],
        "brave-origin-beta": ["brave", "brave-origin"],
        "brave-origin-nightly": ["brave", "brave-origin"],
        "brave-beta": ["brave", "brave-origin"],
        "brave-nightly": ["brave", "brave-origin"],
        "chrome": ["chrome", "chromium"],
        "chromium": ["chromium", "chrome"],
        "edge": ["microsoft-edge", "chrome"],
        "vivaldi": ["vivaldi", "chrome"],
        "opera": ["opera", "chrome"],
    }.get(browser, ["chrome"])

    key = _chromium_key_from_secret_service(app_candidates)
    if key is None:
        return None

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except Exception:
        return None
    rows = []
    try:
        cur = conn.execute(
            "SELECT host_key, name, value, path, expires_utc, is_secure, "
            "is_httponly, encrypted_value FROM cookies"
        )
        rows = cur.fetchall()
    except Exception:
        conn.close()
        return None
    conn.close()

    # Filter to the requested domain.
    def _host_matches(host_key: str) -> bool:
        hk = host_key.lstrip(".")
        target = domain.lstrip(".")
        return hk == target or hk.endswith("." + target) or target.endswith("." + hk)

    jar = http.cookiejar.CookieJar()
    for host_key, name, value, path, expires_utc, is_secure, is_httponly, enc in rows:
        if not _host_matches(host_key or ""):
            continue
        # Decrypt if needed.
        if value:
            cookie_value = value
        else:
            dec = _decrypt_chromium_value(enc or b"", key, host_key or "")
            if dec is None:
                continue
            cookie_value = dec
        # expires_utc is microseconds since 1601.
        if expires_utc and expires_utc > 0:
            expires = expires_utc / 1_000_000 - 11644473600
        else:
            expires = None
        initial_dot = (host_key or "").startswith(".")
        try:
            ck = http.cookiejar.Cookie(
                version=0,
                name=name,
                value=cookie_value,
                port=None,
                port_specified=False,
                domain=host_key,
                domain_specified=True,
                domain_initial_dot=initial_dot,
                path=path or "/",
                path_specified=True,
                secure=bool(is_secure),
                expires=expires,
                discard=expires is None,
                comment=None,
                comment_url=None,
                rest={"HttpOnly": ""} if is_httponly else {},
            )
            jar.set_cookie(ck)
        except Exception:
            continue
    return jar


def load_from_browser(browser: str, *, domain: str = "tiktok.com") -> http.cookiejar.CookieJar:
    """Load cookies directly from the browser (brave/chrome/firefox)
    like gallery-dl --cookies-from-browser.

    Direct Firefox reads copy the cookie DB to a private 0600 temporary file
    created with ``tempfile.mkstemp`` and remove it after reading; Flatpak
    Chromium reads open the DB read-only. Third-party ``browser_cookie3``
    loaders may still use their own temporary files.
    """
    b = browser.lower()

    # Firefox: read directly from cookies.sqlite (unencrypted) instead of
    # browser_cookie3, which sometimes fails to find the profile directory.
    # This path must not require browser_cookie3 to be installed.
    if b in ("firefox", "firefox-esr", "firefox-nightly"):
        firefox_jar = _load_firefox_direct(domain)
        if firefox_jar is not None and len(firefox_jar) > 0:
            return firefox_jar
        # Fall through to browser_cookie3 if direct read found nothing.

    # Flatpak browsers: browser_cookie3 cannot read them because their runtime
    # Python is not visible to the host (libpython3.14.so.1.0 missing). Read
    # the cookie DB directly instead; this also avoids requiring the package.
    if _is_flatpak_browser(b):
        flatpak_jar = _load_flatpak_chromium(b, domain)
        if flatpak_jar is not None:
            return flatpak_jar
        raise ValueError(
            f"could not read cookies from Flatpak browser '{browser}'. "
            "Export cookies.txt manually (ElDevoraCucas) or use scrapmf's "
            "cookie capture (Configuration -> Cookie profiles)."
        )

    try:
        import browser_cookie3  # type: ignore
    except ImportError as e:
        raise ImportError(
            "browser-cookie3 not installed. "
            "Install with: pip install tikstractormf "
            "(browser-cookie3 is a core dependency) or pip install browser-cookie3"
        ) from e

    # Brave ships several independent profiles under the same config root, and
    # browser_cookie3 only has a shortcut for the default one:
    #
    #   browser_cookie3.brave()  ->  BraveSoftware/Brave-Browser   (the *stale* one)
    #
    # A user whose live session lives in Brave-Origin therefore gets an old jar
    # without any sign of it. The class accepts explicit paths, so each variant
    # is pointed at its own profile directory.
    loaders = {
        "brave": lambda d: browser_cookie3.brave(domain_name=d),
        "brave-browser": lambda d: browser_cookie3.brave(domain_name=d),
        "brave-origin": _brave_variant(_BRAVE_PROFILE_DIRS["brave-origin"], browser_cookie3),
        "brave-origin-beta": _brave_variant(
            _BRAVE_PROFILE_DIRS["brave-origin-beta"], browser_cookie3
        ),
        "brave-origin-nightly": _brave_variant(
            _BRAVE_PROFILE_DIRS["brave-origin-nightly"], browser_cookie3
        ),
        "brave-nightly": _brave_variant(_BRAVE_PROFILE_DIRS["brave-nightly"], browser_cookie3),
        "brave-beta": _brave_variant(_BRAVE_PROFILE_DIRS["brave-beta"], browser_cookie3),
        "chrome": lambda d: browser_cookie3.chrome(domain_name=d),
        "chromium": lambda d: browser_cookie3.chromium(domain_name=d),
        "firefox": lambda d: browser_cookie3.firefox(domain_name=d),
        "firefox-esr": lambda d: browser_cookie3.firefox(domain_name=d),
        "firefox-nightly": lambda d: browser_cookie3.firefox(domain_name=d),
        "edge": lambda d: browser_cookie3.edge(domain_name=d),
        "opera": lambda d: browser_cookie3.opera(domain_name=d),
        "vivaldi": lambda d: browser_cookie3.vivaldi(domain_name=d),
    }
    loader = loaders.get(b)
    if loader is None:
        raise ValueError(
            f"unsupported browser: {browser} (use {'|'.join(sorted(loaders))})"
        )
    jar: http.cookiejar.CookieJar = loader(domain)

    return jar
