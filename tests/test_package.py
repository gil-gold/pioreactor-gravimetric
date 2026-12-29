"""The package metadata: one version everywhere, and every data file is shipped."""
import re
from pathlib import Path
import pytest
import pioreactor_gravimetric as G

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'pioreactor_gravimetric'
tomllib = pytest.importorskip('tomllib')           # Python 3.11 or newer
META = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))


def test_the_version_and_the_author_are_the_same_everywhere():
    p = META['project']; assert p['version'] == G.__version__ == G.__plugin_version__ and p['name'] == G.__plugin_name__ and p['authors'][0]['name'] == G.__plugin_author__
    assert re.search(r'^## (\S+)', (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8'), re.M).group(1) == p['version']


def test_every_data_file_is_shipped():
    shipped = {f for pat in META['tool']['setuptools']['package-data']['pioreactor_gravimetric'] for f in PKG.glob(pat)}
    data = {f for f in PKG.rglob('*') if f.is_file() and f.suffix not in ('.py', '.pyc')}; assert data and shipped == data


def test_pioreactor_finds_the_plugin():
    assert META['project']['entry-points']['pioreactor.plugins'] == {'pioreactor_gravimetric': 'pioreactor_gravimetric'}
