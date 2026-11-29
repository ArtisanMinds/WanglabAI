import pytest

from open_webui.utils.library.local_graph_runtime import BatchScheduler, TorchBatch


STOP = 0


class Engine:
    """A prompt "5 6 0/3" has three input tokens and emits 5, 6, 0; its last token repeats when the script ends.

    decode checks that every row receives its own previous token, so a misaligned keep fails the test.
    """

    stops = frozenset({STOP})
    layers = 1
    kv_bytes = 1

    def __init__(self, *, capacity=10**9, workspace_per_token=0):
        self.capacity = capacity
        self.workspace_per_token = workspace_per_token
        self.loaded = False
        self.loads = 0
        self.rows = []
        self.batches = []

    def encode(self, system, prompt):
        _, length = prompt.split("/")
        return [prompt] * int(length)

    def text(self, tokens):
        return " ".join(str(token) for token in tokens if token not in self.stops)

    def load(self):
        self.loaded = True
        self.loads += 1

    def prefill(self, ids):
        script = [int(token) for token in ids[0].split("/")[0].split()]
        self.rows.append({"script": script, "emitted": 1})
        return script[0], self.workspace_per_token * len(ids)

    def decode(self, tokens):
        self.batches.append(len(tokens))
        assert len(tokens) == len(self.rows)
        output = []
        for row, token in zip(self.rows, tokens, strict=True):
            script = row["script"]
            assert token == script[min(row["emitted"], len(script)) - 1]
            output.append(script[min(row["emitted"], len(script) - 1)])
            row["emitted"] += 1
        return output

    def keep(self, indices):
        self.rows = [self.rows[index] for index in indices]


def run(scheduler, sent):
    while scheduler.busy:
        scheduler.step()
    return {message["id"]: message.get("text", message.get("error")) for message in sent
            if "text" in message or "error" in message}


def test_rows_of_different_lengths_decode_together_and_leave_the_batch_when_they_stop():
    engine, sent = Engine(), []
    scheduler = BatchScheduler(engine, sent.append, input_tokens=8, output_tokens=6)
    for task_id, prompt in (("a", "1 2 0/3"), ("b", "4 0/7"), ("c", "5 6 7 8 0/5"), ("long", "1 0/9")):
        scheduler.receive(("task", task_id, "", prompt))
    assert sent == [{"id": "long", "error": "graph_context_too_long"}]
    assert run(scheduler, sent) == {"long": "graph_context_too_long", "a": "1 2", "b": "4", "c": "5 6 7 8"}
    assert sent[1:5] == [{"id": "a", "status": "running"}, {"loaded": True},
                         {"id": "b", "status": "running"}, {"id": "c", "status": "running"}]
    assert engine.batches == [3, 2, 1, 1] and engine.loads == 1 and not engine.rows


def test_a_row_at_the_output_limit_reports_truncation_while_the_others_complete():
    engine, sent = Engine(), []
    scheduler = BatchScheduler(engine, sent.append, input_tokens=8, output_tokens=3)
    for task_id, prompt in (("short", "7 0/2"), ("endless", "9/4"), ("exact", "1 2 0/2"), ("empty", "0/2")):
        scheduler.receive(("task", task_id, "", prompt))
    assert run(scheduler, sent) == {"empty": "graph_empty_output", "short": "7",
                                    "endless": "graph_output_truncated", "exact": "1 2"}
    assert engine.batches == [3, 2]


