"""H3 Story API keys: one per host, kept in a ComfyUI system user folder that is never served over HTTP."""

import ipaddress
import json
import os
import socket
from urllib.parse import urlsplit

import folder_paths

FOLDER = "h3c_story"
MAX_KEY_LENGTH = 4096
BAD_URL = "Enter a base URL that starts with http:// or https://."
BLOCKED_URL = "The base URL points to a blocked network address."
PRIVATE_BLOCKED_URL = "Private or loopback base URLs are disabled in this deployment."
PRIVATE_NETWORKS = [ipaddress.ip_network(network) for network in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
    "::1/128", "fc00::/7")]
BLOCKED_NETWORKS = tuple(ipaddress.ip_network(network) for network in (
    "0.0.0.0/8", "169.254.0.0/16", "224.0.0.0/4", "240.0.0.0/4",
    "::/128", "fe80::/10", "fd00:ec2::254/128", "ff00::/8"))


def private_outbound_allowed():
    """Whether loopback and private-network outbound targets are permitted (default True).

    Set H3C_BLOCK_PRIVATE_OUTBOUND=1 in hosted cloud deployments to disallow local/LAN targets.
    """
    raw = os.environ.get("H3C_BLOCK_PRIVATE_OUTBOUND", "").strip().lower()
    return raw not in ("1", "true", "yes", "on")


def _allow_private(allow_private):
    return private_outbound_allowed() if allow_private is None else bool(allow_private)


def _is_localhost_name(host):
    lowered = (host or "").strip().lower().rstrip(".")
    return lowered == "localhost" or lowered.endswith(".localhost")


def _parse_ip(host):
    """Parse `host` as an IPv4/IPv6 address (stripping brackets/zone IDs and unwrapping IPv4-mapped IPv6)."""
    if not isinstance(host, str):
        return None
    cleaned = host.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0]
    if not cleaned:
        return None
    try:
        address = ipaddress.ip_address(cleaned)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _is_blocked_ip(address):
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if any(address in network for network in BLOCKED_NETWORKS):
        return True
    if address.is_link_local or address.is_multicast or address.is_unspecified:
        return True
    return bool(address.is_reserved and not address.is_loopback)


def _is_private_ip(address):
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return address.is_loopback or address.is_private or any(address in network for network in PRIVATE_NETWORKS)


def validate_ip_address(address, *, allow_private=None):
    """Raise ValueError if `address` is in a blocked IP range (or private/loopback when disallowed)."""
    parsed = _parse_ip(address) if isinstance(address, str) else address
    if parsed is None:
        raise ValueError(BAD_URL)
    if _is_blocked_ip(parsed):
        raise ValueError(BLOCKED_URL)
    if not _allow_private(allow_private) and _is_private_ip(parsed):
        raise ValueError(PRIVATE_BLOCKED_URL)
    return parsed


def _split_url(base_url):
    try:
        parts = urlsplit(str(base_url).strip())
        port = parts.port
    except ValueError:
        raise ValueError(BAD_URL) from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(BAD_URL)
    return parts, scheme, parts.hostname.lower(), port


def host_of(base_url, *, allow_private=None):
    """The lowercase host of `base_url`, with ":port" when the URL names one; raises ValueError for invalid or blocked URLs."""
    _, _, hostname, port = _split_url(base_url)
    address = _parse_ip(hostname)
    if address is not None:
        validate_ip_address(address, allow_private=allow_private)
    elif not _allow_private(allow_private) and _is_localhost_name(hostname):
        raise ValueError(PRIVATE_BLOCKED_URL)
    host = f"[{hostname}]" if ":" in hostname else hostname
    return host if port is None else f"{host}:{port}"


def validate_outbound_url(base_url, *, resolve_dns=True, allow_private=None):
    """Validate `base_url` against scheme, literal IP, and DNS-resolved IP restrictions; returns normalized host[:port]."""
    _, scheme, hostname, port = _split_url(base_url)
    host = host_of(base_url, allow_private=allow_private)
    if resolve_dns and _parse_ip(hostname) is None:
        effective_port = port if port is not None else (443 if scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(hostname, effective_port, type=socket.SOCK_STREAM)
        except OSError:
            infos = ()
        for info in infos:
            sockaddr = info[4]
            if sockaddr:
                resolved = _parse_ip(sockaddr[0])
                if resolved is not None:
                    validate_ip_address(resolved, allow_private=allow_private)
    return host


def outbound_connector(*, allow_private=None):
    """Return an aiohttp.TCPConnector that validates every resolved IP immediately before connecting."""
    import aiohttp
    from aiohttp.abc import AbstractResolver
    from aiohttp.resolver import DefaultResolver

    class _ValidatingResolver(AbstractResolver):
        def __init__(self, inner=None):
            self._inner = inner or DefaultResolver()

        async def resolve(self, host, port=0, family=socket.AF_UNSPEC):
            literal = _parse_ip(host)
            if literal is not None:
                validate_ip_address(literal, allow_private=allow_private)
            elif not _allow_private(allow_private) and _is_localhost_name(host):
                raise ValueError(PRIVATE_BLOCKED_URL)
            results = await self._inner.resolve(host, port, family)
            for item in results:
                resolved = _parse_ip(item.get("host", ""))
                if resolved is None:
                    raise ValueError(BLOCKED_URL)
                validate_ip_address(resolved, allow_private=allow_private)
            return results

        async def close(self):
            await self._inner.close()

    return aiohttp.TCPConnector(resolver=_ValidatingResolver(), use_dns_cache=False)


def _path():
    return os.path.join(folder_paths.get_system_user_directory(FOLDER), "keys.json")


def _load():
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {host: key for host, key in data.items() if isinstance(host, str) and isinstance(key, str)}


def hosts():
    """The hosts that have a saved key."""
    return sorted(_load())


def save(base_url, key):
    """Saves `key` for the host of `base_url`, or forgets that host's key when `key` is empty; returns hosts()."""
    host = host_of(base_url)
    key = str(key or "").strip()
    if len(key) > MAX_KEY_LENGTH:
        raise ValueError(f"The key is longer than {MAX_KEY_LENGTH} characters.")
    keys = _load()
    if key:
        keys[host] = key
    else:
        keys.pop(host, None)
    path = _path()
    dir_path = os.path.dirname(path)
    tmp_path = path + ".tmp"
    os.makedirs(dir_path, mode=0o700, exist_ok=True)
    if os.name == "posix":
        os.chmod(dir_path, 0o700)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp_path, flags, 0o600)
    try:
        if os.name == "posix":
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
            else:
                os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            fd = None
            json.dump(keys, f)
        if os.name == "posix":
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except BaseException:
        if fd is not None:
            os.close(fd)
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return sorted(keys)


def may_send(base_url):
    """Whether a key may go to `base_url`: over https, or over http to this machine or a private address."""
    parts = urlsplit(str(base_url).strip())
    host = (parts.hostname or "").lower()
    if not host:
        return False
    address = _parse_ip(host)
    if address is not None and _is_blocked_ip(address):
        return False
    if parts.scheme.lower() == "https":
        return True
    if _is_localhost_name(host):
        return True
    if address is None:
        return False
    return any(address in network for network in PRIVATE_NETWORKS)


def key_for(base_url):
    """The key to send to `base_url`, or None when its host has none; raises ValueError when the connection isn't
    safe for it."""
    host = host_of(base_url)
    key = _load().get(host)
    if key is not None and not may_send(base_url):
        raise ValueError(f"Use https for {host}, or a private network address, to send its key.")
    return key
