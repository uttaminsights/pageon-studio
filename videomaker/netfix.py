"""Make Python's internet calls robust when the home connection's IPv6 is broken.

Browsers quietly fall back to IPv4 when IPv6 doesn't work; plain Python does not - it waits ~20 s
on every IPv6 address first (YouTube's API has 8 of them), so the app looked frozen/empty.
Here we simply try IPv4 addresses first (IPv6 is still used if there is no IPv4 at all).
"""
from __future__ import annotations

import socket

_orig = socket.getaddrinfo


def _ipv4_first(*args, **kwargs):
    res = _orig(*args, **kwargs)
    return sorted(res, key=lambda r: 0 if r[0] == socket.AF_INET else 1)


def apply() -> None:
    if socket.getaddrinfo is not _ipv4_first:
        socket.getaddrinfo = _ipv4_first
