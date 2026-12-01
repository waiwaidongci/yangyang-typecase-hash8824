"""Write stable, signed sparse features without a per-shop category vocabulary."""
from collections import defaultdict
from hashlib import blake2b

from src.domain.numeric import number


FIELDS = ("caster_code", "case_code", "make_ready")


def assignment(token, bucket_count):
    digest = blake2b(token.encode("utf-8"), digest_size=16, person=b"typecase-v1").digest()
    bucket = int.from_bytes(digest[:8], "big") % bucket_count
    sign = -1 if digest[8] & 1 else 1
    return bucket, sign


def evaluate(rows, params):
    encoded = {}
    occupants = defaultdict(set)
    keys_by_row = []
    for row in rows:
        caster, case = row["caster_code"], row["case_code"]
        pair = f"caster_case={len(caster)}:{caster}{case}"
        keys = (*[f"{field}={row[field]}" for field in FIELDS], pair)
        keys_by_row.append(keys)
        for key in keys:
            if key not in encoded:
                encoded[key] = assignment(key, params.buckets)
            occupants[encoded[key][0]].add(key)
    collisions = {bucket: sorted(keys) for bucket, keys in occupants.items() if len(keys) > 1}
    records = []
    for row, keys in zip(rows, keys_by_row):
        counts = defaultdict(int)
        for key in keys:
            bucket, sign = encoded[key]
            counts[bucket] += sign
        first_bucket, first_sign = encoded[keys[0]]
        pair_bucket, pair_sign = encoded[keys[-1]]
        records.append({
            "id": row["id"],
            "signed_slot": (first_bucket + 1) * first_sign,
            "caster_case_slot": (pair_bucket + 1) * pair_sign,
            "letter_count": row["letter_count"],
            "sparse_code": " ".join(f"{bucket}:{weight}" for bucket, weight in sorted(counts.items()) if weight),
            "review": any(encoded[key][0] in collisions for key in keys),
        })
    return {
        "metrics": {
            "collision_fraction": number(sum(len(keys) for keys in collisions.values()) / len(encoded)),
            "occupied_buckets": len(occupants),
            "distinct_codes": len(encoded),
        },
        "diagnostics": {
            "algorithm": "BLAKE2b-128/typecase-v1, zero-based slots and signed unit increments",
            "field_order": (*FIELDS, "caster_case"),
            "buckets": params.buckets,
            "shared_buckets": collisions,
        },
        "records": records,
    }
