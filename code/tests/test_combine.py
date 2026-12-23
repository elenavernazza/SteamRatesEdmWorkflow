"""combine: two MC samples with different cross sections add up to the brute-force sum of
scale_s x (events of sample s) for rates, pure rates, totals and overlaps; refusals."""

import json
import math

import numpy as np
import pytest

from steamrates.merging.combine import CombineError, combine, main, write
from steamrates.merging.merge import merge
from steamrates.merging.results import write_results

from test_merge import read_bits, run_measurement

EXTRA = """
raw:
  McRawA:
    type: mc
    normalization: {{mode: cross_section, xsec_pb: 1000.0, filter_eff: 1.0, target_lumi: 7.5}}
  McRawB:
    type: mc
    normalization: {{mode: cross_section, xsec_pb: 20.0, filter_eff: 0.1, target_lumi: 7.5}}
ntuples:
  McNanoA: {{raw: McRawA, format: nano, inputs: ["{a}"], complete: true}}
  McNanoB: {{raw: McRawB, format: nano, inputs: ["{b}"], complete: true}}
"""


@pytest.fixture
def two_samples(catalog_dir, write_config, tmp_path):
    a, b = str(tmp_path / "mc" / "m0.root"), str(tmp_path / "mc" / "m1.root")
    (tmp_path / "catalog" / "extra.yaml").write_text(EXTRA.format(a=a, b=b))
    wds = {}
    for s in ("A", "B"):
        cfg = write_config(f"name: mc{s}\ninput: {{ntuples: McNano{s}}}\njobs: {{events_per_job: 100}}\n",
                           name=f"mc{s}.yaml")
        wd = run_measurement(cfg, str(tmp_path / f"wd{s}"), catalog_dir)
        write_results(merge(wd.path), wd.p("results"))
        wds[s] = wd
    ev = {"A": read_bits([a]), "B": read_bits([b])}
    scale = {s: x * f * 7.5 * 0.01 / len(ev[s]["run"]) for s, x, f in (("A", 1000.0, 1.0), ("B", 20.0, 0.1))}
    return wds, ev, scale


def brute(ev, scale, sel):
    """Σ_s scale_s x (events of s passing sel), and its uncertainty."""
    rate = sum(scale[s] * sel(ev[s]).sum() for s in ev)
    err = math.sqrt(sum(scale[s] ** 2 * sel(ev[s]).sum() for s in ev))
    return rate, err


def test_combine_matches_brute_force(two_samples, tmp_path):
    wds, ev, scale = two_samples
    out = str(tmp_path / "comb")
    assert main([wds["A"].path, wds["B"].path, "-o", out]) == 0
    res = lambda f: json.load(open(f"{out}/results/{f}"))   # noqa: E731
    summary = res("summary.json")
    approx = lambda x: pytest.approx(x, rel=1e-5)            # outputs have 6 significant digits   # noqa: E731

    assert summary["normalization"]["mode"] == "combined" and len(summary["combined_from"]) == 2
    assert summary["totals"]["input"]["rate_hz"] == approx((1000.0 + 2.0) * 7.5 * 0.01)
    assert summary["totals"]["input"]["count"] == len(ev["A"]["run"]) + len(ev["B"]["run"])
    either = lambda e: e["HLT_A"] | e["HLT_B"]                # noqa: E731
    r, _ = brute(ev, scale, either)
    assert summary["totals"]["regex_HLT"]["rate_hz"] == approx(r)
    assert summary["totals"]["regex_HLT"]["fraction_of_input"] == approx(r / summary["totals"]["input"]["rate_hz"])

    paths = {p["name"]: p for p in res("paths_hlt.json")["records"]}
    r, e = brute(ev, scale, lambda x: x["HLT_A"])
    assert paths["HLT_A"]["rate_hz"] == approx(r) and paths["HLT_A"]["rate_err_hz"] == approx(e)
    r, _ = brute(ev, scale, lambda x: x["HLT_A"] & ~x["HLT_B"])          # pure: no other HLT_ path
    assert paths["HLT_A"]["pure_rate_hz"] == approx(r)

    ov = res("overlaps_paths.json")
    i, j = ov["rows"].index("HLT_A"), ov["rows"].index("HLT_B")
    entry = {(x[0], x[1]): x for x in ov["entries"]}[(min(i, j), max(i, j))]
    r, e = brute(ev, scale, lambda x: x["HLT_A"] & x["HLT_B"])
    assert entry[3] == approx(r) and entry[4] == approx(e)
    assert entry[2] == (ev["A"]["HLT_A"] & ev["A"]["HLT_B"]).sum() + (ev["B"]["HLT_A"] & ev["B"]["HLT_B"]).sum()

    by_sample = open(f"{out}/results/paths_hlt_by_sample.csv").read().splitlines()
    assert by_sample[0] == "name,rate_hz,rate_err_hz,McNanoA,McNanoB"
    assert "samples.csv" in summary["files"]


def test_combine_refusals(two_samples, tmp_path):
    wds, _, _ = two_samples
    with pytest.raises(CombineError, match="at least two"):
        combine([wds["A"].path], "x")
    with pytest.raises(CombineError, match="given twice"):
        combine([wds["A"].path, wds["A"].path], "x")
    # different target luminosity
    p = wds["B"].p("results", "summary.json")
    s = json.load(open(p))
    s["normalization"]["target_lumi"] = 5.0
    json.dump(s, open(p, "w"))
    with pytest.raises(CombineError, match="target luminosities"):
        combine([wds["A"].path, wds["B"].path], "x")
    # an item described differently (e.g. a path excluded in one sample only)
    s["normalization"]["target_lumi"] = 7.5
    json.dump(s, open(p, "w"))
    q = wds["B"].p("results", "paths_hlt.json")
    d = json.load(open(q))
    d["records"][0]["excluded"] = not d["records"][0]["excluded"]
    json.dump(d, open(q, "w"))
    with pytest.raises(CombineError, match="'excluded' differs"):
        combine([wds["A"].path, wds["B"].path], "x")


def test_combined_result_cannot_be_combined_again(two_samples, tmp_path):
    wds, _, _ = two_samples
    docs, csvs = combine([wds["A"].path, wds["B"].path], "c")
    write(docs, csvs, str(tmp_path / "c" / "results"))
    with pytest.raises(CombineError, match="already a combined"):
        combine([str(tmp_path / "c"), wds["A"].path], "x")
