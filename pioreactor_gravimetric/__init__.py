__version__='1.3.0'
__plugin_name__='pioreactor-gravimetric'
__plugin_version__=__version__
__plugin_author__='Milo Lab (G.I. Goldberg)'
__status__='release; what was and was not tested is in README.md'
# Import problems are recorded and logged instead of silently swallowed;
# verify_install.py reports IMPORT_ERRORS.
import logging as _logging
IMPORT_ERRORS={}
try:
    from .job import click_gravimetric_feed
except Exception as _e:
    IMPORT_ERRORS['job']=repr(_e)
    _logging.getLogger('pioreactor_gravimetric').warning(f'gravimetric_feed job not loaded: {_e!r}')
try:
    from .waste import click_gravimetric_waste   # optional second scale; does nothing until it is started
except Exception as _e:
    IMPORT_ERRORS['waste']=repr(_e)
    _logging.getLogger('pioreactor_gravimetric').warning(f'gravimetric_waste job not loaded: {_e!r}')
try:
    from .leader import register
    LEADER_REGISTERED=register()
except Exception as _e:
    IMPORT_ERRORS['leader']=repr(_e);LEADER_REGISTERED=False
    _logging.getLogger('pioreactor_gravimetric').warning(f'gravimetric DB registration failed: {_e!r}')
try:
    from . import calibration as _calibration   # registers the media_scale calibration protocol
except Exception as _e:
    IMPORT_ERRORS['calibration']=repr(_e)