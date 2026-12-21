import json

import pytest

from hdl_scope.wave import check as ck
from hdl_scope.wave.trace import QueryError


def test_a_protocol_rule_the_fixture_breaks(run, indexed):
    # The source drops in_valid while stalled (a gap every eighth cycle): AXI forbids that.
    out = run("check", "--db", indexed[1], "in_valid && !in_ready |=> in_valid")[1]
    assert out.splitlines() == [
        "in_valid && !in_ready |=> in_valid: 13 attempts in @reset.., 11 passed, 2 failed",
        "  failed @23: antecedent matched @23; the consequent has no match from @24",
        "      @24: in_valid=0, in_ready=1",
        "  failed @47: antecedent matched @47; the consequent has no match from @48",
        "      @48: in_valid=0, in_ready=1",
    ]
    rec = json.loads(run("check", "--db", indexed[1], "in_valid && !in_ready |=> in_valid",
                         "--first", "1", "--json")[1])[0]
    assert rec["failed"] == 2 and [f["at"] for f in rec["failures"]] == [23]


@pytest.mark.parametrize("prop,summary", [
    ("in_valid && in_ready && in_last |=> sum_valid", "10 attempts in @reset.., 10 passed, 0 failed"),
    ("sum_valid |-> ##[0:2] out_ready", "13 attempts in @reset.., 13 passed, 0 failed"),
    ("sum_valid && !out_ready |=> $stable(u_acc.out_data)", "3 attempts in @reset.., 3 passed, 0 failed"),
    ("$rose(sum_valid) |-> ##[1:3] !sum_valid", "10 attempts in @reset.., 10 passed, 0 failed"),
    ("sum_valid |-> ##3 !sum_valid",
     "13 attempts in @reset.., 12 passed, 0 failed, 1 unfinished at the end of the trace"),
    ("in_valid |-> ##[1:$] sum_valid",
     "53 attempts in @reset.., 51 passed, 0 failed, 2 unfinished at the end of the trace"),
])
def test_properties(run, indexed, prop, summary):
    # from @2: Verilator's run leaves reset at @2, Icarus's at @1
    out = run("check", "--db", indexed[1], prop, "--in", "@2..")[1]
    assert out.splitlines()[0] == f"{prop}: {summary.replace('@reset..', '@2..')}"


def test_invariant_and_disable(run, indexed):
    out = run("check", "--db", indexed[1], "cnt_q < 8'd40", "--in", "@2..")[1].splitlines()
    assert out[0].endswith("60 attempts in @2.., 57 passed, 3 failed")
    # three failures in a row are one run, with the values where it starts
    assert out[1] == "  failed @59..61 (3 attempts): the condition does not hold"
    assert out[2].strip() == "@59: cnt_q=0x28"
    # sum_valid |-> out_ready fails where the sink stalls (tick_q[1:0] == 0); disable those
    base = run("check", "--db", indexed[1], "sum_valid |-> out_ready")[1].splitlines()[0]
    off = run("check", "--db", indexed[1],
              "disable iff (tick_q[1:0] == 0) sum_valid |-> out_ready")[1].splitlines()[0]
    assert ", 3 failed" in base and off.endswith(", 0 failed")


def test_sequences_in_the_antecedent(run, indexed):
    # an item accepted, then the next cycle another: the sum is not yet out
    out = run("check", "--db", indexed[1],
              "in_valid && in_ready ##1 in_valid && in_ready && !in_last |-> !sum_valid")[1]
    assert out.splitlines()[0].endswith(" 0 failed")


@pytest.mark.parametrize("bad", ["a ##1 b", "a |-> ##1", "a |-> ##[3:1] b", "a |-> b |-> c",
                                 "disable iff (a b |-> c", "a |-> b ##1 ##1 c"])
def test_errors(bad):
    with pytest.raises(QueryError):
        ck.parse(bad)


def test_fail_exit_status_and_strict(run, indexed):
    db = indexed[1]
    assert run("check", "--db", db, "in_valid && !in_ready |=> in_valid", "--fail")[0] == 3
    assert run("check", "--db", db, "sum_valid |-> ##[0:2] out_ready", "--fail")[0] == 0
    # an attempt open at the end: unfinished, or a failure with --strict
    prop = "sum_valid |-> ##3 !sum_valid"
    assert run("check", "--db", db, prop, "--in", "@2..", "--fail")[0] == 0
    code, out, _ = run("check", "--db", db, prop, "--in", "@2..", "--strict", "--fail")
    assert code == 3 and "did not match by the end of the trace" in out
    assert run("xcheck", "--db", db, "--fail")[0] == 0
