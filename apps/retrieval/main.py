"""Loopback-only Qwen inference. The API environment never imports torch."""

import os
from pathlib import Path
from threading import Lock
from typing import Annotated

import torch
from fastapi import FastAPI
from pydantic import BaseModel, Field
from transformers import AutoModel, AutoTokenizer

from apps.retrieval.fetch import WEIGHTS, verify

root = Path(os.environ["DAP_QWEN_ROOT"])
device = os.getenv("DAP_QWEN_DEVICE", "cpu")
torch.set_num_threads(4)
lock = Lock()
app = FastAPI(docs_url=None, redoc_url=None)
instruction = "Given a web search query, retrieve relevant passages that answer the query"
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
        models[name] = tokenizer, model.eval().to(device)
    return models[name]


class Batch(BaseModel):
    texts: list[Annotated[str, Field(max_length=2048)]] = Field(min_length=1, max_length=16)
    query: str = Field(default="", max_length=512)


@app.post("/embed")
@torch.inference_mode()
def embed(batch: Batch):
    with lock:
        tok, model = load("Embedding")
        texts = [f"Instruct: {instruction}\nQuery: {t}" for t in batch.texts] if batch.query else batch.texts
        inputs = tok(texts, padding=True, truncation=True, max_length=2048, return_tensors="pt").to(device)
        states = model(**inputs, use_cache=False).last_hidden_state[:, -1].float()
        return torch.nn.functional.normalize(states, dim=1).tolist()


@app.post("/rank")
@torch.inference_mode()
def rank(batch: Batch):
    with lock:
        tok, model = load("Reranker")
        prefix = (
            "<|im_start|>system\nJudge whether the Document meets the requirements based on the Query "
            'and the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n'
            f"<|im_start|>user\n<Instruct>: {instruction}\n<Query>: {batch.query}\n<Document>: "
        )
        suffix = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
        texts = [prefix + t + suffix for t in batch.texts]
        inputs = tok(texts, padding=True, truncation=True, max_length=2048, return_tensors="pt").to(device)
        if device == "cpu":
            inputs["inputs_embeds"] = model.get_input_embeddings()(inputs.pop("input_ids")).float()
        states = model(**inputs, use_cache=False).last_hidden_state[:, -1].float()
        # Qwen3-0.6B ties its LM head to the input vocabulary.
        if not model.config.tie_word_embeddings:
            raise ValueError("Expected tied weights")
        weights = model.get_input_embeddings().weight[tok.convert_tokens_to_ids(["no", "yes"])].float()
        return (states @ weights.T).softmax(dim=1)[:, 1].tolist()