def test_cancelling_one_row_keeps_the_others_aligned_and_a_waiting_task_never_starts():
    engine, sent = Engine(capacity=0), []
    scheduler = BatchScheduler(engine, sent.append, input_tokens=8, output_tokens=8)
    scheduler.receive(("task", "a", "", "1 1 1 1 0/2"))
    scheduler.step()
    engine.capacity = 10**9
    scheduler.receive(("task", "b", "", "2 3 4 0/3"))
    scheduler.receive(("task", "c", "", "5 6 7 0/4"))
    scheduler.step()
    engine.capacity = 0
    scheduler.receive(("task", "d", "", "8 0/2"))
    scheduler.receive(("cancel", "b"))
    scheduler.receive(("cancel", "d"))
    scheduler.receive(("cancel", "unknown"))
    assert sent[-1] == {"id": "d", "error": "graph_task_cancelled"} and not scheduler.waiting
    assert run(scheduler, sent) == {"d": "graph_task_cancelled", "b": "graph_task_cancelled",
                                    "c": "5 6 7", "a": "1 1 1 1"}
    assert {"id": "d", "status": "running"} not in sent
    assert engine.batches == [1, 3, 2, 2]


def test_admission_reserves_the_widest_projected_cache_and_the_measured_prompt_workspace():
    # kv_bytes=1 and one layer: each projected token costs two bytes; the first prompt measures 2 bytes/token.
    engine, sent = Engine(capacity=30, workspace_per_token=2), []
    scheduler = BatchScheduler(engine, sent.append, input_tokens=8, output_tokens=4)
    for task_id, prompt in (("a", "1 1 1 0/3"), ("b", "2 0/3"), ("c", "3 0/3")):
        scheduler.receive(("task", task_id, "", prompt))
    scheduler.step()
    # b: 2 rows x (3 + 3) tokens x 2 + 3 x 2 = 30 fits; c would need 3 x 6 x 2 + 6 = 42.
    assert [message["id"] for message in sent if message.get("status")] == ["a", "b"]
    assert scheduler.workspace_per_token == 2 and [item[0] for item in scheduler.waiting] == ["c"]
    results = run(scheduler, sent)
    assert results == {"b": "2", "a": "1 1 1", "c": "3"}
    # After b leaves, a's growing width still keeps c out: 2 x (4 + 3) x 2 + 6 = 34 > 30.
    order = [message["id"] for message in sent if "text" in message or message.get("status")]
    assert order == ["a", "b", "b", "a", "c", "c"]
    assert engine.batches == [2, 1, 1, 1]


def test_left_padded_rows_match_unbatched_greedy_decoding():
    torch = pytest.importorskip("torch")
    transformers = pytest.importorskip("transformers")
    torch.manual_seed(0)
    config = transformers.Qwen3Config(vocab_size=96, hidden_size=32, intermediate_size=64, num_hidden_layers=2,
                                      num_attention_heads=4, num_key_value_heads=2, head_dim=8,
                                      max_position_embeddings=128)
    model = transformers.AutoModelForCausalLM.from_config(config, attn_implementation="sdpa",
                                                          torch_dtype=torch.float32).eval()

    def reference(ids, count):
        sequence = list(ids)
        with torch.inference_mode():
            for _ in range(count):
                sequence.append(int(model(input_ids=torch.tensor([sequence])).logits[0, -1].argmax()))
        return sequence[len(ids):]

    prompts = {"a": [5, 9, 2, 7, 1], "b": [3, 8, 4, 4, 6, 1, 2, 9, 5], "c": [7, 2]}
    batch = TorchBatch(torch, transformers.DynamicCache, model, "cpu")
    produced, order = {}, []

    def admit(name):
        token, added = batch.prefill(prompts[name])
        batch.append(added, len(prompts[name]))
        produced[name] = [token]
        order.append(name)

    def decode():
        for name, token in zip(order, batch.decode([produced[name][-1] for name in order]), strict=True):
            produced[name].append(token)

    admit("a")
    decode()
    decode()
    admit("b")
    decode()
    assert batch.mask.shape[1] == len(prompts["b"]) + 1
    batch.keep([0])
    order.remove("b")
    assert batch.mask.shape[1] == len(prompts["a"]) + 3
    admit("c")
    for _ in range(3):
        decode()
    assert batch.mask.shape[1] == len(prompts["a"]) + len(produced["a"]) - 1
    assert produced["a"] == reference(prompts["a"], 7)
    assert produced["b"] == reference(prompts["b"], 2)
    assert produced["c"] == reference(prompts["c"], 4)
