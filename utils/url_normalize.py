"""URL cleanup before saving, plus a looser key for spotting the same page saved twice."""

import re
from urllib.parse import unquote_plus, urlsplit, urlunsplit


def normalize_url(url: str) -> str:
    """Remove known share/tracking metadata without changing which resource a URL opens."""
    url = (url or "").strip()
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return url
    if parts.scheme not in {"http", "https"} or not host or parts.username is not None:
        return url

    # Hash routers, saved application state and decryption keys need their fragment.
    fragment = parts.fragment
    keep_fragment = (
        fragment.startswith(("/", "!"))
        or host in {"mega.nz", "mega.co.nz", "matrix.to"}
        or ("=" in fragment and ":~:" not in fragment)
    )
    if not keep_fragment:
        fragment = ""

    # Keep the encoding, order, duplicates and bare keys of the fields we retain.
    fields = [
        (unquote_plus(field.partition("=")[0]).lower(), field)
        for field in parts.query.split("&") if field
    ]
    keys = {key for key, _ in fields}
    if keys & {"signature", "sig", "x-amz-signature", "x-goog-signature", "_nc_sid"}:
        return url if fragment else url.partition("#")[0]

    junk = {"fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "_gl"}
    if host in {"x.com", "twitter.com", "mobile.twitter.com"} and "/status/" in parts.path:
        junk.update({"s", "t", "ref_src", "ref_url"})
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}:
        junk.update({"si", "feature"})
    if host in {"docs.google.com", "drive.google.com", "colab.research.google.com"}:
        junk.add("usp")
    if host in {"lwn.net", "ericjmichaud.com", "jessylin.com", "maxhodak.com"}:
        junk.update({"ref", "referrer", "curius"})
    if host == "www.ft.com":
        junk.add("sharetype")
    if host.endswith(".blogspot.com") or host == "ai.googleblog.com":
        junk.add("m")
    if host == "busy.bar":
        junk.add("hn")

    # Substack share links also appear on publications' custom domains.
    substack_share = (
        host in {"substack.com", "open.substack.com", "www.thonking.ai", "www.transformernews.ai"}
        or host.endswith(".substack.com")
        or bool(keys & {"publication_id", "triedredirect", "showwelcomeonshare", "hide_intro_popup"})
    )
    if substack_share and ("/p/" in parts.path or "/inbox/post/" in parts.path):
        junk.update({"publication_id", "post_id", "isfreemail", "r", "triedredirect",
                     "showwelcomeonshare", "hide_intro_popup", "_src_ref", "sd"})

    query = "&".join(raw for key, raw in fields if key not in junk and not key.startswith("utm_"))
    authority = parts.netloc.lower() if "%" not in parts.netloc else parts.netloc
    if (parts.scheme, port) in {("http", 80), ("https", 443)}:
        authority = authority.rsplit(":", 1)[0]
    return urlunsplit((parts.scheme, authority, parts.path or "/", query, fragment))


_ARXIV_ID = re.compile(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?(?:\.pdf)?", re.I)


def dedup_key(url: str) -> str:
    """Same page despite http/https, www., a trailing slash, or arXiv abs/pdf/version variants."""
    clean = normalize_url(url)
    m = _ARXIV_ID.search(clean)
    if m:
        return f"arxiv:{m.group(1).lower()}"
    try:
        parts = urlsplit(clean)
    except ValueError:
        return clean.lower()
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path.rstrip("/") or "/"
    sub = re.match(r"^/pub/([^/]+)(/p/.+)$", path) if host == "open.substack.com" else None
    if sub:
        host, path = f"{sub.group(1).lower()}.substack.com", sub.group(2)
    key = f"{host}{path}"
    if parts.query:
        key += f"?{parts.query}"
    if parts.fragment:
        key += f"#{parts.fragment}"
    return key
