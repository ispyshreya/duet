import sys

from duet.cli import main

for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(errors="replace")  # a legacy console code page must not crash a run
sys.exit(main())
