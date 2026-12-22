"""A native trainer must see every frozen member, including long Windows filenames."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from reefvision.domain.errors import ValidationError
from reefvision.ml.adapters import ultralytics_training
from reefvision.storage.projects import filesystem_io_path


def test_native_reader_preserves_long_paths_and_refuses_partial_cohorts(tmp_path: Path) -> None:
    from ultralytics.data.dataset import YOLODataset
    from ultralytics.data.utils import check_det_dataset

    root = tmp_path
    while len(str(root)) < 197:
        root /= "deep-folder-component"
    dataset = root / "dataset"
    frozen = []
    for split in ("train", "validation"):
        for sub in ("images", "labels"):
            filesystem_io_path(dataset / sub / split).mkdir(parents=True)
        for i in (1, 2):
            name = "reviewed-frozen-source-" + ("x" * 80) + str(i)
            relative = Path("images") / split / (name + ".png")
            pic = filesystem_io_path(dataset / relative)
            Image.new("RGB", (32, 27), (115, i, 25)).save(pic)
            filesystem_io_path(dataset / "labels" / split / (name + ".txt")).write_text(
                "0 .5 .5 .25 .25\n"
            )
            frozen.append({"image_path": relative.as_posix(), "split": split})
    filesystem_io_path(root / "dataset-manifest.json").write_text(json.dumps({"items": frozen}))
    datafile = dataset / "data.yaml"
    filesystem_io_path(datafile).write_text(
        "train: images/train\nval: images/validation\nnames: [coral]\n"
    )
    ultralytics_training.configure_local_training_runtime()
    args = ultralytics_training.local_training_arguments(
        {"data": str(datafile), "project": str(root / "runs")}
    )
    data = check_det_dataset(args["data"])

    def read(key: str):
        return YOLODataset(img_path=data[key], data=data, imgsz=32, task="detect", augment=False)

    train, val = read("train"), read("val")
    assert len(train.im_files) == len(val.im_files) == 2
    for image in train.im_files + val.im_files:
        with Image.open(image) as sample:
            assert sample.size == (32, 27) and len(image) > 260
    trainer = SimpleNamespace(
        args=SimpleNamespace(data=args["data"]),
        save_dir=tmp_path,
        data=data,
        train_loader=SimpleNamespace(dataset=train),
        test_loader=SimpleNamespace(dataset=val),
    )
    ultralytics_training.verify_training_membership(trainer)
    # The upstream reader can drop only the broken member and continue with the rest.
    filesystem_io_path(dataset / frozen[-1]["image_path"]).write_bytes(b"invalid image")
    trainer.test_loader.dataset = read("val")
    assert len(trainer.test_loader.dataset.im_files) == 1
    with pytest.raises(ValidationError, match=r"validation.*expected 2.*accepted 1"):
        ultralytics_training.verify_training_membership(trainer)
