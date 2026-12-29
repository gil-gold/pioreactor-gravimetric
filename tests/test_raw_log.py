"""The optional raw log (raw_log_path): one row per second; a problem with it never stops the measurement."""
import json, sys, tempfile, time as _time, types
from pathlib import Path
import pytest
import test_job_contract as jc
from test_job_contract import _job, _chemostat, _sched


def _raw_run(path):
    starts = [600 + 1200 * k for k in range(3)]
    job, clock, p, j = _job(publish_interval_s=300, raw_log_path=str(path), reconnect_initial_s=.001, reconnect_max_s=.001)
    job.time = types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: 1.8e9 + clock[0],
                                     strftime=_time.strftime, localtime=_time.localtime)
    fake = jc._FakeSerial(job, clock, _chemostat(starts), 3000, _sched(starts))
    job.SerialJSON = fake; fake.j = j
    j.faults = []; orig = j._fault
    def fault(status):                                # a raw-log problem must never become a reader fault:
        j.faults.append(status); orig(status); j._stop.set()   # stop at the first one (fails fast, no reconnect loop)
    j._fault = fault
    j._reader()
    return j


def test_raw_log_has_one_row_per_second():
    d = Path(tempfile.mkdtemp()); path = d / 'sub' / 'raw_1s.csv'
    j = _raw_run(path)
    rows = path.read_text().splitlines()
    assert rows[0] == 'unix_time,iso_time,n,mean_raw,median_raw,sd_raw,min_raw,max_raw,seq_gaps,bad_lines'
    assert 2900 <= len(rows) - 1 <= 3001                         # one row per second
    assert all(int(r.split(',')[2]) == 10 for r in rows[2:-2])  # 10 Hz -> n=10
    assert j.faults == []


def test_raw_log_failure_never_stops_the_measurement():
    d = Path(tempfile.mkdtemp()); blocker = d / 'file'; blocker.write_text('x')
    j = _raw_run(blocker / 'raw.csv')                            # parent is a file: cannot be created
    assert any(l == 'W' and 'raw log disabled' in m for l, m in j.logger.msgs)
    assert sum(1 for l, m in j.logger.msgs if 'raw log disabled' in m) == 1
    assert j.faults == []
    assert [json.loads(pl) for t, pl, _ in j.sent if t.endswith('/dose')]   # doses still measured
    assert j.measurement_status != 'reader_error'


def test_raw_log_is_off_by_default():
    job, clock, p, j = _job()
    assert j._raw_path is None
