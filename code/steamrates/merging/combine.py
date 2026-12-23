"""combine: add up the merged results of several MC samples (e.g. the pT bins of QCD, DY, W+jets).

    ./steamrates combine WORKDIR [WORKDIR ...] -o OUTDIR [--name NAME] [--allow-incomplete]

Each WORKDIR is a merged work dir (or its ``results/`` directory). The combined results are written
to ``OUTDIR/results/`` in the same format as ``merge``, so ``./steamrates plots OUTDIR`` works on them,
plus two breakdown tables: ``samples.csv`` (one row per sample: normalization and totals) and
``paths_hlt_by_sample.csv`` (rate of every HLT path in every sample).

Why a sum is exact
------------------
The samples are disjoint sets of events (different processes, or different generator pT bins), and
every quantity of the results is a sum over events of the event weight x the sample's scale (Hz per
unit weight) times an event-level condition:

    rate of a path / dataset / stream       events where it fired
    pure rate                               events where it fired and no other item of its
                                            reference group did
    shared with standard+parking            events where it fired and a standard/parking path did
    total (e.g. scouting, physics, L1)      events where at least one item of the set fired
    overlap matrix entry (A, B)             events where A and B both fired

The condition is decided inside one event, so the sum over the union of the samples is the sum of
the per-sample sums: rates, pure rates, shared rates, totals and every overlap entry add up. Their
statistical uncertainties (sqrt(Σw²) x scale) are independent between samples and add in
quadrature. ``count`` (number of MC events) is summed as well; it measures the statistics only:
events of different samples have different weights, so counts are not proportional to rates.
Fractions are recomputed from the summed rates (``fraction_of_input``, ``*_fraction``).

What is checked (any difference stops the command)
---------------------------------------------------
* every input is a merged MC result (cross_section or bunch_crossing, not data), all with the same
  normalization mode and target luminosity, merged from combination tables;
* no sample is given twice (same work dir, same ntuples or same RAW entry of the catalog);
* the merge settings are the same (pure-rate references, scouting paths, exclusions, totals,
  datasets/streams, overlaps): otherwise the same name would mean different things;
* the description of every item (category, pure-rate reference, excluded, datasets, ...) is the same
  in every sample.

Items (paths, seeds, overlap entries) missing in a sample count as 0 in it, with a warning listing
them: a sample whose menu lacks a path cannot tell its rate. Incomplete samples (merged with
``--allow-missing``) stop the command unless ``--allow-incomplete``; the combined result is then
flagged incomplete.

Not included: corrections that are not a plain sum, e.g. a stitching correction between the QCD pT
bins in the presence of pileup.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys

from steamrates import __version__
from steamrates.merging.merge import created_now
from steamrates.merging.results import KNOWN_FILES, SCHEMA, _write_atomic, sig

RECORD_FILES = ("paths_hlt.json", "paths_l1.json", "datasets.json", "streams.json", "datasets_split.json",
                "streams_split.json", "excluded_paths.json", "paths_without_dataset.json")
CSV_FROM = {"paths_hlt.csv": "paths_hlt.json", "paths_l1.csv": "paths_l1.json", "datasets.csv": "datasets.json",
            "streams.csv": "streams.json", "datasets_split.csv": "datasets_split.json",
            "streams_split.csv": "streams_split.json"}
# fields that describe an item: they must be the same in every sample
IDENTITY = ("kind", "category", "categories", "excluded", "pure_reference", "datasets", "streams", "seed",
            "flavour", "combined", "method", "dataset_prescale", "patterns", "split", "n_split")
MODES = ("cross_section", "bunch_crossing")


class CombineError(Exception):
    pass


# --------------------------------------------------------------------------------------------------
# Adding up records
# --------------------------------------------------------------------------------------------------

def _kind_of(key):
    """How a numeric field combines: 'sum', 'quad' (uncertainty), 'fraction' (recomputed) or None."""
    if key.endswith("rate_err_hz"):
        return "quad"
    if key.endswith("count") or key.endswith("rate_hz") or key == "bandwidth_mb_per_s":
        return "sum"
    if key.endswith("fraction") or key == "fraction_of_input":
        return "fraction"
    return None


def add_records(recs, where):
    """One record from the same item's records in several samples (``None`` where it is missing)."""
    present = [r for r in recs if r is not None]
    out = dict(present[0])
    for key in IDENTITY:
        values = {json.dumps(r.get(key), sort_keys=True) for r in present}
        if len(values) > 1:
            raise CombineError(f"{where}: {key!r} differs between the samples: {sorted(values)}")
    for key, value in present[0].items():
        kind = _kind_of(key)
        if kind == "sum":
            total = sum(r.get(key, 0) for r in present)
            out[key] = int(total) if key.endswith("count") else sig(total)
        elif kind == "quad":
            out[key] = sig(math.sqrt(sum(r.get(key, 0.0) ** 2 for r in present)))
    if "shared_with_standard_parking_fraction" in out:
        rate = out["rate_hz"]
        out["shared_with_standard_parking_fraction"] = (
            sig(out["shared_with_standard_parking_rate_hz"] / rate) if rate else 0.0)
    return out


