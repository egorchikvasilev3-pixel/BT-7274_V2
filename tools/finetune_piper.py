r"""
tools/finetune_piper.py — дообучение русской модели Piper на новом голосе.

Зачем свой скрипт вместо `python -m piper_train`:
- публичный чекпоинт `ru_RU-dmitri-medium` обучен более новым кодом Piper
  (multi-resolution discriminator). Локальный Piper 1.2.0 таких ключей не знает,
  поэтому веса генератора и дискриминатора загружаются напрямую (strict=False),
  а MRD-слои игнорируются: для дообучения на чистом голосе они не нужны.
- заодно задаём разумные параметры (precision 16, checkpoint каждые N эпох)
  и печатаем прогресс в журнал.

Запуск (в окружении обучения BT-VoiceLab/.venv):
    python tools/finetune_piper.py \
        --dataset "...\dataset_piper\piper_training" \
        --checkpoint "...\base\ru_RU-dmitri-medium-epoch1999.ckpt" \
        --output "...\training_out" \
        --epochs 400 --batch-size 8 --checkpoint-epochs 100

`--smoke` прогоняет 2 батча и завершает работу — проверка, что всё запускается.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PIPER_SRC = Path(
    os.environ.get("PIPER_SRC", r"C:\Users\Admin\Desktop\BT-VoiceLab\piper\src\python")
)
if str(PIPER_SRC) not in sys.path:
    sys.path.insert(0, str(PIPER_SRC))

from pytorch_lightning.callbacks import Callback  # noqa: E402


def build_model(
    dataset_path: Path,
    checkpoint_path: Path,
    batch_size: int,
    segment_size: int | None = None,
    num_workers: int = 0,
    learning_rate: float | None = None,
):
    import torch
    from piper_train.vits.lightning import VitsModel

    config = json.loads((dataset_path / "config.json").read_text(encoding="utf-8"))
    checkpoint = torch.load(checkpoint_path, map_location="cpu")
    hyper = dict(checkpoint.get("hyper_parameters", {}))
    allowed = {
        "resblock",
        "resblock_kernel_sizes",
        "resblock_dilation_sizes",
        "upsample_rates",
        "upsample_initial_channel",
        "upsample_kernel_sizes",
        "filter_length",
        "hop_length",
        "win_length",
        "mel_channels",
        "mel_fmin",
        "mel_fmax",
        "inter_channels",
        "hidden_channels",
        "filter_channels",
        "n_heads",
        "n_layers",
        "kernel_size",
        "p_dropout",
        "n_layers_q",
        "use_spectral_norm",
        "gin_channels",
        "use_sdp",
        "segment_size",
        "learning_rate",
        "betas",
        "eps",
        "c_mel",
        "c_kl",
        "grad_clip",
        "lr_decay",
        "init_lr_ratio",
        "warmup_epochs",
    }
    model_args = {
        "num_symbols": int(config["num_symbols"]),
        "num_speakers": int(config["num_speakers"]),
        "sample_rate": int(config["audio"]["sample_rate"]),
        "dataset": [str(dataset_path / "dataset.jsonl")],
        "batch_size": batch_size,
        "num_workers": num_workers,
        "validation_split": 0.03,
        "num_test_examples": 0,
    }
    if segment_size:
        model_args["segment_size"] = int(segment_size)
    if learning_rate:
        model_args["learning_rate"] = float(learning_rate)
    for key in allowed:
        # В публичном чекпоинте часть гиперпараметров равна None (lr_decay,
        # grad_clip). Их нужно пропустить, иначе планировщик падает.
        value = hyper.get(key)
        if value is not None or key == "mel_fmax":
            model_args[key] = value

    model = VitsModel(**model_args)
    state = checkpoint["state_dict"]
    ignored = [key for key in state if key.startswith("model_mrd.")]
    cleaned = {key: value for key, value in state.items() if key not in ignored}
    missing, unexpected = model.load_state_dict(cleaned, strict=False)
    unexpected = [key for key in unexpected if not key.startswith("model_mrd.")]
    print(
        f"загрузка весов: пропущено MRD-слоёв {len(ignored)}, "
        f"недостающих {len(missing)}, неожиданных {len(unexpected)}"
    )
    if missing or unexpected:
        raise SystemExit(
            f"чекпоинт несовместим: missing={missing[:5]} unexpected={unexpected[:5]}"
        )
    return model


def _gpu_temperature() -> int | None:
    """Температура GPU через nvidia-smi; None, если прочитать не удалось."""
    try:
        result = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode == 0 and result.stdout.strip():
            return int(result.stdout.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    return None


class SessionGuard(Callback):
    """Останавливает обучение по лимиту времени или температуре GPU."""

    def __init__(self, max_minutes: float, max_temp: int, total_epochs: int) -> None:
        super().__init__()
        self._max_seconds = max(0.0, float(max_minutes)) * 60.0
        self._max_temp = int(max_temp)
        self._total = int(total_epochs)
        self._started = time.monotonic()

    def on_train_epoch_end(self, trainer, pl_module) -> None:
        epoch = int(trainer.current_epoch) + 1
        elapsed = time.monotonic() - self._started
        temperature = _gpu_temperature()
        loss = trainer.callback_metrics.get("loss_gen_all")
        loss_text = f"{float(loss):.2f}" if loss is not None else "?"
        print(
            f"эпоха {epoch}/{self._total} | loss {loss_text} | "
            f"{temperature if temperature is not None else '?'} °C | "
            f"{elapsed / 60:.1f} мин",
            flush=True,
        )
        if temperature is not None and temperature >= self._max_temp:
            print(
                f"СТОП: температура GPU {temperature} °C >= {self._max_temp} °C",
                flush=True,
            )
            trainer.should_stop = True
        if self._max_seconds and elapsed >= self._max_seconds:
            print(
                f"СТОП: лимит сессии {self._max_seconds / 60:.0f} мин",
                flush=True,
            )
            trainer.should_stop = True


def latest_checkpoint(root: Path) -> Path | None:
    """Самый свежий чекпоинт в дереве выходной папки.

    Папка ``smoke`` пропускается: это проверочные прогоны на 2 батча, и
    продолжать обучение с такого огрызка — значит потерять качество.
    """
    try:
        candidates = [
            path
            for path in root.rglob("*.ckpt")
            if path.is_file() and "smoke" not in path.parts
        ]
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def next_session_dir(root: Path) -> Path:
    """Папка новой сессии: session_01, session_02, ..."""
    root.mkdir(parents=True, exist_ok=True)
    numbers: list[int] = []
    for child in root.glob("session_*"):
        suffix = child.name.split("_", 1)[-1]
        if suffix.isdigit():
            numbers.append(int(suffix))
    return root / f"session_{max(numbers, default=0) + 1:02d}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Дообучение голоса Piper")
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--checkpoint", default="", help="базовый чекпоинт")
    parser.add_argument(
        "--resume-latest",
        action="store_true",
        help="продолжить с самого свежего чекпоинта в --output",
    )
    parser.add_argument("--output", required=True)
    parser.add_argument("--epochs", type=int, default=60)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--checkpoint-epochs", type=int, default=20)
    parser.add_argument("--precision", default="16")
    parser.add_argument(
        "--segment-size",
        type=int,
        default=0,
        help="длина сегмента в кадрах; меньше = быстрее шаги (0 — как в чекпоинте)",
    )
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument(
        "--learning-rate",
        type=float,
        default=0.0,
        help="переопределить learning rate (0 — как в чекпоинте)",
    )
    parser.add_argument(
        "--max-minutes",
        type=float,
        default=120.0,
        help="лимит сессии в минутах (0 — без лимита)",
    )
    parser.add_argument(
        "--max-temp",
        type=int,
        default=75,
        help="остановиться, если температура GPU достигла этого значения",
    )
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    if not (dataset_path / "dataset.jsonl").is_file():
        raise SystemExit(f"Нет dataset.jsonl в {dataset_path}")

    output_root = Path(args.output)
    output_root.mkdir(parents=True, exist_ok=True)
    if args.resume_latest:
        resume_path = latest_checkpoint(output_root)
        if resume_path is None:
            raise SystemExit(f"В {output_root} нет чекпоинтов для продолжения")
        base_message = f"продолжение с {resume_path}"
    else:
        if not args.checkpoint:
            raise SystemExit("Укажите --checkpoint или --resume-latest")
        resume_path = Path(args.checkpoint)
        if not resume_path.is_file():
            raise SystemExit(f"Нет чекпоинта: {resume_path}")
        base_message = f"база {resume_path.name}"

    session_dir = (
        output_root / "smoke"
        if args.smoke
        else next_session_dir(output_root)
    )
    session_dir.mkdir(parents=True, exist_ok=True)

    import torch
    from pytorch_lightning import Trainer
    from pytorch_lightning.callbacks import ModelCheckpoint

    torch.backends.cudnn.benchmark = True
    torch.manual_seed(1234)

    model = build_model(
        dataset_path,
        resume_path,
        args.batch_size,
        segment_size=args.segment_size or None,
        num_workers=args.num_workers,
        learning_rate=args.learning_rate or None,
    )

    callbacks = [
        ModelCheckpoint(
            dirpath=str(session_dir / "checkpoints"),
            every_n_epochs=max(1, args.checkpoint_epochs),
            save_top_k=-1,
            # Дымовой прогон не должен оставлять 800-МБ чекпоинты в дереве --output.
            save_last=not args.smoke,
        ),
        SessionGuard(args.max_minutes, args.max_temp, args.epochs),
    ]
    precision: object = args.precision
    if isinstance(precision, str) and precision.isdigit():
        precision = int(precision)
    max_epochs = 1 if args.smoke else args.epochs
    trainer = Trainer(
        accelerator="gpu" if torch.cuda.is_available() else "cpu",
        devices=1,
        max_epochs=max_epochs,
        precision=precision,
        default_root_dir=str(session_dir),
        callbacks=callbacks,
        enable_checkpointing=not args.smoke,
        enable_progress_bar=False,
        log_every_n_steps=10,
        num_sanity_val_steps=0,
        limit_train_batches=2 if args.smoke else None,
        limit_val_batches=1 if args.smoke else None,
    )
    print(
        f"старт: {base_message}; сессия {session_dir.name}; "
        f"epochs={max_epochs}, batch={args.batch_size}, "
        f"segment={args.segment_size or 'из чекпоинта'}, precision={precision}, "
        f"lr={args.learning_rate or 'из чекпоинта'}, "
        f"лимит {args.max_minutes:.0f} мин, стоп при {args.max_temp} °C",
        flush=True,
    )
    try:
        trainer.fit(model)
    except KeyboardInterrupt:
        # Ctrl+C: сохраняем прогресс, чтобы не терять эпохи с прошлого чекпоинта.
        print("\nПрерывание: сохраняю чекпоинт последней эпохи…", flush=True)
        target = session_dir / "checkpoints" / "interrupted.ckpt"
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            trainer.save_checkpoint(str(target))
        except Exception as error:  # noqa: BLE001
            print(f"Не удалось сохранить чекпоинт: {error}", flush=True)
            return 130
        print("чекпоинт сохранён:", target, flush=True)
        return 130
    print("сессия завершена; чекпоинты в", session_dir / "checkpoints", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
