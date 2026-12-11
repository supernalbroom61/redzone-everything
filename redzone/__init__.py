"""Pulse."""
try:   # one data folder on this PC for every copy of Pulse (see datahome.py)
    from redzone import datahome as _datahome
    _datahome.ensure()
except Exception:   # never stop Pulse from starting over this
    pass