def add_record_lists(lists, fname, warnings, labels):
    """Records of one file in every sample -> combined records (matched by name)."""
    by_sample = [{r["name"]: r for r in recs} for recs in lists]
    names = list(dict.fromkeys(n for d in by_sample for n in d))
    missing = {}
    out = []
    for n in names:
        recs = [d.get(n) for d in by_sample]
        absent = [labels[i] for i, r in enumerate(recs) if r is None]
        if absent:
            missing[n] = absent
        out.append(add_records(recs, f"{fname}: {n}"))
    # excluded_paths / paths_without_dataset list only the items of one sample; missing items there
    # are expected (e.g. an excluded path that never fired in one sample is not listed)
    if missing and fname not in ("excluded_paths.json", "paths_without_dataset.json"):
        shown = ", ".join(f"{n} (not in {', '.join(s)})" for n, s in list(missing.items())[:10])
        warnings.append(f"{fname}: {len(missing)} item(s) missing in some samples, counted as 0 there: {shown}")
    return sorted(out, key=lambda r: (-r["rate_hz"], r["name"]))


def add_overlaps(docs, fname, warnings):
    """Overlap documents of several samples -> one, matching rows and columns by name.

    Entry (A, B) of the union = sum of the entries (A, B) of the samples; uncertainties in quadrature.
    Symmetric matrices store only row <= col: an entry is mirrored if the combined order swaps it.
    """
    first = docs[0]
    for d in docs[1:]:
        if d["symmetric"] != first["symmetric"] or d["entry_columns"] != first["entry_columns"]:
            raise CombineError(f"{fname}: the samples have different matrix layouts")
    rows = list(dict.fromkeys(n for d in docs for n in d["rows"]))
    cols = list(dict.fromkeys(n for d in docs for n in d["cols"]))
    if any(d["rows"] != first["rows"] or d["cols"] != first["cols"] for d in docs[1:]):
        warnings.append(f"{fname}: the samples have different rows/columns; matched by name ({len(rows)} x {len(cols)})")
    ri, ci = {n: i for i, n in enumerate(rows)}, {n: i for i, n in enumerate(cols)}
    ec = first["entry_columns"]
    i_r, i_c, i_n, i_rate, i_err = (ec.index(k) for k in ("row", "col", "count", "rate_hz", "rate_err_hz"))
    acc = {}
    for d in docs:
        for e in d["entries"]:
            r, c = ri[d["rows"][e[i_r]]], ci[d["cols"][e[i_c]]]
            if first["symmetric"] and r > c:
                r, c = c, r
            a = acc.setdefault((r, c), [0, 0.0, 0.0])
            a[0] += e[i_n]
            a[1] += e[i_rate]
            a[2] += e[i_err] ** 2
    entries = [[r, c, int(a[0]), sig(a[1]), sig(math.sqrt(a[2]))] for (r, c), a in sorted(acc.items())]
    return {k: v for k, v in first.items() if k not in ("rows", "cols", "entries", "measurement")} | {
        "rows": rows, "cols": cols, "entry_columns": ["row", "col", "count", "rate_hz", "rate_err_hz"],
        "entries": entries}


# --------------------------------------------------------------------------------------------------
# Reading and checking the inputs
# --------------------------------------------------------------------------------------------------

def results_dir(path):
    if os.path.exists(os.path.join(path, "summary.json")):
        return os.path.abspath(path)
    if os.path.exists(os.path.join(path, "results", "summary.json")):
        return os.path.abspath(os.path.join(path, "results"))
    raise CombineError(f"{path}: no summary.json (neither here nor in results/): run 'merge' first")


