import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

try:
    from fasthttp._core import (
        check_redirect_url as _rs_check_redirect_url,  # type: ignore
    )
    from fasthttp._core import is_private_ip as _rs_is_private_ip  # type: ignore

    _RUST = True
except ImportError:
    _RUST = False

PRIVATE_RANGES = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
]


@dataclass
class RedirectConfig:
    max_hops: int = 10
    block_file_protocol: bool = True
    block_internal_ips: bool = True
    block_javascript: bool = True
    allow_http_downgrade: bool = False


class RedirectProtection:
    def __init__(self, config: RedirectConfig | None = None) -> None:
        self._config = config or RedirectConfig()
        self._redirect_count = 0

    def reset(self) -> None:
        self._redirect_count = 0

    def check_redirect(
        self,
        original_url: str,
        redirect_url: str,
        original_method: str = "GET",  # noqa: ARG002
        *,
        hop: int | None = None,
    ) -> tuple[bool, str | None]:
        # `hop` is the redirect number within one request. Without it, fall back to
        # the counter shared by all calls (until `reset()`).
        if hop is None:
            self._redirect_count += 1
            hop = self._redirect_count

        if _RUST:
            url_check = _rs_check_redirect_url(  # type: ignore[possibly-unbound]
                original_url,
                redirect_url,
                hop,
                self._config.max_hops,
                self._config.block_file_protocol,
                self._config.block_javascript,
                self._config.allow_http_downgrade,
            )
            if not url_check[0]:
                return url_check
            if self._config.block_internal_ips:
                return self._check_internal_destination(redirect_url)
            return True, None

        if hop > self._config.max_hops:
            return False, f"Too many redirects (max: {self._config.max_hops})"

        parsed = urlparse(redirect_url)
        scheme = parsed.scheme.lower()

        if self._config.block_file_protocol and scheme == "file":
            return False, "Redirect to file:// protocol is blocked"

        if self._config.block_javascript and scheme in ("javascript", "data"):
            return False, f"Redirect to {scheme}:// protocol is blocked"

        if scheme == "http" and self._config.allow_http_downgrade:
            original_parsed = urlparse(original_url)
            if original_parsed.scheme.lower() == "https":
                return False, "HTTP downgrade not allowed (HTTPS -> HTTP)"

        if self._config.block_internal_ips:
            ip_check = self._check_internal_destination(redirect_url)
            if not ip_check[0]:
                return ip_check

        return True, None

    def _check_internal_destination(self, url: str) -> tuple[bool, str | None]:
        parsed = urlparse(url)
        hostname = parsed.hostname

        if not hostname:
            return True, None

        try:
            ip_str = socket.gethostbyname(hostname)

            if _RUST:
                if _rs_is_private_ip(ip_str):
                    return False, f"Redirect to private/internal IP: {ip_str}"
            else:
                ip = ipaddress.ip_address(ip_str)
                if ip.is_loopback:
                    return False, f"Redirect to loopback IP: {ip}"
                if ip.is_link_local:
                    return False, f"Redirect to link-local IP: {ip}"
                for network in PRIVATE_RANGES:
                    if ip in network:
                        return False, f"Redirect to private IP: {ip} ({network})"

        except socket.gaierror:
            pass
        except Exception:  # noqa: S110, BLE001
            pass

        return True, None

    def should_follow_redirect(
        self, original_scheme: str, redirect_scheme: str
    ) -> tuple[bool, str | None]:
        if (
            original_scheme == "https"
            and redirect_scheme == "http"
            and not self._config.allow_http_downgrade
        ):
            return False, "HTTPS -> HTTP downgrade blocked"
        return True, None
