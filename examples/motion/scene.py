"""motion engine real native acceptance fixture (run via bounce/run.py)."""
from motion_engine.smoke import fixture

def build():
    return fixture()