def load(path):
    with open(path) as f:
        return json.load(f)


def check_inputs(summaries, dirs, allow_incomplete):
    """Stops on inputs that cannot be added up; returns the warnings."""
    warnings = []
    if len(set(dirs)) != len(dirs):
        raise CombineError("a results directory is given twice")
    for s, d in zip(summaries, dirs):
        if s.get("schema") != SCHEMA:
            raise CombineError(f"{d}: schema {s.get('schema')!r}, expected {SCHEMA!r}")
        if s.get("combined_from"):
            raise CombineError(f"{d}: already a combined result; give the original samples")
        mode = s["normalization"]["mode"]
        if mode not in MODES:
            raise CombineError(f"{d}: normalization {mode!r}: only MC samples ({', '.join(MODES)}) can be added up")
        if s["merged_from"] != "combination tables":
            raise CombineError(f"{d}: merged from the counters: pure rates and totals are not comparable; "
                               "merge it from the combination tables")
        if not s.get("complete", True):
            msg = f"{d}: incomplete merge ({len(s.get('missing_jobs', []))} jobs missing)"
            if not allow_incomplete:
                raise CombineError(msg + "; add --allow-incomplete to combine anyway")
            warnings.append(msg)

    def same(what, get):
        values = {json.dumps(get(s), sort_keys=True): d for s, d in zip(summaries, dirs)}
        if len(values) > 1:
            raise CombineError(f"the samples have different {what}: " +
                               "; ".join(f"{v} in {d}" for v, d in values.items()))

    same("normalization modes", lambda s: s["normalization"]["mode"])
    same("target luminosities", lambda s: s["normalization"].get("target_lumi"))
    same("merge settings", lambda s: s["settings"])
    same("exclude patterns", lambda s: s.get("exclude_patterns"))
    for key in ("ntuples", "raw"):
        ids = [(s["input"][key] or {}).get("id") if isinstance(s["input"][key], dict) else s["input"][key]
               for s in summaries]
        seen = {}
        for i, d in zip(ids, dirs):
            if i is not None and i in seen:
                raise CombineError(f"the same {key} sample {i!r} is in {seen[i]} and {d}: it would be counted twice")
            seen[i] = d
    if summaries[0]["normalization"]["mode"] == "bunch_crossing" and len(summaries) > 1:
        warnings.append("several bunch_crossing (minimum bias) samples: each is normalized to the full collision "
                        "rate, so their sum counts the collisions more than once")
    menus = {(s["input"].get("menu") or {}).get("name") for s in summaries}
    if len(menus) > 1:
        warnings.append(f"the samples were counted with different HLT menus: {sorted(map(str, menus))}")
    return warnings


def sample_label(s):
    nt = s["input"]["ntuples"]
    return (nt.get("id") if isinstance(nt, dict) else None) or s["measurement"]


# --------------------------------------------------------------------------------------------------
# Combining
# --------------------------------------------------------------------------------------------------

