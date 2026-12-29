"""Pioreactor shows a Pause button for every job. For this one it changes nothing, and it says so."""
import json, types
import test_job_contract as jc


def test_pause_keeps_measuring_and_says_so():
    job = jc._load_job(); j = job.GravimetricFeed('w1', 'exp1', str(jc._cfg())); j.on_ready_to_sleeping()
    assert any('Pause does not stop the scale' in m for _, m in j.logger.msgs)
    ser = types.SimpleNamespace(error_count=0, seq_gaps=0, bad_lines=0, last_error=None); j.on_ready()
    import time
    t = time.monotonic(); j._process(ser, [types.SimpleNamespace(t_monotonic=t - i / 10, raw=200000 + i) for i in range(30, 0, -1)])
    assert j.card_weight is not None and abs(float(j.card_weight) - 200) < 1
    j.on_disconnected()
