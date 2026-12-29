"""Optional second scale, under the waste bottle: `pio run gravimetric_waste`. Off unless started.

The same hardware and the same dose method as the media scale; only the assignment differs: the waste
pump, remove_waste events, and a bottle that gets heavier. It never touches the effective D: less comes
out than went in because of evaporation, sampling and foam, and that is not a pump error. Written and
tested on recordings and simulation only; no waste scale was available."""
from __future__ import annotations
import click
from pioreactor.whoami import get_unit_name, get_assigned_experiment_name
from pioreactor.cli.run import run
from .job import GravimetricFeed


class GravimetricWaste(GravimetricFeed):
    job_name='gravimetric_waste'
    ROLE='waste';EVENT='remove_waste';SIGN=-1.
    published_settings={
      'card_status':{'datatype':'string','settable':False},
      'card_rate':{'datatype':'string','settable':False},
      'card_dose':{'datatype':'string','settable':False},
      'card_weight':{'datatype':'string','settable':False},
      'measurement_status':{'datatype':'string','settable':False},
    }
    def __init__(self,unit,experiment,config_path=None):
        super().__init__(unit,experiment,config_path)
        self.card_rate=None
        # Pioreactor runs the waste pump longer than needed on purpose, so its reported volume says
        # nothing about a weak run, and an emptied bottle has no line to fill
        self.engine.low_delivery_frac=0.;self.engine.line_fill_s=0.
    def start_passive_listeners(self):
        p=f'pioreactor/{self.unit}/{self.experiment}'
        self.subscribe_and_callback(self._on_pwm,[f'{p}/pwms/channel_dc',f'{p}/pwms/dc'],allow_retained=True)
        self.subscribe_and_callback(self._on_dose,f'{p}/dosing_events',allow_retained=False)
    def _auto_reservoir_event(self,ev):
        self._status('bottle_changed','Bottle changed')
        self.logger.info({'refill':'Waste bottle was emptied or replaced.','lift':'Waste bottle was lifted and put back.'}.get(ev['kind'],'Waste bottle put in place.'))
    def _feed_status(self):return False
    def _fault(self,status):
        super()._fault(status);self._set('card_rate',None)
    def _summary(self,r,sd,end,ser):
        ok=r['status'] in ('ok','no_culture_volume');n=r['doses']
        self._set('card_rate',f"{r['rate_ml_h']:.3f} \u00b1 {r['rate_ml_h']*r['uncertainty_pct']/100:.3f}" if ok else None)
        self._set('card_dose',f"{r['mean_ml']:.3f}" if n>=3 else None)
        self._status('ok' if ok else r['status'],None if ok else self._status_text(r))


@run.command(name='gravimetric_waste')
@click.option('--config-path',default=None)
def click_gravimetric_waste(config_path=None):
    unit=get_unit_name();exp=get_assigned_experiment_name(unit)
    with GravimetricWaste(unit,exp,config_path) as job:job.block_until_disconnected()
