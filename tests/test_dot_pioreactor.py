"""The UI starts a calibration in the web server process, which runs as
www-data with home /var/www. The plugin folder must come from DOT_PIOREACTOR, as Pioreactor's own does."""
import os, subprocess, sys
from pathlib import Path
import pioreactor_gravimetric

ROOT = Path(pioreactor_gravimetric.__file__).parents[1]


def _default(**env):
    e = {k: v for k, v in os.environ.items() if k != 'DOT_PIOREACTOR'}
    e.update(env)
    code = ('import importlib.util as u; s=u.spec_from_file_location("c", r"%s"); m=u.module_from_spec(s); '
            's.loader.exec_module(m); print(m.DEFAULT); print(m.LEGACY[0])' % (ROOT / 'pioreactor_gravimetric' / 'configuration.py'))
    return [Path(x) for x in subprocess.run([sys.executable, '-c', code], env=e, capture_output=True, text=True, check=True).stdout.split('\n') if x]


def test_config_folder_follows_dot_pioreactor_not_the_users_home():
    d, legacy = _default(DOT_PIOREACTOR=os.path.join('srv', 'pio', '.pioreactor'), HOME='/var/www', USERPROFILE='/var/www')
    assert d == Path('srv/pio/.pioreactor/storage/gravimetric_feed/config.json')
    assert legacy == Path('srv/pio/.pioreactor/storage/gravimetric_feed_handoff/config.json')


def test_config_folder_falls_back_to_home():
    d, _ = _default(HOME='/home/x', USERPROFILE='/home/x')
    assert d == Path('/home/x/.pioreactor/storage/gravimetric_feed/config.json')
    assert _default(DOT_PIOREACTOR='', HOME='/home/x', USERPROFILE='/home/x')[0] == d
