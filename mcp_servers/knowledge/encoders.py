"""The two local models: bge-small turns text into 384 numbers, and a cross-encoder scores
how well a chunk answers a query. Both run on the CPU through fastembed (ONNX Runtime, no
PyTorch), inside Docker. They are baked into the image (deploy/knowledge/Dockerfile), so
the server never downloads anything when it starts.
"""

import copy
from collections.abc import Sequence

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"  # 384 numbers per text; reads at most 512 tokens.
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
MODEL_DIR = "/models"  # Where the Dockerfile put them.
QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

# bge-small reads at most 512 tokens, 2 of them its own start and end markers; past that,
# text is cut off without warning. 350 leaves a chunk room inside that limit, keeps each
# vector about one thing, and keeps six passages near 2,000 tokens in the planner's request
# (Groq's free tier allows gpt-oss-120b 8,000 tokens a minute).
CHUNK_TOKENS = 350


class Encoders:
    def __init__(self, with_reranker: bool = True) -> None:
        # Imported here: fastembed is only in the knowledge image (the "knowledge" dependency
        # group), and the constants above are used on the host too.
        from fastembed import TextEmbedding
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.embedder = TextEmbedding(EMBEDDING_MODEL, cache_dir=MODEL_DIR)
        self.reranker = (
            TextCrossEncoder(RERANK_MODEL, cache_dir=MODEL_DIR) if with_reranker else None
        )
        # The embedder's own tokenizer, but counting everything: it is set to cut at 512.
        self.tokenizer = copy.deepcopy(self.embedder.model.tokenizer)
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()

    def count_tokens(self, text: str) -> int:
        return len(self.tokenizer.encode(text, add_special_tokens=False).ids)

    def embed_passages(self, texts: Sequence[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self.embedder.passage_embed(list(texts))]

    def embed_query(self, query: str) -> list[float]:
        # bge's model card recommends this instruction before a short query that looks for
        # longer passages; passages get none. fastembed 0.10 doesn't add it (checked), so
        # it is added here.
        return next(iter(self.embedder.query_embed(QUERY_INSTRUCTION + query))).tolist()

    def rerank(self, query: str, texts: Sequence[str]) -> list[float]:
        if self.reranker is None:
            raise RuntimeError("These encoders were made without the reranker.")
        return [float(score) for score in self.reranker.rerank(query, list(texts))]
