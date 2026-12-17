import json

import pytest


def test_interfaces_found(run, indexed):
    out = run("txn", "--db", indexed[1])[1].splitlines()
    assert any(ln.endswith("u_acc.in  valid in_valid, ready in_ready, data in_data in_last")
               for ln in out)
    assert any(ln.endswith("u_acc.out  valid out_valid, ready out_ready, data out_data")
               for ln in out)


def test_transfers_and_stats(run, indexed):
    out = run("txn", "--db", indexed[1], "u_acc.in", "@2..", "--limit", "4")[1].splitlines()
    assert out[3].split()[0].startswith("#")  # numbered from the start of the trace
    assert out[3].split()[1:] == ["@7", "in_data=0x5", "in_last=0", "(waited", "2)"]
    # the fixture's producer drops in_valid while stalled (@48, ...): rule breaks
    assert ("  rule @48: in_valid dropped while stalled: valid fell before "
            "in_ready took the transfer") in out
    summary = next(ln for ln in out if " transfers in " in ln)
    assert summary.endswith(": 40 transfers in 60 cycles (0.67 per cycle), 10 packets; "
                            "stalled 13 cycles, wait per transfer max 2 mean 0.28; "
                            "idle 7 cycles")
    recs = json.loads(run("txn", "--db", indexed[1], "u_acc.out", "@2..", "--json")[1])
    assert [r["data"]["out_data"] for r in recs[:3]] == [0xa, 0x1a, 0x2a]


def test_latency_per_packet(run, indexed):
    out = run("txn", "--db", indexed[1], "u_acc.in", "@2..", "--to", "u_acc.out")[1]
    last = out.splitlines()[-1]
    assert last.endswith("10 packets, latency min 4 max 5 mean 4.70 cycles "
                         "(from the packet's first transfer)")


def test_unknown_interface(run, indexed):
    code, _, err = run("txn", "--db", indexed[1], "nope")
    assert code == 1 and "no valid/ready interface" in err


def _vcd(signals: dict[str, int], rows: list[dict]) -> str:
    """A VCD with a 10ns clock and the given signals set before each rising edge."""
    ids = {n: chr(34 + k) for k, n in enumerate(["clk", *signals])}
    out = ["$timescale 1ns $end", "$scope module t $end"]
    out += [f"$var wire {w} {ids[n]} {n} $end" for n, w in [("clk", 1), *signals.items()]]
    out += ["$upscope $end", "$enddefinitions $end"]

    def val(n, v):
        return f"{v}{ids[n]}" if signals.get(n, 1) == 1 else f"b{v:b} {ids[n]}"
    for k, row in enumerate(rows):
        out.append(f"#{k * 10}")
        out.append(val("clk", 0))
        out += [val(n, v) for n, v in row.items()]
        out.append(f"#{k * 10 + 5}")
        out.append(val("clk", 1))
    out.append(f"#{len(rows) * 10}")
    return "\n".join(out) + "\n"


@pytest.fixture
def conventions(run, tmp_path):
    sigs = {"a_vld": 1, "a_rdy": 1, "a_data": 8, "a_count": 8,
            "c_valid_i": 1, "c_ready_o": 1, "c_data_i": 8,
            "m_req": 1, "m_gnt": 1, "m_addr": 8,
            "ar_valid": 1, "ar_ready": 1, "ar_id": 2,
            "r_valid": 1, "r_ready": 1, "r_id": 2}
    z = dict.fromkeys(sigs, 0)
    rows = [dict(z) for _ in range(12)]
    # a: data 1 stalls a cycle and changes while stalled; then 2, 3
    rows[2].update(a_vld=1, a_data=1)
    rows[3].update(a_vld=1, a_data=9, a_rdy=1)
    rows[4].update(a_vld=1, a_data=2, a_rdy=1)
    rows[5].update(a_vld=1, a_data=3, a_rdy=1)
    rows[6].update(c_valid_i=1, c_ready_o=1, c_data_i=7, m_req=1, m_gnt=1, m_addr=0x40)
    # two reads, ids 1 then 2, answered out of order
    rows[2].update(ar_valid=1, ar_ready=1, ar_id=1)
    rows[3].update(ar_valid=1, ar_ready=1, ar_id=2)
    rows[5].update(r_valid=1, r_ready=1, r_id=2)
    rows[8].update(r_valid=1, r_ready=1, r_id=1)
    trace = tmp_path / "conv.vcd"
    trace.write_text(_vcd(sigs, rows))
    db = tmp_path / "conv.db"
    assert run("build", "--trace", trace, "--out", db, "--clock", "t.clk")[0] == 0
    return db


