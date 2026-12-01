import os
import sys
from pathlib import Path

os.environ["IPCC_LOAD_MODELS"] = "0"                 # no embedding model in unit tests
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
