"""Run the full regression suite with a process-local Python network guard."""
from ipaddress import ip_address
from pathlib import Path
import socket
import sys


def require_loopback(host):
    if host == "localhost":
        return
    try:
        if ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise PermissionError("Laboratory regression suite attempted non-loopback networking")


def restrict_network(event, arguments):
    if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
        require_loopback(arguments[0])
    if event in ("socket.connect", "socket.sendto") and arguments[0].family in (
        socket.AF_INET,
        socket.AF_INET6,
    ):
        require_loopback(arguments[1][0])


if __name__ == "__main__":
    sys.addaudithook(restrict_network)
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    import pytest

    raise SystemExit(pytest.main(["-ra", "-p", "no:cacheprovider"]))
