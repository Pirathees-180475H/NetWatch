"""Country and provider lookup with the free MaxMind GeoLite2 databases.

The files are optional. Without them NetWatch works, but shows no countries.
"""
import logging
from pathlib import Path

import geoip2.database
import geoip2.errors

from netwatch import paths

log = logging.getLogger(__name__)


class GeoLookup:
    def __init__(self):
        self._readers: dict[str, geoip2.database.Reader] = {}
        self._loaded: dict[str, tuple] = {}     # kind -> (path, modified time)
        self.problems: dict[str, str] = {}      # kind -> message for the user

    def configure(self, country_path: str, asn_path: str) -> bool:
        """(Re)open the files if a path or file changed. True = something changed."""
        folder = paths.data_dir() / "geoip"
        country = Path(country_path) if country_path else folder / "GeoLite2-Country.mmdb"
        asn = Path(asn_path) if asn_path else folder / "GeoLite2-ASN.mmdb"
        # Both lines must run, so no "or" between the calls.
        changed = [self._open("country", country, "Country"),
                   self._open("asn", asn, "ASN")]
        return any(changed)

    def _open(self, kind: str, path: Path, label: str) -> bool:
        try:
            stamp = (str(path), path.stat().st_mtime)
        except OSError:
            stamp = (str(path), None)
        if self._loaded.get(kind) == stamp:
            return False
        self._loaded[kind] = stamp
        old = self._readers.pop(kind, None)
        if old:
            old.close()
        self.problems.pop(kind, None)

        if stamp[1] is None:
            self.problems[kind] = f"GeoLite2 {label} file not found: {path}"
            return True
        try:
            reader = geoip2.database.Reader(str(path))
        except Exception as exc:
            self.problems[kind] = f"Cannot read {path}: {exc}"
            return True
        if label not in reader.metadata().database_type:
            self.problems[kind] = (f"{path} is a {reader.metadata().database_type} "
                                   f"file, not a {label} file")
            reader.close()
            return True
        self._readers[kind] = reader
        log.info("Loaded %s", path)
        return True

    def available(self) -> bool:
        return bool(self._readers)

    def lookup(self, ip: str) -> tuple[str | None, str | None]:
        """(country code, provider); None where unknown."""
        country = provider = None
        try:
            if "country" in self._readers:
                country = self._readers["country"].country(ip).country.iso_code
        except (geoip2.errors.AddressNotFoundError, ValueError):
            pass
        try:
            if "asn" in self._readers:
                provider = self._readers["asn"].asn(ip).autonomous_system_organization
        except (geoip2.errors.AddressNotFoundError, ValueError):
            pass
        return country, provider

    def close(self) -> None:
        for reader in self._readers.values():
            reader.close()
        self._readers.clear()
