from __future__ import annotations

import argparse
import json
from pathlib import Path

import torch
from datasets import load_dataset
from peft import LoraConfig, get_peft_model
from transformers import (
    AutoModelForCausalLM,
    AutoTokenizer,
    DataCollatorForLanguageModeling,
    Trainer,
    TrainingArguments,
)

MAX_RANK = 8


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train a Workers AI compatible LoRA adapter.")
    parser.add_argument("--csv", default="train.csv")
    parser.add_argument("--out", default="adapter")
    parser.add_argument("--base", default="mistralai/Mistral-7B-Instruct-v0.2")
    parser.add_argument("--model-type", default="mistral", choices=["mistral", "gemma", "llama"])
    parser.add_argument("--rank", type=int, default=MAX_RANK)
    parser.add_argument("--alpha", type=int, default=16)
    parser.add_argument("--epochs", type=float, default=3.0)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--max-len", type=int, default=1024)
    parser.add_argument("--batch", type=int, default=1)
    parser.add_argument("--accum", type=int, default=8)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.rank > MAX_RANK:
        print(f"Workers AI accepts rank {MAX_RANK} and below, so rank {args.rank} becomes {MAX_RANK}.")
        args.rank = MAX_RANK
    if not torch.cuda.is_available():
        print("No GPU found. This needs a CUDA device, so run it on Colab, Kaggle or a rented GPU.")

    tokenizer = AutoTokenizer.from_pretrained(args.base)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    def tokenize(batch: dict) -> dict:
        encoded = tokenizer(batch["text"], truncation=True, max_length=args.max_len, padding=False)
        encoded["labels"] = [list(ids) for ids in encoded["input_ids"]]
        return encoded

    dataset = load_dataset("csv", data_files=args.csv, split="train")
    print(f"examples: {len(dataset)}")
    dataset = dataset.map(tokenize, batched=True, remove_columns=dataset.column_names)

    dtype = torch.bfloat16 if torch.cuda.is_available() and torch.cuda.is_bf16_supported() else torch.float16
    model = AutoModelForCausalLM.from_pretrained(args.base, torch_dtype=dtype)
    if torch.cuda.is_available():
        model = model.to("cuda")
    model.gradient_checkpointing_enable()
    model.enable_input_require_grads()

    lora = LoraConfig(
        r=args.rank,
        lora_alpha=args.alpha,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "v_proj"],
    )
    model = get_peft_model(model, lora)
    model.print_trainable_parameters()

    collator = DataCollatorForLanguageModeling(tokenizer=tokenizer, mlm=False)
    training = TrainingArguments(
        output_dir=str(Path(args.out) / "checkpoints"),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch,
        gradient_accumulation_steps=args.accum,
        learning_rate=args.lr,
        logging_steps=1,
        save_strategy="no",
        fp16=(dtype is torch.float16),
        bf16=(dtype is torch.bfloat16),
        gradient_checkpointing=True,
        report_to=[],
    )
    Trainer(model=model, args=training, train_dataset=dataset, data_collator=collator).train()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(out)
    tokenizer.save_pretrained(out)

    config_path = out / "adapter_config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["model_type"] = args.model_type
    config["base_model_name_or_path"] = args.base
    config["target_modules"] = ["q_proj", "v_proj"]
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")

    weights = out / "adapter_model.safetensors"
    size_mb = weights.stat().st_size / (1024 * 1024) if weights.exists() else 0.0
    print(f"adapter: {out}")
    print(f"adapter_model.safetensors: {size_mb:.1f} MB (limit 300 MB)")
    print("next: rename nothing, upload adapter_config.json and adapter_model.safetensors as they are")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
