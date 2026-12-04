import os
import sys
from pathlib import Path
import shutil
import tempfile

# Ensure backend root is always on sys.path regardless of working directory
backend_dir = Path(__file__).resolve().parent.parent
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

# Keep test writes out of the user's local prediction-history database.
test_database_dir = Path(tempfile.mkdtemp(prefix="vehicle-health-tests-"))
os.environ["DATABASE_URL"] = f"sqlite:///{(test_database_dir / 'history.db').as_posix()}"


def pytest_sessionfinish(session, exitstatus):
    try:
        from app.db.database import engine

        if engine is not None:
            engine.dispose()
    except ImportError:
        pass

    database_path = test_database_dir / "history.db"
    if test_database_dir.exists():
        shutil.rmtree(test_database_dir)
