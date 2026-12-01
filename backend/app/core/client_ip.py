"""Client IP address behind trusted reverse proxies.

``X-Forwarded-For`` is attacker-controlled unless it was written by a proxy we trust. The rule:

* If the TCP peer is **not** a trusted proxy, the peer address is the client. The header is ignored.
* If it is, walk ``X-Forwarded-For`` from the right (the entry appended by the nearest proxy),
  skipping trusted proxies; the first untrusted address is the client.

Trusted proxies come from ``RESOLVEAI_TRUSTED_PROXIES`` (IPs/CIDRs, e.g. the Next.js server).
Note: uvicorn itself rewrites the peer from ``X-Forwarded-For`` only when the peer is 127.0.0.1
(its ``--forwarded-allow-ips`` default), i.e. a process on the same host or container.
"""

from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network, ip_address

from fastapi import Request

Network = IPv4Network | IPv6Network


def parse_ip(value: str | None) -> IPv4Address | IPv6Address | None:
    """The address in ``value``, or None if it is empty or not an IP address."""
    if not value:
        return None
    try:
        return ip_address(value.strip())
    except ValueError:
        return None


def _trusted(address: IPv4Address | IPv6Address, networks: list[Network]) -> bool:
    return any(address in network for network in networks)


def resolve_client_ip(
    peer: str | None, forwarded_for: str | None, trusted: list[Network]
) -> str | None:
    peer_address = parse_ip(peer)
    if peer_address is None:
        return None
    if not trusted or not _trusted(peer_address, trusted) or not forwarded_for:
        return str(peer_address)
    for hop in reversed(forwarded_for.split(",")):
        address = parse_ip(hop)
        if address is None:
            return None  # malformed chain: do not guess
        if not _trusted(address, trusted):
            return str(address)
    return str(peer_address)  # everything was a trusted proxy


def client_ip(request: Request, trusted: list[Network]) -> str | None:
    peer = request.client.host if request.client else None
    return resolve_client_ip(peer, request.headers.get("x-forwarded-for"), trusted)
