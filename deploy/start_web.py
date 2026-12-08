"""Production entrypoint; never creates trial users or changes payment settings."""
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def prepare_environment():
    if os.getenv("PROHEAT_COMMUNITY_ENABLED", "false").lower() != "true":
        return
    data = Path(os.environ["PROHEAT_DATA_DIR"]).resolve()
    database = Path(os.environ["PROHEAT_DB_PATH"]).resolve()
    if not database.is_file() or not database.is_relative_to(data):
        raise RuntimeError("La base existente debe estar dentro del volumen persistente.")
    if (database.parent / "prueba_comunidad.json").exists():
        raise RuntimeError("No se admite una base marcada de prueba en produccion.")
    if os.getenv("PROHEAT_COMMUNITY_PAYMENTS_MODE", "off").lower() not in {"off", "live"}:
        raise RuntimeError("Produccion no admite pagos mock ni sandbox de Connect.")
    # Only supply Linux defaults, preserving explicit operator configuration.
    os.environ.setdefault("PROHEAT_CONTENT_PYTHON", sys.executable)
    os.environ.setdefault("PROHEAT_CONTENT_MODEL", str(ROOT / "models/model_quantized.onnx"))
    if os.getenv("PROHEAT_CONTENT_ANALYSIS", "false").lower() == "true":
        from community_content_scanner import verify_model
        import onnxruntime
        from PIL import Image
        verify_model(Path(os.environ["PROHEAT_CONTENT_MODEL"]))
        ffmpeg = os.getenv("PROHEAT_FFMPEG") or shutil.which("ffmpeg")
        if not ffmpeg or not Path(ffmpeg).with_name("ffprobe").is_file():
            raise RuntimeError("Se requieren FFmpeg y FFprobe para revisar los videos.")
        os.environ.setdefault("PROHEAT_FFMPEG", ffmpeg)
    print("Connect: configuracion de produccion verificada.", flush=True)


if __name__ == "__main__":
    prepare_environment()
    os.chdir(ROOT)
    os.execv(sys.executable, [sys.executable, "-m", "uvicorn", "backend:app", "--host", "0.0.0.0", "--port", os.getenv("PORT", "8000")])
