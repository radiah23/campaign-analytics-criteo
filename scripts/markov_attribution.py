"""
Markov Chain Multi-Touch Attribution for the Criteo dataset.

Reconstructs customer journeys, builds a first-order Markov
transition graph (Start -> touchpoints -> Conversion/Null), and computes
each channel's "removal effect" — the drop in total conversion
probability when that channel is removed from the graph.

A journey is one conversion, not one user. In the Criteo attribution
dataset every impression followed by a conversion within 30 days has
conversion = 1 and carries that conversion's conversion_id, while
impressions with no later conversion have conversion = 0
(conversion_id = -1). So:

  * each (uid, conversion_id) with conversion = 1 is a converted journey
    made of exactly the impressions that led up to that conversion;
  * a user's remaining impressions (conversion = 0) form one
    non-converting journey ending in (null).

A user who converted twice therefore yields two converted journeys, and
ads shown after a purchase are no longer credited to it.

NOTE: adjust USER_COL and CHANNEL_COL below to match your actual
schema (run a `SELECT * LIMIT 5` first to confirm column names).

Usage:
    python scripts/markov_attribution.py
"""
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "criteo.db"
MARKOV_OUT = DATA_DIR / "markov_attribution.csv"
LAST_TOUCH_OUT = DATA_DIR / "last_touch_baseline.csv"
SUMMARY_OUT = DATA_DIR / "run_summary.json"
TABLE_NAME = "impressions"

# --- Adjust these to match your actual columns ---
USER_COL = "uid"                            # the user who saw the impression
CHANNEL_COL = "campaign"                    # the touchpoint / channel identifier
TIME_COL = "timestamp"                      # orders impressions within a journey
CONVERSION_COL = "conversion"               # 1 if a conversion followed this impression
CONVERSION_ID_COL = "conversion_id"         # which conversion it led to (-1 if none)
CONVERSION_TIME_COL = "conversion_timestamp"  # when that conversion happened (-1 if none)
# ---------------------------------------------------

START = "(start)"
CONVERSION = "(conversion)"
NULL = "(null)"


def load_paths(conn) -> pd.DataFrame:
    query = f"""
        SELECT {USER_COL}, {CHANNEL_COL}, {TIME_COL}, {CONVERSION_COL},
               {CONVERSION_ID_COL}, {CONVERSION_TIME_COL}
        FROM {TABLE_NAME}
    """
    df = pd.read_sql(query, conn)

    # Defensive: a converted journey may only contain impressions shown
    # up to the moment of its conversion.
    converted = df[CONVERSION_COL] == 1
    late = converted & (df[TIME_COL] > df[CONVERSION_TIME_COL])
    if late.any():
        print(f"Dropping {int(late.sum()):,} impressions timestamped after their conversion")
        df = df[~late]

    # Stable sort so impressions sharing a timestamp keep a deterministic order.
    df = df.sort_values([USER_COL, TIME_COL], kind="mergesort")
    return df


def build_paths(df: pd.DataFrame) -> list[list[str]]:
    """Turn raw impressions into ordered channel sequences, one per
    journey (see module docstring), each ending in (conversion) or (null)."""
    converted = df[CONVERSION_COL] == 1
    # Journey key within a user: the conversion_id for converted
    # impressions, and a single shared key (-1) for everything else.
    journey = df[CONVERSION_ID_COL].where(converted, -1)
    if (converted & (journey == -1)).any():
        raise ValueError(
            f"Some rows have {CONVERSION_COL}=1 but {CONVERSION_ID_COL}=-1; "
            "check the column mapping."
        )
    work = pd.DataFrame({
        "user": df[USER_COL].to_numpy(),
        "journey": journey.to_numpy(),
        "channel": df[CHANNEL_COL].astype(str).to_numpy(),
    })
    # Vectorised groupby instead of a Python loop over millions of groups.
    # df is already sorted by (user, time); groupby keeps row order within
    # each group, so every journey's channels stay in time order.
    channel_lists = work.groupby(["user", "journey"], sort=False)["channel"].agg(list)
    return [
        [START] + channels + [NULL if journey_id == -1 else CONVERSION]
        for (_, journey_id), channels in channel_lists.items()
    ]


def transition_counts(paths: list[list[str]]) -> dict:
    counts = defaultdict(lambda: defaultdict(int))
    for path in paths:
        for a, b in zip(path[:-1], path[1:]):
            counts[a][b] += 1
    return counts


def to_probabilities(counts: dict) -> dict:
    probs = {}
    for state, next_counts in counts.items():
        total = sum(next_counts.values())
        probs[state] = {k: v / total for k, v in next_counts.items()}
    return probs


