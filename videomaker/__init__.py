"""CODM Video Maker - free, offline, one-click funny-moments editor."""
__version__ = "0.1.0"

from . import netfix as _netfix

_netfix.apply()  # IPv4 first: a broken IPv6 line must never freeze the app