def test_naming_conventions_found(run, conventions):
    out = run("txn", "--db", conventions)[1]
    assert "t.a  valid a_vld, ready a_rdy, data a_data" in out  # a_count: not a payload word
    assert "t.c  valid c_valid_i, ready c_ready_o, data c_data_i" in out
    assert "t.m  valid m_req, ready m_gnt, data m_addr" in out


def test_rule_break_and_expect(run, conventions, tmp_path):
    code, out, _ = run("txn", "--db", conventions, "--fail", "t.a", "@0..")
    assert code == 3
    assert "  rule @2: a_data changed while stalled (a_vld high, a_rdy low)" in out
    exp = tmp_path / "exp.txt"
    exp.write_text("# expected\n9\na_data=0x2\n4\n5\n")
    out = run("txn", "--db", conventions, "t.a", "@0..", "--expect", exp)[1].splitlines()
    assert "  expect #2 @4 (line 3): a_data=0x3, expected 0x4" in out
    assert "  expect: 1 expected transfer missing; the trace has 3" in out
    assert out[-1] == "  expect: 4 expected, 2 matched, 1 differ"


def test_explicit_signals(run, conventions):
    out = run("txn", "--db", conventions, "--valid", "t.a_vld", "--ready", "t.a_rdy",
              "--data", "t.a_count", "@0..")[1].splitlines()
    assert out[0].split() == ["#0", "@2", "a_count=0x0", "(waited", "1)"]


def test_latency_paired_by_id(run, conventions):
    out = run("txn", "--db", conventions, "t.ar", "@0..", "--to", "t.r")[1].splitlines()
    assert out[0].split() == ["#0", "@1", "->", "@7", "6", "cycles", "ar_id=1"]
    assert out[1].split() == ["#1", "@2", "->", "@4", "2", "cycles", "ar_id=2"]
    assert "paired by ar_id/r_id" in out[-1]


@pytest.fixture
def axi(run, tmp_path):
    sigs = {"s_axi_arvalid": 1, "s_axi_arready": 1, "s_axi_arid": 2, "s_axi_araddr": 8,
            "s_axi_arlen": 8, "s_axi_rvalid": 1, "s_axi_rready": 1, "s_axi_rid": 2,
            "s_axi_rdata": 8, "s_axi_rresp": 2, "s_axi_rlast": 1}
    z = dict.fromkeys(sigs, 0)
    rows = [dict(z) for _ in range(14)]
    rows[2].update(s_axi_arvalid=1, s_axi_arready=1, s_axi_arid=1, s_axi_araddr=0x10,
                   s_axi_arlen=1)  # 2 beats asked
    rows[3].update(s_axi_arvalid=1, s_axi_arready=1, s_axi_arid=2, s_axi_araddr=0x40,
                   s_axi_arlen=0)  # 1 beat
    r = dict(s_axi_rvalid=1, s_axi_rready=1)
    rows[5].update(r, s_axi_rid=2, s_axi_rdata=0xaa, s_axi_rlast=1, s_axi_rresp=2)
    rows[7].update(r, s_axi_rid=1, s_axi_rdata=0x01)
    rows[8].update(r, s_axi_rid=1, s_axi_rdata=0x02)
    rows[9].update(r, s_axi_rid=1, s_axi_rdata=0x03, s_axi_rlast=1)  # one beat too many
    trace = tmp_path / "axi.vcd"
    trace.write_text(_vcd(sigs, rows))
    db = tmp_path / "axi.db"
    assert run("build", "--trace", trace, "--out", db, "--clock", "t.clk")[0] == 0
    return db


def test_axi_bursts(run, axi):
    code, out, _ = run("txn", "--db", axi, "s_axi_r", "@0..", "--bursts", "--fail")
    lines = out.splitlines()
    assert code == 3  # an error response
    assert lines[0].split()[:5] == ["#0", "@4..4", "1", "beat", "s_axi_rid=2"]
    assert "s_axi_rresp=SLVERR" in lines[0] and "s_axi_rdata=[0xaa]" in lines[0]
    assert "s_axi_rdata=[0x1 0x2 0x3]" in lines[1] and "3 beats" in lines[1]
    assert lines[-1] == ("t.s_axi_r: 2 bursts, beats min 1 max 3 mean 2.00; "
                         "1 with an error response")


def test_axi_read_latency_checks_burst_length(run, axi):
    code, out, _ = run("txn", "--db", axi, "s_axi_ar", "@0..", "--to", "s_axi_r", "--fail")
    lines = out.splitlines()
    assert code == 3
    assert lines[0].split()[:6] == ["#0", "@1", "->", "@8", "7", "cycles"]
    assert "(3 beats, s_axi_arlen says 2)" in lines[0]
    assert "(1 beat; s_axi_rresp=SLVERR)" in lines[1]
    assert lines[-1] == ("  rule #0 @1: s_axi_arlen=1 asks for 2 beats, the burst ending @8 "
                         "has 3")
