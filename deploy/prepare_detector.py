"""Build-time download of the already used, pinned local content model."""
import hashlib
import os
from pathlib import Path
import time
import urllib.request

REVISION = "1ceb3c7fe1e9f3f2507e6df577437f23a9149fd5"
SHA256 = "d9afb1e057104e6cc8616d174f0f6a8b8b0389c839eea7d5efa4bdf1a77efd27"
URL = f"https://huggingface.co/onnx-community/nsfw_image_detection-ONNX/resolve/{REVISION}/onnx/model_quantized.onnx"
SIZE = 87333629


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def prepare(destination=None):
    target = Path(destination) if destination else Path(__file__).resolve().parents[1] / "models/model_quantized.onnx"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and target.stat().st_size == SIZE and digest(target) == SHA256:
        print("Detector: modelo existente verificado.", flush=True)
        return target
    partial = target.with_suffix(".download")
    for attempt in range(3):
        try:
            request = urllib.request.Request(URL, headers={"User-Agent": "ProHeat-Connect-build/1"})
            with urllib.request.urlopen(request, timeout=120) as response, partial.open("wb") as output:
                size = 0
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > SIZE:
                        raise ValueError("El modelo excede el tamano esperado.")
                    output.write(chunk)
            if size != SIZE or digest(partial) != SHA256:
                raise ValueError("El modelo no coincide con la version verificada.")
            os.replace(partial, target)
            print("Detector: descarga y SHA256 correctos.", flush=True)
            return target
        except Exception:
            partial.unlink(missing_ok=True)
            if attempt == 2:
                raise
            time.sleep(2)


if __name__ == "__main__":
    prepare()
