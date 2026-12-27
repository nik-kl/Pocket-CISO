"""data/vectors.json: an approval writes it, a lost one is built again (invented texts, stub model)."""
from __future__ import annotations

import json
import threading
import time
import zlib
import unittest
from unittest import mock

import numpy as np

from helpers import fresh_db, rag
from engine.config import HASH_ID, VEC_PATH
from engine.store import ensure_vectors


class VectorFile(unittest.TestCase):
    def setUp(self) -> None:
        fresh_db([("Haus.md", f"§{n} Raum", "L1", f"Raum {n} schließt um {n} Uhr.") for n in range(5)])
        rag.VECTORS.__init__()

    def build(self, works: int = 99) -> tuple[str, dict[str, np.ndarray], list[int]]:
        """ensure_vectors with a model that is gone after so many calls; also the number of texts in each call."""
        calls: list[int] = []

        def embed(texts: list[str]) -> np.ndarray | None:
            calls.append(len(texts))
            return None if len(calls) > works else np.stack([np.random.default_rng(zlib.crc32(t.encode())).random(8, dtype=np.float32) for t in texts])
        with mock.patch.object(rag.OLLAMA, "embed", side_effect=embed), mock.patch.object(rag.OLLAMA, "embed_model", return_value="m"):
            return *ensure_vectors(rag.read_db()), calls

    def test_a_restart_reads_what_was_written_and_files_from_before(self) -> None:
        _, vecs, _ = self.build()
        raw = json.loads(VEC_PATH.read_text(encoding="utf-8"))
        for file in (raw, {**raw, "vectors": {k: [float(x) for x in v] for k, v in vecs.items()}}):
            VEC_PATH.write_text(json.dumps(file), encoding="utf-8")
            rag.VECTORS.__init__()
            self.assertEqual(rag.VECTORS.count(), 10)  # each section and its window
            for k, v in vecs.items():
                np.testing.assert_array_equal(rag.VECTORS.vecs[k], v)
                self.assertEqual(rag.VECTORS.vecs[k].dtype, np.float32)

    def test_an_index_built_halfway_goes_on_where_it_stopped(self) -> None:
        with mock.patch("engine.store.EMBED_PORTION", 2):
            eid, _, calls = self.build(works=2)
            self.assertEqual((eid, calls), (HASH_ID, [2, 2, 2]))
            rag.VECTORS.__init__()  # restart
            eid, vecs, calls = self.build()
            self.assertEqual((eid, len(vecs), calls), ("ollama:m", 10, [2, 2, 2]))

    def test_the_count_does_not_wait_for_a_build(self) -> None:
        held, done = threading.Event(), threading.Event()

        def busy() -> None:
            with rag.VECTORS.lock:
                held.set()
                done.wait(10)
        t = threading.Thread(target=busy)
        t.start()
        held.wait(10)
        start = time.monotonic()
        rag.VECTORS.count()
        waited = time.monotonic() - start
        done.set()
        t.join()
        self.assertLess(waited, 1)


if __name__ == "__main__":
    unittest.main()
