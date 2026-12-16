"""Private loopback transport, independent of the operator's chat proxy."""

import math

import httpx


class QwenRetrieval:
    def __init__(self, port: int):
        self.base = f"http://127.0.0.1:{port}"
        self._client = httpx.Client(
            base_url=self.base,
            trust_env=False,
            timeout=90.0,
            limits=httpx.Limits(max_connections=16, max_keepalive_connections=8),
        )

    def _request(self, route, texts, query):
        results = []
        clean_texts = [t[:2048] if isinstance(t, str) else str(t)[:2048] for t in texts]
        clean_query = query[:512] if isinstance(query, str) else str(query)[:512]
        for start in range(0, len(clean_texts), 16):
            batch = clean_texts[start : start + 16]
            response = self._client.post(route, json={"texts": batch, "query": clean_query})
            response.raise_for_status()
            values = response.json()
            if len(values) != len(batch):
                raise ValueError("Missing inference results")
            results.extend(values)
        return results

    def close(self) -> None:
        self._client.close()

    def embed(self, texts, *, query=False):
        vectors = self._request("/embed", texts, "query" if query else "")
        for v in vectors:
            if len(v) != 1024 or not math.isclose(math.hypot(*v), 1, abs_tol=1e-4):
                raise ValueError("Invalid embedding")
        return vectors

    def rank(self, question, texts):
        scores = self._request("/rank", texts, question)
        if not all(0 <= s <= 1 for s in scores):
            raise ValueError("Invalid rerank scores")
        return scores
