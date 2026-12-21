"""wave-scope's answers against pywellen read directly, cycle by cycle."""

import itertools

import pywellen

from hdl_scope.wave import expr as ex
from hdl_scope.wave import query
from hdl_scope.wave.trace import Point

SIGNALS = ["cnt_q", "tick_q", "u_acc.acc_q", "u_acc.state_q", "in_valid", "in_ready",
           "in_last", "out_ready", "u_acc.out_valid", "u_acc.out_data"]
CONDITIONS = [
    "u_acc.out_valid && !out_ready",
    "in_valid && in_ready && in_last",
    "u_acc.acc_q > 8'd20 || tick_q[2:0] == 3",
    "u_acc.state_q == 2 && !(tick_q[0] ^ tick_q[1])",
    "$rose(u_acc.out_valid)",
    "$past(cnt_q) != cnt_q && !in_valid",
    "$stable(u_acc.acc_q) && $past(tick_q, 3) == 4'd5",
    "(u_acc.acc_q + cnt_q) >> 1 > 8'd30",
    "{tick_q[1:0], in_last} == 3'b101",
    "&tick_q[1:0] || u_acc.state_q === 2'b10",
]


def oracle(trace):
    """(edges, {tail: [value at cycle n]}): the value at cycle n is the value just before
    rising edge n+1, read with pywellen's own value_at."""
    w = pywellen.Waveform(trace)
    by = {v.full_name: v for v in w.all_vars()}

    def find(tail):
        return min((v for n, v in by.items() if n.endswith("." + tail)),
                   key=lambda v: len(v.full_name))
    clk = find("clk")
    ch = []
    w.stream_changes(lambda t, s, v: ch.append((t, v)), [clk])
    edges = [t for (_, pv), (t, v) in itertools.pairwise(ch) if pv == 0 and v == 1]
    vals = {}
    for tail in SIGNALS:
        sig = find(tail).signal
        vals[tail] = [sig.value_at(edges[n + 1] - 1) for n in range(len(edges) - 1)]
    return edges, vals


def test_cycles_and_values(indexed, tr):
    edges, vals = oracle(indexed[0])
    assert tr.edges == edges
    for tail, series in vals.items():
        v = tr.one(tail)
        for n, want in enumerate(series):
            got = tr.at(v, Point(cycle=n))
            if isinstance(want, str):  # pywellen: a str for a value with x or z bits
                assert isinstance(got, str) and got.endswith(want.lstrip("0") or "0"), \
                    (tail, n, got, want)
            else:
                assert got == want, (tail, n, got, want)


def test_when_against_brute_force(indexed, tr):
    edges, vals = oracle(indexed[0])
    last = len(edges) - 2  # the oracle has no value for the last cycle
    for cond in CONDITIONS:
        e = ex.parse(cond)
        vars_ = ex.bind(e, tr)
        tails = {v.shown: next(t for t in SIGNALS if v.path.endswith("." + t.split("[")[0]))
                 for v in vars_}
        by = {v.shown: v for v in vars_}

        def get(name, n, by=by, tails=tails):
            return by[name].apply(vals[tails[name]][n]) if n >= 0 else None
        want = []
        for n in range(last + 1):
            env = ex.Env({name: get(name, n) for name in by},
                         lambda name, b, n=n: get(name, n - b))
            if ex.truth(e, env):
                want.append(n)
        res = query.when(tr, cond, f"@0..{last}", None, 0)
        got = [c for r in res.records for c in range(r["from"], r["to"] + 1)]
        assert got == want, cond


def test_show_against_pywellen(indexed, tr):
    edges, vals = oracle(indexed[0])
    last = len(edges) - 2
    names = ["cnt_q", "u_acc.acc_q", "tick_q[2:0]"]
    res = query.show(tr, names, f"@0..{last}", "hex", 0, fold=False)
    assert [r["cycle"] for r in res.records] == list(range(last + 1))
    for r in res.records:
        n = r["cycle"]
        assert r["values"]["cnt_q"] == vals["cnt_q"][n]
        assert r["values"]["u_acc.acc_q"] == vals["u_acc.acc_q"][n]
        assert r["values"]["tick_q[2:0]"] == vals["tick_q"][n] & 7