def combine(inputs, name, allow_incomplete=False):
    """Returns ``(documents, csv_tables)`` of the combined result."""
    if len(inputs) < 2:
        raise CombineError("give at least two merged work dirs")
    dirs = [results_dir(p) for p in inputs]
    summaries = [load(os.path.join(d, "summary.json")) for d in dirs]
    warnings = check_inputs(summaries, dirs, allow_incomplete)
    labels = [sample_label(s) for s in summaries]
    head = lambda kind: {"schema": SCHEMA, "kind": kind, "measurement": name, "unit": "Hz"}   # noqa: E731

    docs = {}
    file_sets = [set(s.get("files", [])) for s in summaries]
    common = set.intersection(*file_sets)
    for f in sorted(set.union(*file_sets) - common):
        warnings.append(f"{f} is not in every sample: left out")

    for fname in RECORD_FILES:
        if fname not in common:
            continue
        parts = [load(os.path.join(d, fname)) for d in dirs]
        doc = {k: v for k, v in parts[0].items() if k not in ("records", "measurement")}
        docs[fname] = head(doc.pop("kind")) | doc | {
            "records": add_record_lists([p["records"] for p in parts], fname, warnings, labels)}

    for fname in sorted(f for f in common if f.startswith("overlaps_")):
        parts = [load(os.path.join(d, fname)) for d in dirs]
        docs[fname] = {"measurement": name} | add_overlaps(parts, fname, warnings)

    # ---- totals ----------------------------------------------------------------------------------
    labels_t = list(dict.fromkeys(t for s in summaries for t in s["totals"]))
    totals = {}
    for t in labels_t:
        recs = [s["totals"].get(t) for s in summaries]
        if any(r is None for r in recs):
            warnings.append(f"total {t!r} is not in every sample: counted as 0 where missing")
        totals[t] = add_records(recs, f"total {t}")
    in_rate = totals["input"]["rate_hz"]
    for t in totals.values():
        t["fraction_of_input"] = sig(t["rate_hz"] / in_rate) if in_rate else 0.0

    # ---- per-sample breakdown ----------------------------------------------------------------------
    samples = []
    for s, d, label in zip(summaries, dirs, labels):
        n = s["normalization"]
        samples.append({"sample": label, "raw": (s["input"]["raw"] or {}).get("id") if isinstance(s["input"]["raw"], dict)
                        else s["input"]["raw"], "measurement": s["measurement"], "results": d,
                        "complete": s.get("complete", True), "events": s["events"]["selected"],
                        "xsec_pb": n.get("xsec_pb"), "filter_eff": n.get("filter_eff"),
                        "scale_hz_per_unit_weight": n.get("scale_hz_per_unit_weight"),
                        "sumw_total": n.get("sumw_total"), "sumw_total_source": n.get("sumw_total_source"),
                        "totals_hz": {t: v["rate_hz"] for t, v in s["totals"].items()},
                        "fraction_of_combined": {t: sig(v["rate_hz"] / totals[t]["rate_hz"]) if totals[t]["rate_hz"] else 0.0
                                                 for t, v in s["totals"].items()}})
    by_text = {}                         # the same warning in several samples: one line
    for s, label in zip(summaries, labels):
        for w in s.get("warnings", []):
            by_text.setdefault(w, []).append(label)
    for w, labs in by_text.items():
        where = "all samples" if len(labs) == len(labels) else ", ".join(labs)
        warnings.append(f"[{where}] {w}")

    first = summaries[0]
    ev = {k: sum(s["events"][k] for s in summaries) for k in ("read", "selected")}
    summary = {
        **head("summary"),
        "measurement_info": {"name": name, "combined": created_now(), "steamrates_version": __version__},
        "combined_from": samples,
        "input": {"ntuples": {"id": "+".join(labels)}, "raw": None, "menu": first["input"].get("menu"),
                  "format": first["input"].get("format"), "n_samples": len(samples)},
        "complete": all(s.get("complete", True) for s in summaries),
        "missing_jobs": {lab: s["missing_jobs"] for s, lab in zip(summaries, labels) if s.get("missing_jobs")},
        "events": ev,
        "normalization": {"mode": "combined", "sample_mode": first["normalization"]["mode"],
                          "target_lumi": first["normalization"].get("target_lumi"),
                          "note": "sum of the samples' rates, each normalized with its own scale (combined_from)"},
        "merged_from": first["merged_from"],
        "totals": totals,
        "checks": {"combine": {"result": "ok", "description": "same mode, target luminosity, merge settings and "
                               "item descriptions in every sample; no sample given twice"}},
        "maps": first.get("maps"),
        "exclude_patterns": first.get("exclude_patterns"),
        "excluded_paths": [r["name"] for r in docs.get("excluded_paths.json", {}).get("records", [])],
        "paths_without_dataset": [r["name"] for r in docs.get("paths_without_dataset.json", {}).get("records", [])],
        "settings": first["settings"],
        "warnings": warnings,
    }
    docs["summary.json"] = summary

    # ---- CSV: same columns as the samples' CSV files -----------------------------------------------
    csvs = {}
    for cname, jname in CSV_FROM.items():
        if cname in common and jname in docs:
            with open(os.path.join(dirs[0], cname), newline="") as f:
                header = next(csv.reader(f))
            rows = [[" ".join(v) if isinstance(v, list) else ("" if v is None else v)
                     for v in (r.get(c, "") for c in header)] for r in docs[jname]["records"]]
            csvs[cname] = (header, rows)
    tot_names = list(totals)
    csvs["samples.csv"] = (["sample", "xsec_pb", "filter_eff", "events", "scale_hz_per_unit_weight", "complete"]
                           + [f"{t}_rate_hz" for t in tot_names] + [f"{t}_fraction_of_combined" for t in tot_names],
                           [[x["sample"], x["xsec_pb"], x["filter_eff"], x["events"], x["scale_hz_per_unit_weight"],
                             x["complete"]] + [x["totals_hz"].get(t, 0.0) for t in tot_names]
                            + [x["fraction_of_combined"].get(t, 0.0) for t in tot_names] for x in samples])
    if "paths_hlt.json" in docs:
        per = [{r["name"]: r["rate_hz"] for r in load(os.path.join(d, "paths_hlt.json"))["records"]} for d in dirs]
        csvs["paths_hlt_by_sample.csv"] = (
            ["name", "rate_hz", "rate_err_hz"] + labels,
            [[r["name"], r["rate_hz"], r["rate_err_hz"]] + [p.get(r["name"], 0.0) for p in per]
             for r in docs["paths_hlt.json"]["records"]])
    return docs, csvs


