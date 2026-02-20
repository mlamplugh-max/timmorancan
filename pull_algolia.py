#!/usr/bin/env python3
"""Pull inventory from 3 DealerInspire Algolia indexes.

Outputs raw NDJSON files for:
- new_demo (per rooftop index)
- used_cpo_all_makes (per rooftop index)

Secrets (recommended via env):
- ALGOLIA_APP_ID
- ALGOLIA_SEARCH_KEY
- ALG_INDEX_CHEVY
- ALG_INDEX_FORD
- ALG_INDEX_HYUNDAI

This script is intentionally "raw": it doesn't apply your canonical VDP rules.
Normalization happens in build_microsite_v1.py.
"""

import os, json, time, argparse
import requests
from collections import Counter

ALG_HOST_TMPL = "https://{app}.algolia.net/1/indexes/{index}/query"


def alg_query(app_id, api_key, index, params, session: requests.Session):
    url = ALG_HOST_TMPL.format(app=app_id, index=index)
    headers = {
        "X-Algolia-API-Key": api_key,
        "X-Algolia-Application-Id": app_id,
        "Content-Type": "application/json",
    }
    r = session.post(url, headers=headers, data=json.dumps({"params": params}), timeout=30)
    r.raise_for_status()
    return r.json()


def pull_all_hits(app_id, api_key, index, filters, source_store, out_path, session: requests.Session):
    page = 0
    hits_total = 0
    cond = Counter()
    with open(out_path, "w", encoding="utf-8") as f:
        while True:
            params = "&".join([
                "query=",
                "hitsPerPage=1000",
                f"page={page}",
                "attributesToRetrieve=vin,stock,year,make,model,trim,type,true_inventory_type,demo_vehicles,certified,certified_preowned,price,msrp,sale_price,odometer,mileage,photos,photo,link,url,vehicle_detail_url,exterior_color,interior_color,transmission,drivetrain,fuel_type,body_style",
                f"filters={requests.utils.quote(filters, safe='()\":=ANDOR ') }",
            ])
            data = alg_query(app_id, api_key, index, params, session)
            hits = data.get("hits", [])
            nb_pages = data.get("nbPages", 0)

            for h in hits:
                # annotate provenance
                h["_source_store"] = source_store
                h["_source_index"] = index
                f.write(json.dumps(h, ensure_ascii=False) + "\n")
                hits_total += 1
                t = h.get("type") or h.get("true_inventory_type")
                if t:
                    cond[str(t)] += 1

            if page + 1 >= nb_pages:
                break
            page += 1
            time.sleep(0.2)

    return {"index": index, "filters": filters, "hits": hits_total, "type_counts": dict(cond)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", required=True)
    args = ap.parse_args()

    outdir = args.outdir
    os.makedirs(outdir, exist_ok=True)

    app_id = os.environ["ALGOLIA_APP_ID"]
    api_key = os.environ["ALGOLIA_SEARCH_KEY"]

    idx = {
        "chevy": os.environ["ALG_INDEX_CHEVY"],
        "ford": os.environ["ALG_INDEX_FORD"],
        "hyundai": os.environ["ALG_INDEX_HYUNDAI"],
    }

    # NEW + DEMO
    f_new_demo = '(type:"New" OR demo_vehicles:"Demo")'
    # USED + CPO (all makes)
    f_used_cpo = '(type:"Used" OR type:"Certified Used")'

    meta = {"new_demo": {}, "used_cpo": {}}

    with requests.Session() as s:
        for store, index in idx.items():
            meta["new_demo"][store] = pull_all_hits(
                app_id, api_key, index, f_new_demo, store,
                os.path.join(outdir, f"raw_{store}_new_demo.ndjson"),
                s,
            )
            meta["used_cpo"][store] = pull_all_hits(
                app_id, api_key, index, f_used_cpo, store,
                os.path.join(outdir, f"raw_{store}_used_cpo.ndjson"),
                s,
            )

    with open(os.path.join(outdir, "pull_meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
