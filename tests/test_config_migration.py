import json
from pathlib import Path

from pioreactor_gravimetric.configuration import resolve, load, save

CAL = {'serial_port': '/dev/x', 'device_id': 'scale-01', 'zero_counts': 31500, 'counts_per_g': 1256.5,
       'culture_volume_ml': 20, 'density_g_ml': 1.0}


def test_legacy_calibration_is_copied_never_moved(tmp_path):
    old = tmp_path / 'gravimetric_feed_handoff' / 'config.json'; old.parent.mkdir(); old.write_text(json.dumps(CAL))
    new = tmp_path / 'gravimetric_feed' / 'config.json'
    p, note = resolve(None, default=new, legacy=[old])
    assert p == new and note.startswith('migrated_from:')
    assert old.exists() and old.read_bytes() == new.read_bytes()        # original untouched
    assert load(p)['counts_per_g'] == 1256.5
    new.write_text(json.dumps({**CAL, 'counts_per_g': 999}))
    p, note = resolve(None, default=new, legacy=[old])
    assert note == 'default' and load(p)['counts_per_g'] == 999            # never overwritten by legacy


def test_stale_config_ini_path_to_legacy_location_still_finds_the_calibration(tmp_path):
    old = tmp_path / 'gravimetric_feed_handoff' / 'config.json'; old.parent.mkdir(); old.write_text(json.dumps(CAL))
    new = tmp_path / 'gravimetric_feed' / 'config.json'
    p, note = resolve(str(old), default=new, legacy=[old])                  # existing explicit path wins
    assert p == old and note == 'configured'
    gone = tmp_path / 'elsewhere' / 'config.json'
    p, note = resolve(str(gone), default=new, legacy=[old])                 # explicit missing path is reported, not guessed
    assert p == gone and note == 'configured_missing'


def test_nothing_anywhere_is_reported_missing(tmp_path):
    p, note = resolve(None, default=tmp_path / 'a' / 'config.json', legacy=[tmp_path / 'b' / 'config.json'])
    assert note == 'missing' and not p.exists()


def test_save_is_atomic_and_keeps_a_backup(tmp_path):
    p = tmp_path / 'config.json'; save(CAL, p); save({**CAL, 'culture_volume_ml': 30}, p)
    assert json.loads(p.read_text())['culture_volume_ml'] == 30
    assert json.loads((tmp_path / 'config.json.bak').read_text())['culture_volume_ml'] == 20
    assert not list(tmp_path.glob('*.tmp'))


def test_stale_legacy_settings_path_is_ignored_when_the_1_0_file_exists(tmp_path):
    """Review 3 m4: config.ini still points at the OLD file, the calibration protocol
    wrote the NEW one -> the job must read the new one (both calibrations differ)."""
    old = tmp_path / 'old' / 'config.json'; old.parent.mkdir(); old.write_text(json.dumps({'counts_per_g': 1256.5}))
    new = tmp_path / 'new' / 'config.json'; new.parent.mkdir(); new.write_text(json.dumps({'counts_per_g': 1300.0}))
    p, note = resolve(configured=str(old), default=str(new), legacy=[str(old)])
    assert p == new and 'stale' in note
    assert json.loads(p.read_text())['counts_per_g'] == 1300.0
    assert old.exists() and json.loads(old.read_text())['counts_per_g'] == 1256.5   # untouched
