import os
import sys
from pathlib import Path

# Ensure project root is in sys.path for test discovery
root_dir = str(Path(__file__).resolve().parent.parent)
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

# Prevent PyMongo from attempting SRV DNS lookups against Atlas in offline/sandbox environments
os.environ["MONGODB_URI"] = "mongodb://127.0.0.1:27017/test_db"

try:
    from app.core.config import settings
    if "mongodb+srv" in str(getattr(settings, "MONGODB_URI", "")):
        settings.MONGODB_URI = "mongodb://127.0.0.1:27017/test_db"
except Exception:
    pass

