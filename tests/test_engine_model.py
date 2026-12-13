import json
import unittest
from unittest.mock import patch

from overauth.engine import Model


class ClaudeCliModelTests(unittest.TestCase):
    def test_extraction_retry_reduces_large_optional_arrays_only(self):
        schema = {"type": "object", "properties": {
            "rules": {"type": "array", "minItems": 4, "maxItems": 24},
            "answers": {"type": "array", "minItems": 18, "maxItems": 18},
        }}

        reduced = Model._smaller_array_schema(schema)

        self.assertEqual(reduced["properties"]["rules"]["maxItems"], 12)
        self.assertEqual(reduced["properties"]["rules"]["minItems"], 4)
        self.assertEqual(reduced["properties"]["answers"]["maxItems"], 18)
        self.assertEqual(schema["properties"]["rules"]["maxItems"], 24)

    def test_structured_output_failure_is_logged_before_retry(self):
        failed = {
            "is_error": True,
            "subtype": "error_max_structured_output_retries",
            "result": "The structured response could not be produced.",
            "usage": {"input_tokens": 12, "output_tokens": 3},
            "modelUsage": {"glm-5.3": {"costUSD": 0.02}},
        }
        completed = {
            "structured_output": {"answer": "ok"},
            "usage": {"input_tokens": 10, "output_tokens": 2},
            "modelUsage": {"glm-5.3": {"costUSD": 0.01}},
        }

        with patch("overauth.model.subprocess.run", side_effect=[
                type("Process", (), {"returncode": 1, "stdout": json.dumps(failed),
                                     "stderr": "schema retry limit\n"
                                         "[claude-code:unrecognized_model] {\"model\":\"glm-5.3\"}\n"})(),
                type("Process", (), {"returncode": 0, "stdout": json.dumps(completed),
                                     "stderr": ""})(),
        ]) as cli_run:
            model = Model("claude_cli", model="glm-5.3")
            answer = model.ask("read", "system", {"source": "manual"},
                               {"type": "object", "properties": {"answer": {"type": "string"}}})

        self.assertEqual(answer, {"answer": "ok"})
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(model.calls[0]["status"], "failed")
        self.assertEqual(model.calls[0]["error_class"], "structured_output")
        self.assertEqual(model.calls[0]["cli_subtype"], "error_max_structured_output_retries")
        self.assertEqual(model.calls[0]["cost_usd"], 0.02)
        self.assertEqual(model.calls[0]["stderr_excerpt"], "schema retry limit")
        self.assertEqual(model.calls[1]["status"], "completed")
        self.assertEqual(model.calls[1]["attempt"], 2)
        self.assertIn("--strict-mcp-config", cli_run.call_args_list[0].args[0])

    def test_document_reader_retry_uses_reduced_schema(self):
        failed = {"is_error": True, "subtype": "error_max_structured_output_retries",
            "result": "Structured output failed."}
        completed = {"structured_output": {"rules": []}}
        schema = {"type": "object", "properties": {
            "rules": {"type": "array", "items": {"type": "string"}, "maxItems": 20}}}

        with patch("overauth.model.subprocess.run", side_effect=[
                type("Process", (), {"returncode": 1, "stdout": json.dumps(failed),
                                     "stderr": "retry limit"})(),
                type("Process", (), {"returncode": 0, "stdout": json.dumps(completed),
                                     "stderr": ""})(),
        ]) as cli_run:
            model = Model("claude_cli", model="glm-5.3")
            value = model.ask("temporary_document_reader:docs", "system", {}, schema)

        self.assertEqual(value, {"rules": []})
        retry_command = cli_run.call_args_list[1].args[0]
        schema_index = retry_command.index("--json-schema") + 1
        self.assertEqual(json.loads(retry_command[schema_index])["properties"]["rules"]["maxItems"], 10)


class OpenAICompatibleTruncationTests(unittest.TestCase):
    @staticmethod
    def _response(envelope):
        payload = json.dumps(envelope).encode()

        class Fake:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return payload

        return Fake()

    def test_length_truncation_retries_once_with_larger_budget(self):
        truncated = {"choices": [{"finish_reason": "length",
            "message": {"content": '{"rules": [{"subject": "tru'}}], "usage": {}}
        good = {"choices": [{"finish_reason": "stop",
            "message": {"content": '{"answer": "ok"}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20}}
        budgets = []

        def fake_urlopen(request, timeout=None):
            budgets.append(json.loads(request.data.decode())["max_tokens"])
            return self._response(truncated if len(budgets) == 1 else good)

        schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
        import os
        with patch("overauth.model.urllib.request.urlopen", side_effect=fake_urlopen), \
                patch.dict(os.environ, {"UNIT_API_KEY": "k"}):
            model = Model("openai_compatible", model="unit-model",
                api_base_url="http://unit.test/v1", api_key_env="UNIT_API_KEY")
            value = model.ask("truncation_test", "system", {"q": 1}, schema, 100)

        self.assertEqual(value, {"answer": "ok"})
        self.assertEqual(budgets, [8100, 24300])
        self.assertEqual(model.calls[0]["status"], "retry_truncated")
        self.assertEqual(model.calls[1]["output_tokens"], 20)

    def test_persistent_truncation_fails_with_observation(self):
        always_truncated = {"choices": [{"finish_reason": "length",
            "message": {"content": '{"half": '}}], "usage": {}}
        budgets = []

        def fake_urlopen(request, timeout=None):
            budgets.append(json.loads(request.data.decode())["max_tokens"])
            return self._response(always_truncated)

        import os
        with patch("overauth.model.urllib.request.urlopen", side_effect=fake_urlopen), \
                patch.dict(os.environ, {"UNIT_API_KEY": "k"}):
            model = Model("openai_compatible", model="unit-model",
                api_base_url="http://unit.test/v1", api_key_env="UNIT_API_KEY")
            with self.assertRaises(RuntimeError):
                model.ask("truncation_test", "system", {"q": 1},
                    {"type": "object", "properties": {"answer": {"type": "string"}}}, 100)

        self.assertEqual(budgets, [8100, 24300])
        self.assertEqual(model.calls[-1]["status"], "failed")
        self.assertEqual(model.calls[-1]["error_class"], "structured_json")
        self.assertEqual(model.calls[-1]["finish_reason"], "length")


if __name__ == "__main__":
    unittest.main()
