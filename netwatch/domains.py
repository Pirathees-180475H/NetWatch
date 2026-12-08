"""Groups host names and IP addresses into something readable."""
import ipaddress
from functools import lru_cache

# In "bbc.co.uk" the owner's name is the third part from the end, not the second.
_SECOND_LEVEL = {"co", "com", "net", "org", "gov", "edu", "ac", "or", "ne", "go"}


# One owner, many separate services: "teams.microsoft.com" says more than
# "microsoft.com", so these keep one extra part.
_MANY_SERVICES = {"microsoft.com", "live.com", "office.com", "google.com", "apple.com",
                  "icloud.com", "yahoo.com", "amazon.com"}


UNKNOWN = "Unknown destination"     # e.g. imported Windows history


# The screens ask for the same names again and again, so answers are remembered.
@lru_cache(50_000)
def site(domain: str) -> str:
    """rr4---sn-abc.googlevideo.com -> googlevideo.com"""
    parts = domain.strip(".").lower().split(".")
    if len(parts) <= 2:
        return ".".join(parts)
    keep = 3 if len(parts[-1]) == 2 and parts[-2] in _SECOND_LEVEL else 2
    if ".".join(parts[-keep:]) in _MANY_SERVICES and parts[-keep - 1] != "www":
        keep += 1
    return ".".join(parts[-keep:])


@lru_cache(50_000)
def unnamed_group(ip: str) -> str:
    """104.18.3.4 -> "104.18.x.x": one row for nearby addresses without a name."""
    if ip == "0.0.0.0":
        return UNKNOWN
    address = ipaddress.ip_address(ip)
    if address.version == 4:
        return ".".join(ip.split(".")[:2]) + ".x.x"
    return ":".join(f"{int(p, 16):x}" for p in address.exploded.split(":")[:2]) + ":…"


@lru_cache(50_000)
def subnet(ip: str) -> str:
    """The block of addresses an IP belongs to, e.g. 142.250.4.0/24."""
    bits = 24 if ipaddress.ip_address(ip).version == 4 else 48
    return str(ipaddress.ip_network(f"{ip}/{bits}", strict=False))