def write(docs, csvs, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    written = sorted(docs) + sorted(csvs)
    docs["summary.json"]["files"] = written
    for fname, doc in docs.items():
        compact = fname.startswith("overlaps_")
        _write_atomic(os.path.join(out_dir, fname),
                      lambda f, doc=doc, compact=compact: (json.dump(doc, f, indent=None if compact else 1,
                                                                     separators=(",", ":") if compact else None),
                                                           f.write("\n")))
    for fname, (header, rows) in csvs.items():
        def w(f, header=header, rows=rows):
            cw = csv.writer(f)
            cw.writerow(header)
            cw.writerows(rows)
        _write_atomic(os.path.join(out_dir, fname), w)
    for fname in KNOWN_FILES + ("samples.csv", "paths_hlt_by_sample.csv"):      # leftovers of an earlier combine
        if fname not in written and os.path.exists(os.path.join(out_dir, fname)):
            os.remove(os.path.join(out_dir, fname))


def print_summary(docs, out_dir, top=10):
    s = docs["summary.json"]
    t = s["totals"]
    lines = [f"Combined {len(s['combined_from'])} samples into {out_dir}/"
             + ("" if s["complete"] else "  ** INCOMPLETE: some samples have missing jobs **")]
    order = ["input", "standard", "parking", "scouting", "physics", "standard_parking", "all_datasets",
             "scouting_and_standard_parking", "l1", "l1_final"]
    shown = [k for k in order if k in t] + [k for k in t if k.startswith("regex_")]
    lines.append("  totals [Hz]: " + ", ".join(f"{k} {t[k]['rate_hz']:.6g} ± {t[k]['rate_err_hz']:.2g}" for k in shown))
    lines.append("  per sample [Hz]:")
    for x in s["combined_from"]:
        lines.append(f"    {x['sample']:<40} input {x['totals_hz'].get('input', 0):11.5g}"
                     + "".join(f"  {k} {x['totals_hz'].get(k, 0):9.4g}" for k in ("scouting", "standard") if k in t))
    paths = [p for p in docs.get("paths_hlt.json", {}).get("records", []) if p.get("kind") == "hlt"]
    if paths:
        lines.append(f"  top {top} HLT paths [Hz]: " + ", ".join(f"{p['name']} {p['rate_hz']:.4g}" for p in paths[:top]))
    for w in s["warnings"]:
        lines.append(f"  WARNING: {w}")
    print("\n".join(lines))


def main(argv=None):
    p = argparse.ArgumentParser(prog="steamrates combine", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter,
                                epilog=__doc__.split("\n\n", 1)[1])
    p.add_argument("workdirs", nargs="+", help="merged work dirs (or their results/ directories)")
    p.add_argument("-o", "--output", required=True, help="output directory (results in OUTPUT/results/)")
    p.add_argument("--name", help="name of the combined measurement (default: the output directory name)")
    p.add_argument("--allow-incomplete", action="store_true", help="combine samples merged with missing jobs")
    args = p.parse_args(argv)
    name = args.name or os.path.basename(os.path.abspath(args.output))
    try:
        docs, csvs = combine(args.workdirs, name, args.allow_incomplete)
    except CombineError as e:
        raise SystemExit(f"error: combine: {e}") from None
    out_dir = os.path.join(args.output, "results")
    write(docs, csvs, out_dir)
    print_summary(docs, out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
