"""Loopback-only Qwen inference. The API environment never imports torch."""

import os
from pathlib import Path
from threading import Lock
from typing import Annotated

import torch
from fastapi import FastAPI
from pydantic import BaseModel, Field
from transformers import AutoModel, AutoTokenizer
from transformers.cache_utils import DynamicCache

from apps.retrieval.fetch import WEIGHTS, verify

root = Path(os.environ["DAP_QWEN_ROOT"])
device = os.getenv("DAP_QWEN_DEVICE", "cpu")
threads = max(1, int(os.getenv("DAP_QWEN_THREADS", str(min(8, os.cpu_count() or 4)))))
torch.set_num_threads(threads)
lock = Lock()
app = FastAPI(docs_url=None, redoc_url=None)
instruction = "Given a web search query, retrieve relevant passages that answer the query"
RANK_MICRO_BATCH = 4
RANK_MAX_DOC_TOKENS = 640
EMBED_MAX_TOKENS = 1024
models = {}


def load(name):
    if name not in models:
        path = root / name
        verify(path, WEIGHTS[name][1])
        tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, padding_side="left")
        model = AutoModel.from_pretrained(path, local_files_only=True, dtype="auto", use_safetensors=True)
        if device == "cpu" and name == "Reranker":
            # AVX2 CPUs emulate bfloat16 matmuls. Keep the vocabulary mapped in its original dtype.
            model.layers.float()
            model.norm.float()
        if name == "Reranker" and not model.config.tie_word_embeddings:
            raise ValueError("Expected tied weights")
        models[name] = tokenizer, model.eval().to(device)
    return models[name]


class Batch(BaseModel):
    texts: list[Annotated[str, Field(max_length=2048)]] = Field(min_length=1, max_length=16)
    query: str = Field(default="", max_length=512)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "device": device,
        "threads": torch.get_num_threads(),
        "loaded": sorted(models.keys()),
    }


@app.post("/embed")
@torch.inference_mode()
def embed(batch: Batch):
    with lock:
        tok, model = load("Embedding")
        texts = [f"Instruct: {instruction}\nQuery: {t}" for t in batch.texts] if batch.query else batch.texts
        inputs = tok(texts, padding=True, truncation=True, max_length=EMBED_MAX_TOKENS, return_tensors="pt").to(device)
        states = model(**inputs, use_cache=False).last_hidden_state[:, -1].float()
        return torch.nn.functional.normalize(states, dim=1).tolist()


@app.post("/rank")
@torch.inference_mode()
def rank(batch: Batch):
    with lock:
        tok, model = load("Reranker")
        embed_layer = model.get_input_embeddings()
        weights = embed_layer.weight[tok.convert_tokens_to_ids(["no", "yes"])].float()

        prefix = (
            "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query "
            'and the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n'
            f"<|im_start|>user\n<Instruct>: {instruction}\n<Query>: {batch.query}\n<Document>: "
        )
        suffix = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"

        # Compute the shared system + instruction + query KV cache once per request.
        pref_in = tok([prefix], return_tensors="pt").to(device)
        pref_kwargs = {"attention_mask": pref_in["attention_mask"], "use_cache": True}
        if device == "cpu":
            pref_kwargs["inputs_embeds"] = embed_layer(pref_in["input_ids"]).float()
        else:
            pref_kwargs["input_ids"] = pref_in["input_ids"]
        pref_out = model(**pref_kwargs)
        pkv = pref_out.past_key_values
        pref_len = int(pref_in["input_ids"].shape[1])

        # Length-bucket into micro-batches to minimize padding overhead while keeping exact output order.
        ordered = sorted(enumerate(batch.texts), key=lambda pair: len(pair[1]))
        out_scores = [0.0] * len(batch.texts)

        for start in range(0, len(ordered), RANK_MICRO_BATCH):
            chunk = ordered[start : start + RANK_MICRO_BATCH]
            bsz = len(chunk)
            doc_texts = [text + suffix for _, text in chunk]
            doc_in = tok(
                doc_texts,
                padding=True,
                truncation=True,
                max_length=RANK_MAX_DOC_TOKENS,
                add_special_tokens=False,
                return_tensors="pt",
            ).to(device)
            doc_mask = doc_in["attention_mask"]

            expanded = DynamicCache()
            for layer_idx in range(len(pkv)):
                k, v = pkv[layer_idx]
                expanded.update(
                    k.expand(bsz, -1, -1, -1).contiguous(),
                    v.expand(bsz, -1, -1, -1).contiguous(),
                    layer_idx,
                )

            full_mask = torch.cat(
                [torch.ones((bsz, pref_len), dtype=doc_mask.dtype, device=device), doc_mask],
                dim=1,
            )
            pos_ids = (pref_len + doc_mask.cumsum(dim=1) - 1).masked_fill(doc_mask == 0, 0)

            fwd_kwargs = {
                "attention_mask": full_mask,
                "position_ids": pos_ids,
                "past_key_values": expanded,
                "use_cache": False,
            }
            if device == "cpu":
                fwd_kwargs["inputs_embeds"] = embed_layer(doc_in["input_ids"]).float()
            else:
                fwd_kwargs["input_ids"] = doc_in["input_ids"]

            states = model(**fwd_kwargs).last_hidden_state[:, -1].float()
            scores = (states @ weights.T).softmax(dim=1)[:, 1].tolist()
            for (orig_idx, _), score in zip(chunk, scores, strict=True):
                out_scores[orig_idx] = score

        return out_scores
