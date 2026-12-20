"""DIAGNOSIS 05: experiment overlay. Blocks new entries of a strategy in one group of one dimension.

The strategy still computes its signals; at the moment it decides (the close of its candle) an entry request that falls
in a blocked group is dropped, market or pending alike. Exits, stops and `ctx.close()` are never touched.
"""
from .diagnosis import day_and_hour, session_labels

DIMENSIONS = ("session", "weekday", "hour", "direction")


def validate(spec):
    """The normalised overlay, or ValueError. One dimension and a list of its group keys."""
    if not isinstance(spec, dict) or set(spec) != {"dimension", "values"}:
        raise ValueError("Overlay harus berisi tepat dimension dan values.")
    if spec["dimension"] not in DIMENSIONS:
        raise ValueError("Dimensi overlay tidak dikenal: %r. Pilihan: %s." % (spec["dimension"], ", ".join(DIMENSIONS)))
    values = spec["values"]
    if not isinstance(values, list) or not values:
        raise ValueError("values harus daftar tidak kosong.")
    return {"dimension": spec["dimension"], "values": list(values)}


def wrap(on_bar, spec, day):
    spec = validate(spec)
    dimension, values = spec["dimension"], set(spec["values"])

    def group_of(ctx, side):
        if dimension == "direction":
            return side
        when = [int(ctx._decision_time())]
        if dimension == "session":
            return session_labels(when)[0][0]
        days, hours = day_and_hour(when, *day)
        return days[0] if dimension == "weekday" else hours[0]

    def wrapped(ctx):
        on_bar(ctx)
        order = ctx._order
        if order is not None and order[0] in ("long", "short") and group_of(ctx, order[0]) in values:
            ctx._order = None
        kept = []
        for kind, payload in ctx._requests:
            if kind == "place" and group_of(ctx, payload["side"]) in values:
                continue
            kept.append((kind, payload))
        ctx._requests = kept
    return wrapped
