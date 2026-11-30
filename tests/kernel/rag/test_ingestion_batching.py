from rkjo_kernel.rag.ingestion import EMBEDDING_BATCH_SIZE, _embed_all


class BatchProvider:
    def __init__(self):
        self.batches = []

    def embed(self, text):  # pragma: no cover - must not be used
        raise AssertionError("embed_batch should be preferred")

    def embed_batch(self, texts):
        self.batches.append(len(texts))
        return [[float(len(t)), 1.0] for t in texts]


class SingleProvider:
    def __init__(self):
        self.calls = 0

    def embed(self, text):
        self.calls += 1
        return [float(len(text)), 1.0]


def test_long_documents_are_embedded_in_batches_in_order():
    provider = BatchProvider()
    texts = [f"chunk {i}" for i in range(EMBEDDING_BATCH_SIZE * 2 + 5)]
    vectors = _embed_all(provider, texts)
    assert provider.batches == [EMBEDDING_BATCH_SIZE, EMBEDDING_BATCH_SIZE, 5]
    assert vectors == [[float(len(t)), 1.0] for t in texts]


def test_providers_without_batching_fall_back_to_one_call_per_chunk():
    provider = SingleProvider()
    assert len(_embed_all(provider, ["a", "bb", "ccc"])) == 3
    assert provider.calls == 3
