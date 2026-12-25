"""Trusted Studio host raster worker for a registered stream frame."""
import sys
from .streaming import materialize
if __name__=='__main__':
    if len(sys.argv)!=5:raise SystemExit('Expected registry directory, surface, frame and output')
    materialize(sys.argv[1],sys.argv[2],int(sys.argv[3]),sys.argv[4])
