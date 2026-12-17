import json


def test_interfaces_found(run, indexed):
    out = run("txn", "--db", indexed[1])[1].splitlines()
    assert any(ln.endswith("u_acc.in  valid in_valid, ready in_ready, data in_data in_last")
               for ln in out)
    assert any(ln.endswith("u_acc.out  valid out_valid, ready out_ready, data out_data")
               for ln in out)


def test_transfers_and_stats(run, indexed):
    out = run("txn", "--db", indexed[1], "u_acc.in", "@2..", "--limit", "4")[1].splitlines()
    assert out[3].split() == ["@7", "in_data=0x5", "in_last=0", "(waited", "2)"]
    assert out[-1].endswith(": 40 transfers in 60 cycles (0.67 per cycle), 10 packets; "
                            "stalled 13 cycles, wait per transfer max 2 mean 0.33; "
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
