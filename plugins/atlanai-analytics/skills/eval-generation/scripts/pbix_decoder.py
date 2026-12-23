"""Run the installed Power BI model decoder in the locked plugin environment."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from eval_builder.sources.powerbi.model import _decoder_main  # noqa: E402

if __name__ == "__main__":
    sys.exit(_decoder_main(sys.argv[1]) if len(sys.argv) == 2 else 2)
