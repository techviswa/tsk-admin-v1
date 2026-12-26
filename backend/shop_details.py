"""Shop details printed on a restaurant's bills (phone, address, GST, FSSAI).

The POS owns these and checks them again; this module checks them first so staff see a plain message straight
away, and turns AdminCore's field names into the names the POS bridge expects.
"""
import re

GST_SCHEMES = ("regular", "composition", "unregistered")
GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
LIMITS = {"phone": 40, "address": 1000, "legal_name": 160}
POS_NAMES = {"phone": "phone", "address": "address", "legal_name": "legalName", "gst": "gst", "fssai": "fssai",
             "gst_scheme": "gstScheme"}


def clean(details: dict | None) -> dict:
    """Return the POS bridge fields for the details that were filled in. Raises ValueError with a plain message."""
    details = {key: (value.strip() if isinstance(value, str) else value) for key, value in (details or {}).items()}
    result = {}
    for field, limit in LIMITS.items():
        value = details.get(field)
        if not value:
            continue
        if len(value) > limit:
            raise ValueError(f"{field.replace('_', ' ').capitalize()} can be at most {limit} characters")
        result[POS_NAMES[field]] = value
    phone = result.get("phone")
    if phone and len(re.sub(r"\D", "", phone)) < 7:
        raise ValueError("Enter a full phone number")
    scheme = details.get("gst_scheme") or ""
    if scheme and scheme not in GST_SCHEMES:
        raise ValueError("Choose regular GST, composition or not registered")
    gst = re.sub(r"\s+", "", (details.get("gst") or "")).upper()
    if gst:
        if not GSTIN.match(gst):
            raise ValueError("Enter the 15-character GSTIN exactly as on the GST certificate")
        if scheme == "unregistered":
            raise ValueError("A business that is not registered for GST has no GSTIN. Clear the GSTIN or change the GST choice.")
        result["gst"] = gst
        scheme = scheme or "regular"
    if scheme:
        result["gstScheme"] = scheme
    fssai = re.sub(r"\s+", "", (details.get("fssai") or ""))
    if fssai:
        if not re.fullmatch(r"\d{14}", fssai):
            raise ValueError("The FSSAI licence number has 14 digits")
        result["fssai"] = fssai
    return result
