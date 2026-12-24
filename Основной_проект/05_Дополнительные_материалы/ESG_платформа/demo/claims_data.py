"""Read the same data as the verified annual tables in the project."""
from pathlib import Path
import subprocess
import sys

demo = Path(__file__).resolve().parent
script = demo.parent/'public_register.py'
subprocess.run([sys.executable, str(script), str(demo)], check=True)
