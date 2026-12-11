"""Launcher: ``blender -b -P _run.py -- "<script>|<arg>"`` runs ``<script>`` with ``<arg>`` as its one argument. Blender swallows Python
exceptions from ``-P`` scripts (exit code 0, traceback on stderr, which the farm does not capture); this prints them to stdout as
``ENGINE ERROR`` lines and exits 1 so a failed job fails."""
import sys, traceback, os
spec = sys.argv[sys.argv.index("--") + 1]
script, arg = spec.split("|", 1)
sys.argv = sys.argv[:sys.argv.index("--") + 1] + [arg]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    exec(compile(open(script).read(), script, "exec"), {"__name__": "__main__", "__file__": os.path.abspath(script)})
except SystemExit:
    raise
except BaseException:
    print("ENGINE ERROR " + traceback.format_exc().replace("\n", "\nENGINE ERROR "), flush=True)
    sys.exit(1)
