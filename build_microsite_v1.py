#!/usr/bin/env python3
"""Normalize raw Algolia NDJSON into microsite_inventory_v1 (mixed-only).

Rules:
- Combine new/demo from all rooftops.
- Combine used/cpo from all rooftops, DEDUPE by VIN.
- Canonicalize Used/CPO click to timmorancan VIN search URL.
- Default sort: display_price asc.

Note on in-transit:
- We will implement once you confirm the exact field(s) to use. Placeholder hook included.
"""

import os, json, argparse, hashlib, datetime
from collections import Counter

CANON_USED = "https://www.timmorancan.com/searchused.aspx?vin="


def get_first(d: dict, keys):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def to_int(x):
    try: return int(x)
    except Exception: return None


def to_float(x):
    try: return float(x)
    except Exception: return None


def stable_id(vin, stock, vdp_url):
    if vin:
        return vin
    base = "|".join([stock or "", vdp_url or ""]) or "missing"
    return "u_" + hashlib.sha1(base.encode("utf-8")).hexdigest()[:16]


def map_condition(raw_type, demo_flag=False):
    rt = (raw_type or "").strip()
    if rt == "New":
        return "demo" if demo_flag else "new"
    if rt == "Used":
        return "used"
    if rt == "Certified Used":
        return "cpo"
    # Some feeds mark demo as CTP in other systems; for Algolia we use demo_vehicles flag
    if demo_flag:
        return "demo"
    return rt.lower().replace(" ", "_") or "unknown"


def looks_in_transit(hit: dict) -> bool:
    """Heuristic exclusion for in-transit / incoming units.

    Rule (per direction):
    - KEEP if it looks like a real on-lot unit (has stock + price + photos)
    - EXCLUDE only if it clearly looks not-on-lot / in-transit.

    Because DealerInspire/Algolia schemas can vary, we check a mix of:
    - common boolean/status fields (if present)
    - keyword signals in selected fields
    """

    stock = get_first(hit, ["stock", "stock_number", "Stock", "stockNumber"])
    price = get_first(hit, ["price", "sale_price", "msrp"])
    photos = get_first(hit, ["photos", "photo"])
    has_photos = bool(photos)

    # If it has the 3 key on-lot signals, keep it.
    if stock not in (None, "") and price not in (None, "") and has_photos:
        return False

    # Hard signals (if present)
    for k in [
        "in_transit", "inTransit", "is_in_transit", "isInTransit",
        "incoming", "is_incoming", "isIncoming",
        "on_lot", "onLot", "is_on_lot", "isOnLot",
        "availability", "status", "vehicle_status", "inventory_status",
    ]:
        if k in hit and hit[k] not in (None, ""):
            v = hit[k]
            if k in ("on_lot", "onLot", "is_on_lot", "isOnLot") and v in (False, 0, "0", "false", "False", "NO", "No"):
                return True
            if k in ("in_transit", "inTransit", "is_in_transit", "isInTransit", "incoming", "is_incoming", "isIncoming") and v in (True, 1, "1", "true", "True", "YES", "Yes"):
                return True
            if isinstance(v, str):
                vv = v.lower()
                if any(tok in vv for tok in ["in transit", "in-transit", "incoming", "on order", "factory order", "order", "arrival", "arriving", "pipeline", "reserved"]):
                    return True

    # Soft keyword scan (only exclude if we ALSO lack the 3 on-lot signals)
    for k in ["availability", "status", "vehicle_status", "inventory_status", "comments", "note", "notes", "display_status"]:
        v = hit.get(k)
        if isinstance(v, str):
            vv = v.lower()
            if any(tok in vv for tok in ["in transit", "in-transit", "incoming", "on order", "pipeline", "arriving", "reserved"]):
                return True

    return False


def normalize_hit(hit: dict):
    vin = (get_first(hit, ["vin", "VIN"]) or "").strip() or None
    stock = get_first(hit, ["stock", "stock_number", "Stock", "stockNumber"])

    raw_type = get_first(hit, ["type", "true_inventory_type"])  # ex: New/Used/Certified Used
    demo_flag = (get_first(hit, ["demo_vehicles"]) == "Demo")

    condition = map_condition(raw_type, demo_flag=demo_flag)

    year = to_int(get_first(hit, ["year"]))
    make = get_first(hit, ["make"]) or None
    model = get_first(hit, ["model"]) or None
    trim = get_first(hit, ["trim"]) or None

    # pricing
    price = to_float(get_first(hit, ["price"]))
    sale_price = to_float(get_first(hit, ["sale_price"]))
    display_price = sale_price if sale_price is not None else price

    mileage = to_int(get_first(hit, ["mileage", "odometer"]))

    # photos
    photos = get_first(hit, ["photos"]) or []
    if isinstance(photos, str):
        photos = [photos]
    if not photos:
        one = get_first(hit, ["photo"]) 
        if one:
            photos = [one]

    vdp = get_first(hit, ["link", "url", "vehicle_detail_url", "vehicleDetailUrl"])

    source_store = hit.get("_source_store")

    # Canonicalize used/cpo click to timmorancan
    if condition in ("used", "cpo") and vin:
        vdp = CANON_USED + vin

    title = " ".join([p for p in [str(year) if year else None, make, model, trim] if p])

    badges = []
    if condition == "cpo":
        badges.append("CPO")
    if condition == "demo":
        badges.append("Demo")

    unit = {
        "id": stable_id(vin, stock, vdp),
        "vin": vin,
        "stock": stock,
        "condition": condition,
        "year": year,
        "make": make,
        "model": model,
        "trim": trim,
        "title": title,
        "price": price,
        "sale_price": sale_price,
        "display_price": display_price,
        "mileage": mileage,
        "photos": photos,
        "vdp_url": vdp,
        "source_store": source_store,
        "badges": badges,
        "meta": {
            "source_index": hit.get("_source_index"),
        }
    }

    if unit["condition"] in ("used", "cpo") and unit["mileage"] is None:
        unit["meta"]["mileage_missing"] = True

    return unit


def load_ndjson(path):
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rawdir", required=True)
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)

    raw_files = [
        os.path.join(args.rawdir, f)
        for f in os.listdir(args.rawdir)
        if f.startswith("raw_") and f.endswith(".ndjson")
    ]

    units = []
    cond_ctr = Counter()

    # Used/CPO dedupe by VIN
    seen_used_vins = set()

    for fp in sorted(raw_files):
        for hit in load_ndjson(fp):
            if looks_in_transit(hit):
                continue

            u = normalize_hit(hit)

            # dedupe used/cpo by VIN
            if u["condition"] in ("used", "cpo") and u["vin"]:
                if u["vin"] in seen_used_vins:
                    continue
                seen_used_vins.add(u["vin"])

            units.append(u)
            cond_ctr[u["condition"]] += 1

    # sort
    units.sort(key=lambda x: (x["display_price"] is None, x["display_price"] if x["display_price"] is not None else 10**18))

    nd_path = os.path.join(args.outdir, "microsite_inventory_v1.ndjson")
    js_path = os.path.join(args.outdir, "microsite_inventory_v1.json")

    with open(nd_path, "w", encoding="utf-8") as f:
        for u in units:
            f.write(json.dumps(u, ensure_ascii=False) + "\n")

    payload = {
        "schema": "microsite_inventory_v1",
        "generated_at": datetime.datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "default_sort": "display_price_asc",
        "counts": {"total": len(units), "by_condition": dict(cond_ctr)},
        "units": units,
    }

    with open(js_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)

    print("wrote", nd_path)
    print("wrote", js_path)
    print("counts", payload["counts"])


if __name__ == "__main__":
    main()
