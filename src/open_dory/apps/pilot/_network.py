"""Local route inference only; never changes interfaces or sends probe traffic."""

import ipaddress
import socket


def select_address(requested: str) -> tuple[str, str]:
    """Reevaluate the OS route each attempt; explicit IPv4 takes precedence.

    UDP connect selects a local route without sending a datagram. This is routing
    inference, NOT evidence that Dory is reachable or that video binds this NIC.
    Avoid silently using an internet default route when Dory Wi-Fi is absent.
    """
    if requested != "auto":
        explicit = ipaddress.IPv4Address(requested)
        if explicit.is_multicast or explicit.is_loopback or explicit.is_link_local:
            raise ValueError("choose a usable local IPv4 address or auto")
        return str(explicit), "explicit override (wildcard delegates routing to OS)"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect(("192.168.1.1", 40000))
        address = str(sock.getsockname()[0])
    if ipaddress.IPv4Address(address) not in ipaddress.IPv4Network("192.168.1.0/24"):
        raise OSError(
            "No Dory-subnet route: connect either adapter to Dory Wi-Fi, "
            "then Retry Connection; or set --bind-address explicitly"
        )
    return address, "OS route inference to 192.168.1.1 (not reachability proof)"
