"""Queue in front of the model."""
from __future__ import annotations

import itertools
import threading
import time
import unittest
from unittest import mock

import httpx
from fastapi.testclient import TestClient

from helpers import fresh_db, rag, same_subject, stub_llm
from engine import api, llm
from engine.model_queue import CHECK, IMPORT, QUESTION, ModelQueue

PASSWORD = ("Passwort.md", "§1 Länge", "L1", "Passwörter müssen mindestens 14 Zeichen lang sein.")


def wait_until(ok) -> None:
    end = time.monotonic() + 5
    while not ok():
        if time.monotonic() > end:
            raise AssertionError("not reached within 5 s")
        time.sleep(0.005)


class Queue(unittest.TestCase):
    def test_order_checks_then_questions_then_imports(self) -> None:
        q, served, threads = ModelQueue(1, 5, 16), [], []

        def work(name: str, rank: int) -> None:
            with q.slot(rank):
                served.append(name)
        with q.slot(QUESTION):
            for n, (name, rank) in enumerate([("import", IMPORT), ("q1", QUESTION), ("q2", QUESTION), ("check", CHECK)]):
                threads.append(threading.Thread(target=work, args=(name, rank)))
                threads[-1].start()
                wait_until(lambda: q.status()["waiting"] == n + 1)
        for t in threads:
            t.join(5)
        self.assertEqual(served, ["check", "q1", "q2", "import"])
        self.assertEqual(q.status(), {"running": 0, "waiting": 0})

    def test_only_questions_give_up(self) -> None:
        q, out = ModelQueue(1, 0.05, 1), {}

        def work(name: str, rank: int) -> None:
            with q.slot(rank) as got:
                out[name] = (got, q.take_refused(), q.take_refused())
        with q.slot(QUESTION):
            slow = [threading.Thread(target=work, args=a) for a in (("import", IMPORT), ("q1", QUESTION))]
            for t in slow:
                t.start()
            slow[1].join(5)
            self.assertEqual(out, {"q1": (False, True, False)})  # waited too long; reported once
            q._max_wait = 5
            waiting = threading.Thread(target=work, args=("q2", QUESTION))
            waiting.start()
            wait_until(lambda: q.status()["waiting"] == 2)
            work("q3", QUESTION)  # queue full: at once
            self.assertFalse(out["q3"][0])
        for t in (slow[0], waiting):
            t.join(5)
        self.assertTrue(out["import"][0] and out["q2"][0])

    def test_waiting_is_not_model_time(self) -> None:
        """Three calls of 0.1 s with a timeout of 0.15 s: all are answered, one after the other, and a crash frees the slot."""
        running, most, out = [0], [0], []

        def post(url: str, json: dict, timeout: float, **_: object) -> httpx.Response:
            running[0] += 1
            most[0] = max(most[0], running[0])
            time.sleep(0.1)
            running[0] -= 1
            self.assertEqual(timeout, 0.15)
            if json["messages"][1]["content"] == "crash":
                raise httpx.ReadTimeout("x")
            return httpx.Response(200, json={"message": {"content": "JA"}}, request=httpx.Request("POST", url))
        client = llm.OllamaClient()
        with mock.patch.object(client, "llm_model", return_value="stub"), mock.patch("engine.llm.httpx.post", side_effect=post), \
                mock.patch.object(llm, "QUEUE", ModelQueue(1, 5, 16)):
            threads = [threading.Thread(target=lambda u=u: out.append(client.chat("s", u, schema={}, timeout=0.15))) for u in ("crash", "a", "b")]
            for t in threads:
                t.start()
            for t in threads:
                t.join(5)
        self.assertEqual((sorted(map(str, out)), most[0]), (["JA", "JA", "None"], 1))

    def test_warm_up_loads_the_model_once_the_server_is_there(self) -> None:
        for names, loads in ((["stub"], 1), ([], 0), (None, 0)):  # None: the server never comes up
            client = llm.OllamaClient()
            with mock.patch.object(client, "tags", side_effect=itertools.chain([None], itertools.repeat(names))), mock.patch.object(llm, "LLM_MODEL", "stub"), \
                    mock.patch.object(llm, "OPENAI", False), mock.patch("engine.llm.time.sleep"), \
                    mock.patch("engine.llm.httpx.post", side_effect=httpx.ReadTimeout("x")) as post:  # a failed load ends quietly
                client.warm_up()
            self.assertEqual(post.call_count, loads, names)
            if loads:
                sent = post.call_args.kwargs["json"]
                self.assertEqual((sent["messages"], sent["options"]["num_ctx"]), ([], llm.LLM_NUM_CTX))

    def test_start_does_not_wait_for_the_model(self) -> None:
        loading, done = threading.Event(), threading.Event()
        with mock.patch.object(rag.OLLAMA, "warm_up", side_effect=lambda: (loading.set(), done.wait(10))), TestClient(api.app) as server:
            self.assertTrue(loading.wait(5))
            self.assertEqual(server.get("/health").status_code, 200)
            self.assertFalse(done.is_set())
            done.set()

    def test_overload_is_named(self) -> None:
        fresh_db([PASSWORD])
        ask = lambda: api.query(api.QueryBody(question="Wie viele Zeichen muss ein Passwort haben?"), None)["result"]  # noqa: E731
        with stub_llm("JA"):
            self.assertNotIn("overloaded", ask()["trace"])
        full = ModelQueue(1, 5, 0)
        client = llm.OllamaClient()
        with mock.patch.object(llm, "QUEUE", full), mock.patch.object(api, "QUEUE", full), same_subject(), \
                mock.patch.object(rag.OLLAMA, "llm_model", return_value="stub"), mock.patch.object(client, "llm_model", return_value="stub"), \
                mock.patch.object(rag.OLLAMA, "chat", side_effect=client.chat):
            got = ask()
        self.assertEqual((got["kind"], got["trace"]["overloaded"], got["segments"][-1]), ("search", True, {"type": "note", "text": api.OVERLOADED}))
        self.assertEqual(api.service_status()["queue"], {"running": 0, "waiting": 0})

if __name__ == "__main__":
    unittest.main()
