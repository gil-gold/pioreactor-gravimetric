#!/bin/bash
# config.json k -> first active Pioreactor calibration (never replaces one)
/opt/pioreactor/venv/bin/python3 -c "from pioreactor_gravimetric.calibration import migrate_config_k; print(migrate_config_k())" || true