def build_edges(probs: dict, states: list[str]) -> list[tuple[str, str, float]]:
    """Flatten the transition graph into (src, dst, prob) edges."""
    return [(s, nxt, p) for s in states for nxt, p in probs.get(s, {}).items()]


def conversion_probability(
    edges: list[tuple[str, str, float]],
    states: list[str],
    removed: set[str] | None = None,
) -> float:
    """Probability of eventually being absorbed into (conversion) from
    (start), optionally with certain channels removed (their traffic
    redirected to null).

    The aggregated transition graph is a general (possibly cyclic) Markov
    chain, not a DAG, so this solves the absorbing-chain linear system
    (I - Q)x = R instead of recursing — recursion would loop forever on
    cycles like campaign A -> B -> A.
    """
    removed = removed or set()
    if START in removed:
        raise ValueError("Cannot remove the start state.")
    transient = [s for s in states if s not in removed]
    idx = {s: i for i, s in enumerate(transient)}
    n = len(transient)
    Q = np.zeros((n, n))
    R = np.zeros(n)
    for s, nxt, p in edges:
        i = idx.get(s)
        if i is None:
            continue
        if nxt in removed or nxt == NULL:
            continue
        elif nxt == CONVERSION:
            R[i] += p
        else:
            j = idx.get(nxt)
            if j is not None:
                Q[i, j] += p
    x = np.linalg.solve(np.eye(n) - Q, R)
    return x[idx[START]]


def removal_effects(probs: dict, channels: list[str]) -> pd.DataFrame:
    states = [START] + channels
    edges = build_edges(probs, states)
    baseline = conversion_probability(edges, states)
    rows = []
    for ch in channels:
        p_without = conversion_probability(edges, states, removed={ch})
        effect = (baseline - p_without) / baseline if baseline > 0 else 0
        rows.append({"channel": ch, "removal_effect": effect})
    result = pd.DataFrame(rows).sort_values("removal_effect", ascending=False)
    result["attribution_share"] = result["removal_effect"] / result["removal_effect"].sum()
    return result.reset_index(drop=True)


def last_touch_baseline(paths: list[list[str]], channels: list[str]) -> pd.DataFrame:
    """Simple last-touch credit, for comparison. Every channel is listed,
    including those that were never the last touch (share 0), so the
    result lines up row-for-row with the Markov output."""
    credit = defaultdict(int)
    for path in paths:
        if path[-1] == CONVERSION and len(path) >= 3:
            last_channel = path[-2]
            credit[last_channel] += 1
    total = sum(credit.values())
    if total == 0:
        raise ValueError("No converted paths found: check CONVERSION_COL.")
    rows = [{"channel": ch, "last_touch_share": credit.get(ch, 0) / total} for ch in channels]
    return pd.DataFrame(rows).sort_values("last_touch_share", ascending=False).reset_index(drop=True)


def main():
    if not DB_PATH.exists():
        raise FileNotFoundError(
            f"{DB_PATH} not found. Run scripts/convert_to_sqlite.py first."
        )
    with sqlite3.connect(DB_PATH) as conn:
        df = load_paths(conn)

    n_users = df[USER_COL].nunique()
    print(f"Loaded {len(df):,} impressions across {n_users:,} users")

    paths = build_paths(df)
    n_converted = sum(1 for p in paths if p[-1] == CONVERSION)
    print(f"Built {len(paths):,} journeys ({n_converted:,} converted)")

    counts = transition_counts(paths)
    probs = to_probabilities(counts)

    channels = sorted({c for path in paths for c in path if c not in (START, CONVERSION, NULL)})
    print(f"Found {len(channels)} distinct channels/campaigns")

    print("\nComputing Markov removal effects (this can take a while for many channels)...")
    markov_result = removal_effects(probs, channels)
    print("\n=== Markov Attribution (removal effect) ===")
    print(markov_result.to_string(index=False))

    lt_result = last_touch_baseline(paths, channels)
    print("\n=== Last-Touch Baseline (for comparison) ===")
    print(lt_result.to_string(index=False))

    markov_result.to_csv(MARKOV_OUT, index=False)
    lt_result.to_csv(LAST_TOUCH_OUT, index=False)
    summary = {
        "impressions": int(len(df)),
        "users": int(n_users),
        "journeys": len(paths),
        "converted_journeys": n_converted,
        "campaigns": len(channels),
    }
    SUMMARY_OUT.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"\nSaved results to {MARKOV_OUT}, {LAST_TOUCH_OUT} and {SUMMARY_OUT}")


if __name__ == "__main__":
    main()
