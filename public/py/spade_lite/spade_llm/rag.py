"""Retrieval: documents, a vector store and a retriever.

In the browser the vector store lives in memory and "embeddings" are simple
word counts, so two texts are similar when they share words. A real embedding
model also matches texts that mean the same with different words.
"""

import math
import re
import zlib
from dataclasses import dataclass, field
from typing import Any, Dict

_STOP = {
    "a", "an", "the", "of", "for", "to", "and", "or", "in", "on", "at", "is", "are", "be",
    "do", "does", "i", "we", "you", "it", "my", "our", "can", "how", "what", "many", "much",
    "get", "have", "has", "with", "per", "by", "from", "that", "this", "there", "as",
}
_DIMENSIONS = 256
_counter = 0


def _tokens(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words if w not in _STOP]


def embed(text):
    vector = [0.0] * _DIMENSIONS
    for token in _tokens(text):
        vector[zlib.crc32(token.encode()) % _DIMENSIONS] += 1.0
    return vector


async def simple_embeddings(texts):
    return [embed(text) for text in texts]


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def _next_id():
    global _counter
    _counter += 1
    return f"doc-{_counter}"


@dataclass
class Document:
    content: str
    metadata: Dict[str, Any] = field(default_factory=dict)
    id: str = field(default_factory=_next_id)

    def __post_init__(self):
        if not isinstance(self.content, str):
            raise TypeError("content must be a string")
        if not isinstance(self.metadata, dict):
            raise TypeError("metadata must be a dictionary")

    @property
    def text(self):
        return self.content

    def to_dict(self):
        return {"id": self.id, "content": self.content, "metadata": dict(self.metadata)}


class VectorStore:
    pass


class Chroma(VectorStore):
    """An in-memory stand-in for the Chroma vector store."""

    def __init__(self, collection_name="spade_llm", embedding_fn=None, persist_directory=None, **kwargs):
        self.collection_name = collection_name
        self.embedding_fn = embedding_fn or simple_embeddings
        self._documents = []
        self._vectors = []
        self._initialized = False

    async def initialize(self):
        self._initialized = True

    async def add_documents(self, documents):
        for document in documents:
            if not isinstance(document, Document):
                raise TypeError("add_documents() expects a list of Document objects")
        vectors = await self.embedding_fn([d.content for d in documents])
        self._documents.extend(documents)
        self._vectors.extend(vectors)
        return [d.id for d in documents]

    async def similarity_search_with_score(self, query, k=4, **kwargs):
        if not self._documents:
            return []
        query_vector = (await self.embedding_fn([query]))[0]
        scored = [
            (document, _cosine(query_vector, vector))
            for document, vector in zip(self._documents, self._vectors)
        ]
        scored.sort(key=lambda pair: -pair[1])
        return [pair for pair in scored[:k] if pair[1] > 0]

    async def similarity_search(self, query, k=4, **kwargs):
        return [document for document, _ in await self.similarity_search_with_score(query, k)]

    async def get_document_count(self):
        return len(self._documents)

    @classmethod
    async def from_documents(cls, documents, embedding_fn=None, collection_name="spade_llm", **kwargs):
        store = cls(collection_name=collection_name, embedding_fn=embedding_fn)
        await store.initialize()
        await store.add_documents(documents)
        return store

    @classmethod
    async def from_texts(cls, texts, embedding_fn=None, collection_name="spade_llm", **kwargs):
        return await cls.from_documents([Document(content=t) for t in texts], embedding_fn, collection_name)


class BaseRetriever:
    async def retrieve(self, query, k=4, **kwargs):
        raise NotImplementedError


class VectorStoreRetriever(BaseRetriever):
    def __init__(self, vector_store):
        self.vector_store = vector_store

    async def retrieve(self, query, k=4, search_type="similarity", **kwargs):
        if search_type != "similarity":
            raise NotImplementedError("Only similarity search is available in the browser version")
        return await self.vector_store.similarity_search(query=query, k=k)
