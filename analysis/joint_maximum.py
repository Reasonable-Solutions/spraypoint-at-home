"""Empirical joint maximum versus the product of its empirical edge marginals.

No routing, resampling or independence assumption about real network loads.
The product law is an explicit dependence-removal diagnostic. CDF arithmetic,
quantile comparisons and moments use exact integers/Fractions; JSON CDFs and
summary statistics are rounded only at the serialization boundary.
"""

from collections import Counter, defaultdict
from fractions import Fraction

QUANTILES = [Fraction(1, 2), Fraction(9, 10), Fraction(19, 20), Fraction(99, 100)]


def distributions(rows):
    """Return exact (threshold, joint CDF, product CDF) at every marginal atom."""
    if not rows or not rows[0] or any(len(r) != len(rows[0]) for r in rows):
        raise ValueError("nonempty rectangular load matrix required")
    if any(not isinstance(v, (int, Fraction)) or v < 0 for r in rows for v in r):
        raise ValueError("nonnegative exact loads required")
    n, width = len(rows), len(rows[0])
    events = defaultdict(list)
    for edge, column in enumerate(zip(*rows)):
        for value, count in Counter(column).items():
            events[Fraction(value)].append((edge, count))
    peaks = Counter(max(r) for r in rows)
    counts, nonzero_product, zeros, joint_count = [0] * width, 1, width, 0
    denominator = n**width
    cdf = []
    for value, changes in sorted(events.items()):
        for edge, count in changes:
            old = counts[edge]
            if old:
                nonzero_product //= old
            else:
                zeros -= 1
            counts[edge] += count
            nonzero_product *= counts[edge]
        joint_count += peaks[value]
        cdf.append(
            (
                value,
                Fraction(joint_count, n),
                Fraction(nonzero_product if zeros == 0 else 0, denominator),
            )
        )
    if cdf[-1][1:] != (1, 1):
        raise ValueError("CDF mass does not sum to one")
    return cdf


def summarize(cdf):
    previous_value = previous_joint = previous_product = Fraction(0)
    joint_mean = product_mean = w1 = ks = Fraction(0)
    quantiles = {"joint": {}, "product": {}}
    tails = {}
    for value, joint, product in cdf:
        joint_mean += value * (joint - previous_joint)
        product_mean += value * (product - previous_product)
        w1 += (value - previous_value) * abs(previous_joint - previous_product)
        ks = max(ks, abs(joint - product))
        for q in QUANTILES:
            key = str(q)
            if joint >= q and key not in quantiles["joint"]:
                quantiles["joint"][key] = float(value)
            if product >= q and key not in quantiles["product"]:
                quantiles["product"][key] = float(value)
                tails[key] = {
                    "threshold": float(value),
                    "joint_exceedance": float(1 - joint),
                    "product_exceedance": float(1 - product),
                    "joint_minus_product": float(product - joint),
                }
        previous_value, previous_joint, previous_product = value, joint, product
    return {
        "joint_mean": float(joint_mean),
        "product_mean": float(product_mean),
        "joint_minus_product_mean": float(joint_mean - product_mean),
        "wasserstein_1": float(w1),
        "kolmogorov_distance": float(ks),
        "quantiles": quantiles,
        "exceedance_at_product_quantile": tails,
    }


def analyze(header, samples):
    edges = header["edges"]
    scale = Fraction(
        header["demand_scale"]["numerator"], header["demand_scale"]["denominator"]
    )
    if scale <= 0 or not edges or any(e["capacity"] <= 0 for e in edges):
        raise ValueError("positive scale/capacity required")
    if any(len(s["loads"]) != len(edges) for s in samples):
        raise ValueError("missing edge loads")
    if any(not isinstance(v, int) or v < 0 for s in samples for v in s["loads"]):
        raise ValueError("nonnegative integer observations required")
    rows = [
        [Fraction(v, e["capacity"]) * scale for v, e in zip(s["loads"], edges)]
        for s in samples
    ]
    order = sorted(range(len(edges)), key=lambda i: (-edges[i]["mean"], i))
    expected = edges[order[0]]["mean"]
    if expected <= 0:
        raise ValueError("positive expected peak required")
    selections = {"all": list(range(len(edges)))}
    selections.update({f"top{k}": sorted(order[:k]) for k in [1, 2, 4, 8]})
    selections["near95"] = [
        i for i, e in enumerate(edges) if e["mean"] >= 0.95 * expected
    ]
    cache, subsets, full_cdf = {}, {}, None
    peaks = [max(r) for r in rows]
    for name, selected in selections.items():
        key = tuple(selected)
        if key not in cache:
            local = [[r[i] for i in selected] for r in rows]
            cdf = distributions(local)
            summary = summarize(cdf)
            summary.update(
                joint_mean_over_expected=summary["joint_mean"] / expected,
                product_mean_over_expected=summary["product_mean"] / expected,
                dependence_mean_over_expected=summary["joint_minus_product_mean"]
                / expected,
                normalized_wasserstein=summary["wasserstein_1"] / expected,
                full_maximum_captured_fraction=sum(
                    max(r) == p for r, p in zip(local, peaks)
                )
                / len(rows),
            )
            cache[key] = summary
            if name == "all":
                full_cdf = [
                    [x.numerator, x.denominator, float(j), float(p)] for x, j, p in cdf
                ]
        subsets[name] = {"edges": selected, **cache[key]}
    return {
        "samples": len(rows),
        "expected_peak": expected,
        "edge_order": [[e["link"], e["from"], e["to"]] for e in edges],
        "subsets": subsets,
        "cdf_columns": [
            "threshold_numerator",
            "threshold_denominator",
            "joint_cdf",
            "product_cdf",
        ],
        "all_edge_cdf": full_cdf,
    }
