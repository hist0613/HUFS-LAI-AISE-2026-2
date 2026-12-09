"""분류기 독립 테스트. 디스크, planner, 실제 추론 엔진을 사용하지 않는다."""

import json
import io
import unittest
from copy import deepcopy
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import classifier
from models import LLMRequest, ScannedFile


def sample(file_id: str = "f1", name: str = "보고서.pdf", selected: bool = True) -> ScannedFile:
    return {"file_id": file_id, "name": name, "rel_path": f"수업/{name}",
            "ext": ".pdf" if name.endswith(".pdf") else ".txt",
            "size_bytes": 123, "mtime": "2026-01-31T23:59:59Z", "selected": selected}


ROW = {"file_id": "f1", "target_rel_path": "문서/보고서.pdf", "reason": "보고서"}
NOTE = {"file_id": "f2", "target_rel_path": "메모/노트.txt", "reason": "필기"}
ARGS = {"endpoint": "mock", "model": "test"}


class ResponseTests(unittest.TestCase):
    def setUp(self):
        self.files = [sample(), sample("f2", "노트.txt"), sample("f3", selected=False)]

    def test_valid_items_and_empty_array(self):
        before = deepcopy(self.files)
        items = classifier.parse_llm_response(json.dumps([NOTE, ROW]), self.files)
        self.assertEqual(items, [dict(NOTE, plan_id="p_0001", action="symlink", approved=False),
                                 dict(ROW, plan_id="p_0002", action="symlink", approved=False)])
        self.assertEqual(self.files, before)
        self.assertEqual(classifier.parse_llm_response("[]", self.files), [])

    def test_bad_json_or_outer_type(self):
        for raw in (None, b"[]", "", "[", "[] text", "null", "{}", "[1]", "[[]]",
                    '[{"file_id":"x","file_id":"f1","target_rel_path":"a","reason":"ok"}]'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                classifier.parse_llm_response(raw, self.files)

    def test_missing_or_wrong_type_for_each_field(self):
        for key in ROW:
            missing = ROW.copy()
            del missing[key]
            for row in [missing] + [dict(ROW, **{key: v}) for v in (None, 1, True, [], {})]:
                with self.subTest(row=row), self.assertRaises(ValueError):
                    classifier.parse_llm_response(json.dumps([row]), self.files)

    def test_extra_fields_even_if_values_look_safe(self):
        for key, value in (("action", "move"), ("approved", False), ("plan_id", "p_9999"), ("x", 0)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                classifier.parse_llm_response(json.dumps([dict(ROW, **{key: value})]), self.files)

    def test_unknown_unselected_duplicate_or_empty_id_rejects_whole_array(self):
        for file_id in ("unknown", "f3", "f1", ""):
            with self.subTest(file_id=file_id), self.assertRaises(ValueError):
                classifier.parse_llm_response(json.dumps([ROW, dict(ROW, file_id=file_id)]), self.files)

    def test_cross_platform_paths(self):
        paths = ("", "   ", ".", "..", "/a", "C:/x", "c:x", r"D:\x", r"\\server\share\x",
                 "//server/share/x", r"\x", "../a", "a/../b", "a/..", r"a\..\b", "a/.. /b",
                 "a/./b", "a//b", "a/", "a/D:x", "a\x00b")
        for path in paths:
            with self.subTest(path=path), self.assertRaises(ValueError):
                classifier.parse_llm_response(json.dumps([dict(ROW, target_rel_path=path)]), self.files)


class LLMTests(unittest.TestCase):
    def setUp(self):
        self.request: LLMRequest = {
            "files": [sample(), sample("f2", "노트.txt"), sample("f3", selected=False)],
            "output_dirs": ["문서", "문서/PDF"],
            "excerpts": [{"file_id": "f1", "text": "보고서 내용", "error": None},
                         {"file_id": "f2", "text": "강의 내용", "error": None},
                         {"file_id": "f3", "text": "미선택", "error": None},
                         {"file_id": "f4", "text": "알 수 없음", "error": None},
                         {"file_id": "f2", "text": "실패", "error": "추출 오류"}],
        }

    def test_invalid_endpoint_blocks_network(self):
        with patch("classifier.build_opener") as opener:
            with self.assertRaises(RuntimeError):
                classifier.classify_llm(self.request, **ARGS)
            opener.assert_not_called()

    def test_prompt_metadata_and_excerpt_filter(self):
        before = deepcopy(self.request)
        with patch("classifier._call_llm", return_value=json.dumps([ROW])) as call:
            result = classifier.classify_llm(self.request, **ARGS)
        instructions, raw = call.call_args.args
        self.assertIn("target_rel_path", instructions)
        self.assertNotIn("강의 내용", instructions)
        self.assertEqual(call.call_args.kwargs, ARGS)
        data = json.loads(raw)
        self.assertEqual(data["files"], [{k: v for k, v in f.items() if k != "selected"}
                                         for f in self.request["files"][:2]])
        self.assertEqual(data["output_dirs"], self.request["output_dirs"])
        self.assertEqual(data["excerpts"], [{"file_id": "f1", "text": "보고서 내용"},
                                           {"file_id": "f2", "text": "강의 내용"}])
        self.assertEqual(result[0]["target_rel_path"], ROW["target_rel_path"])
        self.assertEqual(self.request, before)

    def test_no_excerpt_consent_or_extra_metadata(self):
        request = {"files": [dict(sample(), source_root="C:/private")],
                   "output_dirs": [], "excerpts": []}
        with patch("classifier._call_llm", return_value=json.dumps([ROW])) as call:
            classifier.classify_llm(request, **ARGS)
        data = json.loads(call.call_args.args[1])
        self.assertEqual(data["excerpts"], [])
        self.assertNotIn("source_root", data["files"][0])

    def test_absolute_metadata_blocked_before_call(self):
        for key in ("rel_path", "name", "output_dirs"):
            request = deepcopy(self.request)
            if key == "output_dirs":
                request[key] = ["C:/private"]
            else:
                request["files"][0][key] = "/private/a.pdf"
            with self.subTest(key=key), patch("classifier._call_llm") as call:
                with self.assertRaises(ValueError):
                    classifier.classify_llm(request, **ARGS)
                call.assert_not_called()

    def test_invalid_source_ids_block_request_and_response_parsing(self):
        cases = [[sample(file_id=value)] for value in ("", " ", None, 1, [])]
        cases.extend([sample(), sample(selected=selected)] for selected in (True, False))
        for files in cases:
            with self.subTest(files=files), patch("classifier._call_llm") as call:
                self.request["files"] = files
                with self.assertRaises(ValueError):
                    classifier.classify_llm(self.request, **ARGS)
                with self.assertRaises(ValueError):
                    classifier.parse_llm_response("[]", files)
                call.assert_not_called()

    def test_llm_propagates_engine_errors(self):
        with patch("classifier._call_llm", side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(RuntimeError, "offline"):
                classifier.classify_llm(self.request, **ARGS)

    def test_no_inference_without_selected_files(self):
        for files in ([], [sample(selected=False)]):
            with self.subTest(files=files), patch("classifier._call_llm") as call:
                self.request["files"] = files
                self.assertEqual(classifier.classify_llm(self.request, **ARGS), [])
                call.assert_not_called()


def completion(content: object = "[]", finish: str = "stop") -> bytes:
    return json.dumps({"choices": [{"finish_reason": finish, "message": {"content": content}}]}).encode("utf-8")


@patch.dict("os.environ", {"JAPA_LLM_ENDPOINT": "https://llm.invalid/v1/chat/completions",
                           "JAPA_LLM_MODEL": "test-model"}, clear=True)
class APITests(unittest.TestCase):
    def setUp(self):
        patcher = patch("classifier.build_opener")
        self.factory = patcher.start()
        self.addCleanup(patcher.stop)
        self.open = self.factory.return_value.open
        self.open.return_value = io.BytesIO(completion(json.dumps([ROW])))

    def test_env_settings_payload_and_real_parser(self):
        request = {"files": [sample(), sample("f2", selected=False)], "output_dirs": [], "excerpts": []}
        with patch.dict("os.environ", {"JAPA_LLM_TIMEOUT": "6.5", "JAPA_LLM_API_KEY": "dummy-key"}):
            items = classifier.classify_llm(request, endpoint="", model="")
        self.open.assert_called_once()
        sent = self.open.call_args.args[0]
        self.assertEqual(sent.full_url, "https://llm.invalid/v1/chat/completions")
        self.assertEqual(sent.get_method(), "POST")
        self.assertEqual(sent.get_header("Authorization"), "Bearer dummy-key")
        self.assertEqual(self.open.call_args.kwargs["timeout"], 6.5)
        payload = json.loads(sent.data)
        self.assertEqual(payload["model"], "test-model")
        self.assertIs(payload["stream"], False)
        self.assertEqual(payload["messages"][0], {"role": "system", "content": classifier._INSTRUCTIONS})
        self.assertEqual(payload["messages"][1]["role"], "user")
        self.assertEqual([f["file_id"] for f in json.loads(payload["messages"][1]["content"])["files"]], ["f1"])
        self.assertNotIn("dummy-key", sent.data.decode())
        self.assertEqual(items, [dict(ROW, plan_id="p_0001", action="symlink", approved=False)])

    def test_explicit_settings_override_environment_without_auth(self):
        classifier._call_llm("system", "{}", endpoint="https://other.invalid/chat", model="explicit")
        sent = self.open.call_args.args[0]
        self.assertEqual(sent.full_url, "https://other.invalid/chat")
        self.assertEqual(json.loads(sent.data)["model"], "explicit")
        self.assertIsNone(sent.get_header("Authorization"))
        self.assertEqual(self.open.call_args.kwargs["timeout"], 30)
        handler = self.factory.call_args.args[0]
        self.assertIsNone(handler.redirect_request(sent, None, 302, "Found", {}, "https://else.invalid"))

    def test_bad_settings_block_network(self):
        cases = [("ENDPOINT", value) for value in ("", "file:///tmp/x", "https://user:pass@host/x",
                  "https://host/x#fragment", "https://host:bad/x", "http://[bad")]
        cases += [("MODEL", " ")] + [("TIMEOUT", value) for value in ("", "bad", "0", "-1", "nan", "inf")]
        for key, value in cases:
            with self.subTest(key=key, value=value), patch.dict("os.environ", {"JAPA_LLM_" + key: value}):
                with self.assertRaises(RuntimeError):
                    classifier._call_llm("system", "{}", endpoint="", model="")
                self.factory.assert_not_called()

    def test_network_errors_are_not_retried_or_exposed(self):
        errors = [TimeoutError("private"), URLError("private")] + [
            HTTPError("https://private", code, "private", {}, None) for code in (302, 401, 500)]
        for error in errors:
            self.open.reset_mock()
            self.open.side_effect = error
            with self.subTest(error=type(error).__name__), self.assertRaises(RuntimeError) as caught:
                classifier._call_llm("system", "{}", endpoint="", model="")
            self.open.assert_called_once()
            self.assertNotIn("private", str(caught.exception))

    def test_bad_empty_truncated_and_oversized_responses(self):
        cases = [b"", b"{", b"null", b"[]", b"{}", b'{"choices": []}', b'{"choices": [null]}', b"\xff",
                 completion(None), completion(" "), completion("[]", "length"),
                 b"x" * (classifier._MAX_RESPONSE_BYTES + 1)]
        for raw in cases:
            self.open.return_value = io.BytesIO(raw)
            with self.subTest(prefix=raw[:40]), self.assertRaises(RuntimeError):
                classifier._call_llm("system", "{}", endpoint="", model="")

    def test_reasoning_effort_env_option_and_validation(self):
        classifier._call_llm("system", "{}", endpoint="", model="")
        self.assertNotIn("reasoning_effort", json.loads(self.open.call_args.args[0].data))

        self.open.return_value = io.BytesIO(completion(json.dumps([ROW])))
        with patch.dict("os.environ", {"JAPA_LLM_REASONING_EFFORT": "none"}):
            classifier._call_llm("system", "{}", endpoint="", model="")
        self.assertEqual(json.loads(self.open.call_args.args[0].data)["reasoning_effort"], "none")

        self.factory.reset_mock()
        with patch.dict("os.environ", {"JAPA_LLM_REASONING_EFFORT": "invalid"}):
            with self.assertRaises(RuntimeError):
                classifier._call_llm("system", "{}", endpoint="", model="")
        self.factory.assert_not_called()

    def test_specific_response_error_messages(self):
        self.open.return_value = io.BytesIO(completion("[]", "length"))
        with self.assertRaisesRegex(RuntimeError, "length"):
            classifier._call_llm("system", "{}", endpoint="", model="")

        self.open.return_value = io.BytesIO(completion("   "))
        with self.assertRaisesRegex(RuntimeError, "비어 있습니다"):
            classifier._call_llm("system", "{}", endpoint="", model="")


if __name__ == "__main__":
    unittest.main()
