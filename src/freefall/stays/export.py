"""Export a price snapshot and the evidence behind each decision."""

from .records import listed, directions, km, stats, amenity, reference_price


def clean(value):
    if not isinstance(value, str):
        return value
    value = " ".join(value.split())
    return "'" + value if value.startswith(("=", "+", "-", "@")) else value


def rows(t):
    headers = [
        "Property",
        "Room",
        "Stay " + t["currency"],
        "Bathtub",
        "Seen",
        "Found",
        "km to " + (t["activity"] or "activity"),
        "Photo scope",
        "Evidence",
        "Photo link",
        "Listing",
        "Status",
        "Area",
        "Score",
        "Centre",
        "Conditions",
        "Source",
        "Check-in",
        "Check-out",
        "Adults",
        "Checked UTC",
        "Directions",
        "Availability",
        "Quote",
        "Room amenities",
        "Before discount",
        "Gallery note",
        "Bathtub listed",
        "Tub photos",
    ]
    output = [headers]
    for x in t["offers"]:
        verdict, seen, found, positives = stats(x)
        p = next(iter(positives), next((p for p in x["photos"] if p.get("result") == "Unclear"), {}))
        output.append(
            [
                clean(v)
                for v in [
                    x["name"],
                    x.get("room", ""),
                    x.get("total") or "",
                    verdict,
                    seen,
                    found,
                    km(t["point"], x.get("point")),
                    p.get("scope", x.get("scope", "")),
                    p.get("evidence", ""),
                    p.get("url", ""),
                    x["url"],
                    x["status"],
                    x.get("area", ""),
                    x.get("rating", ""),
                    x.get("distance", ""),
                    x.get("terms", ""),
                    x["site"],
                    t["start"],
                    t["end"],
                    t["adults"],
                    x["seen"],
                    directions(t, x),
                    "Advertised" if x.get("total") else "Unverified",
                    x.get("quote", ""),
                    amenity(x),
                    reference_price(x),
                    x.get("note", ""),
                    listed(x),
                    len(positives) if seen else "",
                ]
            ]
        )
    return output


def table(t):
    return "\n".join("\t".join(map(str, row)) for row in rows(t))
