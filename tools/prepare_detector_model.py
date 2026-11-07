"""Prepare the pinned FreestyleParser YOLO checkpoint for offline CPU inference.

Only this preparation tool imports Torch/Ultralytics. The player uses ONNX Runtime.
"""

import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import tempfile
import urllib.request


REVISION = "aaf72341eea41e49082a78b4ee68f0e3af7bd3e0"
WEIGHT_SHA = "1caa81c0195412efa411b632bcfb8c184939dddb6ae41f6a80c41b211ff257c3"
URL = f"https://raw.githubusercontent.com/aershov/freestyleparser/{REVISION}/models/yolo11s-seg.pt"


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weights", type=Path, help="Уже полученный checkpoint; иначе скачивается закреплённый файл")
    parser.add_argument("--output", type=Path, default=Path("data/models/yolo11s-seg"))
    args = parser.parse_args()
    if (args.output / "manifest.json").exists():
        # Rechecking an existing kit needs only the standard library, including
        # in a preparation venv where the player itself has never been installed.
        manifest = json.loads((args.output / "manifest.json").read_text(encoding="utf-8"))
        if (manifest.get("schema_version") != 1 or manifest.get("kind") != "yolo11-seg-coco-presence" or
                manifest.get("input_size") != 640 or manifest.get("classes") != [0, 8, 37]):
            raise ValueError("Неизвестный формат подготовленной модели")
        for name in ("model.onnx", "LICENSE"):
            if sha(args.output / name) != manifest.get("files", {}).get(name):
                raise ValueError(f"Контрольная сумма модели не совпала: {name}")
        print(args.output / "model.onnx")
        return
    if metadata.version("ultralytics") != "8.3.146":
        raise ValueError("Подготовка проверена с ultralytics==8.3.146")
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("YOLO_CONFIG_DIR", str(args.output / "preparation"))
    os.environ.setdefault("YOLO_AUTOINSTALL", "False")
    with tempfile.TemporaryDirectory(prefix="fvp-detector-", dir=args.output) as temp:
        weights = Path(temp) / "yolo11s-seg.pt"
        if args.weights:
            shutil.copyfile(args.weights, weights)
        else:
            with urllib.request.urlopen(URL, timeout=60) as source, weights.open("xb") as target:
                shutil.copyfileobj(source, target)
        if sha(weights) != WEIGHT_SHA:
            raise ValueError("Checkpoint отличается от проверенного FreestyleParser snapshot")
        import torch
        torch.set_num_threads(2)
        from ultralytics import YOLO
        model = YOLO(str(weights))
        exported = Path(model.export(format="onnx", imgsz=640, opset=17, simplify=False,
                                     dynamic=False, device="cpu", nms=False, batch=1))
        shutil.copyfile(exported, args.output / "model.onnx")
        package = metadata.distribution("ultralytics")
        license_file = next(item for item in package.files if item.name == "LICENSE")
        shutil.copyfile(package.locate_file(license_file), args.output / "LICENSE")
        manifest = {"schema_version": 1, "kind": "yolo11-seg-coco-presence", "input_size": 640,
                    "classes": [0, 8, 37], "class_names": {str(i): model.names[i] for i in (0, 8, 37)},
                    "source": URL, "source_revision": REVISION, "checkpoint_sha256": WEIGHT_SHA,
                    "license": "AGPL-3.0", "ultralytics": metadata.version("ultralytics"),
                    "torch": metadata.version("torch"), "onnx": metadata.version("onnx"),
                    "files": {name: sha(args.output / name) for name in ("model.onnx", "LICENSE")}}
        staging = args.output / "manifest.json.tmp"
        staging.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(staging, args.output / "manifest.json")
    print(args.output / "manifest.json")


if __name__ == "__main__":
    main()
